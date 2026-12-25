"""Full-blooded continuous-clock virtual optical tweezer rig & scenario presets.

Features:
  - Continuous physical clock t_s (CCD=0.05s, SLM switch=0.03s, Ramsey=20s)
  - Composable disturbances: static bias + linear slow drift + continuous OU/fast jitter
    + sudden step jump + periodic mechanical vibration + thermal telemetry
  - 8 curated laboratory presets (normal drift, coma, 4f coma cancellation trap,
    rear-lens false drift, fast vibration, wide-FoV field curvature, NA=0.75 clipping,
    atom source drop)
  - Built-in lossless dataset snapshot export (.npy + .json inside a .zip or folder)
"""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from typing import Any
import zipfile

import numpy as np
from numpy.typing import NDArray

from .optics import (
    PostChamberOptics,
    Propagation,
    ideal_ramsey_probabilities,
    sample_ramsey_scores,
)
from .protocol import (
    CCDFrame,
    DEFAULT_PARAM_BOUNDS,
    DEFAULT_PARAM_STEPS,
    DisturbanceSchedule,
    GroundTruthMetrics,
    OpticalParams,
    PathState,
    RamseyResult,
    SCMOSBatchFrame,
    ZERNIKE_MODES,
    ZERNIKE_NAMES_ZH,
)

DT_CCD_S = 0.05
DT_SLM_S = 0.03
DT_RAMSEY_S = 20.0


def _z_tuple(values: dict[int, float]) -> tuple[float, ...]:
    arr = [0.0] * 8
    for idx, val in values.items():
        arr[idx] = float(val)
    return tuple(arr)


# 8 representative real-lab physical presets for instant exploration & testing
SCENARIO_PRESETS: dict[str, dict[str, Any]] = {
    "ideal_clean": {
        "name": "① 理想标定态（基准）",
        "desc": "对称双物镜、零漂移、零抖动，适合检验正常光斑与接口联通。",
        "base_state": PathState(),
        "schedule": DisturbanceSchedule(temp_rise_c_per_200s=0.0),
    },
    "thermal_slow_drift": {
        "name": "② 主物镜热慢漂（典型白天工况）",
        "desc": "主物镜随温度缓慢发生离焦 + 像散 + 彗差 + 功率缓慢衰减，最常见的实验台日间漂移。",
        "base_state": PathState(
            main_vignetting=0.08, main_curvature_rad=0.10,
            rear_z=_z_tuple({0: 0.12, 2: 0.08, 4: 0.15}),
        ),
        "schedule": DisturbanceSchedule(
            drift_target="main",
            drift_z_per_200s=_z_tuple({0: 0.36, 2: -0.18, 4: 0.22, 7: 0.14}),
            drift_power_per_200s=-0.14,
            temp_rise_c_per_200s=0.65,
        ),
    },
    "strong_coma_shift": {
        "name": "③ 强彗差拖尾与“假重心”偏移",
        "desc": "主物镜强水平彗差导致光斑单侧拖尾、真实势阱底横向偏移超百纳米。",
        "base_state": PathState(main_z=_z_tuple({4: 0.55, 0: 0.12})),
        "schedule": DisturbanceSchedule(
            drift_target="main",
            drift_z_per_200s=_z_tuple({4: 0.25}),
            temp_rise_c_per_200s=0.30,
        ),
    },
    "coma_4f_cancel_trap": {
        "name": "④ 4f 对称彗差抵消盲区（重要物理现象！）",
        "desc": "前后对称双物镜同时产生 +0.45 rad 水平彗差：后置 CCD 几乎看不出拖尾，但原子端光阱已明显偏坏！",
        "base_state": PathState(
            orient="symmetric_4f",
            main_z=_z_tuple({4: 0.45}),
            rear_z=_z_tuple({4: 0.45}),
        ),
        "schedule": DisturbanceSchedule(
            drift_target="coupled_both",
            drift_z_per_200s=_z_tuple({4: 0.25}),
        ),
    },
    "rear_lens_false_fault": {
        "name": "⑤ 后收集镜自漂（假故障陷阱）",
        "desc": "真空腔里原子光阱完全健康，仅后收集镜离焦 + 后相机偏位；可切换看 sCMOS 揭穿假警报！",
        "base_state": PathState(
            rear_z=_z_tuple({0: 0.50, 2: 0.20}),
            camera_defocus_um=2.5,
            ccd_shift_um=(0.6, -0.4),
        ),
        "schedule": DisturbanceSchedule(
            drift_target="rear",
            drift_z_per_200s=_z_tuple({0: 0.25}),
        ),
    },
    "fast_jitter_vibration": {
        "name": "⑥ 强随机抖动 + 6 秒机械振动",
        "desc": "模拟台面机械振动与快于控制节拍的高频抖动，用于测试防追噪冻结与功率噪声谱采集。",
        "base_state": PathState(),
        "schedule": DisturbanceSchedule(
            jitter_z_rms_rad=0.09,
            jitter_power_rms=0.035,
            jitter_tau_s=1.5,
            vibration_period_s=6.0,
            vibration_z_amp_rad=_z_tuple({0: 0.16, 4: 0.10}),
            vibration_power_amp=0.03,
        ),
    },
    "wide_fov_spatial": {
        "name": "⑦ 大视场空间像差（边缘场曲 + 离轴彗差 + 暗角）",
        "desc": "中心清晰但四角严重脱焦、拖尾和变暗，展示全局 8 项像差修补不到的空间非均匀边界。",
        "base_state": PathState(
            main_curvature_rad=0.75,
            main_field_coma_rad=0.65,
            main_vignetting=0.32,
        ),
        "schedule": DisturbanceSchedule(
            drift_target="main",
            drift_curvature_per_200s=0.25,
            drift_field_coma_per_200s=0.20,
            temp_rise_c_per_200s=0.50,
        ),
    },
    "atom_source_drop_na75": {
        "name": "⑧ 原子源骤暗 + 后镜口径裁切 (NA=0.75)",
        "desc": "后置 CCD 光斑依然明亮漂亮（且裁掉了外环 1.0 rad 像差），但原子源掉线致 sCMOS 荧光骤降 85%！",
        "base_state": PathState(
            outer_rad=1.0,
            na_ratio=0.75,
            atom_source_scale=0.15,
        ),
        "schedule": DisturbanceSchedule(),
    },
}


