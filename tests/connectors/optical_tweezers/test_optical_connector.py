"""隔离的光镊算法与设备适配器测试，不依赖任何运行中的服务。"""

import base64
import math
import struct
import time
from unittest.mock import Mock

import pytest

from connectors.algorithms.client import infer
from connectors.optical_tweezers.algorithms import definitions, predict
from connectors.optical_tweezers.catalog import CHANNELS, PARAMETERS, POWER_COMMAND, RATIO, SOURCE, catalog
from connectors.optical_tweezers.flows import flows
from connectors.optical_tweezers.rig import MAX_ACTIONS, Simulator
from connectors.optical_tweezers.worker import MissingSDK, algorithm_service, instrument
from twin_app.domain.flow_graph import compile_plan
from twin_app.domain.pipeline import Algorithm, Pipeline
from twin_app.domain.signals import DataSpec, SignalConfig


def wire(dtype, shape, raw):
    return dict(dtype=dtype, shape=shape, data_b64=base64.b64encode(raw).decode())


def power_request(**kwargs):
    inputs = dict(power_pd=0.95, power_scale=1.0, target_pd=1.0)
    return dict(model_id="optical_power", version="1.0", inputs=inputs | kwargs)


def test_model_and_pipeline_definitions_support_only_label_use_of_truth():
    empty = dict(nodes=[], groups=[], template={"entity_types": []}, model_id="test", structure_revision=0)
    plan = catalog(empty)
    signals = {row["node"]["node_id"]: SignalConfig(**row["signal"])
               for row in plan["entries"] if "signal" in row}
    algorithms = {(a["id"], a["version"]): Algorithm(**a) for a in definitions(9000)}
    assert len(signals) == len(CHANNELS)
    assert signals["ot_loading"].origin == "truth"
    assert signals["ot_ramsey"].origin == "calibration"
    assert signals["ot_brightness"].source_id == "pipeline"
    assert signals["ot_power_scale"].source_id == SOURCE
    for flow in flows():
        graph = compile_plan(Pipeline(**flow), dict(signals=signals), algorithms)
        if flow["id"] == "optical_dataset":
            assert graph.labels == {"mean_depth"}
        else:
            assert all(item.origin != "truth" for item in graph.sources.values())
        if graph.action:
            assert graph.params[graph.action.id].mode == "review"
    with pytest.raises(ValueError):
        catalog(empty | {"nodes": [1]})


@pytest.mark.parametrize("transform", ["direct", "window", "formula", "convert", "write"])
def test_estimate_cannot_be_relabelled_as_a_power_command(transform):
    operations = {op: {key: DataSpec(**spec) for key, spec in fields.items()}
                  for op, fields in PARAMETERS.items()}
    estimate = dict(RATIO, semantic="relative_depth_estimate")
    signals = {"measured": SignalConfig(value_type="number", source_id="lab", data_spec=RATIO),
               "stored": SignalConfig(value_type="number", source_id="pipeline", data_spec=RATIO)}
    algorithm = Algorithm(id="estimate", version="1", name="估计", endpoint="http://127.0.0.1:19023/predict",
                          inputs={"x": RATIO}, outputs={"y": estimate})
    nodes = [dict(id="source", op="signal", params=dict(node_id="measured")),
             dict(id="model", op="model", params=dict(model_id="estimate", version="1"),
                  inputs={"x": {"node": "source"}})]
    ref = {"node": "model", "port": "y"}
    if transform == "write":
        nodes = [dict(id="saved", op="signal", params=dict(node_id="stored"))]
        ref = {"node": "saved"}
    elif transform != "direct":
        config = {"window": dict(method="mean", size=1), "formula": dict(expression="x", unit="1"),
                  "convert": dict(unit="1")}
        nodes.append(dict(id="converted", op=transform, params=config[transform], inputs={"x": ref}))
        ref = {"node": "converted"}
    nodes.append(dict(id="action", op="action", inputs=dict(power_scale=ref), params=dict(operation="set_power")))
    flow = Pipeline(id="test", name="错误操作建议", nodes=nodes)
    with pytest.raises(ValueError, match="power_scale"):
        compile_plan(flow, dict(signals=signals), {("estimate", "1"): algorithm}, operations=operations)


