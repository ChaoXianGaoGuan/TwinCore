"""Standalone self-test suite verifying physics fidelity, zero external imports,
continuous clock, 8-bit SLM phase override, ZIP export, and live HTTP REST API.
"""
from __future__ import annotations

import base64
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import threading
from urllib.request import Request, urlopen
import zipfile

import numpy as np

# Strictly isolate sys.path: keep Python stdlib & site-packages, exclude parent repo roots!
ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = ROOT.parents[1]
_BLOCKED = {_REPO_ROOT.resolve(), (_REPO_ROOT / "simulator").resolve()}
sys.path = [str(ROOT)] + [p for p in sys.path if p and Path(p).resolve() not in _BLOCKED]

from gui_server import RigStateHolder, _find_free_port, make_handler
from tweezer_sim_core import (
    DisturbanceSchedule,
    OpticalParams,
    PathState,
    SCENARIO_PRESETS,
    VirtualTweezerRig,
)


def test_4f_coma_cancellation_and_rotation_physics() -> None:
    """Verify real coherent FFT physics: 4f symmetric coma cancels on post-CCD, 180 deg doubles,
    and 90 deg rotation cancels cosine astigmatism."""
    rig = VirtualTweezerRig(array="compact_64", seed=42)
    clean_ccd = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)

    # Symmetric 4f equal main + rear horizontal coma (+0.45 rad): post-CCD nearly unchanged, atoms degraded!
    rig.set_base_state(
        orient="symmetric_4f",
        main_z=(0, 0, 0, 0, 0.45, 0, 0, 0),
        rear_z=(0, 0, 0, 0, 0.45, 0, 0, 0),
    )
    sym_ccd = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)
    sym_diff = np.linalg.norm(sym_ccd - clean_ccd) / np.linalg.norm(clean_ccd)
    sym_gt = rig.get_ground_truth()
    assert sym_diff < 1e-3, f"Expected 4f symmetric coma cancel on post-CCD, got diff={sym_diff}"
    assert sym_gt.strehl_mean < 0.90, f"Atom plane should degrade under 0.45 rad coma, got {sym_gt.strehl_mean}"

    # 180 deg asymmetric equal main + rear coma: post-CCD sees strong doubling!
    rig.set_base_state(orient="same_sign_asymmetric")
    asym_ccd = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)
    asym_diff = np.linalg.norm(asym_ccd - clean_ccd) / np.linalg.norm(clean_ccd)
    assert asym_diff > 0.20, f"Expected 180 deg coma amplification on post-CCD, got diff={asym_diff}"

    # 90 deg rotated rear lens: cosine astigmatism (2,2) flips sign and cancels on post-CCD!
    rig.set_base_state(
        orient="rotated",
        rotation_deg=90.0,
        main_z=(0, 0, 0.40, 0, 0, 0, 0, 0),
        rear_z=(0, 0, 0.40, 0, 0, 0, 0, 0),
    )
    rot90_ccd = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)
    rot90_diff = np.linalg.norm(rot90_ccd - clean_ccd) / np.linalg.norm(clean_ccd)
    assert rot90_diff < 1e-3, f"Expected 90 deg astigmatism cancellation, got diff={rot90_diff}"


def test_na_clipping_spatial_aberrations_and_slm_override() -> None:
    """Verify NA=0.75 clips outer annulus, spatial curvature hurts corners, and direct 8-bit SLM map works."""
    rig = VirtualTweezerRig(array="wide_64", seed=42)
    rig.set_base_state(na_ratio=0.75, outer_rad=0.0)
    base_na75 = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)
    rig.set_base_state(na_ratio=0.75, outer_rad=2.5)
    clip_na75 = rig.capture_ccd("post", noise=False, advance_clock=False).image.astype(float)
    clip_diff = np.linalg.norm(clip_na75 - base_na75) / np.linalg.norm(base_na75)
    clip_gt = rig.get_ground_truth()
    assert clip_diff < 1e-3, f"Outer annulus beyond 0.75 NA must be invisible at na_ratio=0.75, got {clip_diff}"
    assert clip_gt.well_depth_mean < 0.90, f"Atom plane must suffer under outer_rad=2.5, got {clip_gt.well_depth_mean}"

    # Field curvature hurts wide_64 corners, and SLM field_curvature_rad compensates it!
    rig.set_base_state(na_ratio=1.0, outer_rad=0.0, main_curvature_rad=0.80)
    gt_curved = rig.get_ground_truth()
    rig.apply_params({"field_curvature_rad": -0.80})
    gt_fixed = rig.get_ground_truth()
    assert gt_fixed.strehl_worst5 > gt_curved.strehl_worst5 + 0.08

    # Direct 8-bit SLM grayscale phase map round-trip
    rig.apply_params({"field_curvature_rad": 0.0})
    slm_u8 = rig.get_slm_phase_uint8()
    assert slm_u8.dtype == np.uint8 and slm_u8.shape == (128, 128)
    img_formula = rig.capture_ccd("pre", noise=False, advance_clock=False).image
    rig.apply_params({"phase_map_uint8": slm_u8})
    img_direct = rig.capture_ccd("pre", noise=False, advance_clock=False).image
    assert np.array_equal(img_formula, img_direct), "Direct 8-bit SLM phase override should match formula output"


