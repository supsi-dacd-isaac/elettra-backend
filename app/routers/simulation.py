import math

from typing import List, Union, Literal
from uuid import UUID
from pydantic import ValidationError

import numpy as np
import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import exists, select, func, true
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_async_session
from app.schemas.database import PredictionRunsRead, TripPredictionsRead, OptimizationRunsRead
from app.schemas.responses import (
    PredictionSubmitResponse,
    YearlyPredictionSubmitResponse,
    OptimizationSubmitResponse,
    OptimizationDeleteResponse,
    CombinedTripStatisticsResponse,
    OptimizationRunListItemRead,
    ChargingStopCandidateRead,
)
from app.schemas.pagination import (
    PaginatedResponse, PaginationParams, build_paginated_response,
)
from app.schemas.requests import (
    ChargingStopCandidatesRequest,
    TripStatisticsRequest,
    PredictionRequest,
    YearlyPredictionRequest,
    OptimizationRequest,
    OptimizationRunUpdate,
    _OPTIMIZATION_EXAMPLES,
)
from app.schemas.external_apis import (
    PvgisTmyResponse,
    PvgisTmyMetadataResponse,
    WeatherClusteringRequest,
    WeatherClusteringResponse,
    ClusterItem,
)
from app.models import (
    Users,
    GtfsTrips, GtfsStops, GtfsStopsTimes,
    PredictionRuns, TripPredictions, Shifts, ShiftsStructures, Buses, BusesModels,
    Depots,
    OptimizationRuns, YearlyAnalysis,
)
from app.core.auth import get_current_user, require_analyst
from app.core.ownership import (
    gtfs_stop_accessible_filter,
    get_accessible_gtfs_trip,
    get_owned_bus_model,
    get_owned_optimization_run,
    get_owned_prediction_run,
    get_owned_shift,
    get_owned_yearly_analysis,
    prediction_run_owned_filter,
    shift_trips_accessible_filter,
)
from app.services.weather import (
    count_weather_records,
    fetch_weather_records,
    compute_daily_avg_temps,
    run_kmeans_clustering,
    save_clustering,
    get_saved_clustering,
    get_active_temperature_series,
    apply_hybrid_temperature_series,
)
from app.services.deletion_integrity import blocker, reject_blocked_deletion
from app.services.hybrid_temperature import (
    HYBRID_PROVIDER,
    OPENMETEO_MODEL,
    PROCESSING_VERSION,
    HybridTemperatureError,
    canonical_coordinates,
    coordinate_decimals,
    fetch_hybrid_temperature_series,
)
from app.services.elevation_profiles import (
    ElevationProfileFormatError,
    ElevationProfileNotFoundError,
    ElevationProfileNotReadyError,
    ElevationProfileStorageError,
    ensure_shift_profiles_ready,
    load_trip_elevation_dataframe,
)
from app.services.runtime_release import (
    LEGACY_AUXILIARY_ESTIMATOR,
    PredictionStack,
    PredictionStackRelease,
    RuntimeReleaseConfigurationError,
    resolve_prediction_selection,
)
from app.services.shift_weekdays import resolve_study_weekdays, weekdays_for_shifts
from app.services.vecto_auxiliary import build_vecto_auxiliary_binding
from app.utils.trip_statistics import (
    combine_elevation_profiles,
    combine_trip_schedules,
    compute_global_trip_statistics_combined,
    extract_stop_to_stop_statistics_for_schedule,
    extract_route_difficulty_metrics_from_elevation
)

router = APIRouter()