@pytest.mark.parametrize("bad", [0, -1, True, float("nan"), float("inf"), "1"])
def test_model_rejects_invalid_inputs_and_undeclared_ports(bad):
    with pytest.raises(ValueError):
        predict(power_request(power_pd=bad))
    with pytest.raises(ValueError):
        predict(power_request(ground_truth=0.7))


def test_independent_model_server_validates_response_and_does_not_accept_actions():
    with algorithm_service() as port:
        endpoint = definitions(port)[0]["endpoint"]
        assert infer(endpoint, power_request(), 2)["outputs"]["suggested_power"] == 1.052632
        with pytest.raises(ValueError, match="HTTP 422"):
            infer(endpoint, power_request(extra=1), 2)
        with pytest.raises(ValueError, match="HTTP 404"):
            infer(endpoint.replace("predict", "apply"), power_request(), 2)


def test_camera_coordinates_are_col_row_and_measurements_follow_reference_order():
    # 非对称靶点能发现 [row,col] 与 (x,y) 的颠倒，以及展平次序错误。
    center = [(17 + col * 56, 35 + row * 56) for row in range(8) for col in range(8)]
    raw = bytearray(struct.pack("<H", 50) * (512 * 512))
    for i, (col, row) in enumerate(center):
        struct.pack_into("<H", raw, ((row + 2) * 512 + col + 1) * 2, 150 + i)
    coords = b"".join(struct.pack("<ff", *xy) for xy in center)
    request = dict(model_id="optical_spots", version="1.0",
                   inputs=dict(ccd=wire("uint16", [512, 512], raw), targets=wire("float32", [64, 2], coords)))
    response = predict(request)["outputs"]
    values = struct.unpack("<64f", base64.b64decode(response["brightness"]["data_b64"]))
    assert values == tuple(range(100, 164))
    xy = base64.b64decode(response["centers"]["data_b64"])
    assert list(struct.iter_unpack("<ff", xy)) == [(x + 1, y + 2) for x, y in center]
    request["inputs"]["ccd"]["shape"] = [512, 256]
    with pytest.raises(ValueError):
        predict(request)


def test_uncertain_readback_does_not_release_the_same_operation_for_retry():
    device = Mock(seq_state_flag="idle_no_atom")
    device.get_info.return_value = dict(current_params=dict(power_scale=1.0))
    rig = Simulator(None)
    rig.rig = device
    rig.session_id = "s"
    rig.action_count = MAX_ACTIONS
    rig.latest_fast = dict(capture_id="c", taken=time.monotonic(), pd=0.97)
    context = dict(session_id="s", capture_id="c", parameter_specs=dict(power_scale=POWER_COMMAND))
    request = ("set_power", {"power_scale": 1.03}, "request", context)
    with pytest.raises(ValueError, match="上限"):
        rig.apply(*request)
    rig.action_count = 0
    device.seq_state_flag = "experiment"
    with pytest.raises(ValueError, match="空档"):
        rig.apply(*request)
    device.seq_state_flag = "idle_no_atom"
    rig.latest_fast["taken"] -= 301
    with pytest.raises(ValueError, match="5 分钟"):
        rig.apply(*request)
    device.apply_params.assert_not_called()
    rig.latest_fast["taken"] = time.monotonic()
    device.get_info.side_effect = [dict(current_params=dict(power_scale=1.0)), ValueError("回读不可用")]
    for _ in range(2):
        with pytest.raises(RuntimeError, match="未知"):
            rig.apply(*request)
    device.apply_params.assert_called_once()
    assert rig.latest_fast is None


