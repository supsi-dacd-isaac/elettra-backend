"""SQL attribution for saved work; never updates or backfills historical rows."""

from functools import lru_cache

from sqlalchemy import String, Text, Uuid, and_, case, cast, exists, false, func, literal, literal_column, null, or_, select, true, union_all
from sqlalchemy.dialects.postgresql import JSONB

from app.core.workspaces import workspace_mode
from app.models import (
    Buses, BusesModels, Depots, ElevationProfileJobs, GtfsAgencies, GtfsRoutes,
    GtfsTrips, OptimizationRuns, PredictionRuns, Shifts, ShiftsStructures,
    PersonalWorkspaces, WorkspaceResourceLinks, SupervisionAgencyProvenance, TripPredictions, Users, YearlyAnalysis,
)


WORK_MODELS = {'prediction': PredictionRuns, 'optimization': OptimizationRuns, 'analysis': YearlyAnalysis,
               'bus-models': BusesModels, 'buses': Buses, 'depots': Depots, 'shifts': Shifts,
               'auxiliary-trips': GtfsTrips, 'gtfs-routes': GtfsRoutes}
UUID_PATTERN = r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'


def _uuid_marker(marker):
    return case((marker.op('~')(UUID_PATTERN), cast(marker, Uuid)), else_=cast(null(), Uuid))


def _optimization_links(kind, run_ids=None):
    """Expand saved UUID references once, then use indexed UUID joins.

    Avoid a run-by-run JSON containment join across every prediction/shift.
    CASE guards make malformed legacy JSON and invalid UUID strings inspectable.
    """
    columns = [(OptimizationRuns.input_params['shift_ids'], False)] if kind == 'shift' else [
        (OptimizationRuns.prediction_run_ids, False), (OptimizationRuns.input_params['prediction_run_ids'], False),
        (OptimizationRuns.input_params['reference_prediction_run_ids'], True),
    ]
    queries = []
    for i, (column, object_values) in enumerate(columns):
        shape, empty = ('object', '{}') if object_values else ('array', '[]')
        valid = case((func.jsonb_typeof(column) == shape, column), else_=cast(literal(empty), JSONB))
        elements = (func.jsonb_each_text(valid).table_valued('key', 'value') if object_values else
                    func.jsonb_array_elements_text(valid).table_valued('value')).alias(f'{kind}_refs_{i}')
        query = (select(OptimizationRuns.id.label('id'), _uuid_marker(elements.c.value).label('target'))
                 .select_from(OptimizationRuns).join(elements, true()))
        if run_ids is not None:
            query = query.where(OptimizationRuns.id.in_(run_ids))
        queries.append(query)
    return union_all(*queries).cte('optimization_' + kind + '_links')


def _workspace_kind(kind):
    return {'bus-models': 'model', 'buses': 'bus', 'depots': 'depot', 'shifts': 'shift',
            'auxiliary-trips': 'auxiliary_trip'}.get(kind, kind)


def _workspace_assignment(kind, model, run_ids):
    resource_kind = _workspace_kind(kind)
    stamp = literal_column(f'public.{model.__tablename__}.personal_workspace_id', type_=Uuid)
    link = WorkspaceResourceLinks
    workspace = PersonalWorkspaces
    assignment = (select(model.id.label('resource'), workspace.id.label('workspace'),
                         workspace.owner_user_id.label('owner'), workspace.agency_id.label('agency'),
                         GtfsAgencies.agency_name.label('name')).select_from(model)
                  .outerjoin(link, and_(link.resource_kind == resource_kind, link.resource_id == model.id))
                  .join(workspace, workspace.id == func.coalesce(stamp, link.workspace_id))
                  .join(GtfsAgencies, GtfsAgencies.id == workspace.agency_id))
    if run_ids is not None:
        assignment = assignment.where(model.id.in_(run_ids))
    return assignment.cte('assigned_' + kind.replace('-', '_'))