def _validate_vecto_prediction_request(
    *,
    selected_stack: PredictionStackRelease,
    bus_model_specs: dict,
    occupancy_percent: float,
    external_temp_celsius: float,
    auxiliary_heating_type: str,
) -> None:
    """Fail before persistence when a VECTO scenario cannot be served."""

    if selected_stack.stack is PredictionStack.LEGACY:
        return
    build_vecto_auxiliary_binding(
        stack_release=selected_stack,
        bus_model_specs=bus_model_specs,
        occupancy_percent=occupancy_percent,
        external_temp_celsius=external_temp_celsius,
        auxiliary_heating_type=auxiliary_heating_type,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_optimization_run_name(run: OptimizationRuns) -> str | None:
    """Return the display name for an optimization run.

    Resolution order (read-time, with backward-compat fallback for legacy rows):
    1. `optimization_runs.name` (DB column) if set and non-empty after trim.
    2. `input_params["name"]` if present, a string, and non-empty after trim.
    3. None.

    Old rows can have a NULL DB column; some transitional rows may carry a
    `name` inside `input_params`. New rows store the name only in the
    dedicated DB column.
    """
    db_name = getattr(run, "name", None)
    if isinstance(db_name, str):
        trimmed = db_name.strip()
        if trimmed:
            return trimmed

    input_params = getattr(run, "input_params", None)
    if isinstance(input_params, dict):
        legacy_name = input_params.get("name")
        if isinstance(legacy_name, str):
            trimmed = legacy_name.strip()
            if trimmed:
                return trimmed

    return None


def _serialize_optimization_run(run: OptimizationRuns) -> OptimizationRunsRead:
    """Build an OptimizationRunsRead applying the read-time name fallback."""
    from simulation.optimization_contract import result_integrity
    results = dict(run.results or {})
    results["integrity_audit"] = result_integrity(results, (run.input_params or {}).get("shift_ids"))
    from app.services.charging_energy import CHARGING_POLICY, energy_boundary, station_connections
    # Read-time assessment only: persisted solver outputs and historic artifacts stay unchanged.
    assessment = {"policy": CHARGING_POLICY, "power_boundary": "DC delivered to bus"}
    try:
        buses = results.get("per_bus_summary") or []
        if not buses or any(b.get("total_charged_kwh") is None for b in buses):
            raise ValueError("Actual charged energy is unavailable in this result")
        if len({b.get("shift_id") for b in buses}) != len(buses):
            raise ValueError("Ambiguous physical buses: repeated shift alternatives")
        assessment["charged_energy"] = energy_boundary(sum(float(b["total_charged_kwh"]) for b in buses))
        assessment["station_connections"] = station_connections(
            (run.input_params or {}).get("charging_stations", []), results.get("installed_chargers") or {})
        assessment["status"] = "complete"
    except (ValueError, KeyError, TypeError) as exc:
        assessment.update(status="incomplete", reason=str(exc))
    results["grid_assessment"] = assessment
    return OptimizationRunsRead.model_validate(run).model_copy(
        update={"name": _resolve_optimization_run_name(run), "results": results}
    )


def _serialize_optimization_run_list_item(
    run: OptimizationRuns,
) -> OptimizationRunListItemRead:
    """Build a lightweight list item, extracting summary fields from results.

    The full ``input_params`` and ``results`` blobs are intentionally not
    returned in the list payload — fetch the detail endpoint to read them.
    """
    results = run.results if isinstance(run.results, dict) else {}
    objective_value = results.get("objective_value")
    return OptimizationRunListItemRead(
        id=run.id,
        user_id=run.user_id,
        bus_model_id=run.bus_model_id,
        name=_resolve_optimization_run_name(run),
        mode=run.mode,
        status=run.status,
        created_at=run.created_at,
        completed_at=run.completed_at,
        electrification_feasible=results.get("electrification_feasible"),
        yearly_eligible=(results.get("integrity_audit") or {}).get(
            "yearly_eligible"
        ),
        solver_status=results.get("solver_status"),
        consumption_basis=(run.input_params or {}).get("consumption_basis"),
        quantile_consumption=(run.input_params or {}).get("quantile_consumption"),
        verification_status=(results.get("forecast_verification") or {}).get("status"),
        objective_value=(
            float(objective_value) if isinstance(objective_value, (int, float)) else None
        ),
    )


def _renamed_optimization_variant(
    base_name: str,
    run: OptimizationRuns,
    root_id: UUID,
) -> str:
    """Return the display name for one member of a Mean/Q95 family."""
    if run.id == root_id:
        return base_name
    params = run.input_params if isinstance(run.input_params, dict) else {}
    basis = params.get("consumption_basis")
    if basis == "aggregate_q95" or params.get("paired_basis_role") == "comparison":
        return f"{base_name} · Q95"
    if basis == "mean":
        return f"{base_name} · Mean"
    return base_name


def _assert_yearly_prediction_stack_compatible(
    existing: list,
    selected: PredictionStackRelease,
    *,
    auxiliary_heating_type: str,
) -> None:
    expected = (
        selected.stack.value,
        selected.model_release,
        selected.auxiliary_estimator,
        auxiliary_heating_type,
    )
    for row in existing:
        stack = str(row[0] or "legacy")
        auxiliary = row[2]
        if auxiliary is None and stack == "legacy":
            auxiliary = LEGACY_AUXILIARY_ESTIMATOR
        actual = (stack, row[1], auxiliary, str(row[3] or "default"))
        if actual != expected:
            raise ValueError(
                "a yearly analysis cannot mix prediction stack, model release "
                "or auxiliary estimator/heating type"
            )


# ---------------------------------------------------------------------------
# Charging-stop candidate endpoint
# ---------------------------------------------------------------------------


@router.post(
    "/charging-stops/candidates",
    response_model=list[ChargingStopCandidateRead],
)
async def list_charging_stop_candidates(
    request: ChargingStopCandidatesRequest,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
):
    """Return unique trip termini for a complete set of owned shifts.

    Authorization is deliberately performed for the complete request before
    reading stop rows.  A mixed owned/foreign request therefore fails without
    disclosing which UUID is missing or belongs to another user.
    """

    shift_ids = list(dict.fromkeys(request.shift_ids))
    requested_ids = set(shift_ids)
    accessible_result = await db.execute(
        select(Shifts.id)
        .join(Buses, Shifts.bus_id == Buses.id)
        .where(
            Shifts.id.in_(requested_ids),
            Buses.user_id == current_user.id,
            shift_trips_accessible_filter(
                current_user.id,
                current_user.company_id,
            ),
        )
    )
    if set(accessible_result.scalars().all()) != requested_ids:
        raise HTTPException(
            status_code=404,
            detail="One or more shifts were not found",
        )

    terminal_stop = (
        select(GtfsStopsTimes.stop_id.label("stop_id"))
        .where(GtfsStopsTimes.trip_id == ShiftsStructures.trip_id)
        .order_by(
            GtfsStopsTimes.stop_sequence.desc().nulls_last(),
            GtfsStopsTimes.id.desc(),
        )
        .limit(1)
        .correlate(ShiftsStructures)
        .lateral("terminal_stop")
    )
    is_owned_depot = exists(
        select(1)
        .select_from(Depots)
        .where(
            Depots.stop_id == GtfsStops.id,
            Depots.user_id == current_user.id,
        )
    )
    terminal_result = await db.execute(
        select(
            ShiftsStructures.shift_id,
            ShiftsStructures.sequence_number,
            GtfsStops.id.label("stop_id"),
            GtfsStops.stop_name,
            is_owned_depot.label("is_depot"),
        )
        .select_from(ShiftsStructures)
        .outerjoin(terminal_stop, true())
        .outerjoin(GtfsStops, GtfsStops.id == terminal_stop.c.stop_id)
        .where(ShiftsStructures.shift_id.in_(requested_ids))
    )

    shift_order = {shift_id: index for index, shift_id in enumerate(shift_ids)}
    rows = sorted(
        terminal_result.all(),
        key=lambda row: (
            shift_order[row.shift_id],
            row.sequence_number,
        ),
    )
    last_sequence_by_shift: dict[UUID, int] = {}
    for row in rows:
        last_sequence_by_shift[row.shift_id] = max(
            row.sequence_number,
            last_sequence_by_shift.get(row.shift_id, row.sequence_number),
        )

    candidates: dict[UUID, dict] = {}
    for row in rows:
        if row.stop_id is None:
            continue
        candidate = candidates.setdefault(
            row.stop_id,
            {
                "stop_id": row.stop_id,
                "stop_name": row.stop_name or str(row.stop_id),
                "is_depot": bool(row.is_depot),
                "is_custom": False,
                "depot_bus_count": 0,
            },
        )
        if (
            row.is_depot
            and row.sequence_number == last_sequence_by_shift[row.shift_id]
        ):
            candidate["depot_bus_count"] += 1
            candidate["is_custom"] = True

    return [ChargingStopCandidateRead(**candidate) for candidate in candidates.values()]


# ---------------------------------------------------------------------------
# Prediction Runs endpoints
# ---------------------------------------------------------------------------


@router.get("/prediction-default")
async def get_prediction_default(current_user: Users = Depends(get_current_user)) -> dict[str, str]:
    """Identify the server default for new analyses and comparisons with saved runs."""
    release = resolve_prediction_selection()
    return {"prediction_stack": release.stack.value, "model_name": release.model_release}


@router.post("/prediction-runs/", response_model=PredictionSubmitResponse)
async def create_prediction_runs(
    request: PredictionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    try:
        selected_stack = resolve_prediction_selection(
            prediction_stack=request.prediction_stack,
            model_name=request.model_name,
        )
    except RuntimeReleaseConfigurationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    from app.services.hvac_policy import resolve_policy
    try:
        policy = resolve_policy(request.auxiliary_policy_id, annual=request.yearly_analysis_id is not None,
                                legacy_stack=selected_stack.stack is PredictionStack.LEGACY)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    bus_model = await get_owned_bus_model(db, request.bus_model_id, current_user.id)
    if selected_stack.stack is not PredictionStack.LEGACY:
        try:
            # Validate the complete request-bound VECTO scenario before any
            # prediction rows are inserted or background work is scheduled.
            # In particular, unsupported declaration-length gaps must be a
            # synchronous client error rather than a delayed failed run.
            _validate_vecto_prediction_request(
                selected_stack=selected_stack,
                bus_model_specs=bus_model.specs or {},
                occupancy_percent=request.occupancy_percent,
                external_temp_celsius=request.external_temp_celsius,
                auxiliary_heating_type=request.auxiliary_heating_type,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if request.yearly_analysis_id is not None:
        await get_owned_yearly_analysis(
            db, request.yearly_analysis_id, current_user.id
        )
        result = await db.execute(
            select(YearlyAnalysis)
            .where(YearlyAnalysis.id == request.yearly_analysis_id)
            .with_for_update()
        )
        ya = result.scalar_one_or_none()
        if ya is None:
            raise HTTPException(status_code=404, detail="Yearly analysis not found")
        result = await db.execute(
            select(
                PredictionRuns.prediction_stack,
                PredictionRuns.model_name,
                PredictionRuns.auxiliary_estimator_release,
                PredictionRuns.auxiliary_heating_type,
            )
            .where(PredictionRuns.yearly_analysis_id == request.yearly_analysis_id)
            .distinct()
        )
        try:
            _assert_yearly_prediction_stack_compatible(
                list(result.all()),
                selected_stack,
                auxiliary_heating_type=request.auxiliary_heating_type,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    for shift_id in request.shift_ids:
        await get_owned_shift(
            db, shift_id, current_user.id, current_user.company_id
        )

    try:
        await ensure_shift_profiles_ready(db, request.shift_ids)
    except ElevationProfileNotReadyError as exc:
        raise HTTPException(status_code=409, detail=exc.as_detail()) from exc

    run_ids: list[UUID] = []
    for shift_id in request.shift_ids:
        run = PredictionRuns(
            user_id=current_user.id,
            shift_id=shift_id,
            bus_model_id=request.bus_model_id,
            yearly_analysis_id=request.yearly_analysis_id,
            model_name=selected_stack.model_release,
            prediction_stack=selected_stack.stack.value,
            auxiliary_estimator_release=selected_stack.auxiliary_estimator,
            external_temp_celsius=request.external_temp_celsius,
            auxiliary_heating_type=request.auxiliary_heating_type,
            occupancy_percent=request.occupancy_percent,
            contextual_parameters={'auxiliary_policy_id': policy},
            status="pending",
        )
        db.add(run)
        await db.flush()
        run_ids.append(run.id)

    await db.commit()

    from app.services.prediction import run_prediction_jobs_background
    background_tasks.add_task(
        run_prediction_jobs_background,
        [(run_id, request.num_battery_packs) for run_id in run_ids],
        request.quantiles,
    )

    return PredictionSubmitResponse(prediction_run_ids=run_ids)


@router.post("/yearly-prediction-runs/", response_model=YearlyPredictionSubmitResponse)
async def create_yearly_prediction_runs(
    request: YearlyPredictionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    from app.services.prediction import physical_bus_mass, run_yearly_prediction_background

    # Validate every resource and scenario before creating any run.
    await get_owned_yearly_analysis(db, request.yearly_analysis_id, current_user.id)
    bus_model = await get_owned_bus_model(db, request.bus_model_id, current_user.id)
    shift_ids = [item.shift_id for item in request.assignments]
    for shift_id in shift_ids:
        await get_owned_shift(db, shift_id, current_user.id, current_user.company_id)
    try:
        selected_stack = resolve_prediction_selection(
            prediction_stack=request.prediction_stack, model_name=request.model_name,
        )
    except RuntimeReleaseConfigurationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        from app.services.hvac_policy import resolve_policy
        policy = resolve_policy(request.auxiliary_policy_id, annual=True,
                                legacy_stack=selected_stack.stack is PredictionStack.LEGACY)
        for item in request.assignments:
            physical_bus_mass(bus_model.specs or {}, occupancy_percent=request.occupancy_percent,
                              num_battery_packs=item.num_battery_packs)
        for scenario in request.scenarios:
            _validate_vecto_prediction_request(
                selected_stack=selected_stack, bus_model_specs=bus_model.specs or {},
                occupancy_percent=request.occupancy_percent,
                external_temp_celsius=scenario.external_temp_celsius,
                auxiliary_heating_type=request.auxiliary_heating_type,
            )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        await ensure_shift_profiles_ready(db, shift_ids)
    except ElevationProfileNotReadyError as exc:
        raise HTTPException(status_code=409, detail=exc.as_detail()) from exc

    await db.execute(select(YearlyAnalysis).where(
        YearlyAnalysis.id == request.yearly_analysis_id,
    ).with_for_update())
    existing = await db.scalar(select(PredictionRuns.id).where(
        PredictionRuns.yearly_analysis_id == request.yearly_analysis_id,
    ).limit(1))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Predictions already exist for this yearly analysis")

    jobs = []
    scenarios = []
    for scenario in request.scenarios:
        ids = []
        for assignment in request.assignments:
            run = PredictionRuns(
                user_id=current_user.id, shift_id=assignment.shift_id,
                bus_model_id=request.bus_model_id, yearly_analysis_id=request.yearly_analysis_id,
                model_name=selected_stack.model_release, prediction_stack=selected_stack.stack.value,
                auxiliary_estimator_release=selected_stack.auxiliary_estimator,
                external_temp_celsius=scenario.external_temp_celsius,
                occupancy_percent=request.occupancy_percent,
                contextual_parameters={'auxiliary_policy_id': policy, 'yearly_scenario_id': scenario.scenario_id},
                auxiliary_heating_type=request.auxiliary_heating_type, status="pending",
            )
            db.add(run)
            await db.flush()
            ids.append(run.id)
            jobs.append((run.id, assignment.num_battery_packs))
        scenarios.append({"scenario_id": scenario.scenario_id, "prediction_run_ids": ids})
    await db.commit()
    background_tasks.add_task(run_yearly_prediction_background, jobs, request.quantiles)
    return {"prediction_run_ids": [run_id for run_id, _ in jobs], "scenarios": scenarios}


@router.get("/prediction-runs/", response_model=List[PredictionRunsRead])
async def list_prediction_runs(
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
    yearly_analysis_id: UUID | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(1000, ge=1, le=1000),
):
    query = select(PredictionRuns).where(prediction_run_owned_filter(current_user.id))
    if yearly_analysis_id is not None:
        await get_owned_yearly_analysis(db, yearly_analysis_id, current_user.id)
        query = query.where(PredictionRuns.yearly_analysis_id == yearly_analysis_id)
    result = await db.execute(
        query
        .order_by(PredictionRuns.created_at.desc(), PredictionRuns.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return result.scalars().all()


@router.get("/prediction-runs/{run_id}", response_model=PredictionRunsRead)
async def get_prediction_run(
    run_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
):
    return await get_owned_prediction_run(db, run_id, current_user.id)


@router.get('/prediction-runs/{run_id}/auxiliary-assumptions')
async def prediction_auxiliary_assumptions(run_id: UUID, include_inputs: bool = False,
    db: AsyncSession = Depends(get_async_session), current_user: Users = Depends(get_current_user)):
    from app.services.hvac_export import export_runs
    run = await get_owned_prediction_run(db, run_id, current_user.id)
    return await export_runs(db, [run], include_inputs=include_inputs)


@router.get('/optimization-runs/{run_id}/auxiliary-assumptions')
async def optimization_auxiliary_assumptions(run_id: UUID, include_inputs: bool = False,
    db: AsyncSession = Depends(get_async_session), current_user: Users = Depends(get_current_user)):
    from app.services.hvac_export import export_runs
    run = await get_owned_optimization_run(db, run_id, current_user.id)
    ids = list(((run.results or {}).get('selected_prediction_run_ids') or {}).values()) or run.prediction_run_ids or []
    predictions = [await get_owned_prediction_run(db, UUID(str(pid)), current_user.id) for pid in ids]
    return await export_runs(db, predictions, include_inputs=include_inputs)


@router.get("/prediction-runs/{run_id}/predictions", response_model=List[TripPredictionsRead])
async def get_prediction_run_predictions(
    run_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
):
    await get_owned_prediction_run(db, run_id, current_user.id)

    result = await db.execute(
        select(TripPredictions)
        .where(TripPredictions.prediction_run_id == run_id)
        .order_by(TripPredictions.sequence_number)
    )
    return result.scalars().all()


# ---------------------------------------------------------------------------
# Optimization Runs endpoints
# ---------------------------------------------------------------------------

@router.post("/optimization-runs/", response_model=OptimizationSubmitResponse)
async def create_optimization_run(
    background_tasks: BackgroundTasks,
    request: OptimizationRequest = Body(openapi_examples=_OPTIMIZATION_EXAMPLES),
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    """Create and start an optimization run (background task)."""
    return await _submit_optimization(background_tasks, request, db, current_user)


async def _submit_optimization(background_tasks, request, db, current_user, *, basis_source_run_id=None):
    explicit_bus_model = None
    if request.bus_model_id is not None:
        explicit_bus_model = await get_owned_bus_model(
            db, request.bus_model_id, current_user.id
        )

    owned_shifts = []
    for shift_id in request.shift_ids:
        owned_shifts.append(
            await get_owned_shift(
                db, shift_id, current_user.id, current_user.company_id
            )
        )

    prediction_bus_model_ids: set[UUID] = set()
    prediction_stack_pairs: set[tuple[str, str, str]] = set()
    catalogue = []
    if request.prediction_run_ids:
        for pred_id in request.prediction_run_ids:
            pred = await get_owned_prediction_run(db, pred_id, current_user.id)
            catalogue.append(pred)
            if pred.status != "completed":
                raise HTTPException(
                    status_code=400,
                    detail=f"Prediction run {pred_id} is not completed (status={pred.status})",
                )
            prediction_bus_model_ids.add(pred.bus_model_id)
            try:
                selected = resolve_prediction_selection(
                    prediction_stack=getattr(pred, "prediction_stack", None) or None,
                    model_name=pred.model_name,
                )
            except RuntimeReleaseConfigurationError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            stored_estimator = getattr(pred, "auxiliary_estimator_release", None)
            legacy_unversioned = (
                stored_estimator is None and selected.stack.value == "legacy"
            )
            if (
                not legacy_unversioned
                and stored_estimator != selected.auxiliary_estimator
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Prediction run {pred_id} auxiliary estimator does not "
                        "match its registered prediction stack"
                    ),
                )
            prediction_stack_pairs.add(
                (
                    selected.stack.value,
                    selected.model_release,
                    selected.auxiliary_estimator,
                )
            )

        if request.bus_model_id is not None:
            mismatched_model_ids = prediction_bus_model_ids - {request.bus_model_id}
            if mismatched_model_ids:
                found = ", ".join(str(model_id) for model_id in sorted(mismatched_model_ids, key=str))
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "prediction_run_ids must use the same bus_model_id as the optimization "
                        f"request bus_model_id ({request.bus_model_id}); found {found}"
                    ),
                )

        if len(prediction_stack_pairs) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    "prediction_run_ids must all use the same prediction stack, "
                    "model release and auxiliary estimator"
                ),
            )

    if request.mode == "joint" and request.battery_cost_per_kwh is None:
        # Joint optimization needs a price for every physical pack before a
        # pending run is persisted. Resolve the same model precedence used by
        # the worker and retain the explicit legacy CHF/kWh fallback.
        model_ids: set[UUID] = set()
        if explicit_bus_model is not None:
            model_ids.add(explicit_bus_model.id)
        elif prediction_bus_model_ids:
            model_ids.update(prediction_bus_model_ids)
        else:
            bus_ids = {shift.bus_id for shift in owned_shifts if shift.bus_id is not None}
            if bus_ids:
                result = await db.execute(
                    select(Buses.bus_model_id).where(Buses.id.in_(bus_ids))
                )
                model_ids.update(
                    model_id for model_id in result.scalars().all() if model_id is not None
                )

        if not model_ids:
            raise HTTPException(
                status_code=422,
                detail="Joint optimization requires a resolvable bus model",
            )

        for model_id in model_ids:
            model = (
                explicit_bus_model
                if explicit_bus_model is not None and explicit_bus_model.id == model_id
                else await get_owned_bus_model(db, model_id, current_user.id)
            )
            pack_cost = (model.specs or {}).get("battery_pack_cost_chf")
            try:
                numeric_pack_cost = float(pack_cost)
            except (TypeError, ValueError):
                numeric_pack_cost = math.nan
            if not math.isfinite(numeric_pack_cost) or numeric_pack_cost < 0:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Set a finite nonnegative battery_pack_cost_chf in every "
                        "bus model used by joint optimization"
                    ),
                )

    # Validate every private UUID before reading elevation/profile data. This
    # keeps foreign and missing references indistinguishable even when an
    # otherwise valid shift still has a pending profile.
    from app.services.gtfs_datasets import capture_provenance, validate_analysis_provenance
    gtfs_provenance = await capture_provenance(db, request.shift_ids, current_user.company_id)
    validate_analysis_provenance(gtfs_provenance)

    if catalogue:
        from simulation.optimization_contract import select_references
        try:
            select_references(catalogue, request.shift_ids, mode=request.mode,
                              user_id=current_user.id, explicit=request.reference_prediction_run_ids)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    service_weekdays = resolve_study_weekdays(
        request.service_weekday, await weekdays_for_shifts(db, owned_shifts)
    )
    try:
        await ensure_shift_profiles_ready(db, request.shift_ids)
    except ElevationProfileNotReadyError as exc:
        raise HTTPException(status_code=409, detail=exc.as_detail()) from exc

    # `name` is a first-class column on optimization_runs; keep it out of
    # input_params (which is reserved for solver/technical inputs).
    input_params = request.model_dump(mode="json", exclude={"name"})
    input_params.update(service_weekdays)
    from simulation.battery_policy import operating_assumptions
    input_params["operating_assumptions"] = operating_assumptions(input_params)
    input_params["gtfs_provenance"] = gtfs_provenance
    if request.evaluate_both_bases:
        input_params["consumption_basis"] = "mean"

    run = OptimizationRuns(
        user_id=current_user.id,
        bus_model_id=request.bus_model_id,
        mode=request.mode,
        name=request.name,
        input_params=input_params,
        prediction_run_ids=[str(pid) for pid in request.prediction_run_ids] if request.prediction_run_ids else None,
        status="pending",
    )
    db.add(run)
    await db.flush()
    run_id = run.id
    comparison = None
    basis_ids = None
    if request.evaluate_both_bases:
        from simulation.aggregate_consumption import METHOD_VERSION
        comparison = OptimizationRuns(
            user_id=current_user.id, bus_model_id=request.bus_model_id, mode=request.mode,
            name=f"{request.name} · Q95", status="pending",
            prediction_run_ids=list(run.prediction_run_ids) if run.prediction_run_ids else None,
            input_params={**input_params, "consumption_basis": "aggregate_q95",
                          "basis_source_run_id": str(run_id), "paired_basis_role": "comparison",
                          "basis_method_version": METHOD_VERSION},
        )
        db.add(comparison)
        await db.flush()
        basis_ids = {"mean": str(run_id), "aggregate_q95": str(comparison.id)}
        run.input_params = {**input_params, "paired_basis_role": "primary",
                            "basis_run_ids": basis_ids, "basis_method_version": METHOD_VERSION}
        comparison.input_params = {**comparison.input_params, "basis_run_ids": basis_ids}
    if basis_source_run_id is not None:
        from simulation.aggregate_consumption import METHOD_VERSION
        run.input_params = {**run.input_params, 'basis_source_run_id': str(basis_source_run_id),
                            'basis_method_version': METHOD_VERSION}
    await db.commit()

    from app.services.optimization import run_optimization_background
    if comparison is not None:
        background_tasks.add_task(run_optimization_background, run_id, comparison.id)
    else:
        background_tasks.add_task(run_optimization_background, run_id)

    return OptimizationSubmitResponse(optimization_run_id=run_id, basis_run_ids=basis_ids)


@router.get(
    "/optimization-runs/",
    response_model=PaginatedResponse[OptimizationRunListItemRead],
    summary="List optimization runs (paginated)",
    description=(
        "Returns a paginated list of optimization runs owned by the current "
        "user, ordered by ``created_at DESC, id DESC``. The heavy "
        "``input_params`` and ``results`` blobs are omitted; a few summary "
        "fields (``electrification_feasible``, ``solver_status``, "
        "``objective_value``) are extracted from ``results`` for "
        "convenience. Use the detail endpoint to load the full payload."
    ),
)
async def list_optimization_runs(
    pagination: PaginationParams = Depends(),
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
    include_basis_variants: bool = Query(False),
):
    base_query = select(OptimizationRuns).where(
        OptimizationRuns.user_id == current_user.id,
    )
    if include_basis_variants is not True:
        base_query = base_query.where(
            OptimizationRuns.input_params["paired_basis_role"].astext.is_distinct_from("comparison"))

    total = await db.scalar(
        select(func.count()).select_from(base_query.subquery())
    )

    items_result = await db.execute(
        base_query
        .order_by(
            OptimizationRuns.created_at.desc(),
            OptimizationRuns.id.desc(),
        )
        .offset(pagination.skip)
        .limit(pagination.limit)
    )
    runs = list(items_result.scalars().all())
    items = [
        _serialize_optimization_run_list_item(r)
        for r in runs
    ]
    if include_basis_variants is not True:
        summaries = await _load_basis_summaries(db, runs, current_user.id)
        for item, run in zip(items, runs):
            ids = (run.input_params or {}).get("basis_run_ids")
            if ids:
                item.basis_summaries = {basis: summaries.get(rid, {"status": "unavailable"})
                                        for basis, rid in ids.items()}
                states = [row["status"] for row in item.basis_summaries.values()]
                item.status = ("running" if any(s in {"pending", "running"} for s in states)
                               else "completed" if "completed" in states else "failed")
    return build_paginated_response(
        items=items,
        total=int(total or 0),
        skip=pagination.skip,
        limit=pagination.limit,
    )


async def _load_basis_summaries(db, runs, user_id):
    paired_ids = {UUID(rid) for run in runs
                  for rid in (run.input_params or {}).get("basis_run_ids", {}).values()}
    if not paired_ids:
        return {}
    pairs = await db.execute(select(
        OptimizationRuns.id, OptimizationRuns.status,
        OptimizationRuns.results["electrification_feasible"].label("feasible"),
        OptimizationRuns.results["forecast_verification"]["status"].astext.label("verification"),
    ).where(OptimizationRuns.id.in_(paired_ids), OptimizationRuns.user_id == user_id))
    return {str(r.id): {"status": r.status, "electrification_feasible": r.feasible,
                        "verification_status": r.verification} for r in pairs.all()}


@router.get("/optimization-runs/{run_id}", response_model=OptimizationRunsRead)
async def get_optimization_run(
    run_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
):
    """Get optimization run status and results."""
    run = await get_owned_optimization_run(db, run_id, current_user.id)
    result = _serialize_optimization_run(run)
    ids = (run.input_params or {}).get("basis_run_ids")
    if ids:
        summaries = await _load_basis_summaries(db, [run], current_user.id)
        result.basis_summaries = {basis: summaries.get(rid, {"status": "unavailable"})
                                  for basis, rid in ids.items()}
    return result


@router.patch("/optimization-runs/{run_id}", response_model=OptimizationRunsRead)
async def update_optimization_run(
    run_id: UUID,
    payload: OptimizationRunUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    """Rename an owned feasibility evaluation and its Mean/Q95 variants."""
    target = await get_owned_optimization_run(db, run_id, current_user.id)
    target_params = target.input_params if isinstance(target.input_params, dict) else {}

    root = target
    source_id = target_params.get("basis_source_run_id")
    if source_id:
        try:
            root = await get_owned_optimization_run(db, UUID(str(source_id)), current_user.id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="The evaluation has invalid Mean/Q95 relationship metadata",
            ) from exc

    family: dict[UUID, OptimizationRuns] = {root.id: root, target.id: target}
    referenced_ids: set[UUID] = set()
    for candidate in (root, target):
        params = candidate.input_params if isinstance(candidate.input_params, dict) else {}
        for value in (params.get("basis_run_ids") or {}).values():
            try:
                referenced_ids.add(UUID(str(value)))
            except (TypeError, ValueError):
                continue

    if referenced_ids:
        referenced = await db.execute(
            select(OptimizationRuns).where(
                OptimizationRuns.user_id == current_user.id,
                OptimizationRuns.id.in_(referenced_ids),
            )
        )
        family.update((run.id, run) for run in referenced.scalars().all())

    variants = await db.execute(
        select(OptimizationRuns).where(
            OptimizationRuns.user_id == current_user.id,
            OptimizationRuns.input_params["basis_source_run_id"].astext == str(root.id),
        )
    )
    family.update((run.id, run) for run in variants.scalars().all())

    try:
        for run in family.values():
            run.name = _renamed_optimization_variant(payload.name, run, root.id)
        await db.commit()
        await db.refresh(target)
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Failed to rename optimization run",
        ) from exc

    return _serialize_optimization_run(target)


async def _basis_comparison(db, current_user, run_id, basis):
    from simulation.aggregate_consumption import METHOD_VERSION
    source = await get_owned_optimization_run(db, run_id, current_user.id)
    paired_id = (source.input_params or {}).get("basis_run_ids", {}).get(basis)
    if paired_id:
        return source, await get_owned_optimization_run(db, UUID(paired_id), current_user.id)
    root_id = (source.input_params or {}).get("basis_source_run_id")
    if root_id:
        source = await get_owned_optimization_run(db, UUID(root_id), current_user.id)
    candidates = [source]
    rows = await db.execute(select(OptimizationRuns).where(
        OptimizationRuns.user_id == current_user.id,
        OptimizationRuns.input_params["basis_source_run_id"].astext == str(source.id),
        OptimizationRuns.input_params["consumption_basis"].astext == basis,
    ).order_by(OptimizationRuns.created_at.desc()).limit(50))
    candidates += list(rows.scalars().all())
    for candidate in candidates:
        params, results = candidate.input_params or {}, candidate.results or {}
        analysis = results.get("consumption_analysis") or {}
        same_method = (analysis.get("version") == METHOD_VERSION or
                       params.get("basis_method_version") == METHOD_VERSION)
        if params.get("consumption_basis") == basis and same_method and candidate.status in {
                "completed", "running", "pending"}:
            return source, candidate
    return source, None


@router.get("/optimization-runs/{run_id}/basis/{basis}")
async def find_basis_comparison(
    run_id: UUID, basis: Literal["mean", "aggregate_q95"],
    db: AsyncSession = Depends(get_async_session), current_user: Users = Depends(get_current_user),
):
    """Look up an owned compatible result without starting any computation."""
    _, candidate = await _basis_comparison(db, current_user, run_id, basis)
    return {"optimization_run_id": str(candidate.id) if candidate else None,
            "status": candidate.status if candidate else "not_calculated"}


@router.post("/optimization-runs/{run_id}/basis/{basis}")
async def create_basis_comparison(
    run_id: UUID, basis: Literal["mean", "aggregate_q95"], background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session), current_user: Users = Depends(require_analyst),
):
    """Explicitly optimize one basis; reuse a compatible owned result if present."""
    from simulation.aggregate_consumption import METHOD_VERSION
    source, candidate = await _basis_comparison(db, current_user, run_id, basis)
    if candidate:
        return {"optimization_run_id": str(candidate.id), "status": candidate.status, "reused": True}
    from simulation.battery_policy import historical_battery_params
    try:
        request = OptimizationRequest.model_validate({
            **historical_battery_params(source.input_params), "name": f"{source.name or 'Evaluation'} · {'Q95' if basis == 'aggregate_q95' else 'Mean'}",
            "prediction_run_ids": source.input_params.get("prediction_run_ids") or getattr(source, "prediction_run_ids", None),
            "consumption_basis": basis, "quantile_consumption": "mean",
            "evaluate_both_bases": False,
        })
    except ValidationError as exc:
        raise HTTPException(status_code=409, detail="Historical inputs cannot be reused; create a new evaluation with complete parameters") from exc
    response = await _submit_optimization(background_tasks, request, db, current_user,
                                          basis_source_run_id=source.id)
    created = await db.get(OptimizationRuns, response.optimization_run_id)
    return {"optimization_run_id": str(created.id), "status": created.status, "reused": False}


