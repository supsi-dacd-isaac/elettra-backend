"""Count and page global run identities before fetching display details."""
from sqlalchemy import false, func, literal, or_, select, union_all

from app.services.supervision_context import WORK_MODELS, direct_run_agencies, run_context, runs_owned_by


# Keep evidence joins and optimization JSON expansion bounded on long histories.
CONTEXT_BATCH_SIZE = 512


def run_keys(kind, window):
    model = WORK_MODELS[kind]
    keys = select(model.id, model.created_at, literal(kind).label('kind'))
    start, end = window
    if start is not None:
        keys = keys.where(model.created_at >= start, model.created_at < end)
    return keys


def _candidates(kind, filters, window):
    model = WORK_MODELS[kind]
    keys = run_keys(kind, window)
    if filters.status is not None:
        keys = keys.where(model.status == filters.status)
    if filters.operation_id is not None:
        keys = keys.where(model.audit_operation_id == filters.operation_id)
    if filters.user_id is not None:
        # A different recorded owner is either the sole owner or conflicting
        # evidence. Neither can resolve to the requested user.
        keys = keys.where(or_(model.user_id.is_(None), model.user_id == filters.user_id))
        owners = runs_owned_by(kind, filters.user_id)
        keys = keys.join(owners, owners.c.id == model.id)
    if filters.agency_id is None and filters.agency_context_source is None:
        return keys.add_columns(false().label('needs_context'))

    direct = direct_run_agencies(kind, keys)
    legacy = direct.c.agency_id.is_(None)
    source = filters.agency_context_source
    if source in ('workspace', 'recorded', 'preserved_before_global_scope'):
        legacy = false()
    query = select(direct.c.id, direct.c.created_at, direct.c.kind, legacy.label('needs_context'))
    if filters.agency_id is not None:
        query = query.where(or_(legacy, direct.c.agency_id == filters.agency_id))
    if source is not None:
        query = query.where(or_(legacy, direct.c.agency_context_source == source))
    return query


async def _matching_page(db, ordered, kinds, filters):
    # The total must include all matches. Stream only keys, resolving uncertain
    # rows in bounded sets so a legacy record is never lost at a page boundary.
    total, page = 0, []
    cursor = await db.stream(ordered)
    try:
        async for batch in cursor.partitions(CONTEXT_BATCH_SIZE):
            matched = set()
            for kind in kinds:
                ids = [row.id for row in batch if row.needs_context and row.kind == kind]
                if not ids:
                    continue
                ctx = run_context(kind, ids)
                query = select(ctx.c.id)
                for column, value in ((ctx.c.agency_id, filters.agency_id),
                                      (ctx.c.agency_context_source, filters.agency_context_source)):
                    if value is not None:
                        query = query.where(column == value)
                matched.update((kind, rid) for rid in await db.scalars(query))
            for row in batch:
                key = (row.kind, row.id)
                if not row.needs_context or key in matched:
                    if filters.skip <= total < filters.skip + filters.limit:
                        page.append(key)
                    total += 1
    finally:
        await cursor.close()
    return page, total


async def run_page(db, filters, window):
    kinds = [filters.kind] if filters.kind else ['prediction', 'optimization']
    candidates = union_all(*[_candidates(k, filters, window) for k in kinds]).subquery()
    ordered = select(candidates).order_by(candidates.c.created_at.desc().nulls_last(),
                                          candidates.c.id.desc(), candidates.c.kind.desc())
    requires_resolution = (filters.agency_context_source in ('derived_current', 'unknown') or
                           (filters.agency_id is not None and filters.agency_context_source is None))
    if requires_resolution:
        page, total = await _matching_page(db, ordered, kinds, filters)
    else:
        total = await db.scalar(select(func.count()).select_from(candidates))
        rows = await db.execute(ordered.offset(filters.skip).limit(filters.limit))
        page = [(row.kind, row.id) for row in rows]
    details = {}
    for kind in kinds:
        ids = [rid for source, rid in page if source == kind]
        if ids:
            rows = (await db.execute(select(run_context(kind, ids)))).mappings()
            details.update(((kind, row['id']), row) for row in rows)
    return [details[key] for key in page], total
