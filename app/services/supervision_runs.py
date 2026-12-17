"""Count and page global run identities before fetching display details."""
from collections import Counter

from sqlalchemy import BigInteger, Text, Uuid, column, false, func, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB

from app.services.supervision_context import WORK_MODELS, direct_work_agencies, context_for_ids, runs_owned_by


# Keep evidence joins and optimization JSON expansion bounded on long histories.
CONTEXT_BATCH_SIZE = 512


def run_keys(kind, window):
    model = WORK_MODELS[kind]
    keys = select(model.id, model.created_at, literal(kind).label('kind'))
    start, end = window
    if start is not None:
        keys = keys.where(model.created_at >= start, model.created_at < end)
    return keys


def _count_by_status(source, agency_id):
    query = select(source.c.agency_id, func.max(source.c.agency_name).label('agency_name'),
                   source.c.status, func.count().label('n'))
    if agency_id is not None:
        query = query.where(source.c.agency_id == agency_id)
    return query.group_by(source.c.agency_id, source.c.status)


async def run_status_counts(db, kind, window, agency_id):
    """Group directly attributed runs in SQL. Resolve historical exceptions in batches."""
    direct = direct_work_agencies(kind, run_keys(kind, window).add_columns(WORK_MODELS[kind].status))
    counts = _count_by_status(direct, agency_id).where(direct.c.agency_id.is_not(None))
    unresolved = select(direct.c.id).where(direct.c.agency_id.is_(None))
    historical = Counter()
    cursor = await db.stream_scalars(unresolved)
    try:
        async for ids in cursor.partitions(CONTEXT_BATCH_SIZE):
            legacy = context_for_ids(kind, ids)
            for agency, name, status, count in await db.execute(_count_by_status(legacy, agency_id)):
                historical[agency, name, status] += count
    finally:
        await cursor.close()
    if historical:
        # Combine batch aggregates under the same PostgreSQL collation as the
        # direct groups, including NULL names and former names of an agency.
        data = [dict(agency_id=str(agency) if agency else None, agency_name=name, status=status, n=count)
                for (agency, name, status), count in historical.items()]
        records = func.jsonb_to_recordset(literal(data, type_=JSONB)).table_valued(
            column('agency_id', Uuid), column('agency_name', Text), column('status', Text),
            column('n', BigInteger)).render_derived(with_types=True)
        groups = union_all(counts, select(records)).subquery()
        counts = select(groups.c.agency_id, func.max(groups.c.agency_name), groups.c.status,
                        func.sum(groups.c.n).cast(BigInteger)).group_by(groups.c.agency_id, groups.c.status)
    return await db.execute(counts)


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
    if filters.agency_id is None and filters.agency_context_source is None:
        return keys.add_columns(literal(filters.user_id is not None).label('needs_context'))

    direct = direct_work_agencies(kind, keys)
    legacy = direct.c.agency_id.is_(None)
    source = filters.agency_context_source
    if source in ('workspace', 'recorded', 'preserved_before_global_scope'):
        legacy = false()
    query = select(direct.c.id, direct.c.created_at, direct.c.kind,
                   (literal(True) if filters.user_id is not None else legacy).label('needs_context'))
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
                if filters.user_id is not None and filters.agency_id is None and filters.agency_context_source is None:
                    owners = runs_owned_by(kind, filters.user_id, ids)
                    query = select(owners.c.id)
                else:
                    ctx = context_for_ids(kind, ids)
                    query = select(ctx.c.id)
                    for column, value in ((ctx.c.owner_user_id, filters.user_id),
                                          (ctx.c.agency_id, filters.agency_id),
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
    requires_resolution = (filters.user_id is not None or filters.agency_context_source in ('derived_current', 'unknown') or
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
            rows = (await db.execute(select(context_for_ids(kind, ids)))).mappings()
            details.update(((kind, row['id']), row) for row in rows)
    return [details[key] for key in page], total