def direct_work_agencies(kind, keys):
    """Read snapshot, preserved or workspace agency. NULL requires legacy resolution."""
    model = WORK_MODELS[kind]
    provenance = SupervisionAgencyProvenance
    query = keys.outerjoin(
        provenance, and_(provenance.resource_kind == kind, provenance.resource_id == model.id))
    evidence = [(provenance.agency_id, provenance.agency_name, 'preserved_before_global_scope')]
    if hasattr(model, 'agency_id_at_creation'):
        evidence.insert(0, (model.agency_id_at_creation, model.agency_name_at_creation, 'recorded'))
    if workspace_mode() and kind != 'gtfs-routes':
        link = WorkspaceResourceLinks
        stamp = literal_column(f'public.{model.__tablename__}.personal_workspace_id', type_=Uuid)
        query = (query.outerjoin(link, and_(link.resource_kind == _workspace_kind(kind), link.resource_id == model.id))
                 .outerjoin(PersonalWorkspaces, PersonalWorkspaces.id == func.coalesce(stamp, link.workspace_id))
                 .outerjoin(GtfsAgencies, GtfsAgencies.id == PersonalWorkspaces.agency_id))
        evidence.append((GtfsAgencies.id, GtfsAgencies.agency_name, 'workspace'))
    return query.add_columns(
        func.coalesce(*(agency for agency, _, _ in evidence)).label('agency_id'),
        case(*[(agency.is_not(None), name) for agency, name, _ in evidence]).label('agency_name'),
        case(*[(agency.is_not(None), source) for agency, _, source in evidence]).label('agency_context_source'),
    ).cte(kind + '_direct_agencies')


def work_context(kind, *, include_provenance=True):
    return _work_context(kind, include_provenance, workspace_mode())


@lru_cache(maxsize=None)
def _work_context(kind, include_provenance, with_workspaces):
    return _build_work_context(kind, include_provenance, with_workspaces)


def context_for_ids(kind, resource_ids):
    return _build_work_context(kind, True, workspace_mode(), resource_ids)


def runs_owned_by(kind, user_id, run_ids):
    return _build_work_context(kind, False, workspace_mode(), run_ids, filter_owner=user_id)


