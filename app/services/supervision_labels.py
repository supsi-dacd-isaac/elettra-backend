"""Bounded current display labels, separate from immutable audit snapshots.

Only public names/email are selected, after pagination, in the reader's existing
read-only transaction. Missing/deleted identities stay unknown; a background
event's owner is never presented as its actor.
"""

from sqlalchemy import func, select

from app.models import GtfsStops, GtfsTrips, PredictionRuns, Shifts, Users
from app.schemas.supervision import EventSummary, SessionSummary, WorkSummary
from app.services.supervision_context import WORK_MODELS


async def enrich_labels(db, items):
    identities = set()
    for item in items:
        fields = ('user_id',) if isinstance(item, SessionSummary) else ('actor_user_id', 'owner_user_id') if isinstance(item, EventSummary) else ('owner_user_id',)
        identities.update(value for field in fields if (value := getattr(item, field, None)) is not None)
    people = {row.id: row for row in (await db.execute(
        select(Users.id, Users.full_name, Users.email).where(Users.id.in_(identities)))).all()} if identities else {}
    resources = {}
    types = {'user': Users, 'prediction_run': PredictionRuns, 'optimization_run': WORK_MODELS['optimization'],
             'yearly_analysis': WORK_MODELS['analysis'], 'bus_model': WORK_MODELS['bus-models'],
             'bus': WORK_MODELS['buses'], 'depot': WORK_MODELS['depots'], 'shift': Shifts,
             'auxiliary_trip': GtfsTrips, 'gtfs_trip': GtfsTrips, 'gtfs_stop': GtfsStops,
             'gtfs_route': WORK_MODELS['gtfs-routes']}
    grouped = {}
    for item in items:
        if isinstance(item, EventSummary) and item.resource_type in types and item.resource_id:
            grouped.setdefault(item.resource_type, set()).add(item.resource_id)
    for kind, ids in grouped.items():
        model = types[kind]
        if kind == 'prediction_run':
            query = select(model.id, Shifts.name).outerjoin(Shifts, Shifts.id == model.shift_id)
        else:
            label = (func.coalesce(func.nullif(Users.full_name, ''), Users.email) if kind == 'user' else
                     func.coalesce(func.nullif(model.route_short_name, ''), model.route_long_name) if kind == 'gtfs_route' else
                     func.coalesce(func.nullif(model.trip_short_name, ''), model.trip_headsign) if kind in {'gtfs_trip', 'auxiliary_trip'} else
                     model.stop_name if kind == 'gtfs_stop' else model.name)
            query = select(model.id, label)
        resources.update({(kind, rid): name for rid, name in (await db.execute(query.where(model.id.in_(ids)))).all()})
    for item in items:
        prefixes = ('user',) if isinstance(item, SessionSummary) else ('actor', 'owner') if isinstance(item, EventSummary) else ('owner',)
        for prefix in prefixes:
            uid = getattr(item, 'user_id' if prefix == 'user' else prefix + '_user_id')
            person = people.get(uid)
            setattr(item, prefix + '_full_name', person.full_name if person else None)
            setattr(item, prefix + '_email', person.email if person else None)
        if isinstance(item, EventSummary):
            item.resource_name = resources.get((item.resource_type, item.resource_id))
    return items