@router.delete("/optimization-runs/{run_id}", response_model=OptimizationDeleteResponse)
async def delete_optimization_run(
    run_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    """Delete an optimization run owned by the current user."""
    result = await db.execute(
        select(OptimizationRuns).where(
            OptimizationRuns.id == run_id,
            OptimizationRuns.user_id == current_user.id,
        )
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="Optimization run not found")

    runs = [run]
    paired = (run.input_params or {}).get("basis_run_ids", {})
    for other_id in set(paired.values()) - {str(run_id)}:
        runs.append(await get_owned_optimization_run(db, UUID(other_id), current_user.id))
    if paired and any(candidate.status in {"pending", "running"} for candidate in runs):
        raise HTTPException(status_code=409, detail="Wait for both evaluations to finish before deleting them")
    try:
        linked_analyses = []
        for candidate in runs:
            linked_analyses.extend(
                (
                    await db.execute(
                    select(YearlyAnalysis.id, YearlyAnalysis.name).where(
                        YearlyAnalysis.optimization_run_id == candidate.id
                    )
                    )
                ).all()
            )
        reject_blocked_deletion(
            [blocker("yearly_analysis", row.id, row.name) for row in linked_analyses]
        )
        for candidate in runs:
            await db.delete(candidate)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Failed to delete optimization run",
        ) from exc

    return OptimizationDeleteResponse(deleted=True, id=run_id)