def test_continuous_clock_scmos_ramsey_presets_and_zip_export() -> None:
    """Verify all 8 presets, continuous clock progression, sCMOS, Ramsey, and snapshot ZIP."""
    rig = VirtualTweezerRig(array="wide_64", seed=42)
    for preset_id in SCENARIO_PRESETS:
        rig.load_preset(preset_id)
        gt = rig.get_ground_truth()
        assert np.isfinite(gt.well_depth_mean) and np.isfinite(gt.z_rms_nm)

    rig.load_preset("fast_jitter_vibration")
    t0 = rig.t_s
    f1 = rig.capture_ccd("post", probe_rad=0.35, noise=True, advance_clock=True)
    assert abs((rig.t_s - t0) - 0.11) < 1e-6  # 0.03 probe + 0.05 ccd + 0.03 restore
    assert f1.image.dtype == np.uint16 and f1.image.shape == (512, 512)

    scmos = rig.capture_scmos(n_shots=8, is_piggyback=True)
    assert scmos.site_patches.shape == (8, 64, 16, 16)
    assert scmos.loading_rate.shape == (64,)

    t_before_ram = rig.t_s
    ram = rig.run_ramsey(n_shots=20, advance_clock=True)
    assert abs((rig.t_s - t_before_ram) - 20.0) < 1e-6
    assert ram.scores.shape == (64,) and 0.0 <= ram.mean_score <= 1.0

    # ZIP snapshot export
    raw_zip = rig.export_snapshot_zip_bytes()
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        names = set(zf.namelist())
        assert "snapshot_manifest.json" in names
        assert "frames/post_ccd_uint16.npy" in names
        assert "frames/slm_phase_uint8.npy" in names
        arr = np.load(io.BytesIO(zf.read("frames/post_ccd_uint16.npy")))
        assert arr.dtype == np.uint16 and arr.shape == (512, 512)


def test_live_http_api_roundtrip() -> None:
    """Spin up gui_server on an ephemeral port and verify every REST endpoint end-to-end."""
    port = _find_free_port(18765)
    holder = RigStateHolder(array="compact_64", seed=42)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(holder))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urlopen(f"{base}/", timeout=10) as r:
            html = r.read().decode("utf-8")
            assert "光镊阵列满血版虚拟仿真机" in html
        with urlopen(f"{base}/api/info", timeout=10) as r:
            info = json.loads(r.read().decode("utf-8"))
            assert info["n_sites"] == 64 and len(info["presets"]) == 8
        with urlopen(f"{base}/api/ccd?camera=post&format=npy", timeout=10) as r:
            arr = np.load(io.BytesIO(r.read()))
            assert arr.dtype == np.uint16 and arr.shape == (256, 256)
        with urlopen(f"{base}/api/slm_phase?format=json", timeout=10) as r:
            slm = json.loads(r.read().decode("utf-8"))
            raw = base64.b64decode(slm["image_b64"])
            assert len(raw) == 128 * 128
        req = Request(
            f"{base}/api/apply_params",
            data=json.dumps({"power_scale": 1.05, "zernike_coeffs": [-0.1, 0, 0, 0, 0, 0, 0, 0]}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=10) as r:
            resp = json.loads(r.read().decode("utf-8"))
            assert abs(resp["state"]["params"]["power_scale"] - 1.05) < 1e-6
        with urlopen(f"{base}/api/export_snapshot", timeout=10) as r:
            zf = zipfile.ZipFile(io.BytesIO(r.read()))
            assert "snapshot_manifest.json" in zf.namelist()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    for fn in (
        test_4f_coma_cancellation_and_rotation_physics,
        test_na_clipping_spatial_aberrations_and_slm_override,
        test_continuous_clock_scmos_ramsey_presets_and_zip_export,
        test_live_http_api_roundtrip,
    ):
        fn()
        print(f"PASS: {fn.__name__}")
    print("ALL STANDALONE SIMULATOR TESTS PASSED!")