def test_invalid_verification_preserves_confirmed_parameter_application():
    rig = Simulator(None)
    rig.rig = Mock(seq_state_flag="idle_no_atom", t_s=42)
    rig.rig.get_info.side_effect = [dict(current_params=dict(power_scale=v)) for v in (1.0, 1.03)]
    rig.session_id, rig.action_count = "s", 0
    rig.latest_fast = dict(capture_id="c", taken=time.monotonic(), pd=0.97)
    rig.capture = Mock(return_value=dict(capture_id="v", context=dict(valid=False),
                                         samples=dict(ot_power_pd=dict(value=1.01))))
    context = dict(session_id="s", capture_id="c", parameter_specs=dict(power_scale=POWER_COMMAND))
    request = ("set_power", {"power_scale": 1.03}, "request", context)
    reply = rig.apply(*request)["result"]
    assert reply["applied"] and reply["verification"]["readback_matches"]
    assert reply["verification"]["valid"] is False
    assert rig.apply(*request) == {"result": reply}
    rig.rig.apply_params.assert_called_once()


def test_sdk_power_and_slm_are_isolated_bounded_and_consume_one_current_frame():
    try:
        with instrument() as call:
            call("start", preset="thermal_slow_drift")
            fast = call("capture", kind="fast_loop", advance_s=79.95)
            context = dict(session_id=fast["session_id"], capture_id=fast["capture_id"],
                           parameter_specs={"power_scale": POWER_COMMAND})
            assert fast["context"]["valid"] and fast["context"]["virtual_end_s"] == 80
            assert "source_at" not in fast["samples"]["ot_ccd"]
            assert fast["started_at"] > 1_000_000_000
            for bad in (1.3, False, -2):
                with pytest.raises(ValueError):
                    call("apply", operation="set_power", parameters={"power_scale": bad},
                         request_id="bad", context=context)
            for bad in ({}, {"power_scale": RATIO}, {"power_scale": dict(POWER_COMMAND, unit="K")},
                        {"power_scale": dict(POWER_COMMAND, shape=[1])},
                        {"power_scale": dict(RATIO, semantic="relative_depth_estimate")}):
                with pytest.raises(ValueError):
                    call("apply", operation="set_power", parameters={"power_scale": 1.03},
                         request_id="wrong_unit", context=dict(context, parameter_specs=bad))
            pd = fast["samples"]["ot_power_pd"]["value"]
            scale = predict(power_request(power_pd=pd))["outputs"]["suggested_power"]
            params = dict(operation="set_power", parameters=dict(power_scale=scale), request_id="a", context=context)
            applied = call("apply", **params)
            assert applied["capture"]["kind"] == "verification"
            assert applied["capture"]["context"]["verification_of"] == "a"
            assert math.isclose(applied["result"]["readback"]["power_scale"], scale)
            assert abs(applied["result"]["verification"]["pd_after"] - 1) < abs(pd - 1)
            assert call("apply", **params) == {"result": applied["result"]}
            with pytest.raises(ValueError):
                call("apply", **(params | dict(request_id="b")))
            with pytest.raises(ValueError):
                call("apply", **(params | dict(parameters={"power_scale": 1.0})))
            assert call("status")["action_count"] == 1

            other = call("capture", kind="fast_loop")
            slm_context = dict(context, capture_id=other["capture_id"],
                               parameter_specs=PARAMETERS["apply_slm"])
            request = dict(operation="apply_slm", request_id="slm", context=slm_context)
            weights = wire("float32", [64], struct.pack("<64f", *([1.02] * 64)))
            for bad in (0.06, -4, float("nan")):
                bad_z = wire("float32", [8], struct.pack("<8f", *([bad] * 8)))
                with pytest.raises(ValueError):
                    call("apply", **request, parameters=dict(zernike_coeffs=bad_z, weights=weights))
            assert call("status")["action_count"] == 1
            z = wire("float32", [8], struct.pack("<8f", *([0.03] * 8)))
            result = call("apply", **request, parameters=dict(zernike_coeffs=z, weights=weights))
            assert result["result"]["verification"]["readback_matches"]
            assert result["capture"]["samples"]["ot_weights"]["value"] == weights

            latest = call("capture", kind="fast_loop")
            call("start", preset="ideal_clean")
            with pytest.raises(ValueError):
                call("apply", **(params | dict(request_id="new_session",
                                               context=dict(context, capture_id=latest["capture_id"]))))
    except MissingSDK as exc:
        pytest.skip(str(exc))
