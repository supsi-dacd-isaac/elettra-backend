"""Offline population of initial workspaces, with owner-sized transaction checkpoints."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from uuid import UUID
import json

from sqlalchemy import select, text

from app.core.ownership import (
    gtfs_stop_accessible_filter, gtfs_trip_accessible_filter,
    prediction_run_owned_filter, shift_trips_accessible_filter, yearly_analysis_owned_filter,
)
from app.core.workspace_definitions import RESOURCE_TARGETS, WORKSPACE_TABLE_NAMES
from app.core.workspace_storage import validate_workspace_storage
from app.models import (
    Buses, BusesModels, Depots, GtfsStops, GtfsTrips, OptimizationRuns,
    PredictionRuns, Shifts, YearlyAnalysis, YearlyAnalysisWeatherRevisions,
)
from app.schemas.gtfs_dataset import GtfsDatasetReference
from app.services.shift_planner import Programme, Service, Stay
from app.services.workspace_preflight import SOURCE_TABLES, _read_inventory

POLICY = 'initial-workspace-v1'
JOURNAL = 'workspace_backfill_decisions'
ORDINARY = {'analyst', 'admin', 'viewer'}


class BackfillBlocked(Exception):
    """Only fixed operator diagnostics may reach aggregate output."""


@dataclass(frozen=True)
class Decision:
    classification: str
    disposition: str
    reasons: tuple
    # Initial owner/agency pair, resolved to its immutable workspace at insertion.
    pair: tuple | None = None


def account_decision(owner, user, agencies):
    if user['role'] == 'supervisor':
        return Decision('supervisor', 'global_supervisor', ('global_role',))
    if user['role'] not in ORDINARY:
        return Decision('invalid', 'preserved_unassigned', ('invalid_role',))
    if user['agency'] not in agencies:
        return Decision('missing', 'preserved_unassigned', ('initial_agency_unavailable',))
    return Decision('resolved', 'initial_workspace', (), (owner, user['agency']))


def ownership_query(kind, owner, agency):
    """Use the same access predicates as legacy reads, including JSON marker semantics."""
    direct = {'model': BusesModels, 'bus': Buses, 'depot': Depots, 'optimization': OptimizationRuns}
    if kind in direct:
        model = direct[kind]
        return model, select(model.id).where(model.user_id == owner)
    if kind == 'shift':
        return Shifts, select(Shifts.id).join(Buses, Shifts.bus_id == Buses.id).where(
            Buses.user_id == owner, shift_trips_accessible_filter(owner, agency))
    if kind == 'prediction':
        return PredictionRuns, select(PredictionRuns.id).where(prediction_run_owned_filter(owner))
    if kind == 'analysis':
        return YearlyAnalysis, select(YearlyAnalysis.id).where(yearly_analysis_owned_filter(owner))
    if kind == 'revision':
        return YearlyAnalysisWeatherRevisions, select(YearlyAnalysisWeatherRevisions.id).join(
            YearlyAnalysis, YearlyAnalysisWeatherRevisions.yearly_analysis_id == YearlyAnalysis.id
        ).where(yearly_analysis_owned_filter(owner))
    if kind == 'auxiliary_trip':
        return GtfsTrips, select(GtfsTrips.id).where(
            GtfsTrips.status != 'gtfs', gtfs_trip_accessible_filter(owner, agency))
    if kind == 'private_stop':
        return GtfsStops, select(GtfsStops.id).where(gtfs_stop_accessible_filter(owner, agency))
    raise BackfillBlocked('unknown_resource_kind')


# Additional saved configuration can contain private references beyond the step 5
# projections. Preserve it for review when the v1 policy cannot prove its scope.
# Only matching row IDs leave PostgreSQL. No saved payload is logged/copied.
EMBEDDED_REVIEW = {
    'optimization': """CASE WHEN jsonb_typeof(input_params)='object' THEN
        (jsonb_strip_nulls(input_params) - ARRAY['shift_ids','prediction_run_ids',
        'reference_prediction_run_ids','bus_model_id'])::text ~* $1 OR results::text ~* $1
        OR (input_params->>'bus_model_id' IS NOT NULL
            AND input_params->>'bus_model_id' IS DISTINCT FROM bus_model_id::text)
        OR EXISTS (SELECT FROM jsonb_object_keys(CASE WHEN
          jsonb_typeof(input_params->'reference_prediction_run_ids')='object'
          THEN input_params->'reference_prediction_run_ids' ELSE '{}' END) k
          WHERE NOT COALESCE((input_params->'shift_ids') ? k, false)) ELSE true END""",
    'analysis': """CASE WHEN jsonb_typeof(features)='object' THEN
        (features - ARRAY['_owner_user_id','config'])::text ~* $1 OR
        CASE WHEN jsonb_typeof(features->'config')='object' THEN
          ((features->'config') - ARRAY['shift_ids','bus_model_id'])::text ~* $1
        ELSE features ? 'config' END ELSE true END""",
    'revision': "previous_features::text ~* $1",
    'prediction': "contextual_parameters::text ~* $1 OR summary::text ~* $1",
}
# Match identifier-shaped fields even when the saved identifier itself is malformed.
IDENTIFIER_PATTERN = r'"([^"]*_)?ids?"\s*:|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'


async def programme_depots(connection, shift_id, saved):
    """Validate v1 embedded trips against persisted movements before following depot IDs."""
    if not isinstance(saved, dict):
        raise ValueError()
    GtfsDatasetReference.model_validate(saved.pop('dataset'))
    connections = saved.pop('connections')
    saved.pop('creation_payload', None)
    saved.pop('revision')
    programme = Programme.model_validate(saved)
    if not isinstance(connections, list) or len(connections) > 1001:
        raise ValueError()

    trips = await connection.fetch("""
        SELECT t.id,t.status::text,t.route_id,
          CASE WHEN t.status <> 'gtfs' THEN ARRAY(SELECT st.stop_id FROM public.gtfs_stops_times st
                WHERE st.trip_id=t.id ORDER BY st.stop_sequence LIMIT 3) END stops
        FROM public.shifts_structures s JOIN public.gtfs_trips t ON t.id=s.trip_id
        WHERE s.shift_id=$1 LIMIT 1502""", shift_id)
    movements = {r['id']: r for r in trips}
    if len(trips) > 1501:
        raise ValueError()
    services = {s.trip_id for s in programme.steps if isinstance(s, Service)}
    if services != {t for t, row in movements.items() if row['status'] == 'gtfs'}:
        raise ValueError()
    auxiliary = set()
    for item in connections:
        if not isinstance(item, dict) or set(item) != {'id', 'key'}:
            raise ValueError()
        trip_id = UUID(item['id'])
        row = movements[trip_id]
        key = item['key']
        if (not isinstance(key, list) or len(key) != 7 or row['status'] == 'gtfs'
                or key[:2] != [programme.weekday, row['status']]
                or [UUID(key[2]), UUID(key[3])] != row['stops'] or UUID(key[6]) != row['route_id']):
            raise ValueError()
        auxiliary.add(trip_id)
    if auxiliary != movements.keys() - services:
        raise ValueError()
    return {programme.depot_id, *(s.depot_id for s in programme.steps if isinstance(s, Stay))}


async def programme_evidence(connection, inventory):
    review = set()
    sql = """
        SELECT id, CASE WHEN octet_length(programme::text) <= 262144 THEN programme::text END payload
        FROM public.shifts WHERE programme IS NOT NULL AND programme <> '{}'::jsonb"""
    async for row in connection.cursor(sql):
        key = 'shift', str(row['id'])
        try:
            if row['payload'] is None:
                raise ValueError()
            depots = await programme_depots(connection, row['id'], json.loads(row['payload']))
        except (ValueError, TypeError, AttributeError, KeyError):
            review.add(key)
            continue
        for depot in depots:
            inventory.link(inventory.resources[key], 'depot', depot)
    return review


async def build_plan(session, connection, max_resources, max_rows):
    # Journal v1 is immutable, including the decisions made by earlier builds.
    # Migration 024 independently reconciles actual historical access at cutover.
    inventory, _ = await _read_inventory(connection, max_resources, max_rows, replay_v1=True)
    # A private auxiliary trip also needs all its private stops in the same scope.
    for stop in inventory.resources.values():
        if stop.kind == 'private_stop':
            for target in stop.dependencies:
                if target[0] == 'auxiliary_trip' and target in inventory.resources:
                    inventory.link(inventory.resources[target], stop.kind, stop.id)

    decisions = {('account', owner): account_decision(owner, user, inventory.agencies)
                 for owner, user in inventory.users.items()}
    review = await programme_evidence(connection, inventory)
    details = {(r['kind'], r['id']): r for r in inventory.evaluate()}
    for kind, condition in EMBEDDED_REVIEW.items():
        sql = f'SELECT id FROM public.{RESOURCE_TARGETS[kind]} WHERE {condition}'
        params = [IDENTIFIER_PATTERN] if '$1' in condition else []
        async for row in connection.cursor(sql, *params):
            review.add((kind, str(row['id'])))

    candidates = defaultdict(list)
    reverse = defaultdict(set)
    for key, row in details.items():
        owner, agency = row['candidate_owner'], row['candidate_agency']
        pair = owner, agency
        reasons = set(row['reasons']) - {'derived_owner_requires_policy'}
        if row['classification'] == 'resolved':
            account = decisions.get(('account', owner))
            if account is None or account.pair != pair:
                reasons.add('not_initial_company')
            elif key in review:
                reasons.add('embedded_references_require_review')
            else:
                candidates[(key[0], owner, agency)].append(key[1])
        decisions[key] = Decision(row['classification'], 'preserved_unassigned', tuple(sorted(reasons)))
        for dependency in row['dependencies']:
            reverse[tuple(dependency)].add(key)

    for (kind, owner, agency), ids in candidates.items():
        model, query = ownership_query(kind, UUID(owner), UUID(agency))
        for offset in range(0, len(ids), 1000):
            batch = ids[offset:offset + 1000]
            allowed = {str(value) for value in await session.scalars(
                query.where(model.id.in_([UUID(value) for value in batch])))}
            for value in batch:
                if value in allowed:
                    decisions[kind, value] = Decision('resolved', 'mapped', (), (owner, agency))
                else:
                    decisions[kind, value] = Decision('resolved', 'preserved_unassigned', ('legacy_access_unproved',))

    # Withdraw initially admissible parents until their private dependency closure
    # is also admissible. Each withdrawn row enters the queue once, including cycles.
    rejected = deque(key for key in details if decisions[key].pair is None)
    for key, row in details.items():
        pair = decisions[key].pair
        if pair and any(tuple(dep) not in decisions or decisions[tuple(dep)].pair not in (None, pair)
                        for dep in row['dependencies']):
            decisions[key] = Decision('resolved', 'preserved_unassigned', ('dependency_workspace_mismatch',))
            rejected.append(key)
    while rejected:
        for parent in reverse[rejected.popleft()]:
            if decisions[parent].pair:
                decisions[parent] = Decision('resolved', 'preserved_unassigned', ('dependency_unassigned',))
                rejected.append(parent)
    return decisions


async def stored_metadata(connection, max_rows):
    async def bounded_rows(table, columns):
        rows = await connection.fetch(f'SELECT {columns} FROM public.{table} LIMIT $1', max_rows + 1)
        if len(rows) > max_rows:
            raise BackfillBlocked('metadata_limit')
        return rows

    workspaces = {(str(r['owner_user_id']), str(r['agency_id'])): r['id']
                  for r in await bounded_rows('personal_workspaces', 'id,owner_user_id,agency_id')}
    links = {(r['resource_kind'], str(r['resource_id'])): r['workspace_id']
             for r in await bounded_rows('workspace_resource_links', 'resource_kind,resource_id,workspace_id')}
    journal = {(r['subject_kind'], str(r['subject_id'])): r for r in await bounded_rows(JOURNAL, '*')}
    return workspaces, links, journal


async def retained_history(connection, decisions, links, journal):
    """Legacy DELETE remains valid. Keep its decisions as history, never resurrect a link."""
    absent = journal.keys() - decisions.keys()
    by_kind = defaultdict(list)
    for kind, value in absent:
        if (kind, value) in links:
            raise BackfillBlocked('previous_decision_drift')
        by_kind[kind].append(value)
    tables = {'account': 'users', **RESOURCE_TARGETS}
    for kind, values in by_kind.items():
        if kind not in tables or await connection.fetchval(
            f'SELECT EXISTS(SELECT FROM public.{tables[kind]} WHERE id=ANY($1::uuid[]))', values
        ):
            # An existing target changed scope (e.g. a private stop became shared).
            raise BackfillBlocked('previous_decision_drift')
    return len(absent)


def pending_groups(decisions, workspaces, links, journal):
    """Never quietly replace a recorded decision or adopt an unexpected mapping."""
    if links.keys() - decisions.keys():
        raise BackfillBlocked('previous_decision_drift')
    groups = defaultdict(list)
    for key, decision in decisions.items():
        workspace = workspaces.get(decision.pair)
        prior = journal.get(key)
        if key in links and (decision.disposition != 'mapped' or workspace != links[key]):
            raise BackfillBlocked('previous_decision_drift' if prior else 'existing_link_conflict')
        if prior is None:
            groups[decision.pair[0] if decision.pair else ''].append(key)
            continue
        if (prior['policy_version'] != POLICY or prior['classification'] != decision.classification
                or prior['disposition'] != decision.disposition or tuple(prior['reasons']) != decision.reasons
                or prior['workspace_id'] != workspace or (decision.pair and workspace is None)
                or (decision.disposition == 'mapped' and key not in links)):
            raise BackfillBlocked('previous_decision_drift')
    return groups


async def persist(connection, decisions, keys, workspaces, links):
    pairs = {decisions[key].pair for key in keys if decisions[key].pair}
    for owner, agency in sorted(pairs - workspaces.keys()):
        workspaces[owner, agency] = await connection.fetchval("""
            INSERT INTO public.personal_workspaces(owner_user_id,agency_id)
            VALUES($1,$2) RETURNING id""", owner, agency)
    new_links = defaultdict(list)
    records = []
    for kind, value in keys:
        decision = decisions[kind, value]
        workspace = workspaces.get(decision.pair)
        if decision.disposition == 'mapped' and (kind, value) not in links:
            new_links[kind].append((workspace, decision.pair[0], value))
        records.append((kind, value, POLICY, decision.classification, decision.disposition,
                        workspace, decision.reasons))
    for kind, rows in new_links.items():
        if kind not in RESOURCE_TARGETS:
            raise BackfillBlocked('unknown_resource_kind')
        await connection.executemany(f"""
            INSERT INTO public.workspace_resource_links
                (workspace_id,owner_user_id,resource_kind,resource_id,{kind}_id)
            VALUES($1,$2,'{kind}',$3,$3)""", rows)
    await connection.executemany("""
        INSERT INTO public.workspace_backfill_decisions
            (subject_kind,subject_id,policy_version,classification,disposition,workspace_id,reasons)
        VALUES($1,$2,$3,$4,$5,$6,$7)""", records)


async def checkpoint(sessions, *, apply=False, owners_per_batch=50, max_resources=250_000, max_rows=1_000_000):
    """Commit whole owners and their dependency graphs or roll the batch back."""
    if not 1 <= owners_per_batch <= 1000:
        raise ValueError('Invalid owner batch size')
    async with sessions.begin() as session:
        transaction = 'READ COMMITTED READ WRITE' if apply else 'REPEATABLE READ READ ONLY'
        await session.execute(text('SET TRANSACTION ISOLATION LEVEL ' + transaction))
        await session.execute(text('SET LOCAL search_path = pg_catalog, public'))
        connection = (await (await session.connection()).get_raw_connection()).driver_connection
        if apply:
            if not await connection.fetchval('SELECT pg_try_advisory_xact_lock(573916420199::bigint)'):
                raise BackfillBlocked('mapper_busy')
            source_names = ','.join('public.' + name for name in sorted(SOURCE_TABLES))
            destination_names = ','.join('public.' + name for name in sorted((*WORKSPACE_TABLE_NAMES, JOURNAL)))
            await connection.execute(f'LOCK TABLE {source_names} IN SHARE MODE NOWAIT')
            await connection.execute(f'LOCK TABLE {destination_names} IN SHARE ROW EXCLUSIVE MODE NOWAIT')

        await validate_workspace_storage(session, principal=None)
        private = await connection.fetchval("""
            SELECT c.relkind='r' AND c.relpersistence='p' AND NOT c.relrowsecurity AND NOT c.relhasrules
              AND NOT c.relhastriggers
              AND (SELECT array_agg(a.attname::text || ' ' || format_type(a.atttypid,a.atttypmod)
                       || CASE WHEN a.attnotnull THEN '!' ELSE '' END ORDER BY a.attnum)
                   FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped)
                = ARRAY['subject_kind text!','subject_id uuid!','policy_version text!',
                        'classification text!','disposition text!','workspace_id uuid','reasons text[]!',
                        'recorded_at timestamp with time zone!']
              AND EXISTS (SELECT FROM pg_constraint k JOIN pg_index i ON i.indexrelid=k.conindid
                WHERE k.conrelid=c.oid AND k.contype='p' AND k.convalidated AND NOT k.condeferrable
                  AND i.indisvalid AND i.indisready
                  AND ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY n(num,pos)
                    JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=n.num ORDER BY n.pos)
                    = ARRAY['subject_kind','subject_id'])
              AND (SELECT array_agg(a.attname::text || '=' || pg_get_expr(d.adbin,d.adrelid))
                   FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid=d.adrelid AND a.attnum=d.adnum
                   WHERE d.adrelid=c.oid) = ARRAY['recorded_at=clock_timestamp()']
              AND NOT EXISTS (
                SELECT FROM aclexplode(c.relacl) a WHERE a.grantee<>c.relowner)
              AND NOT EXISTS (SELECT FROM pg_attribute a, LATERAL aclexplode(a.attacl) p
                WHERE a.attrelid=c.oid AND p.grantee<>c.relowner)
            FROM pg_class c WHERE c.oid=to_regclass('public.workspace_backfill_decisions')""")
        if not private:
            raise BackfillBlocked('private_journal_required')
        # The single-company mapper is a pre-cutover tool. Once stamped resources
        # exist, their owners can have multiple agencies and its legacy inference
        # could assign a conflicting link to a resource with a known workspace.
        stamped_tables = await connection.fetch("""
            SELECT rel.relname FROM pg_catalog.pg_attribute col
            JOIN pg_catalog.pg_class rel ON rel.oid=col.attrelid
            WHERE rel.relnamespace='public'::regnamespace AND rel.relname=ANY($1::text[])
              AND col.attname='personal_workspace_id' AND NOT col.attisdropped
        """, list(RESOURCE_TARGETS.values()))
        for table in stamped_tables:
            if await connection.fetchval(f"SELECT EXISTS(SELECT FROM public.{table['relname']} WHERE personal_workspace_id IS NOT NULL)"):
                raise BackfillBlocked('legacy_checkpoint_after_workspace_writes')
        decisions = await build_plan(session, connection, max_resources, max_rows)
        workspaces, links, journal = await stored_metadata(connection, max_rows)
        historical = await retained_history(connection, decisions, links, journal)
        groups = pending_groups(decisions, workspaces, links, journal)
        selected = sorted(groups)[:owners_per_batch] if apply else []
        keys = [key for group in selected for key in groups[group]]
        if keys:
            await persist(connection, decisions, keys, workspaces, links)
        remaining = sum(map(len, groups.values())) - len(keys)
        counts = Counter(d.disposition for d in decisions.values())
        reasons = Counter(reason for d in decisions.values() if d.disposition == 'preserved_unassigned'
                          for reason in d.reasons)
        return {'policy_version': POLICY, 'mode': 'apply' if apply else 'preview',
                'counts': dict(counts), 'exception_reasons': dict(reasons),
                'deleted_subjects_retained': historical, 'pending_decisions': remaining, 'recorded_this_batch': len(keys)}
