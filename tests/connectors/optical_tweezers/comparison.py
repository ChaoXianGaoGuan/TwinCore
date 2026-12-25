"""离线复算第 04 篇的两个仿真实验。只在独立进程载入随附的 v1 SDK。"""

from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import fmean, median
import sys

from connectors.optical_tweezers.algorithms import decode, predict
from connectors.optical_tweezers.catalog import CCD, POWER_COMMAND
from connectors.optical_tweezers.rig import Simulator


def _start(rig, scene, seed):
    # 演示固定用 42。仅在本次试验提供另一工厂，不更改演示默认值或 SDK。
    def factory(**options):
        return rig(**(options | {"seed": seed}))

    sim = Simulator(factory)
    sim.start(scene)
    return sim


def _static(rig):
    results = {}
    reference = None
    for scene in ("ideal_clean", "rear_lens_false_fault", "coma_4f_cancel_trap", "thermal_slow_drift"):
        sim = _start(rig, scene, 42)
        frame = sim.capture("fast_loop", 79.95, noise=False)
        samples = frame["samples"]
        assert frame["context"]["valid"] and math.isclose(sim.rig.t_s, 80)
        pixels = decode(samples["ot_ccd"]["value"], CCD, "H")
        if reference is None:
            reference = pixels
        truth = sim.rig.get_ground_truth()
        results[scene] = dict(
            changed_pixels=sum(a != b for a, b in zip(reference, pixels, strict=True)),
            power_pd=samples["ot_power_pd"]["value"],
            main_temp_k=samples["ot_main_temp"]["value"] + 273.15,
            power_scale=samples["ot_power_scale"]["value"],
            depth=truth.well_depth_mean, xy_rms_nm=truth.xy_rms_nm, cv_pct=truth.uniformity_cv_pct,
        )
    return results


def _verify(sim, context, scale, key):
    result = sim.apply("set_power", {"power_scale": scale}, key, context)["result"]
    measurement = result["verification"]
    assert result["applied"] and measurement["readback_matches"] and measurement["valid"]
    assert math.isclose(measurement["virtual_time_s"], 80.08)
    truth = sim.rig.get_ground_truth()
    return dict(scale=result["readback"]["power_scale"], pd=measurement["pd_after"],
                depth=truth.well_depth_mean, xy_rms_nm=truth.xy_rms_nm)


def _pair(rig, scene, seed):
    sim = _start(rig, scene, seed)
    for _ in range(4):
        sim.capture("fast_loop", 15.95)
    sim.capture("fluorescence")
    frame = sim.capture("fast_loop", 11.95)
    assert frame["context"]["valid"] and math.isclose(sim.rig.t_s, 80)
    samples = frame["samples"]
    pd = samples["ot_power_pd"]["value"]
    scale = samples["ot_power_scale"]["value"]
    command = predict(dict(model_id="optical_power", version="1.0",
                           inputs=dict(power_pd=pd, power_scale=scale, target_pd=1.0)))
    context = dict(session_id=frame["session_id"], capture_id=frame["capture_id"],
                   parameter_specs={"power_scale": POWER_COMMAND})
    # 从同一个随机数状态分支。对照也应用一次参数，保证两路同刻复测。
    keep = _verify(deepcopy(sim), context, scale, "keep")
    adjust = _verify(sim, context, command["outputs"]["suggested_power"], "adjust")
    return dict(seed=seed, pd_before=pd, keep=keep, adjust=adjust)


def _paired(rig, scene):
    rows = [_pair(rig, scene, seed) for seed in range(42, 58)]

    def error(row, branch):
        return abs(row[branch]["pd"] - 1)

    summary = {
        branch: dict(pd_mae=fmean(error(row, branch) for row in rows),
                     median_xy_rms_nm=median(row[branch]["xy_rms_nm"] for row in rows))
        for branch in ("keep", "adjust")
    }
    improved = sum(error(row, "adjust") < error(row, "keep") for row in rows)
    return dict(improved=improved, summary=summary, pairs=rows)


def main():
    if not __debug__:
        raise SystemExit("复验需要启用断言，请取消 -O。")
    root = Path(__file__).resolve().parents[3]
    sdk = root / "docs/integrations/optical-tweezers/v1/光镊虚拟仿真机_满血交付包_v1"
    if not (sdk / "tweezer_sim_core/rig.py").is_file():
        raise SystemExit(f"未找到仿真 SDK，检查 {sdk}")
    sys.path.insert(0, str(sdk))
    try:
        from tweezer_sim_core import VirtualTweezerRig
    except ModuleNotFoundError as exc:
        if exc.name not in ("numpy", "scipy"):
            raise
        raise SystemExit(f"当前环境缺少 {exc.name}。请使用安装了 NumPy 和 SciPy 的 Python 3.12。") from None

    scenes = ("thermal_slow_drift", "coma_4f_cancel_trap")
    static = _static(VirtualTweezerRig)
    paired = {scene: _paired(VirtualTweezerRig, scene) for scene in scenes}
    print(json.dumps(dict(static=static, paired=paired), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
