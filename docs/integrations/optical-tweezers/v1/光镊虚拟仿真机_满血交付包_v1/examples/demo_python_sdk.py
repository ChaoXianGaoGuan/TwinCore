"""Example 1: Direct in-process Python SDK usage of the standalone Full-Blooded Simulator."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tweezer_sim_core import PathState, VirtualTweezerRig


def main() -> None:
    # 1. Create a wide-FoV 8x8 virtual rig
    rig = VirtualTweezerRig(array="wide_64", seed=42)
    info = rig.get_info()
    print(f"设备: {info['device_id']} | 阵列: {info['grid_shape']} | CCD: {info['ccd_shape']}")

    # 2. Load thermal slow-drift preset and advance clock by 80 seconds
    preset = rig.load_preset("thermal_slow_drift")
    print(f"已加载预设: {preset['name']}")
    rig.advance_time(80.0)

    # 3. Capture fast-loop Post-CCD & Pre-CCD + SLM 8-bit grayscale map
    post_frame = rig.capture_ccd(camera="post", probe_rad=0.0, noise=True)
    pre_frame = rig.capture_ccd(camera="pre", probe_rad=0.0, noise=True)
    slm_u8 = rig.get_slm_phase_uint8()
    print(
        f"快环采集 | 后置CCD: {post_frame.image.shape} max={post_frame.image.max()} "
        f"| 前置CCD max={pre_frame.image.max()} | 功率PD={post_frame.sensors['power_pd']:.4f} "
        f"| SLM灰度图: {slm_u8.shape} {slm_u8.dtype}"
    )

    # 4. Capture slow-loop 780 nm sCMOS fluorescence & environmental telemetry
    scmos = rig.capture_scmos(n_shots=16, is_piggyback=True)
    tel = rig.get_telemetry()
    gt_before = rig.get_ground_truth().to_summary_dict()
    print(
        f"慢环与真值(补偿前) | 装载率={100*scmos.loading_rate.mean():.1f}% "
        f"| 主镜温度={tel['temperature_c']['main_obj']}℃ "
        f"| 有效光阱={gt_before['valid_trap_pct']}% | Z偏移={gt_before['z_rms_nm']} nm"
    )

    # 5. Apply counter-compensation to Laser Power + SLM Zernike
    eff = rig.current_path_state()
    rig.apply_params({
        "power_scale": min(1.3, 1.0 / eff.upstream_power),
        "zernike_coeffs": [-v for v in eff.main_z],
        "field_curvature_rad": -eff.main_curvature_rad,
    })
    gt_after = rig.get_ground_truth().to_summary_dict()
    ramsey = rig.run_ramsey(n_shots=20)
    print(
        f"补偿后真值 | 有效光阱={gt_after['valid_trap_pct']}% "
        f"| Z偏移={gt_after['z_rms_nm']} nm | Ramsey实测均值={100*ramsey.mean_score:.1f}%"
    )

    # 6. Demonstrate 4f symmetric coma cancellation trap
    rig.set_base_state(orient="symmetric_4f", main_z=(0, 0, 0, 0, 0.45, 0, 0, 0), rear_z=(0, 0, 0, 0, 0.45, 0, 0, 0))
    rig.reset_clock()
    print("4f 对称彗差盲区演示完毕（可调用 capture_ccd 与 get_ground_truth 对照）。")


if __name__ == "__main__":
    main()
