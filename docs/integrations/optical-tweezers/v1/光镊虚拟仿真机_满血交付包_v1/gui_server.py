"""Standalone local GUI & HTTP REST API server for the Full-Blooded Optical Tweezer Simulator.

Usage:
    python gui_server.py [--port 8765] [--array wide_64] [--no-browser]

Requires only Python 3.10+ stdlib, numpy, and scipy.
"""
from __future__ import annotations

import argparse
import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import socket
import threading
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

import numpy as np

from tweezer_sim_core import (
    PROFILES,
    SCENARIO_PRESETS,
    VirtualTweezerRig,
)

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web_ui"


def _find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, *range(preferred + 1, preferred + 50), 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return 0


class RigStateHolder:
    """Thread-safe holder for the live VirtualTweezerRig instance."""

    def __init__(self, array: str = "wide_64", seed: int = 42) -> None:
        self.lock = threading.RLock()
        self.rig = VirtualTweezerRig(array=array, seed=seed)
        self.active_preset = "ideal_clean"
        self.api_log: list[dict[str, object]] = []

    def log_api(self, method: str, path: str, status: int) -> None:
        self.api_log.append({
            "time": time.strftime("%H:%M:%S"),
            "method": method,
            "path": path,
            "status": status,
        })
        if len(self.api_log) > 30:
            self.api_log = self.api_log[-30:]

    def switch_array(self, array: str, seed: int = 42) -> None:
        if array not in PROFILES:
            raise ValueError(f"Unknown array {array!r}")
        self.rig = VirtualTweezerRig(array=array, seed=seed)
        self.active_preset = "ideal_clean"

    def full_state_payload(self) -> dict:
        r = self.rig
        gt = r.get_ground_truth()
        return {
            "active_preset": self.active_preset,
            "array": r.array,
            "seed": r.seed,
            "t_s": round(r.t_s, 3),
            "seq": r.seq,
            "params": r.current_params.to_public_dict(),
            "base_state": r.base_state.to_dict(),
            "effective_state": r.current_path_state().to_dict(),
            "schedule": r.schedule.to_dict(),
            "telemetry": r.get_telemetry(),
            "ground_truth": gt.to_summary_dict(),
            "site_well_depths": np.round(gt.well_depths, 4).tolist(),
            "site_strehl": np.round(gt.strehl, 4).tolist(),
            "site_xy_err_nm": np.round(
                1000.0 * np.hypot(
                    gt.centers_um[:, 0] - r.profile.target_xy_um[:, 0],
                    gt.centers_um[:, 1] - r.profile.target_xy_um[:, 1],
                ), 1
            ).tolist(),
            "site_z_err_nm": np.round(1000.0 * gt.centers_um[:, 2], 1).tolist(),
            "history": r.history[-120:],
            "api_log": self.api_log[-12:],
        }


