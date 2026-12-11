"""Capture or compare a private per-account inventory during a quiesced workspace rehearsal."""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from sqlalchemy import any_, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.ownership import depot_stop_access_filter
from app.core.workspace_definitions import RESOURCE_TARGETS
from app.core.workspaces import WorkspaceContext, apply_context
from app.models import TripPredictions
from app.services.workspace_backfill import ownership_query
from scripts.workspace_preflight import source_dsn, write_private_report


def within(column, ids):
    return column == any_(bindparam('candidate_ids', value=ids, type_=ARRAY(UUID(as_uuid=True))))


def fingerprint(ids):
    digest = hashlib.sha256()
    for value in sorted(ids):
        digest.update(value.bytes)
    return {'count': len(ids), 'sha256': digest.hexdigest()}


async def inventory(db, *, scoped):
    await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
    accounts = (await db.execute(text("""
        SELECT id, company_id FROM public.users
        WHERE role IN ('analyst','viewer','admin') ORDER BY id
    """))).all()
    trips = list(await db.scalars(text("SELECT id FROM public.gtfs_trips WHERE status<>'gtfs'")))
    # Shared timetable stops are not private workspace records. A legacy private
    # stop required a depot owned by the reader.
    stops = list(await db.scalars(text("""
        SELECT DISTINCT d.stop_id FROM public.depots d WHERE d.stop_id IS NOT NULL
        AND NOT EXISTS (SELECT FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
                        WHERE st.stop_id=d.stop_id AND t.status='gtfs')
    """)))
    workspaces = {}
    if scoped:
        workspaces = {(u, a): w for w, u, a in (await db.execute(text("""
            SELECT id,owner_user_id,agency_id FROM public.personal_workspaces
        """)))}
    result = {}
    for owner, agency in accounts:
        if scoped:
            # One repeatable-read transaction for the whole comparison. Verify
            # the restricted DB principal and the directory binding at every switch.
            context = WorkspaceContext(workspaces[owner, agency], owner, agency)
            await (await db.connection()).run_sync(apply_context, context, False)
        report = {}
        for kind in RESOURCE_TARGETS:
            model, query = ownership_query(kind, owner, agency)
            if kind == 'auxiliary_trip':
                query = query.where(within(model.id, trips))
            if kind == 'private_stop':
                # The unscoped inventory already excluded every timetable stop.
                query = select(model.id).where(within(model.id, stops), depot_stop_access_filter(owner))
            ids = list(await db.scalars(query))
            report[kind] = fingerprint(ids)
            if kind == 'prediction':
                children = select(TripPredictions.id).where(within(TripPredictions.prediction_run_id, ids))
                report['trip_result'] = fingerprint(list(await db.scalars(children)))
        result[str(owner)] = {'initial_agency': str(agency), 'records': report}
    return result


async def run(args):
    dsn = source_dsn('WORKSPACE_VISIBILITY_DATABASE_URL').replace('postgresql://', 'postgresql+asyncpg://', 1)
    engine = create_async_engine(dsn, hide_parameters=True, connect_args={'server_settings': {
        'application_name': 'workspace-visibility', 'default_transaction_read_only': 'on', 'jit': 'off',
    }})
    try:
        async with async_sessionmaker(engine).begin() as db:
            actual = await inventory(db, scoped=args.compare is not None)
    finally:
        await engine.dispose()
    if args.capture is not None:
        write_private_report(args.capture, {'version': 1, 'accounts': actual})
    else:
        expected = json.loads(Path(args.compare).read_text())
        if expected['version'] != 1:
            raise ValueError('Unknown baseline format')
        baseline = expected['accounts']
        if baseline != actual:
            changed = Counter()
            for owner in baseline.keys() & actual.keys():
                before, after = baseline[owner], actual[owner]
                if before['initial_agency'] != after['initial_agency']:
                    changed['initial_agency'] += 1
                for kind in before['records'].keys() | after['records'].keys():
                    if before['records'].get(kind) != after['records'].get(kind):
                        changed[kind] += 1
            print(json.dumps({'matched': False, 'missing_accounts': len(baseline.keys() - actual.keys()),
                              'extra_accounts': len(actual.keys() - baseline.keys()), 'changed_accounts_by_kind': changed}))
            return 1
    totals = Counter()
    for entry in actual.values():
        totals.update({k: v['count'] for k, v in entry['records'].items()})
    summary = {'accounts': len(actual), 'counts': totals}
    if args.compare is not None:
        summary['matched'] = True
    print(json.dumps(summary))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--capture', metavar='PRIVATE_FILE', help='Capture pre-workspace API visibility')
    mode.add_argument('--compare', metavar='PRIVATE_FILE', help='Compare actual scoped reads with the captured baseline')
    try:
        return asyncio.run(run(parser.parse_args(argv)))
    except Exception:
        print('Workspace visibility check failed. Verify the database, restricted login and baseline.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