# ---------------------------------------------------------------------------
# PVGIS/Open-Meteo hybrid TMY endpoint (authenticated users only)
# ---------------------------------------------------------------------------
@router.get(
    "/pvgis-tmy/",
    response_model=Union[PvgisTmyResponse, PvgisTmyMetadataResponse],
    summary="PVGIS-selected, Open-Meteo-corrected TMY temperature",
    description=(
        "Ensures a hybrid TMY for the requested lat/lon is available in the "
        "database. PVGIS selects the typical months; Open-Meteo supplies "
        "terrain-corrected temperature. Missing or legacy data is upgraded "
        "regardless of the `download` flag.\n\n"
        "The **download** flag controls only what is returned to the client:\n\n"
        "- **download=false** (default): return lightweight metadata "
        "(availability, record count, source).\n"
        "- **download=true**: return the full TMY time-series payload."
    ),
)
async def generate_pvgis_tmy(
    latitude: float,
    longitude: float,
    download: bool = Query(
        False,
        description="If true, return full TMY data to the client. "
                    "If false, only return availability metadata. "
                    "In both cases, missing or legacy data is generated and stored.",
    ),
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    import datetime as dt_mod
    from app.core.config import get_cached_settings

    try:
        settings = get_cached_settings()
        coerce_year = settings.pvgis_coerce_year

        canonical_lat, canonical_lon = canonical_coordinates(latitude, longitude)
        lat_dec, lon_dec = coordinate_decimals(canonical_lat, canonical_lon)

        existing_count = await count_weather_records(db, lat_dec, lon_dec)
        temperature_series = await get_active_temperature_series(db, lat_dec, lon_dec)

        source = "db"
        needs_generation = (
            existing_count != 8760
            or temperature_series is None
            or temperature_series.provider != HYBRID_PROVIDER
            or temperature_series.openmeteo_model != OPENMETEO_MODEL
            # A read must not replace a historical hybrid series solely
            # because a newer importer is available. New imports use v2;
            # explicit maintenance/recalculation owns historical upgrades.
        )
        if needs_generation:
            hybrid = await fetch_hybrid_temperature_series(
                latitude=canonical_lat,
                longitude=canonical_lon,
                coerce_year=coerce_year,
            )
            temperature_series, applied = await apply_hybrid_temperature_series(
                db, hybrid, resume=True
            )
            source = HYBRID_PROVIDER if applied else "db"
            existing_count = 8760

        openmeteo_elevation = None
        for month_metadata in temperature_series.openmeteo_metadata or []:
            if month_metadata.get("returned_elevation_m") is not None:
                openmeteo_elevation = float(month_metadata["returned_elevation_m"])
                break

        # ---- download=false: return metadata only ----
        if not download:
            return PvgisTmyMetadataResponse(
                latitude=canonical_lat,
                longitude=canonical_lon,
                available_in_db=True,
                records_count=existing_count,
                source=source,
                temperature_provider=temperature_series.provider,
                temperature_model=temperature_series.openmeteo_model,
                temperature_series_id=temperature_series.id,
                processing_version=temperature_series.processing_version,
                requested_latitude=float(temperature_series.requested_latitude),
                requested_longitude=float(temperature_series.requested_longitude),
                openmeteo_elevation_m=openmeteo_elevation,
                pvgis_months_selected=temperature_series.pvgis_months_selected,
            )

        # ---- download=true: return full TMY payload ----
        weather_records = await fetch_weather_records(db, lat_dec, lon_dec)
        data_records = [
            {
                'time_utc': r.time_utc.isoformat() if r.time_utc is not None else None,
                'temp_air': float(r.temp_air) if r.temp_air is not None else None,
                'relative_humidity': float(r.relative_humidity) if r.relative_humidity is not None else None,
                'ghi': float(r.ghi) if r.ghi is not None else None,
                'dni': float(r.dni) if r.dni is not None else None,
                'dhi': float(r.dhi) if r.dhi is not None else None,
                'IR(h)': float(r.ir_h) if r.ir_h is not None else None,
                'wind_speed': float(r.wind_speed) if r.wind_speed is not None else None,
                'wind_direction': float(r.wind_direction) if r.wind_direction is not None else None,
                'pressure': int(r.pressure) if r.pressure is not None else None,
            }
            for r in weather_records
        ]

        metadata_dict = {
            'inputs': {
                'latitude': canonical_lat,
                'longitude': canonical_lon,
                'temperature_provider': temperature_series.provider,
                'temperature_model': temperature_series.openmeteo_model,
                'openmeteo_elevation_m': openmeteo_elevation,
                'processing_version': temperature_series.processing_version,
            },
            'outputs': {
                'tmy_hourly': {
                    'variables': {
                        'time_utc': 'Timestamp in UTC (ISO 8601)',
                        'temp_air': 'Air temperature (°C)',
                        'relative_humidity': 'Relative humidity (%)',
                        'ghi': 'Global horizontal irradiance (W/m²)',
                        'dni': 'Direct normal irradiance (W/m²)',
                        'dhi': 'Diffuse horizontal irradiance (W/m²)',
                        'IR(h)': 'Infrared radiation from sky (W/m²)',
                        'wind_speed': 'Wind speed (m/s)',
                        'wind_direction': 'Wind direction (°)',
                        'pressure': 'Air pressure (Pa)',
                    }
                }
            },
            'months_selected': temperature_series.pvgis_months_selected,
            'field_provenance': {
                'temp_air': 'Open-Meteo Archive temperature_2m at PVGIS-selected source timestamps',
                'relative_humidity': 'PVGIS',
                'ghi': 'PVGIS',
                'dni': 'PVGIS',
                'dhi': 'PVGIS',
                'IR(h)': 'PVGIS',
                'wind_speed': 'PVGIS',
                'wind_direction': 'PVGIS',
                'pressure': 'PVGIS',
            },
        }

        return PvgisTmyResponse(
            data={"records": data_records},
            metadata=metadata_dict,
            latitude=canonical_lat,
            longitude=canonical_lon,
            coerce_year=coerce_year,
            generated_at=dt_mod.datetime.now(dt_mod.timezone.utc),
            source=source,
            temperature_provider=temperature_series.provider,
            temperature_model=temperature_series.openmeteo_model,
            temperature_series_id=temperature_series.id,
            processing_version=temperature_series.processing_version,
        )

    except HybridTemperatureError as exc:
        raise HTTPException(status_code=502, detail=f"Hybrid TMY upstream error: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error generating hybrid TMY data: {exc}") from exc


# ---------------------------------------------------------------------------
# Weather temperature clustering endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/weather-temperature-clusters/",
    response_model=WeatherClusteringResponse,
    summary="Compute K-means clustering on daily average temperature",
    description=(
        "Compute K-means clustering on **daily average** `temp_air` from "
        "`weather_measurements` for the given lat/lon.\n\n"
        "Only measurements whose time-of-day falls within "
        "`[start_time, end_time)` are used. Defaults: k=8, start_time=05:00, "
        "end_time=24:00 (end-of-day inclusive). '24:00' is accepted.\n\n"
        "The result is persisted in `weather_temperature_clusters` (replacing "
        "any previous clustering for the same configuration)."
    ),
)
async def create_weather_temperature_clusters(
    request: WeatherClusteringRequest,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(require_analyst),
):
    from app.services.weather import _parse_time_str

    try:
        _parse_time_str(request.start_time)
        _parse_time_str(request.end_time)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    canonical_lat, canonical_lon = canonical_coordinates(
        request.latitude, request.longitude
    )
    lat_dec, lon_dec = coordinate_decimals(canonical_lat, canonical_lon)

    records = await fetch_weather_records(db, lat_dec, lon_dec)
    if not records:
        raise HTTPException(
            status_code=400,
            detail=f"No weather measurements found for lat={canonical_lat}, lon={canonical_lon}. "
                   "Download TMY data first using GET /pvgis-tmy/?download=true.",
        )

    daily_avgs = compute_daily_avg_temps(records, request.start_time, request.end_time)
    n_days = len(daily_avgs)
    if n_days < request.k:
        raise HTTPException(
            status_code=400,
            detail=f"Not enough daily data points ({n_days}) for k={request.k} clusters. "
                   f"Need at least k={request.k} days with valid temp_air in the time window.",
        )

    clusters = run_kmeans_clustering(daily_avgs, request.k)
    temperature_series = await get_active_temperature_series(db, lat_dec, lon_dec)

    await save_clustering(
        db,
        lat_dec,
        lon_dec,
        request.k,
        request.start_time,
        request.end_time,
        clusters,
        temperature_series_id=(temperature_series.id if temperature_series else None),
    )

    return WeatherClusteringResponse(
        latitude=canonical_lat,
        longitude=canonical_lon,
        k=request.k,
        start_time=request.start_time,
        end_time=request.end_time,
        n_days_used=n_days,
        temperature_series_id=(temperature_series.id if temperature_series else None),
        clusters=[ClusterItem(**c) for c in clusters],
    )