def _build_work_context(kind, include_provenance, with_workspaces, run_ids=None, *, filter_owner=None):
    """One row per resource, with conservative consistent-evidence attribution."""
    model = WORK_MODELS[kind]
    uid_null = cast(null(), Uuid)
    assignment = None
    if with_workspaces and kind != 'gtfs-routes':
        assignment = _workspace_assignment(kind, model, run_ids)
    owners, agencies = [], []
    invalid = false()
    if hasattr(model, 'user_id'):
        owners.append(select(model.id.label('id'), model.user_id.label('value')))
    if kind == 'buses':
        owners.append(select(Buses.id, BusesModels.user_id).join(BusesModels, Buses.bus_model_id == BusesModels.id))
    if kind == 'shifts':
        owners.append(select(Shifts.id, Buses.user_id).join(Buses, Shifts.bus_id == Buses.id))
        agencies.append(select(ShiftsStructures.shift_id.label('id'), GtfsRoutes.agency_id.label('value'))
                        .select_from(ShiftsStructures).join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id)
                        .join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id))
    if kind == 'prediction':
        owners += [select(PredictionRuns.id, BusesModels.user_id).join(BusesModels, BusesModels.id == PredictionRuns.bus_model_id),
                   select(PredictionRuns.id, Buses.user_id).join(Shifts, Shifts.id == PredictionRuns.shift_id).join(Buses, Buses.id == Shifts.bus_id)]
        agencies.append(select(PredictionRuns.id, GtfsRoutes.agency_id).join(ShiftsStructures, ShiftsStructures.shift_id == PredictionRuns.shift_id)
                        .join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id).join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id))
        agencies.append(select(PredictionRuns.id, YearlyAnalysis.agency_id_at_creation).join(YearlyAnalysis, YearlyAnalysis.id == PredictionRuns.yearly_analysis_id))
    if kind == 'optimization':
        predictions = _optimization_links('prediction', run_ids)
        shifts = _optimization_links('shift', run_ids)
        owners += [select(predictions.c.id, PredictionRuns.user_id).join(PredictionRuns, PredictionRuns.id == predictions.c.target),
                   select(predictions.c.id, BusesModels.user_id).select_from(predictions).join(PredictionRuns, PredictionRuns.id == predictions.c.target)
                   .join(BusesModels, BusesModels.id == PredictionRuns.bus_model_id),
                   select(predictions.c.id, Buses.user_id).select_from(predictions).join(PredictionRuns, PredictionRuns.id == predictions.c.target)
                   .join(Shifts, Shifts.id == PredictionRuns.shift_id).join(Buses, Buses.id == Shifts.bus_id),
                   select(shifts.c.id, Buses.user_id).select_from(shifts).join(Shifts, Shifts.id == shifts.c.target).join(Buses, Buses.id == Shifts.bus_id)]
        agencies += [select(predictions.c.id, PredictionRuns.agency_id_at_creation).join(PredictionRuns, PredictionRuns.id == predictions.c.target),
                     select(predictions.c.id, GtfsRoutes.agency_id).select_from(predictions).join(PredictionRuns, PredictionRuns.id == predictions.c.target)
                     .join(ShiftsStructures, ShiftsStructures.shift_id == PredictionRuns.shift_id).join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id)
                     .join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id),
                     select(shifts.c.id, GtfsRoutes.agency_id).select_from(shifts).join(Shifts, Shifts.id == shifts.c.target)
                     .join(ShiftsStructures, ShiftsStructures.shift_id == Shifts.id).join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id)
                     .join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id)]
    if kind == 'analysis':
        marker = YearlyAnalysis.features['_owner_user_id'].astext
        invalid = and_(marker.is_not(None), ~marker.op('~')(UUID_PATTERN))
        owners += [select(YearlyAnalysis.id, _uuid_marker(marker).label('value')),
                   select(YearlyAnalysis.id, OptimizationRuns.user_id).join(OptimizationRuns, OptimizationRuns.id == YearlyAnalysis.optimization_run_id),
                   select(YearlyAnalysis.id, PredictionRuns.user_id).join(PredictionRuns, PredictionRuns.yearly_analysis_id == YearlyAnalysis.id)]
        agencies += [select(YearlyAnalysis.id, OptimizationRuns.agency_id_at_creation).join(OptimizationRuns, OptimizationRuns.id == YearlyAnalysis.optimization_run_id),
                     select(YearlyAnalysis.id, PredictionRuns.agency_id_at_creation).join(PredictionRuns, PredictionRuns.yearly_analysis_id == YearlyAnalysis.id),
                     select(YearlyAnalysis.id, GtfsRoutes.agency_id).join(PredictionRuns, PredictionRuns.yearly_analysis_id == YearlyAnalysis.id)
                     .join(ShiftsStructures, ShiftsStructures.shift_id == PredictionRuns.shift_id).join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id)
                     .join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id)]
        predictions, shifts = _optimization_links('prediction'), _optimization_links('shift')
        owners += [select(YearlyAnalysis.id, PredictionRuns.user_id).join(predictions, predictions.c.id == YearlyAnalysis.optimization_run_id)
                   .join(PredictionRuns, PredictionRuns.id == predictions.c.target),
                   select(YearlyAnalysis.id, Buses.user_id).join(shifts, shifts.c.id == YearlyAnalysis.optimization_run_id)
                   .join(Shifts, Shifts.id == shifts.c.target).join(Buses, Buses.id == Shifts.bus_id)]
        agencies += [select(YearlyAnalysis.id, GtfsRoutes.agency_id).join(shifts, shifts.c.id == YearlyAnalysis.optimization_run_id)
                     .join(ShiftsStructures, ShiftsStructures.shift_id == shifts.c.target).join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id)
                     .join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id),
                     select(YearlyAnalysis.id, PredictionRuns.agency_id_at_creation).join(predictions, predictions.c.id == YearlyAnalysis.optimization_run_id)
                     .join(PredictionRuns, PredictionRuns.id == predictions.c.target),
                     select(YearlyAnalysis.id, GtfsRoutes.agency_id).join(predictions, predictions.c.id == YearlyAnalysis.optimization_run_id)
                     .join(PredictionRuns, PredictionRuns.id == predictions.c.target).join(ShiftsStructures, ShiftsStructures.shift_id == PredictionRuns.shift_id)
                     .join(GtfsTrips, GtfsTrips.id == ShiftsStructures.trip_id).join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id)]
    if kind == 'auxiliary-trips':
        marker = ElevationProfileJobs.payload['owner_user_id'].astext
        owners += [select(ElevationProfileJobs.trip_id.label('id'), _uuid_marker(marker).label('value')),
                   select(ShiftsStructures.trip_id, Buses.user_id).join(Shifts, Shifts.id == ShiftsStructures.shift_id).join(Buses, Buses.id == Shifts.bus_id)]
        invalid = select(func.count()).where(ElevationProfileJobs.trip_id == GtfsTrips.id, marker.is_not(None),
                                            ~marker.op('~')(UUID_PATTERN)).scalar_subquery() > 0
        agencies.append(select(GtfsTrips.id, GtfsRoutes.agency_id).join(GtfsRoutes, GtfsRoutes.id == GtfsTrips.route_id))
    if kind == 'gtfs-routes':
        agencies.append(select(GtfsRoutes.id, GtfsRoutes.agency_id.label('value')))
    if assignment is not None:
        owners.append(select(assignment.c.resource, assignment.c.owner))
        agencies.append(select(assignment.c.resource, assignment.c.agency))
    if not owners:
        owners.append(select(model.id.label('id'), uid_null.label('value')).where(false()))
    def normalized(query):
        columns = list(query.selected_columns)
        if run_ids is not None:
            query = query.where(columns[0].in_(run_ids))
        return query.with_only_columns(columns[0].label('id'), columns[1].label('value'), maintain_column_froms=True)

    evidence = union_all(*(normalized(query) for query in owners)).cte(kind.replace('-', '_') + '_owners')
    if filter_owner is not None:
        # NULL evidence carries no owner. At least one known owner must match
        # and any different known owner excludes this run.
        return (select(evidence.c.id).group_by(evidence.c.id)
                .having(func.bool_and(evidence.c.value == filter_owner)).cte(kind + '_owned_runs'))
    owner_stats = select(evidence.c.id, func.count(func.distinct(evidence.c.value)).label('n'),
                         cast(func.min(cast(evidence.c.value, Text)), Uuid).label('owner'))
    owner_stats = owner_stats.group_by(evidence.c.id).cte(kind.replace('-', '_') + '_owner_stats')
    affiliation = select(evidence.c.id, Users.company_id.label('value')).join(Users, Users.id == evidence.c.value)
    if assignment is not None:
        affiliation = affiliation.outerjoin(assignment, assignment.c.resource == evidence.c.id).where(
            assignment.c.resource.is_(None))
    agencies.append(affiliation)
    agency_evidence = union_all(*(normalized(query) for query in agencies)).cte(kind.replace('-', '_') + '_agencies')
    agency_stats = select(agency_evidence.c.id, func.count(func.distinct(agency_evidence.c.value)).label('n'),
                          cast(func.min(cast(agency_evidence.c.value, Text)), Uuid).label('agency'))
    agency_stats = agency_stats.group_by(agency_evidence.c.id).cte(kind.replace('-', '_') + '_agency_stats')
    owner_conflict = func.coalesce(owner_stats.c.n, 0) > 1
    agency_conflict = func.coalesce(agency_stats.c.n, 0) > 1
    consistent = and_(~owner_conflict, ~agency_conflict, ~invalid, agency_stats.c.n == 1)
    recorded_id = getattr(model, 'agency_id_at_creation', uid_null)
    recorded_name = getattr(model, 'agency_name_at_creation', cast(null(), String))
    # Immutable transition evidence is historical, not today's affiliation or
    # an invented creation snapshot. No live agency/user join is needed to read it.
    provenance = SupervisionAgencyProvenance.__table__.alias('provenance_' + kind.replace('-', '_'))
    preserved = provenance.c.resource_id.is_not(None) if include_provenance else false()
    id_choices = [(recorded_id.is_not(None), recorded_id)]
    name_choices = [(recorded_id.is_not(None), recorded_name)]
    source_choices = [(recorded_id.is_not(None), 'recorded')]
    if include_provenance:
        id_choices.append((preserved, provenance.c.agency_id))
        name_choices.append((preserved, provenance.c.agency_name))
        source_choices.append((preserved, 'preserved_before_global_scope'))
    if assignment is not None:
        assigned = assignment.c.workspace.is_not(None)
        id_choices.append((assigned, assignment.c.agency))
        name_choices.append((assigned, assignment.c.name))
        source_choices.append((assigned, 'workspace'))
    agency_id = case(*id_choices, (consistent, agency_stats.c.agency), else_=uid_null)
    agency_name = case(*name_choices, (consistent, GtfsAgencies.agency_name), else_=None)
    source = case(*source_choices, (consistent, 'derived_current'), else_='unknown')
    provenance_data = case((preserved, cast(func.jsonb_build_object(
        'owner_user_id', provenance.c.owner_user_id, 'agency_id', provenance.c.agency_id,
        'agency_name', provenance.c.agency_name, 'operation_id', provenance.c.operation_id,
        'captured_at', provenance.c.captured_at, 'basis', provenance.c.basis), JSONB)), else_=cast(null(), JSONB)) if include_provenance else cast(null(), JSONB)
    provenance_owner_mismatch = and_(preserved, ~owner_conflict, ~invalid, owner_stats.c.owner.is_not(None),
                                    owner_stats.c.owner != provenance.c.owner_user_id) if include_provenance else false()
    name = getattr(model, 'name', getattr(model, 'trip_short_name', getattr(model, 'route_short_name', literal(None))))
    workspace_id = assignment.c.workspace if assignment is not None else uid_null
    query = select(model.id, workspace_id.label('workspace_id'), literal(kind).label('kind'), name.label('name'),
                   case((and_(~owner_conflict, ~invalid), owner_stats.c.owner), else_=uid_null).label('owner_user_id'),
                   agency_id.label('agency_id'), agency_name.label('agency_name'), source.label('agency_context_source'),
                   provenance_data.label('agency_provenance'), provenance_owner_mismatch.label('provenance_owner_mismatch'),
                   owner_conflict.label('owner_conflict'), agency_conflict.label('agency_conflict'), invalid.label('invalid_owner'),
                   (false() if kind == 'gtfs-routes' else func.coalesce(owner_stats.c.n, 0) == 0).label('owner_missing'),
                   getattr(model, 'created_at', cast(null(), model_created_type())).label('created_at'),
                   cast(getattr(model, 'status', literal(None)), Text).label('status'),
                   getattr(model, 'audit_operation_id', uid_null).label('operation_id'),
                   getattr(model, 'started_at', cast(null(), model_created_type())).label('started_at'),
                   getattr(model, 'completed_at', cast(null(), model_created_type())).label('completed_at'),
                   (or_(and_(model.summary.is_not(None), cast(model.summary, Text) != 'null'),
                        exists(select(1).where(TripPredictions.prediction_run_id == model.id))) if kind == 'prediction'
                    else and_(model.results.is_not(None), cast(model.results, Text) != 'null') if kind == 'optimization'
                    else or_(model.features['results'].astext.is_not(None), model.features['energy_summary'].astext.is_not(None))
                    if kind == 'analysis' else false()).label('result_available'))
    query = query.select_from(model).outerjoin(owner_stats, owner_stats.c.id == model.id)
    query = query.outerjoin(agency_stats, agency_stats.c.id == model.id).outerjoin(GtfsAgencies, GtfsAgencies.id == agency_stats.c.agency)
    if assignment is not None:
        query = query.outerjoin(assignment, assignment.c.resource == model.id)
    if include_provenance:
        query = query.outerjoin(provenance, and_(provenance.c.resource_kind == kind, provenance.c.resource_id == model.id))
    if kind == 'auxiliary-trips':
        query = query.where(GtfsTrips.status != 'gtfs')
    if run_ids is not None:
        query = query.where(model.id.in_(run_ids))
    return query.cte('ctx_' + kind.replace('-', '_'))


def model_created_type():
    from sqlalchemy import DateTime
    return DateTime(timezone=True)
