"""G3 inference invariants through the runtime and aggregate Q95 paths."""

from copy import copy

import numpy as np
import pandas as pd
import pytest
from quantile_forest import RandomForestQuantileRegressor

from app.services.model_release import (
    ModelReleaseValidationError,
    _validate_loaded_model_artifact,
)
from app.services.runtime_release import PredictionStack, PredictionStackRelease
from elettra_core import FEATURE_CONTRACT_VERSION, categorical_feature_contract
from elettra_core.greybox import GREYBOX_PRED_FEATURE
from simulation.aggregate_consumption import (
    AggregateOptions,
    aggregate_profile,
    empirical_qrf_support,
)
from simulation.consumption_prediction import ConsumptionPredictor
from simulation.g3_model import CommonGradeGreyBox, CommonGradeHybridGreyboxQRF


@pytest.fixture(scope="module")
def inputs():
    return pd.DataFrame({
        "trip_id": ["same", "same", "third"],
        "bus_length_m": [12.0, 12.0, 12.0],
        "bus_battery_kwh": [240.0, 240.0, 240.0],
        "total_distance_m": [8_000.0, 10_000.0, 5_000.0],
        "driving_average_speed_kmh": [35.0, 25.0, 20.0],
        "total_ascent_m": [70.0, 30.0, 50.0],
        "total_descent_m": [25.0, 150.0, 240.0],
        "driving_time_minutes": [10.0, 12.0, 6.0],
        "total_duration_minutes": [15.0, 15.0, 9.0],
        "pct_downhill_segments": [20.0, 30.0, 4.0],
    })


@pytest.fixture(scope="module")
def artifact():
    greybox = CommonGradeGreyBox(alpha_roll_incremental=7.3e-8)
    greybox.theta_ = np.array([2.1e-8, 4.2e-12, 3.08e-6, 0.835, 0.4, 82., 30., 2.4, 0.05])
    selected = [GREYBOX_PRED_FEATURE, "total_distance_m"]
    train = pd.DataFrame({
        GREYBOX_PRED_FEATURE: np.linspace(2., 20., 50),
        "total_distance_m": np.linspace(1_000., 20_000., 50),
    })
    forest = RandomForestQuantileRegressor(
        n_estimators=450, random_state=42, max_samples_leaf=1, min_samples_leaf=4
    ).fit(train, np.cos(train[GREYBOX_PRED_FEATURE]))
    return CommonGradeHybridGreyboxQRF(
        greybox=greybox,
        qrf=forest,
        selected_features=selected,
        qrf_reference_occupancy_percent=20.0,
    )


@pytest.fixture
def metadata(artifact):
    return {
        "model_type": "HybridGreyboxQRF",
        "feature_contract_version": FEATURE_CONTRACT_VERSION,
        "categorical_feature_contract": categorical_feature_contract(),
        "selected_features": artifact.selected_features,
        "greybox_params": artifact.greybox.get_params_dict(),
        "passenger_prior": {
            "source": "vbz-ogd",
            "release_id": "vbz-ogd-prior-v1",
            "sha256": "b" * 64,
            "correction_factor_s": 1.0,
            "qrf_reference_occupancy_percent": 20.0,
            "mass_weighting": "distance",
            "hvac_weighting": "duration",
            "matching_policy": "vbz-ogd-gtfs-v1",
            "primary_secondary_distance_coverage": 0.86,
            "passenger_mass_kg": 68.0,
            "scale_policy": {"policy": "ogd-unscaled", "calibration_performed": False},
        },
    }


def _hvac(frame):
    return {"hvac_electrical_kwh": frame["total_duration_minutes"].to_numpy() / 6.0}