def make_handler(holder: RigStateHolder):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # quiet console
            return

        def _send_bytes(self, body: bytes, content_type: str, status: int = 200,
                        filename: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, obj: dict, status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(raw, "application/json; charset=utf-8", status=status)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            if length > 32 << 20:
                raise ValueError("Request body too large (>32 MB)")
            data = self.rfile.read(length)
            return json.loads(data.decode("utf-8"))

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    html_bytes = (WEB_DIR / "index.html").read_bytes()
                    self._send_bytes(html_bytes, "text/html; charset=utf-8")
                    return
                if path == "/api/info":
                    with holder.lock:
                        info = holder.rig.get_info()
                        info["profiles"] = {
                            k: {"n_sites": p.n_sites, "grid_shape": list(p.grid_shape),
                                "ccd_shape": list(p.ccd_shape), "site_pitch_um": round(p.site_pitch_um, 3)}
                            for k, p in PROFILES.items()
                        }
                        info["presets"] = {
                            k: {"name": v["name"], "desc": v["desc"]}
                            for k, v in SCENARIO_PRESETS.items()
                        }
                        holder.log_api("GET", path, 200)
                    self._send_json(info)
                    return

                if path == "/api/state":
                    with holder.lock:
                        payload = holder.full_state_payload()
                    self._send_json(payload)
                    return

                if path == "/api/ccd":
                    cam = qs.get("camera", ["post"])[0]
                    probe = float(qs.get("probe_rad", ["0"])[0])
                    noise = qs.get("noise", ["1"])[0] not in ("0", "false", "False")
                    advance = qs.get("advance", ["0"])[0] in ("1", "true", "True")
                    fmt = qs.get("format", ["json"])[0]
                    with holder.lock:
                        frame = holder.rig.capture_ccd(
                            camera=cam, probe_rad=probe, noise=noise, advance_clock=advance
                        )
                        holder.log_api("GET", f"{path}?camera={cam}", 200)
                    if fmt == "npy":
                        buf = io.BytesIO()
                        np.save(buf, frame.image)
                        self._send_bytes(
                            buf.getvalue(), "application/octet-stream",
                            filename=f"{cam}_ccd_t{frame.t_exp_end_s:.2f}s.npy",
                        )
                        return
                    img_u16 = np.ascontiguousarray(frame.image, dtype="<u2")
                    self._send_json({
                        "camera": frame.camera,
                        "dtype": "uint16",
                        "shape": list(img_u16.shape),
                        "min": int(img_u16.min()),
                        "max": int(img_u16.max()),
                        "ref_intensity": frame.ref_intensity,
                        "dark_bg": frame.dark_bg,
                        "defocus_probe_rad": frame.defocus_probe_rad,
                        "t_exp_start_s": frame.t_exp_start_s,
                        "t_exp_end_s": frame.t_exp_end_s,
                        "slm_settled_t_s": frame.slm_settled_t_s,
                        "sensors": frame.sensors,
                        "image_b64": base64.b64encode(img_u16.tobytes()).decode("ascii"),
                    })
                    return

                if path == "/api/slm_phase":
                    probe = float(qs.get("probe_rad", ["0"])[0])
                    fmt = qs.get("format", ["json"])[0]
                    with holder.lock:
                        slm = holder.rig.get_slm_phase_uint8(probe_rad=probe)
                        t_s = holder.rig.t_s
                        holder.log_api("GET", path, 200)
                    if fmt == "npy":
                        buf = io.BytesIO()
                        np.save(buf, slm)
                        self._send_bytes(
                            buf.getvalue(), "application/octet-stream",
                            filename=f"slm_phase_uint8_t{t_s:.2f}s.npy",
                        )
                        return
                    slm_u8 = np.ascontiguousarray(slm, dtype=np.uint8)
                    self._send_json({
                        "dtype": "uint8",
                        "shape": list(slm_u8.shape),
                        "t_s": round(t_s, 3),
                        "image_b64": base64.b64encode(slm_u8.tobytes()).decode("ascii"),
                    })
                    return

                if path == "/api/export_snapshot":
                    with holder.lock:
                        raw_zip = holder.rig.export_snapshot_zip_bytes()
                        fname = f"tweezer_snapshot_{holder.rig.array}_t{holder.rig.t_s:.1f}s.zip"
                        holder.log_api("GET", path, 200)
                    self._send_bytes(raw_zip, "application/zip", filename=fname)
                    return

                self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                with holder.lock:
                    if path == "/api/apply_params":
                        if "phase_map_b64" in body and body["phase_map_b64"]:
                            raw = base64.b64decode(body["phase_map_b64"])
                            d = holder.rig.profile.pupil_diameter_px
                            body["phase_map_uint8"] = np.frombuffer(raw, dtype=np.uint8).reshape(d, d)
                        res = holder.rig.apply_params(body)
                        holder.log_api("POST", path, 200)
                        self._send_json({"result": res, "state": holder.full_state_payload()})
                        return

                    if path == "/api/set_disturbance":
                        if "base_state" in body and isinstance(body["base_state"], dict):
                            holder.rig.set_base_state(**body["base_state"])
                        if "schedule" in body and isinstance(body["schedule"], dict):
                            holder.rig.set_schedule(**body["schedule"])
                        holder.active_preset = "custom"
                        holder.log_api("POST", path, 200)
                        self._send_json({"ok": True, "state": holder.full_state_payload()})
                        return

                    if path == "/api/load_preset":
                        if "array" in body and body["array"] != holder.rig.array:
                            holder.switch_array(str(body["array"]), int(body.get("seed", holder.rig.seed)))
                        preset_id = str(body.get("preset_id", "ideal_clean"))
                        meta = holder.rig.load_preset(preset_id, reset_params=bool(body.get("reset_params", True)))
                        holder.active_preset = preset_id
                        holder.log_api("POST", path, 200)
                        self._send_json({"preset": meta, "state": holder.full_state_payload()})
                        return

                    if path == "/api/step_time":
                        dt_s = float(body.get("dt_s", 10.0))
                        point = holder.rig.advance_time(dt_s)
                        holder.log_api("POST", path, 200)
                        self._send_json({"point": point, "state": holder.full_state_payload()})
                        return

                    if path == "/api/capture_scmos":
                        n_shots = int(body.get("n_shots", 16))
                        probe = float(body.get("defocus_probe_rad", 0.0))
                        piggy = bool(body.get("is_piggyback", True))
                        adv = bool(body.get("advance_clock", False))
                        batch = holder.rig.capture_scmos(
                            n_shots=n_shots, defocus_probe_rad=probe,
                            is_piggyback=piggy, advance_clock=adv,
                        )
                        patch = np.ascontiguousarray(batch.mean_patch, dtype="<f4")
                        holder.log_api("POST", path, 200)
                        self._send_json({
                            "n_shots": batch.n_shots,
                            "defocus_probe_rad": batch.defocus_probe_rad,
                            "is_piggyback": batch.is_piggyback,
                            "t_start_s": batch.t_start_s,
                            "t_end_s": batch.t_end_s,
                            "loading_mean": round(float(batch.loading_rate.mean()), 4),
                            "loading_rate": np.round(batch.loading_rate, 4).tolist(),
                            "site_counts_mean": np.round(batch.site_counts.mean(axis=0), 2).tolist(),
                            "mean_patch_shape": list(patch.shape),
                            "mean_patch_min": float(patch.min()),
                            "mean_patch_max": float(patch.max()),
                            "mean_patch_b64": base64.b64encode(patch.tobytes()).decode("ascii"),
                            "state": holder.full_state_payload(),
                        })
                        return

                    if path == "/api/run_ramsey":
                        n_shots = int(body.get("n_shots", 20))
                        adv = bool(body.get("advance_clock", True))
                        res = holder.rig.run_ramsey(n_shots=n_shots, advance_clock=adv)
                        holder.log_api("POST", path, 200)
                        self._send_json({
                            "n_shots": res.n_shots,
                            "mean_score_pct": round(100.0 * res.mean_score, 2),
                            "worst5_score_pct": round(100.0 * res.worst5_score, 2),
                            "scores": np.round(res.scores, 4).tolist(),
                            "t_start_s": res.t_start_s,
                            "t_end_s": res.t_end_s,
                            "state": holder.full_state_payload(),
                        })
                        return

                    if path == "/api/reset":
                        if body.get("reset_clock", True):
                            holder.rig.reset_clock()
                        if body.get("reset_params", True):
                            holder.rig.apply_params({
                                "power_scale": 1.0,
                                "lcvr_offset": 0.0,
                                "field_curvature_rad": 0.0,
                                "lateral_shift_um": [0.0, 0.0],
                                "zernike_coeffs": [0.0] * 8,
                                "weights": [1.0] * holder.rig.profile.n_sites,
                                "phase_map_uint8": None,
                            })
                            holder.rig.reset_clock()
                        holder.log_api("POST", path, 200)
                        self._send_json({"ok": True, "state": holder.full_state_payload()})
                        return

                    self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="满血独立版光镊虚拟仿真机图形界面与本地 API 服务")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，占用时自动顺延）")
    parser.add_argument("--array", type=str, default="wide_64", choices=list(PROFILES), help="初始阵列规模")
    parser.add_argument("--seed", type=int, default=42, help="全息随机种子")
    parser.add_argument("--no-browser", action="store_true", help="仅启动服务，不自动弹浏览器")
    args = parser.parse_args()

    port = _find_free_port(args.port)
    holder = RigStateHolder(array=args.array, seed=args.seed)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(holder))
    url = f"http://127.0.0.1:{port}/"
    print("============================================================")
    print("  光镊阵列满血版虚拟仿真机 已启动！")
    print(f"  图形操作界面 : {url}")
    print(f"  HTTP API 根址: {url}api/")
    print("  按 Ctrl+C 即可安全退出。")
    print("============================================================", flush=True)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭虚拟仿真机服务...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
