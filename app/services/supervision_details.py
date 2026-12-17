"""Materialize saved details without computing, repairing or downloading data."""

from uuid import UUID

from sqlalchemy import false, select

from app.models import (
    AuditEvents, Buses, BusesModels, Depots, GtfsRoutes, GtfsStops, GtfsStopsTimes, GtfsTrips,
    OptimizationRuns, PredictionRuns, Shifts, ShiftsStructures, TripPredictions,
    Users, WeatherTemperatureSeries, YearlyAnalysis,
)
from app.schemas.supervision import EventDetail, RelatedReference, UserDetail, WorkDetail
from app.services.supervision import not_found
from app.services.supervision_context import WORK_MODELS, run_context, work_context
from app.services.supervision_privacy import saved_json
from app.services.supervision_labels import enrich_labels


PREFIX = '/api/v1/supervision'
INPUT_FIELDS = {
    'prediction': ('shift_id', 'bus_model_id', 'yearly_analysis_id', 'model_name', 'prediction_stack', 'auxiliary_estimator_release',
                   'external_temp_celsius', 'auxiliary_heating_type', 'occupancy_percent', 'contextual_parameters'),
    'optimization': ('mode', 'input_params', 'prediction_run_ids'),
    'analysis': ('name', 'optimization_run_id', 'weather_temperature_series_id', 'weather_cluster_k', 'weather_cluster_start_time', 'weather_cluster_end_time'),
    'bus-models': ('name', 'specs', 'manufacturer', 'description'),
    'buses': ('name', 'specs', 'bus_model_id'),
    'depots': ('name', 'address', 'features', 'stop_id'),
    'shifts': ('name', 'bus_id', 'service_weekday', 'programme'),
    'auxiliary-trips': ('trip_id', 'route_id', 'service_id', 'gtfs_service_id', 'status', 'trip_headsign', 'trip_short_name', 'direction_id',
                        'block_id', 'shape_id', 'start_stop_name', 'end_stop_name', 'departure_time', 'arrival_time'),
    'gtfs-routes': ('route_id', 'agency_id', 'gtfs_file_date', 'gtfs_year', 'route_short_name', 'route_long_name', 'route_desc', 'route_type', 'route_color', 'route_text_color'),
}


async def user_detail(reader, user_id):
    row = (await reader.db.execute(reader.users_query().where(Users.id == user_id))).mappings().first()
    if row is None:
        raise not_found()
    data = UserDetail(**row, links={key: f'{PREFIX}/{key}?user_id={user_id}' for key in ('sessions', 'events', 'runs', 'analyses')},
                      meta=reader.meta(['logins', 'sessions', 'saved_work']))
    await reader.detail_audit('user', 'user', user_id, owner=user_id, agency=row['agency_id'], agency_name=row['agency_name'])
    return data


async def event_detail(reader, event_id):
    row = (await reader.db.execute(reader.events_query().where(AuditEvents.id == event_id))).mappings().first()
    if row is None:
        raise not_found()
    event = reader.event_dto(row)
    await enrich_labels(reader.db, [event])
    # Availability is checked in the same read-only snapshot as the event.
    # Retaining a deletion event does not imply retaining its deleted payload.
    kinds = {'user': 'users', 'audit_event': 'events', 'prediction_run': 'prediction', 'optimization_run': 'optimization',
             'yearly_analysis': 'analysis', 'bus_model': 'bus-models', 'bus': 'buses', 'depot': 'depots',
             'shift': 'shifts', 'auxiliary_trip': 'auxiliary-trips', 'gtfs_route': 'gtfs-routes'}
    candidates = [('users', event.actor_user_id), ('users', event.owner_user_id)]
    if event.resource_type in kinds:
        candidates.append((kinds[event.resource_type], event.resource_id))
    runs = event.metadata.get('runs')
    for run in runs if isinstance(runs, list) else []:
        if isinstance(run, dict) and run.get('type') in kinds:
            candidates += [(kinds[run['type']], rid) for rid in _ids([run.get('id')])]
    refs = await references(reader.db, candidates, event_condition=reader.retained_events())
    data = EventDetail(**event.model_dump(), references=refs,
                       meta=reader.meta(['security_rejections'] if event.category == 'security' else ['logins', 'submissions']))
    await reader.detail_audit('event', 'audit_event', event_id, owner=event.owner_user_id,
                              agency=event.resource_agency_id, agency_name=event.resource_agency_name)
    return data


def _ids(values):
    if not isinstance(values, list):
        return []
    result = []
    for value in values:
        try:
            result.append(UUID(str(value)))
        except (ValueError, TypeError, AttributeError):
            pass
    return result


