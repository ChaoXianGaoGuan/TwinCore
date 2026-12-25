"""Example 2: Digital-Twin HTTP Client pulling fast/slow loop streams from gui_server.py.

Start the simulator first:
    python gui_server.py --port 8765
Then run this script in another terminal:
    python examples/demo_digital_twin_client.py --url http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import base64
import json
from urllib.request import Request, urlopen

import numpy as np


def _get_json(url: str) -> dict:
    with urlopen(url, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_json(url: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="数字孪生 HTTP 对接拉流演示")
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="仿真机 HTTP 根地址")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    # 1. Handshake
    info = _get_json(f"{base}/api/info")
    print(f"[握手成功] {info['device_id']} | 格点数={info['n_sites']} | CCD={info['ccd_shape']}")

    # 2. Load preset
    _post_json(f"{base}/api/load_preset", {"preset_id": "thermal_slow_drift", "array": "wide_64"})

    # 3. Simulated fast/slow loop digital-twin polling (3 cycles)
    for step in range(1, 4):
        _post_json(f"{base}/api/step_time", {"dt_s": 20.0})
        ccd = _get_json(f"{base}/api/ccd?camera=post&probe_rad=0&noise=1")
        img = np.frombuffer(base64.b64decode(ccd["image_b64"]), dtype="<u2").reshape(ccd["shape"])
        slm = _get_json(f"{base}/api/slm_phase")
        slm_u8 = np.frombuffer(base64.b64decode(slm["image_b64"]), dtype=np.uint8).reshape(slm["shape"])
        st = _get_json(f"{base}/api/state")
        gt = st["ground_truth"]
        tel = st["telemetry"]
        print(
            f"[第 {step} 轮 t={st['t_s']:5.1f}s] 快环 PostCCD max={img.max()} PD={ccd['sensors']['power_pd']:.4f} "
            f"| SLM={slm_u8.shape} | 主镜温度={tel['temperature_c']['main_obj']}℃ "
            f"| 真实有效阱={gt['valid_trap_pct']}% Z={gt['z_rms_nm']}nm"
        )

    # 4. Trigger slow-loop sCMOS & apply one sample control update
    scmos = _post_json(f"{base}/api/capture_scmos", {"n_shots": 16, "is_piggyback": True})
    print(f"[慢环 sCMOS] 平均装载率={100*scmos['loading_mean']:.1f}% | 峰值光子={scmos['mean_patch_max']:.2f}")

    _post_json(f"{base}/api/apply_params", {
        "power_scale": 1.03,
        "zernike_coeffs": [-0.10, 0.0, 0.05, 0.0, -0.05, 0.0, 0.0, 0.0],
    })
    print("[调控下发完成] 已通过 HTTP POST 更新激光功率与 SLM 参数！")


if __name__ == "__main__":
    main()