@router.get(
    "/weather-temperature-clusters/",
    response_model=WeatherClusteringResponse,
    summary="Retrieve saved temperature clustering",
    description=(
        "Return previously computed K-means clustering from "
        "`weather_temperature_clusters` for the exact configuration "
        "(lat, lon, k, start_time, end_time). Returns 404 if no saved "
        "clustering matches."
    ),
)
async def get_weather_temperature_clusters(
    latitude: float,
    longitude: float,
    k: int = Query(8, ge=1, description="Number of clusters"),
    start_time: str = Query("05:00", description="Daily window start (HH:MM)"),
    end_time: str = Query("24:00", description="Daily window end (HH:MM). '24:00' accepted."),
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user),
):
    canonical_lat, canonical_lon = canonical_coordinates(latitude, longitude)
    lat_dec, lon_dec = coordinate_decimals(canonical_lat, canonical_lon)

    clusters = await get_saved_clustering(db, lat_dec, lon_dec, k, start_time, end_time)
    if clusters is None:
        raise HTTPException(
            status_code=404,
            detail=f"No saved clustering found for lat={canonical_lat}, lon={canonical_lon}, "
                   f"k={k}, start_time={start_time}, end_time={end_time}. "
                   "Run POST /weather-temperature-clusters/ first.",
        )

    temperature_series = await get_active_temperature_series(db, lat_dec, lon_dec)
    return WeatherClusteringResponse(
        latitude=canonical_lat,
        longitude=canonical_lon,
        k=k,
        start_time=start_time,
        end_time=end_time,
        temperature_series_id=(temperature_series.id if temperature_series else None),
        clusters=[ClusterItem(**c) for c in clusters],
    )