async def references(db, candidates, *, event_condition=None):
    grouped = {}
    for kind, value in candidates:
        if value is not None:
            grouped.setdefault(kind, set()).add(value)
    result = []
    models = {**WORK_MODELS, 'users': Users, 'events': AuditEvents, 'gtfs-stops': GtfsStops, 'gtfs-trips': GtfsTrips, 'weather-series': WeatherTemperatureSeries}
    for kind, ids in sorted(grouped.items()):
        model = models[kind]
        query = select(model.id).where(model.id.in_(ids))
        if kind == 'events':
            query = query.where(event_condition if event_condition is not None else false())
        trip_statuses = {}
        if kind == 'auxiliary-trips':
            query = query.where(GtfsTrips.status != 'gtfs')
        if kind == 'gtfs-trips':
            trip_statuses = dict((await db.execute(select(GtfsTrips.id, GtfsTrips.status).where(GtfsTrips.id.in_(ids)))).all())
            existing = set(trip_statuses)
        else:
            existing = set(await db.scalars(query))
        for rid in sorted(ids, key=str):
            url = f'{PREFIX}/runs/{kind}/{rid}' if kind in {'prediction', 'optimization'} else f'{PREFIX}/analyses/{rid}' if kind == 'analysis' else (
                f'{PREFIX}/{kind}/{rid}' if kind in {'users', 'events'} else f'{PREFIX}/resources/{kind}/{rid}' if kind in WORK_MODELS else None)
            if kind == 'gtfs-trips' and rid in trip_statuses and trip_statuses[rid] != 'gtfs':
                url = f'{PREFIX}/resources/auxiliary-trips/{rid}'
            result.append(RelatedReference(kind=kind, id=rid, available=rid in existing, detail_url=url if rid in existing else None))
    return result


async def trip_data(db, trip_ids):
    """Indexed local GTFS reads; no routing/elevation/weather service calls."""
    trips = (await db.execute(select(*(getattr(GtfsTrips, key) for key in ('id', *INPUT_FIELDS['auxiliary-trips']))).where(GtfsTrips.id.in_(trip_ids)))).mappings().all()
    stop_times = (await db.execute(select(GtfsStopsTimes.id, GtfsStopsTimes.trip_id, GtfsStopsTimes.stop_id, GtfsStopsTimes.stop_sequence,
        GtfsStopsTimes.arrival_time, GtfsStopsTimes.departure_time, GtfsStopsTimes.shape_dist_traveled).where(
            GtfsStopsTimes.trip_id.in_(trip_ids)).order_by(GtfsStopsTimes.trip_id, GtfsStopsTimes.stop_sequence, GtfsStopsTimes.id))).mappings().all()
    stop_ids = {row['stop_id'] for row in stop_times}
    stops = (await db.execute(select(GtfsStops.id, GtfsStops.stop_id, GtfsStops.stop_name, GtfsStops.stop_lat, GtfsStops.stop_lon,
        GtfsStops.stop_timezone).where(GtfsStops.id.in_(stop_ids)).order_by(GtfsStops.id))).mappings().all()
    return {'trips': [saved_json(dict(row)) for row in trips], 'stop_times': [dict(row) for row in stop_times], 'stops': [dict(row) for row in stops]}