class VirtualTweezerRig:
    """Full-blooded standalone virtual optical tweezer testbench.

    Cleanly separates:
      - Public hardware port: `get_info()`, `apply_params()`, `capture_ccd()`,
        `capture_scmos()`, `run_ramsey()`, `get_slm_phase_uint8()`, `get_telemetry()`
      - Simulator operator / twin controls: `set_base_state()`, `set_schedule()`,
        `load_preset()`, `advance_time()`, `reset_clock()`, `get_ground_truth()`
    """

    def __init__(
        self,
        array: str = "wide_64",
        seed: int = 42,
        base_state: PathState | None = None,
        schedule: DisturbanceSchedule | None = None,
    ) -> None:
        self.array = array
        self.seed = int(seed)
        self.optics = PostChamberOptics(array, seed)
        self.profile = self.optics.profile
        self.base_state: PathState = base_state if base_state is not None else PathState()
        self.schedule: DisturbanceSchedule = (
            schedule if schedule is not None else DisturbanceSchedule()
        )
        self.current_params = OpticalParams(
            weights=np.ones(self.profile.n_sites, dtype=np.float32)
        )
        self.t_s: float = 0.0
        self.slm_settled_t_s: float = 0.0
        self.seq: int = 0
        self.seq_state_flag: str = "idle_no_atom"
        self._rng = np.random.default_rng(np.random.SeedSequence([20261224, self.seed]))
        # Continuous OU jitter state (power + 8 Zernike modes)
        self._ou_state = np.zeros(9, dtype=np.float64)
        self._ou_t_s = 0.0
        self._fast_noise = np.zeros(9, dtype=np.float64)
        self._last_cached_key: tuple | None = None
        self._last_prop: Propagation | None = None
        self.history: list[dict[str, Any]] = []
        self.counts = {
            "ccd_post_calls": 0,
            "ccd_pre_calls": 0,
            "scmos_batches": 0,
            "ramsey_calls": 0,
            "atom_shots": 0,
            "slm_updates": 0,
        }

    # ---------- Clock & Continuous Physics State ----------
    def _advance_clock(self, dt_s: float) -> None:
        dt = float(dt_s)
        if dt < 0.0 or not math.isfinite(dt):
            raise ValueError("dt_s must be finite and >= 0")
        if dt == 0.0:
            return
        self.t_s = round(self.t_s + dt, 6)
        tau = max(0.05, float(self.schedule.jitter_tau_s))
        alpha = math.exp(-dt / tau)
        innov_std = math.sqrt(max(0.0, 1.0 - alpha * alpha))
        self._ou_state = alpha * self._ou_state + innov_std * self._rng.standard_normal(9)
        self._fast_noise = self._rng.standard_normal(9)
        self._ou_t_s = self.t_s
        self._last_cached_key = None

    def advance_time(self, dt_s: float) -> dict[str, Any]:
        """Advance physical simulation clock by `dt_s` seconds and log one summary point."""
        self._advance_clock(dt_s)
        gt = self.get_ground_truth().to_summary_dict()
        tel = self.get_telemetry()
        point = {"t_s": self.t_s, "ground_truth": gt, "telemetry": tel}
        self.history.append(point)
        if len(self.history) > 600:
            self.history = self.history[-600:]
        return point

    def reset_clock(self) -> None:
        self.t_s = 0.0
        self.slm_settled_t_s = 0.0
        self._ou_state[:] = 0.0
        self._fast_noise[:] = 0.0
        self._ou_t_s = 0.0
        self._last_cached_key = None
        self.history.clear()

    def current_path_state(self, t_s: float | None = None) -> PathState:
        """Evaluate exact instantaneous optical PathState at time t_s."""
        t = self.t_s if t_s is None else float(t_s)
        s = self.base_state
        sch = self.schedule
        ramp = t / 200.0

        up_z = np.array(s.upstream_z, dtype=np.float64)
        main_z = np.array(s.main_z, dtype=np.float64)
        rear_z = np.array(s.rear_z, dtype=np.float64)
        up_p = float(s.upstream_power)
        main_curv = float(s.main_curvature_rad)
        main_fcoma = float(s.main_field_coma_rad)

        def _add_to_target(target: str, dz: np.ndarray) -> None:
            if target == "upstream":
                up_z[:] += dz
            elif target == "rear":
                rear_z[:] += dz
            elif target == "coupled_both":
                main_z[:] += dz
                rear_z[:] += dz
            else:
                main_z[:] += dz

        # 1. Slow linear drift
        dz_drift = np.asarray(sch.drift_z_per_200s, dtype=np.float64) * ramp
        if np.any(dz_drift):
            _add_to_target(sch.drift_target, dz_drift)
        up_p += float(sch.drift_power_per_200s) * ramp
        main_curv += float(sch.drift_curvature_per_200s) * ramp
        main_fcoma += float(sch.drift_field_coma_per_200s) * ramp

        # 2. Continuous random jitter (0.8 OU + 0.6 fast -> unit variance)
        if sch.jitter_z_rms_rad > 0.0 or sch.jitter_power_rms > 0.0:
            fluc = 0.8 * self._ou_state + 0.6 * self._fast_noise
            up_p += float(sch.jitter_power_rms) * fluc[0]
            main_z[:] += (float(sch.jitter_z_rms_rad) / math.sqrt(8.0)) * fluc[1:]

        # 3. Sudden step jump
        if t >= float(sch.step_time_s):
            dz_step = np.asarray(sch.step_z_rad, dtype=np.float64)
            if np.any(dz_step):
                _add_to_target(sch.step_target, dz_step)
            up_p += float(sch.step_power_delta)

        # 4. Sinusoidal mechanical vibration
        if sch.vibration_period_s > 0.0:
            phase = math.sin(2.0 * math.pi * t / float(sch.vibration_period_s))
            main_z[:] += np.asarray(sch.vibration_z_amp_rad, dtype=np.float64) * phase
            up_p += float(sch.vibration_power_amp) * phase

        up_p = max(0.05, up_p)
        return replace(
            s,
            upstream_power=up_p,
            upstream_z=tuple(float(v) for v in up_z),
            main_z=tuple(float(v) for v in main_z),
            rear_z=tuple(float(v) for v in rear_z),
            main_curvature_rad=main_curv,
            main_field_coma_rad=main_fcoma,
        )

    def _propagate_current(self, extra_defocus_probe_rad: float = 0.0) -> Propagation:
        state = self.current_path_state()
        p = self.current_params
        pm_hash = None if p.phase_map_uint8 is None else sha256(p.phase_map_uint8.tobytes()).hexdigest()
        key = (
            state,
            float(p.power_scale),
            float(p.lcvr_offset),
            float(p.field_curvature_rad),
            tuple(p.lateral_shift_um),
            tuple(float(v) for v in p.zernike_coeffs),
            sha256(np.asarray(p.weights, "<f4").tobytes()).hexdigest(),
            pm_hash,
            float(extra_defocus_probe_rad),
        )
        if key != self._last_cached_key or self._last_prop is None:
            self._last_prop = self.optics.propagate(
                p, state, extra_defocus_probe_rad=extra_defocus_probe_rad
            )
            self._last_cached_key = key
        return self._last_prop

    # ---------- Operator Configuration Methods ----------
    def set_base_state(self, **kwargs: Any) -> PathState:
        self.base_state = replace(self.base_state, **kwargs)
        self._last_cached_key = None
        return self.base_state

    def set_schedule(self, **kwargs: Any) -> DisturbanceSchedule:
        self.schedule = replace(self.schedule, **kwargs)
        self._last_cached_key = None
        return self.schedule

    def load_preset(self, preset_id: str, *, reset_params: bool = True) -> dict[str, Any]:
        if preset_id not in SCENARIO_PRESETS:
            raise ValueError(f"Unknown preset {preset_id!r}. Available: {list(SCENARIO_PRESETS)}")
        spec = SCENARIO_PRESETS[preset_id]
        self.base_state = spec["base_state"]
        self.schedule = replace(spec["schedule"])
        self.reset_clock()
        if reset_params:
            self.current_params = OpticalParams(
                weights=np.ones(self.profile.n_sites, dtype=np.float32)
            )
        return {"preset_id": preset_id, "name": spec["name"], "desc": spec["desc"]}

    # ---------- Public Hardware / Digital-Twin Port ----------
    def get_info(self) -> dict[str, Any]:
        """Protocol 1.0 handshake metadata (identical structure to real-rig adapter)."""
        p = self.profile
        return {
            "protocol_version": "1.0",
            "device_id": f"virtual_full_rig_{p.name}_seed{self.seed}",
            "array": p.name,
            "n_sites": p.n_sites,
            "grid_shape": list(p.grid_shape),
            "site_order": "row_major_top_left_to_bottom_right",
            "ccd_shape": list(p.ccd_shape),
            "slm_pupil_shape": [p.pupil_diameter_px, p.pupil_diameter_px],
            "ccd_max": 4095,
            "dark_bg": 50.0,
            "pixel_um": p.pixel_um,
            "site_pitch_um": round(p.site_pitch_um, 4),
            "field_width_um": round(p.field_width_um, 3),
            "supports_post_ccd": True,
            "supports_pre_ccd": True,
            "supports_scmos": True,
            "supports_spatial": True,
            "zernike_modes": [list(m) for m in ZERNIKE_MODES],
            "zernike_names_zh": list(ZERNIKE_NAMES_ZH),
            "param_bounds": {k: list(v) for k, v in DEFAULT_PARAM_BOUNDS.items()},
            "param_steps": dict(DEFAULT_PARAM_STEPS),
            "site_centers_px": self.profile.site_centers_px.tolist(),
            "site_coords_norm": self.profile.site_coords_norm.tolist(),
            "current_params": self.current_params.to_public_dict(),
        }

    def apply_params(
        self,
        params: OpticalParams | dict[str, Any],
        *,
        enforce_bounds: bool = True,
    ) -> dict[str, Any]:
        """Apply Laser Power + SLM parameters (advances physical clock by 0.03 s SLM settle)."""
        if isinstance(params, dict):
            cur = self.current_params.copy()
            if "power_scale" in params:
                cur.power_scale = float(params["power_scale"])
            if "lcvr_offset" in params:
                cur.lcvr_offset = float(params["lcvr_offset"])
            if "field_curvature_rad" in params:
                cur.field_curvature_rad = float(params["field_curvature_rad"])
            if "lateral_shift_um" in params:
                xy = params["lateral_shift_um"]
                cur.lateral_shift_um = (float(xy[0]), float(xy[1]))
            if "zernike_coeffs" in params:
                z = np.asarray(params["zernike_coeffs"], dtype=np.float32)
                if z.shape != (8,):
                    raise ValueError("zernike_coeffs must have 8 floats")
                cur.zernike_coeffs = z
            if "weights" in params:
                w = np.asarray(params["weights"], dtype=np.float32)
                if w.shape != (self.profile.n_sites,):
                    raise ValueError(f"weights must have length {self.profile.n_sites}")
                cur.weights = w
            if "phase_map_uint8" in params:
                pm = params["phase_map_uint8"]
                cur.phase_map_uint8 = None if pm is None else np.asarray(pm, dtype=np.uint8)
            next_p = cur
        else:
            next_p = params.copy()

        if enforce_bounds:
            lo_p, hi_p = DEFAULT_PARAM_BOUNDS["power_scale"]
            if not (lo_p <= next_p.power_scale <= hi_p):
                raise ValueError(f"power_scale {next_p.power_scale} outside [{lo_p}, {hi_p}]")
            lo_z, hi_z = DEFAULT_PARAM_BOUNDS["zernike_coeffs"]
            if np.any((next_p.zernike_coeffs < lo_z) | (next_p.zernike_coeffs > hi_z)):
                raise ValueError(f"zernike_coeffs outside [{lo_z}, {hi_z}]")
            lo_w, hi_w = DEFAULT_PARAM_BOUNDS["weights"]
            if np.any((next_p.weights < lo_w) | (next_p.weights > hi_w)):
                raise ValueError(f"weights outside [{lo_w}, {hi_w}]")
            lo_fc, hi_fc = DEFAULT_PARAM_BOUNDS["field_curvature_rad"]
            if not (lo_fc <= next_p.field_curvature_rad <= hi_fc):
                raise ValueError(f"field_curvature_rad outside [{lo_fc}, {hi_fc}]")

        self._advance_clock(DT_SLM_S)
        self.current_params = next_p
        self.slm_settled_t_s = self.t_s
        self.seq += 1
        self.counts["slm_updates"] += 1
        self._last_cached_key = None
        return {
            "ok": True,
            "seq": self.seq,
            "t_s": self.t_s,
            "slm_settled_t_s": self.slm_settled_t_s,
            "params": self.current_params.to_public_dict(),
        }

    def get_slm_phase_uint8(self, probe_rad: float = 0.0) -> NDArray[np.uint8]:
        """Return exact 8-bit grayscale SLM phase map (0..255)."""
        return self.optics.slm_phase_uint8(self.current_params, extra_defocus_probe_rad=probe_rad)

    def capture_ccd(
        self,
        camera: str = "post",
        *,
        probe_rad: float = 0.0,
        noise: bool = True,
        advance_clock: bool = True,
    ) -> CCDFrame:
        """Fast-loop CCD frame capture ('post' default or 'pre' optional)."""
        if camera not in ("post", "pre"):
            raise ValueError("camera must be 'post' or 'pre'")
        if abs(float(probe_rad)) > 0.5:
            raise ValueError("probe_rad must be within [-0.5, 0.5] rad")
        if advance_clock and probe_rad:
            self._advance_clock(DT_SLM_S)
        t_start = self.t_s
        if advance_clock:
            self._advance_clock(DT_CCD_S)
        t_end = self.t_s
        prop = self._propagate_current(extra_defocus_probe_rad=float(probe_rad))
        image, pd_val = prop.capture_ccd_image(camera, rng=self._rng, noise=noise)
        if advance_clock and probe_rad:
            self._advance_clock(DT_SLM_S)  # restore SLM from temporary defocus probe
        self.seq += 1
        self.counts[f"ccd_{camera}_calls"] += 1
        return CCDFrame(
            camera=camera,
            image=image,
            site_centers_px=self.profile.site_centers_px.copy(),
            site_coords_norm=self.profile.site_coords_norm.copy(),
            ref_intensity=4095.0,
            dark_bg=50.0,
            defocus_probe_rad=float(probe_rad),
            t_exp_start_s=t_start,
            t_exp_end_s=t_end,
            slm_settled_t_s=self.slm_settled_t_s,
            sensors={
                "power_pd": float(pd_val),
                "lcvr_v": float(self.current_params.lcvr_offset),
            },
        )

    def capture_scmos(
        self,
        n_shots: int = 20,
        *,
        defocus_probe_rad: float = 0.0,
        is_piggyback: bool = True,
        advance_clock: bool = True,
    ) -> SCMOSBatchFrame:
        """Slow-loop 780 nm atomic fluorescence sCMOS batch."""
        n = int(n_shots)
        if not (1 <= n <= 200):
            raise ValueError("n_shots must be in [1, 200]")
        t_start = self.t_s
        if advance_clock and not is_piggyback:
            self._advance_clock(0.25 * n)
        t_end = self.t_s
        prop = self._propagate_current()
        patches, counts, loading = self.optics.fluorescence.sample_batch(
            prop, n, self._rng, defocus_probe_rad=float(defocus_probe_rad)
        )
        mean_patch = patches.mean(axis=(0, 1), dtype=np.float32)
        self.seq += 1
        self.counts["scmos_batches"] += 1
        return SCMOSBatchFrame(
            site_patches=patches,
            site_counts=counts,
            loading_rate=loading,
            mean_patch=mean_patch,
            n_shots=n,
            defocus_probe_rad=float(defocus_probe_rad),
            is_piggyback=bool(is_piggyback),
            t_start_s=t_start,
            t_end_s=t_end,
            meta={
                "fluo_wavelength_nm": 780.0,
                "trap_wavelength_nm": 830.0,
                "psf_patch_size": float(self.optics.fluorescence.width),
                "pixel_pitch_um": float(self.optics.fluorescence.pixel_pitch_um),
            },
        )

    def run_ramsey(self, n_shots: int = 20, *, advance_clock: bool = True) -> RamseyResult:
        """Low-frequency atomic Ramsey measurement (advances clock by 20 s)."""
        n = int(n_shots)
        if not (1 <= n <= 5000):
            raise ValueError("n_shots must be in [1, 5000]")
        t_start = self.t_s
        if advance_clock:
            self._advance_clock(DT_RAMSEY_S)
        t_end = self.t_s
        prop = self._propagate_current()
        probs = ideal_ramsey_probabilities(
            prop.depths, prop.strehl, atom_source_scale=prop.state.atom_source_scale
        )
        scores = sample_ramsey_scores(probs, n, self._rng)
        k_worst = max(1, math.ceil(0.05 * len(scores)))
        worst5 = float(np.partition(scores, k_worst - 1)[:k_worst].mean())
        self.seq += 1
        self.counts["ramsey_calls"] += 1
        self.counts["atom_shots"] += n
        return RamseyResult(
            scores=scores,
            n_shots=n,
            mean_score=float(scores.mean()),
            worst5_score=worst5,
            t_start_s=t_start,
            t_end_s=t_end,
        )

    def get_telemetry(self) -> dict[str, Any]:
        """Slow-loop environmental & digital-twin telemetry (temperatures + vibration + state)."""
        sch = self.schedule
        dt_temp = float(sch.temp_rise_c_per_200s) * (self.t_s / 200.0)
        amb = float(sch.ambient_temp_c)
        vib_amp = float(np.linalg.norm(sch.vibration_z_amp_rad)) if sch.vibration_period_s > 0 else 0.0
        vib_rms_mg = round(0.12 + 4.5 * vib_amp + 2.5 * float(sch.jitter_z_rms_rad), 3)
        prop = self._propagate_current()
        return {
            "t_s": round(self.t_s, 3),
            "seq": self.seq,
            "seq_state_flag": self.seq_state_flag,
            "slm_settled_t_s": round(self.slm_settled_t_s, 3),
            "power_pd": round(float(prop.power_pd), 4),
            "temperature_c": {
                "slm_heatsink": round(amb + 2.4 + 0.9 * dt_temp, 2),
                "main_obj": round(amb + 0.8 + 1.0 * dt_temp, 2),
                "rear_obj": round(amb + 0.5 + 0.65 * dt_temp, 2),
                "table_air": round(amb + 0.15 * dt_temp, 2),
            },
            "vibration_rms_mg": vib_rms_mg,
            "counts": dict(self.counts),
        }

    def get_ground_truth(self) -> GroundTruthMetrics:
        """Private simulator ground-truth metrics at the real atom plane."""
        prop = self._propagate_current()
        state = prop.state
        wd = np.asarray(prop.well_depths, dtype=np.float64)
        st = np.asarray(prop.strehl, dtype=np.float64)
        xyz = np.asarray(prop.centers_um, dtype=np.float64)
        dxy = xyz[:, :2] - self.profile.target_xy_um
        xy_nm = 1000.0 * np.hypot(dxy[:, 0], dxy[:, 1])
        z_nm = 1000.0 * np.abs(xyz[:, 2])
        ramsey_ideal = ideal_ramsey_probabilities(
            np.asarray(prop.depths, dtype=np.float64),
            st,
            atom_source_scale=state.atom_source_scale,
        )
        k_worst = max(1, math.ceil(0.05 * len(wd)))
        st_worst5 = float(np.partition(st, k_worst - 1)[:k_worst].mean())
        ram_worst5 = float(np.partition(ramsey_ideal, k_worst - 1)[:k_worst].mean())
        valid = (wd >= 0.8) & (wd <= 1.2) & (st >= 0.8) & (xy_nm <= 80.0) & (z_nm <= 350.0)
        # Net residual global wavefront at atom plane (SLM zernike + upstream_z + main_z)
        net_z = (
            np.asarray(self.current_params.zernike_coeffs, dtype=np.float64)
            + np.asarray(state.upstream_z, dtype=np.float64)
            + np.asarray(state.main_z, dtype=np.float64)
        )
        wf_rms = float(np.linalg.norm(net_z))
        wd_mean = float(wd.mean())
        cv_pct = float(100.0 * wd.std() / max(wd_mean, 1e-12))
        return GroundTruthMetrics(
            t_s=self.t_s,
            well_depths=wd,
            strehl=st,
            centers_um=xyz,
            ramsey_ideal=ramsey_ideal,
            well_depth_mean=wd_mean,
            well_depth_rms_pct=float(100.0 * np.sqrt(np.mean((wd - 1.0) ** 2))),
            uniformity_cv_pct=cv_pct,
            strehl_mean=float(st.mean()),
            strehl_worst5=st_worst5,
            xy_rms_nm=float(np.sqrt(np.mean(xy_nm**2))),
            z_rms_nm=float(np.sqrt(np.mean(z_nm**2))),
            ramsey_mean_pct=float(100.0 * ramsey_ideal.mean()),
            ramsey_worst5_pct=float(100.0 * ram_worst5),
            valid_trap_pct=float(100.0 * valid.mean()),
            wavefront_rms_rad=wf_rms,
            boundary_count=int(np.sum(prop.well_at_boundary)),
        )

    def export_snapshot_zip_bytes(self) -> bytes:
        """Package current fast-loop + slow-loop + SLM + ground-truth snapshot into a ZIP."""
        post_ccd = self.capture_ccd("post", noise=True, advance_clock=False)
        pre_ccd = self.capture_ccd("pre", noise=True, advance_clock=False)
        scmos = self.capture_scmos(16, is_piggyback=True, advance_clock=False)
        slm_u8 = self.get_slm_phase_uint8()
        gt = self.get_ground_truth()
        tel = self.get_telemetry()

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            def _put_npy(name: str, arr: np.ndarray) -> str:
                b = io.BytesIO()
                np.save(b, arr)
                raw = b.getvalue()
                zf.writestr(name, raw)
                return sha256(raw).hexdigest()

            manifest = {
                "info": self.get_info(),
                "telemetry": tel,
                "path_state": self.current_path_state().to_dict(),
                "schedule": self.schedule.to_dict(),
                "ground_truth_summary": gt.to_summary_dict(),
                "files_sha256": {
                    "frames/post_ccd_uint16.npy": _put_npy("frames/post_ccd_uint16.npy", post_ccd.image),
                    "frames/pre_ccd_uint16.npy": _put_npy("frames/pre_ccd_uint16.npy", pre_ccd.image),
                    "frames/slm_phase_uint8.npy": _put_npy("frames/slm_phase_uint8.npy", slm_u8),
                    "frames/scmos_mean_patch_float32.npy": _put_npy("frames/scmos_mean_patch_float32.npy", scmos.mean_patch),
                    "frames/scmos_site_counts_float32.npy": _put_npy("frames/scmos_site_counts_float32.npy", scmos.site_counts),
                    "frames/scmos_loading_rate_float32.npy": _put_npy("frames/scmos_loading_rate_float32.npy", scmos.loading_rate),
                    "truth/well_depths.npy": _put_npy("truth/well_depths.npy", gt.well_depths),
                    "truth/strehl.npy": _put_npy("truth/strehl.npy", gt.strehl),
                    "truth/centers_um.npy": _put_npy("truth/centers_um.npy", gt.centers_um),
                },
            }
            zf.writestr("snapshot_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        return buf.getvalue()
