"""Runtime artifact for the VBZ-anchored VECTO G3 model."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Callable, Sequence

import numpy as np
import pandas as pd

from elettra_core.greybox import (
    AuxiliaryEnergyComponents,
    CappedRegenAffineGreyBox,
    GREYBOX_PRED_FEATURE,
    HybridGreyboxQRF,
    PredictionComponents,
)


class CommonGradeGreyBox(CappedRegenAffineGreyBox):
    """VBZ mechanics with separately calibrated incremental rolling."""

    variant = "G3-common-grade"

    def __init__(self, *, alpha_roll_incremental: float, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not math.isfinite(alpha_roll_incremental) or alpha_roll_incremental < 0:
            raise ValueError("alpha_roll_incremental must be finite and non-negative")
        self.alpha_roll_incremental = float(alpha_roll_incremental)

    def get_params_dict(self) -> dict[str, float]:
        params = super().get_params_dict()
        if params:
            params["alpha_roll_incremental"] = self.alpha_roll_incremental
        return params

    def incremental_rolling_correction(
        self,
        X: pd.DataFrame,
        actual_mass: np.ndarray,
        reference_mass: np.ndarray,
    ) -> np.ndarray:
        alpha_roll_vbz = self._require_theta()[0]
        payload_difference = (
            np.asarray(actual_mass, dtype=float).reshape(-1)
            - np.asarray(reference_mass, dtype=float).reshape(-1)
        )
        return (
            (self.alpha_roll_incremental - alpha_roll_vbz)
            * payload_difference
            * X["total_distance_m"].to_numpy(dtype=float)
        )


class CommonGradeHybridGreyboxQRF(HybridGreyboxQRF):
    """Reference-anchored residual QRF and common-grade mechanical response."""

    def __init__(
        self,
        *,
        greybox: CommonGradeGreyBox,
        qrf: Any,
        selected_features: Sequence[str],
        qrf_reference_occupancy_percent: float,
    ) -> None:
        if not isinstance(greybox, CommonGradeGreyBox):
            raise ValueError("vecto-g3 requires CommonGradeGreyBox")
        if qrf_reference_occupancy_percent is None:
            raise ValueError("vecto-g3 requires QRF reference occupancy")
        if GREYBOX_PRED_FEATURE not in selected_features:
            raise ValueError("vecto-g3 requires the reference grey-box QRF feature")
        super().__init__(
            greybox=greybox,
            qrf=qrf,
            selected_features=selected_features,
            prediction_stack="vecto-g2",
            qrf_reference_occupancy_percent=qrf_reference_occupancy_percent,
        )
        self.prediction_stack = "vecto-g3"

    def _external_auxiliary(
        self,
        X: pd.DataFrame,
        aux_energy_fn: Callable[[pd.DataFrame], Any] | None,
    ) -> AuxiliaryEnergyComponents:
        result = super()._external_auxiliary(X, aux_energy_fn)
        if np.any(result.fixed_auxiliary_kwh != 0):
            raise ValueError("vecto-g3 forbids external fixed auxiliary energy")
        return result

    def predict_components(
        self,
        X: pd.DataFrame,
        *,
        aux_energy_fn: Callable[[pd.DataFrame], Any] | None,
        override_mass: np.ndarray | None = None,
        qrf_reference_mass: np.ndarray | None = None,
        quantiles: str | Sequence[float] | None = "mean",
    ) -> PredictionComponents:
        if override_mass is None or qrf_reference_mass is None:
            raise ValueError("vecto-g3 requires actual and QRF reference masses")
        base = super().predict_components(
            X,
            aux_energy_fn=aux_energy_fn,
            override_mass=override_mass,
            qrf_reference_mass=qrf_reference_mass,
            quantiles=quantiles,
        )
        correction = self.greybox.incremental_rolling_correction(
            X, override_mass, qrf_reference_mass
        )
        total_correction = correction[:, None] if base.total_kwh.ndim == 2 else correction
        return replace(
            base,
            mechanical_greybox_kwh=base.mechanical_greybox_kwh + correction,
            total_kwh=base.total_kwh + total_correction,
        )