async def work_detail(reader, kind, resource_id):
    context = run_context(kind, [resource_id]) if kind in {'optimization', 'prediction'} else work_context(kind)
    row = (await reader.db.execute(select(context).where(context.c.id == resource_id))).mappings().first()
    if row is None:
        raise not_found()
    model = WORK_MODELS[kind]
    obj = await reader.db.get(model, resource_id)
    summary = reader.work_dto(row)
    await enrich_labels(reader.db, [summary])
    inputs = {key: getattr(obj, key) for key in INPUT_FIELDS[kind]}
    results, related = None, {}
    candidates = [('users', summary.owner_user_id)]
    if kind == 'prediction':
        candidates += [('shifts', obj.shift_id), ('bus-models', obj.bus_model_id), ('analysis', obj.yearly_analysis_id)]
        columns = ('id', 'trip_id', 'sequence_number', 'prediction_kwh', 'prediction_median_kwh', 'drivetrain_kwh', 'auxiliary_kwh',
                   'mass_sensitivity_kwh_per_kwh_batt', 'quantiles', 'component_breakdown')
        predictions = (await reader.db.execute(select(*(getattr(TripPredictions, key) for key in columns)).where(
            TripPredictions.prediction_run_id == resource_id).order_by(TripPredictions.sequence_number, TripPredictions.id))).mappings().all()
        if obj.summary is not None or predictions:
            results = {'summary': obj.summary, 'trip_predictions': [dict(item) for item in predictions]}
        candidates += [('gtfs-trips', p['trip_id']) for p in predictions]
    elif kind == 'optimization':
        params = obj.input_params if isinstance(obj.input_params, dict) else {}
        ids = _ids(obj.prediction_run_ids) + _ids(params.get('prediction_run_ids'))
        reference_ids = params.get('reference_prediction_run_ids')
        ids += _ids(list(reference_ids.values())) if isinstance(reference_ids, dict) else []
        candidates += [('prediction', rid) for rid in ids]
        candidates += [('shifts', rid) for rid in _ids(params.get('shift_ids'))]
        paired = params.get('basis_run_ids')
        candidates += [('optimization', rid) for rid in _ids(list(paired.values())) if rid != obj.id] if isinstance(paired, dict) else []
        candidates += [('optimization', rid) for rid in _ids([params.get('basis_source_run_id')]) if rid != obj.id]
        candidates.append(('bus-models', obj.bus_model_id))
        results = obj.results
        if results is not None and not isinstance(results, dict):
            summary.integrity_warnings.append('invalid_saved_results')
            results = {'saved_value': results}
    elif kind == 'analysis':
        features = obj.features if isinstance(obj.features, dict) else {}
        inputs['features'] = {key: value for key, value in features.items() if key not in {'results', 'energy_summary'}}
        if not isinstance(obj.features, dict):
            inputs['features'] = obj.features
            summary.integrity_warnings.append('invalid_saved_features')
        results = {key: features[key] for key in ('results', 'energy_summary') if features.get(key) is not None} or None
        candidates += [('optimization', obj.optimization_run_id), ('weather-series', obj.weather_temperature_series_id)]
        predictions = list(await reader.db.scalars(select(PredictionRuns.id).where(PredictionRuns.yearly_analysis_id == obj.id).order_by(PredictionRuns.id)))
        candidates += [('prediction', rid) for rid in predictions]
        energy = features.get('energy_summary')
        scenarios = energy.get('scenarios') if isinstance(energy, dict) else []
        candidates += [('prediction', rid) for rid in _ids([s.get('prediction_run_id') for s in scenarios if isinstance(s, dict)])] if isinstance(scenarios, list) else []
        related['prediction_run_ids'] = predictions
    elif kind == 'buses':
        candidates.append(('bus-models', obj.bus_model_id))
    elif kind == 'depots':
        candidates.append(('gtfs-stops', obj.stop_id))
        stop = (await reader.db.execute(select(GtfsStops.id, GtfsStops.stop_name, GtfsStops.stop_lat, GtfsStops.stop_lon).where(GtfsStops.id == obj.stop_id))).mappings().first()
        related['stop'] = dict(stop) if stop else None
    elif kind == 'shifts':
        candidates.append(('buses', obj.bus_id))
        structures = (await reader.db.execute(select(ShiftsStructures.id, ShiftsStructures.trip_id, ShiftsStructures.sequence_number).where(
            ShiftsStructures.shift_id == obj.id).order_by(ShiftsStructures.sequence_number, ShiftsStructures.id))).mappings().all()
        related['structures'] = [dict(item) for item in structures]
        ids = {s['trip_id'] for s in structures}
        programme = obj.programme if isinstance(obj.programme, dict) else {}
        steps = programme.get('steps') if isinstance(programme.get('steps'), list) else []
        connections = programme.get('connections') if isinstance(programme.get('connections'), list) else []
        ids.update(_ids([s.get('trip_id') for s in steps if isinstance(s, dict)]))
        ids.update(_ids([c.get('id') for c in connections if isinstance(c, dict)]))
        depots = _ids([programme.get('depot_id'), *(s.get('depot_id') for s in steps if isinstance(s, dict))])
        candidates += [('depots', rid) for rid in depots]
        related.update(await trip_data(reader.db, ids))
        candidates += [('gtfs-trips', rid) for rid in ids]
    elif kind == 'auxiliary-trips':
        candidates.append(('gtfs-routes', obj.route_id))
        related.update(await trip_data(reader.db, [obj.id]))
    refs = await references(reader.db, candidates)
    if kind in {'prediction', 'optimization', 'analysis'}:
        availability = 'available' if results is not None else 'unavailable' if summary.status in {'completed', 'failed'} else 'not_computed'
    else:
        availability = 'not_applicable'
    detail = WorkDetail(**{**summary.model_dump(), 'result_available': results is not None},
                        inputs=saved_json(inputs), results=saved_json(results), related_data=saved_json(related),
                        references=refs, availability=availability, meta=reader.meta(['saved_work']))
    event_type = {'prediction': 'prediction_run', 'optimization': 'optimization_run', 'analysis': 'yearly_analysis',
                  'bus-models': 'bus_model', 'buses': 'bus', 'depots': 'depot', 'shifts': 'shift', 'auxiliary-trips': 'auxiliary_trip', 'gtfs-routes': 'gtfs_route'}[kind]
    await reader.detail_audit('run' if kind in {'prediction', 'optimization'} else 'analysis' if kind == 'analysis' else 'resource',
                              event_type, resource_id, owner=summary.owner_user_id, agency=summary.agency_id, agency_name=summary.agency_name)
    return detail