def test_g3_components_and_exact_leaf_support_at_two_payloads(inputs, artifact, metadata):
    predictor = ConsumptionPredictor()
    predictor.load_validated_model(artifact, metadata)
    reference = np.full(len(inputs), 14_000.)
    actual = np.array([13_000., 18_000., 19_000.])
    vbz = artifact.greybox
    reference_mechanics, fixed = vbz.predict_components(inputs, override_mass=reference)
    actual_mechanics, _ = vbz.predict_components(inputs, override_mass=actual)
    # The second trip crosses the regen cap as load increases.
    params = vbz.get_params_dict()
    uncapped_actual = params["regen_ratio"] * params["alpha_up"] * actual * inputs.total_descent_m
    regen_cap = (
        params["regen_c_rate"] * inputs.bus_battery_kwh * inputs.driving_time_minutes / 60
        * inputs.pct_downhill_segments / 100
    )
    assert uncapped_actual[0] < regen_cap[0]
    assert uncapped_actual[1] > regen_cap[1]
    assert (uncapped_actual * reference / actual)[1] < regen_cap[1]
    correction = (7.3e-8 - 2.1e-8) * (actual - reference) * inputs.total_distance_m
    expected_mechanics = actual_mechanics + correction
    hvac = _hvac(inputs)["hvac_electrical_kwh"]
    residual_frame = inputs.assign(
        greybox_pred_kwh=reference_mechanics + fixed
    )[artifact.selected_features]
    residual = artifact.qrf.predict(residual_frame, quantiles="mean")
    anchored = {"qrf_reference_mass": reference, "aux_energy_fn": _hvac}
    predicted = predictor.predict(inputs, quantiles=[0.05, 0.50, 0.95], override_mass=actual, **anchored)
    np.testing.assert_allclose(predicted["mechanical_greybox_kwh"], expected_mechanics)
    np.testing.assert_allclose(predicted["qrf_residual_kwh"], residual)
    np.testing.assert_allclose(predicted["fixed_auxiliary_kwh"], fixed)
    np.testing.assert_allclose(predicted["hvac_electrical_kwh"], hvac)
    np.testing.assert_allclose(predicted["prediction_kwh"], expected_mechanics + fixed + hvac + residual)

    support, mean, details = empirical_qrf_support(predictor, inputs, override_mass=actual, **anchored)
    support_reference, _, _ = empirical_qrf_support(predictor, inputs, override_mass=reference, **anchored)
    mechanical_shift = np.asarray(expected_mechanics - reference_mechanics)
    assert details == {"distribution": "exact_equal_weight_qrf_leaves", "support_points": 450}
    assert support.shape == (len(inputs), 450)
    forest = artifact.qrf
    nodes = forest.apply(residual_frame)
    sample_indices = np.asarray(forest.forest_.y_train_leaves)[np.arange(450), nodes, 0, 0]
    residual_atoms = np.asarray(forest.forest_.y_train)[0, sample_indices - 1]
    deterministic = np.asarray(expected_mechanics + fixed + hvac)
    np.testing.assert_allclose(support, deterministic[:, None] + np.sort(residual_atoms, axis=1))
    np.testing.assert_allclose(support, support_reference + mechanical_shift[:, None])
    np.testing.assert_allclose(mean, predicted["prediction_kwh"])
    np.testing.assert_allclose(np.quantile(support, 0.95, axis=1), predicted["quantile_0.95"])

    options = AggregateOptions(samples=2_000, max_samples=2_000)
    q95 = aggregate_profile(support, options=options)["statistics"]["q95_total_kwh"]
    reference_q95 = aggregate_profile(support_reference, options=options)["statistics"]["q95_total_kwh"]
    assert q95 - reference_q95 == pytest.approx(mechanical_shift.sum())


def test_g3_battery_derivative_moves_actual_and_reference_curb_mass(inputs, artifact, metadata):
    predictor = ConsumptionPredictor()
    predictor.load_validated_model(artifact, metadata)
    actual = np.array([13_000., 18_000., 19_000.])
    reference = np.full(len(inputs), 14_000.)
    density = 6.3
    pred = predictor.predict(inputs, override_mass=actual, qrf_reference_mass=reference)
    summary = predictor.summarize_predictions(
        json_data={"trip_statistics": [{}] * len(inputs)}, features=inputs, predictions=pred,
        bus_length_m=12., battery_capacity_kwh=240., external_temp_celsius=10., quantiles=None,
        override_mass=actual, battery_pack_density_override=density,
    )

    def mechanics(capacity_delta):
        frame = inputs.assign(bus_battery_kwh=inputs["bus_battery_kwh"] + capacity_delta)
        return artifact.predict_components(
            frame, aux_energy_fn=None, override_mass=actual + capacity_delta * density,
            qrf_reference_mass=reference + capacity_delta * density,
        ).mechanical_greybox_kwh

    epsilon = 1e-3
    finite_difference = (mechanics(epsilon) - mechanics(-epsilon)) / (2 * epsilon)
    np.testing.assert_allclose(
        [trip["mass_sensitivity_kwh_per_kwh_batt"] for trip in summary["predictions"]],
        finite_difference, atol=1e-10,
    )


def test_g3_rejects_missing_anchor_and_external_fixed_load(inputs, artifact):
    mass = np.full(len(inputs), 14_000.)
    with pytest.raises(ValueError, match="actual and QRF reference masses"):
        artifact.predict(inputs, override_mass=mass)
    with pytest.raises(ValueError, match="actual and QRF reference masses"):
        artifact.predict(inputs, qrf_reference_mass=mass)
    with pytest.raises(ValueError, match="forbids external fixed auxiliary"):
        artifact.predict(inputs, override_mass=mass, qrf_reference_mass=mass,
                         aux_energy_fn=lambda rows: {"fixed_auxiliary_kwh": np.ones(len(rows))})


def test_g3_release_gate_checks_the_packed_mechanics_and_forest(artifact, metadata):
    release = PredictionStackRelease(PredictionStack.VECTO_G3, "g3", "vecto", "greybox", "production")
    _validate_loaded_model_artifact(artifact, metadata, release)
    invalid_metadata = {**metadata, "greybox_params": {**metadata["greybox_params"], "alpha_roll_incremental": 1e-7}}
    with pytest.raises(ModelReleaseValidationError, match="greybox_params"):
        _validate_loaded_model_artifact(artifact, invalid_metadata, release)
    invalid = copy(artifact)
    invalid.qrf = copy(artifact.qrf)
    invalid.qrf.estimators_ = artifact.qrf.estimators_[:-1]
    with pytest.raises(ModelReleaseValidationError, match="450-tree QRF"):
        _validate_loaded_model_artifact(invalid, metadata, release)