# ---------------------------------------------------------------------------
# Trip statistics endpoint
# ---------------------------------------------------------------------------

@router.post("/trip-statistics/", response_model=CombinedTripStatisticsResponse)
async def compute_trip_statistics(
    request: TripStatisticsRequest,
    db: AsyncSession = Depends(get_async_session),
    current_user: Users = Depends(get_current_user)
):
    """
    Compute combined trip statistics for one or multiple trips as a single sequence.
    Concatenates GTFS schedules and elevation profiles (offsetting cumulative distance)
    and returns a single statistics object.
    """
    if not request.trip_ids:
        return CombinedTripStatisticsResponse(trip_ids=[], statistics={}, error=None)

    # Keep each schedule/profile pair atomic. Independent lists can silently
    # shift when one trip is incomplete and associate a profile with the wrong
    # schedule.
    trip_inputs: list[tuple[pd.DataFrame, pd.DataFrame]] = []

    for idx, trip_id in enumerate(request.trip_ids):
        trip = await get_accessible_gtfs_trip(
            db, trip_id, current_user.id, current_user.company_id
        )
        # 1) Schedule
        result = await db.execute(
            select(
                GtfsStops,
                GtfsStopsTimes.arrival_time,
                GtfsStopsTimes.departure_time,
                GtfsStopsTimes.stop_sequence
            )
            .join(GtfsStopsTimes, GtfsStops.id == GtfsStopsTimes.stop_id)
            .filter(
                GtfsStopsTimes.trip_id == trip_id,
                gtfs_stop_accessible_filter(
                    current_user.id, current_user.company_id
                ),
            )
            .order_by(GtfsStopsTimes.stop_sequence)
        )
        rows = result.all()
        if not rows:
            raise HTTPException(
                status_code=422,
                detail=f"Trip {trip_id} has no stop_times; sequence is incomplete",
            )
        trip_schedule_data = [{
                'stop_id': stop.stop_id,
                'stop_name': stop.stop_name,
                'stop_lat': stop.stop_lat,
                'stop_lon': stop.stop_lon,
                'arrival_time': arrival_time,
                'departure_time': departure_time,
                'stop_sequence': stop_sequence,
                'trip_index': idx
            } for (stop, arrival_time, departure_time, stop_sequence) in rows]
        schedule_df = pd.DataFrame(trip_schedule_data)

        # 2) Elevation (release-aware for GTFS, job-aware for auxiliary trips)
        if not trip.shape_id:
            raise HTTPException(status_code=404, detail=f"Trip {trip_id} has no shape_id")
        try:
            elevation_df = await load_trip_elevation_dataframe(db, trip)
        except ElevationProfileNotReadyError as exc:
            raise HTTPException(status_code=409, detail=exc.as_detail()) from exc
        except ElevationProfileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ElevationProfileStorageError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ElevationProfileFormatError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if elevation_df is None or elevation_df.empty:
            raise HTTPException(
                status_code=404,
                detail=f"Trip {trip_id} has an empty elevation profile",
            )
        trip_inputs.append((schedule_df, elevation_df))

    if len(trip_inputs) != len(request.trip_ids):
        raise HTTPException(
            status_code=500,
            detail="Trip input cardinality changed while preparing statistics",
        )
    schedules = [schedule for schedule, _profile in trip_inputs]
    elevation_dfs = [profile for _schedule, profile in trip_inputs]
    concat_schedule = combine_trip_schedules(schedules)
    combined_elev = combine_elevation_profiles(elevation_dfs)

    # Core errors invalidate the whole sequence; never return an apparently
    # successful 200 response containing partial or empty statistics.
    try:
        global_stats = compute_global_trip_statistics_combined(concat_schedule, combined_elev)
        segment_stats = extract_stop_to_stop_statistics_for_schedule(concat_schedule, combined_elev)
        difficulty_stats = extract_route_difficulty_metrics_from_elevation(combined_elev)

        stats = {}
        stats.update(global_stats)
        stats.update(segment_stats)
        stats.update(difficulty_stats)

        return CombinedTripStatisticsResponse(
            trip_ids=request.trip_ids,
            statistics=stats,
            error=None
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to compute complete trip statistics: {exc}",
        ) from exc
