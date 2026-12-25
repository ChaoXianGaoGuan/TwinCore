"""Public protocol types, constants and state definitions for the standalone
Full-Blooded Optical Tweezer Virtual Simulator (满血独立版光镊虚拟仿真机).

Zero external project dependencies: requires only Python 3.10+, numpy, scipy.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

import numpy as np
from numpy.typing import NDArray


# Explicit (radial degree n, azimuthal order m) in Noll j=4..11 order.
ZERNIKE_MODES: tuple[tuple[int, int], ...] = (
    (2, 0),   # 0: Defocus (离焦)
    (2, -2),  # 1: Sine / Oblique astigmatism (斜像散)
    (2, 2),   # 2: Cosine / Vertical astigmatism (正像散)
    (3, -1),  # 3: Sine / Vertical coma (垂直彗差)
    (3, 1),   # 4: Cosine / Horizontal coma (水平彗差)
    (3, -3),  # 5: Sine trefoil (斜三叶草)
    (3, 3),   # 6: Cosine trefoil (正三叶草)
    (4, 0),   # 7: Primary spherical aberration (初级球差)
)

ZERNIKE_NAMES_ZH: tuple[str, ...] = (
    "离焦 (2,0)",
    "斜像散 (2,-2)",
    "正像散 (2,2)",
    "垂直彗差 (3,-1)",
    "水平彗差 (3,1)",
    "斜三叶草 (3,-3)",
    "正三叶草 (3,3)",
    "初级球差 (4,0)",
)

_ZERO_Z = (0.0,) * len(ZERNIKE_MODES)

DEFAULT_PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "weights": (0.5, 2.0),
    "zernike_coeffs": (-1.5, 1.5),
    "power_scale": (0.7, 1.3),
    "lcvr_offset": (-0.1, 0.1),
    "field_curvature_rad": (-1.5, 1.5),
    "lateral_shift_um": (-2.0, 2.0),
}

DEFAULT_PARAM_STEPS: dict[str, float] = {
    "weights": 1.1,
    "zernike_coeffs": 1.6,
    "power_scale": 0.55,
    "lcvr_offset": 0.08,
    "field_curvature_rad": 0.5,
    "lateral_shift_um": 0.5,
}


@dataclass
class OpticalParams:
    """Hardware actuation command sent to Laser Power + SLM.

    Physical mapping:
      - Laser AOM/EOM actuator: `power_scale`
      - SLM 8-bit phase actuator: synthesized from (`weights`, `zernike_coeffs`,
        `field_curvature_rad`, `lateral_shift_um`) OR directly overridden via
        `phase_map_uint8` (values 0..255 mapped to 0..2*pi).
      - Optional polarization actuator: `lcvr_offset` (0.0 if absent).
    """

    weights: NDArray[np.float32]
    zernike_coeffs: NDArray[np.float32] = field(
        default_factory=lambda: np.zeros(len(ZERNIKE_MODES), dtype=np.float32)
    )
    power_scale: float = 1.0
    lcvr_offset: float = 0.0
    field_curvature_rad: float = 0.0
    lateral_shift_um: tuple[float, float] = (0.0, 0.0)
    phase_map_uint8: NDArray[np.uint8] | None = None

    def copy(self) -> "OpticalParams":
        return OpticalParams(
            weights=np.asarray(self.weights, dtype=np.float32).copy(),
            zernike_coeffs=np.asarray(self.zernike_coeffs, dtype=np.float32).copy(),
            power_scale=float(self.power_scale),
            lcvr_offset=float(self.lcvr_offset),
            field_curvature_rad=float(self.field_curvature_rad),
            lateral_shift_um=(float(self.lateral_shift_um[0]), float(self.lateral_shift_um[1])),
            phase_map_uint8=(
                None if self.phase_map_uint8 is None
                else np.asarray(self.phase_map_uint8, dtype=np.uint8).copy()
            ),
        )

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "weights": np.asarray(self.weights, dtype=float).tolist(),
            "zernike_coeffs": np.asarray(self.zernike_coeffs, dtype=float).tolist(),
            "power_scale": float(self.power_scale),
            "lcvr_offset": float(self.lcvr_offset),
            "field_curvature_rad": float(self.field_curvature_rad),
            "lateral_shift_um": [float(self.lateral_shift_um[0]), float(self.lateral_shift_um[1])],
            "has_direct_phase_map": self.phase_map_uint8 is not None,
        }


@dataclass(frozen=True)
class PathState:
    """Full physical state of the 3-stage optical path (upstream -> main -> atoms -> rear -> CCD).

    All Zernike tuples follow ZERNIKE_MODES order in unit-disc RMS radians.
    """

    # Upstream (Laser + Beam + SLM)
    upstream_power: float = 1.0
    upstream_z: tuple[float, ...] = _ZERO_Z
    beam_shift_norm: tuple[float, float] = (0.0, 0.0)
    slm_lut_nonlinearity: float = 0.0

    # Main focusing objective + front vacuum quartz window (affects atoms AND post CCD)
    main_z: tuple[float, ...] = _ZERO_Z
    main_vignetting: float = 0.0
    main_curvature_rad: float = 0.0
    main_field_coma_rad: float = 0.0
    outer_rad: float = 0.0

    # Rear collection objective + rear window + post-CCD camera (affects ONLY post CCD!)
    rear_z: tuple[float, ...] = _ZERO_Z
    rear_vignetting: float = 0.0
    rear_curvature_rad: float = 0.0
    rear_field_coma_rad: float = 0.0
    na_ratio: float = 1.0
    orient: str = "symmetric_4f"  # "symmetric_4f" | "same_sign_asymmetric" | "rotated"
    rotation_deg: float = 0.0
    pupil_scale: float = 1.0
    camera_defocus_um: float = 0.0
    rear_transmission: float = 1.0
    ccd_shift_um: tuple[float, float] = (0.0, 0.0)

    # Atom-branch independent fault factor (1.0 = healthy; 0.0 = atom source offline)
    atom_source_scale: float = 1.0

    def __post_init__(self) -> None:
        if self.orient not in ("symmetric_4f", "same_sign_asymmetric", "rotated"):
            raise ValueError("orient must be 'symmetric_4f', 'same_sign_asymmetric', or 'rotated'")
        rot = float(self.rotation_deg) if self.orient == "rotated" else 0.0
        object.__setattr__(self, "rotation_deg", rot)
        for name in ("upstream_z", "main_z", "rear_z"):
            arr = np.asarray(getattr(self, name), dtype=float)
            if arr.shape != (8,) or not np.isfinite(arr).all():
                raise ValueError(f"{name} must be length-8 finite sequence")
            object.__setattr__(self, name, tuple(float(v) for v in arr))
        for name in ("beam_shift_norm", "ccd_shift_um"):
            arr = np.asarray(getattr(self, name), dtype=float)
            if arr.shape != (2,) or not np.isfinite(arr).all():
                raise ValueError(f"{name} must be length-2 finite sequence")
            object.__setattr__(self, name, (float(arr[0]), float(arr[1])))
        if not (0.0 < float(self.na_ratio) <= 1.0):
            raise ValueError("na_ratio must lie in (0, 1]")
        if float(self.upstream_power) <= 0.0 or float(self.pupil_scale) <= 0.0:
            raise ValueError("upstream_power and pupil_scale must be positive")
        for name in ("rear_transmission", "main_vignetting", "rear_vignetting", "atom_source_scale"):
            val = float(getattr(self, name))
            if not (0.0 <= val <= 1.0):
                raise ValueError(f"{name} must lie in [0, 1]")

    @property
    def angle_deg(self) -> float:
        return {
            "symmetric_4f": 0.0,
            "same_sign_asymmetric": 180.0,
            "rotated": self.rotation_deg,
        }[self.orient]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DisturbanceSchedule:
    """Continuous-time dynamic disturbance configuration added on top of base PathState."""

    # Linear slow drift (total change per 200 seconds)
    drift_target: str = "main"  # "upstream" | "main" | "rear" | "coupled_both"
    drift_z_per_200s: tuple[float, ...] = _ZERO_Z
    drift_power_per_200s: float = 0.0
    drift_curvature_per_200s: float = 0.0
    drift_field_coma_per_200s: float = 0.0

    # Continuous random jitter (OU correlation time tau + fast white jitter)
    jitter_z_rms_rad: float = 0.0
    jitter_power_rms: float = 0.0
    jitter_tau_s: float = 1.5

    # Sudden step jump occurring at t >= step_time_s
    step_time_s: float = 50.0
    step_target: str = "main"  # "upstream" | "main" | "rear" | "coupled_both"
    step_z_rad: tuple[float, ...] = _ZERO_Z
    step_power_delta: float = 0.0

    # Sinusoidal mechanical vibration
    vibration_period_s: float = 0.0  # 0 = off; e.g. 6.0 s fast or 60.0 s slow
    vibration_z_amp_rad: tuple[float, ...] = _ZERO_Z
    vibration_power_amp: float = 0.0

    # Simulated optical bench thermal drift (deg C / 200s) for twin telemetry
    ambient_temp_c: float = 22.0
    temp_rise_c_per_200s: float = 0.35

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CCDFrame:
    """Fast-loop monitoring CCD observation (12/16-bit lossless uint16)."""

    camera: str  # "post" | "pre"
    image: NDArray[np.uint16]
    site_centers_px: NDArray[np.float32]
    site_coords_norm: NDArray[np.float32]
    ref_intensity: float
    dark_bg: float
    defocus_probe_rad: float
    t_exp_start_s: float
    t_exp_end_s: float
    slm_settled_t_s: float
    sensors: dict[str, float]


@dataclass
class SCMOSBatchFrame:
    """Slow-loop 780-nm atomic fluorescence observation."""

    site_patches: NDArray[np.float32]   # (n_shots, n_sites, P, P)
    site_counts: NDArray[np.float32]    # (n_shots, n_sites)
    loading_rate: NDArray[np.float32]   # (n_sites,)
    mean_patch: NDArray[np.float32]     # (P, P) ensemble average PSF
    n_shots: int
    defocus_probe_rad: float
    is_piggyback: bool
    t_start_s: float
    t_end_s: float
    meta: dict[str, float]


@dataclass
class RamseyResult:
    """Low-frequency atomic ground-truth calibration measurement."""

    scores: NDArray[np.float32]         # (n_sites,) in [0, 1]
    n_shots: int
    mean_score: float
    worst5_score: float
    t_start_s: float
    t_end_s: float


@dataclass
class GroundTruthMetrics:
    """Private simulation truth at the atom plane (for evaluation & twin verification)."""

    t_s: float
    well_depths: NDArray[np.float64]    # (n_sites,) relative to nominal 1.0
    strehl: NDArray[np.float64]         # (n_sites,) in [0, 1]
    centers_um: NDArray[np.float64]     # (n_sites, 3) absolute (x, y, z)
    ramsey_ideal: NDArray[np.float64]   # (n_sites,) noiseless Ramsey prob
    well_depth_mean: float
    well_depth_rms_pct: float
    uniformity_cv_pct: float
    strehl_mean: float
    strehl_worst5: float
    xy_rms_nm: float
    z_rms_nm: float
    ramsey_mean_pct: float
    ramsey_worst5_pct: float
    valid_trap_pct: float
    wavefront_rms_rad: float
    boundary_count: int

    def to_summary_dict(self) -> dict[str, float | int]:
        return {
            "t_s": round(self.t_s, 3),
            "well_depth_mean": round(self.well_depth_mean, 4),
            "well_depth_rms_pct": round(self.well_depth_rms_pct, 2),
            "uniformity_cv_pct": round(self.uniformity_cv_pct, 2),
            "strehl_mean": round(self.strehl_mean, 4),
            "strehl_worst5": round(self.strehl_worst5, 4),
            "xy_rms_nm": round(self.xy_rms_nm, 1),
            "z_rms_nm": round(self.z_rms_nm, 1),
            "ramsey_mean_pct": round(self.ramsey_mean_pct, 2),
            "ramsey_worst5_pct": round(self.ramsey_worst5_pct, 2),
            "valid_trap_pct": round(self.valid_trap_pct, 2),
            "wavefront_rms_rad": round(self.wavefront_rms_rad, 4),
            "boundary_count": int(self.boundary_count),
        }
