"""光镊 HTTP v1 旁听。只读本机仿真机的一次遥测，默认仅打印预览。"""

import argparse
import json
import math
import re
import time
from uuid import uuid4

import httpx

from .catalog import CHANNELS, MONITOR, PROFILE, TELEMETRY, catalog


def _local(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口必须是 1 至 65535 的整数")
    return f"http://127.0.0.1:{port}"


def _read(client, path):
    # 不发送 Cookie、凭据，不允许重定向。返回值中混有真值，必须经白名单重新组织。
    request = httpx.Request("GET", client.base_url.join(path), headers={"Accept-Encoding": "identity"})
    response = client.send(request, stream=True)
    try:
        response.raise_for_status()
        content = bytearray()
        for block in response.iter_bytes():
            if len(block) + len(content) > 4 * 1024 * 1024:
                raise ValueError("仿真机遥测响应过大")
            content.extend(block)
        return json.loads(content)
    finally:
        response.close()


def _number(n):
    if type(n) not in (int, float) or not math.isfinite(n):
        raise ValueError("仿真机遥测值需要有限数字")
    return n


def observe(port=8765, *, transport=None):
    with httpx.Client(base_url=_local(port), transport=transport, timeout=3, trust_env=False) as client:
        info = _read(client, "/api/info")
        if (info["protocol_version"] != "1.0" or info["array"] != PROFILE or info["grid_shape"] != [8, 8]
                or not re.fullmatch(rf"virtual_full_rig_{PROFILE}_seed[0-9]+", info["device_id"])):
            raise ValueError("旁听只支持光镊仿真机 HTTP v1 的 wide_64 配置")
        started = time.time()
        state = _read(client, "/api/state")
        ended = time.time()
    telemetry = state["telemetry"]
    seq, t_s = state["seq"], _number(state["t_s"])
    if (type(state["seed"]) is not int or info["device_id"] != f"virtual_full_rig_{PROFILE}_seed{state['seed']}"
            or state["array"] != PROFILE or type(seq) is not int or seq < 0 or telemetry["seq"] != seq
            or t_s < 0 or _number(telemetry["t_s"]) != t_s):
        raise ValueError("仿真机信息和状态不匹配，已放弃此次旁听")
    temp = telemetry["temperature_c"]
    stage = telemetry["seq_state_flag"]
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,48}", stage):
        raise ValueError("仿真机实验阶段无效")
    values = dict(power_pd=_number(telemetry["power_pd"]), power_scale=_number(state["params"]["power_scale"]),
                  main_temp=_number(temp["main_obj"]), rear_temp=_number(temp["rear_obj"]),
                  slm_temp=_number(temp["slm_heatsink"]), ambient_temp=_number(temp["table_air"]),
                  vibration=_number(telemetry["vibration_rms_mg"]), stage=stage)
    # state.seq 在多次旁听时可能相同，不将其当作观测 ID，也不将 t_s 当作 Unix 秒。
    key = "monitor_" + uuid4().hex
    return dict(capture_id=key, source_id=MONITOR, kind="telemetry", started_at=started, ended_at=ended,
                context=dict(valid=True, virtual_time_s=t_s, device_id=info["device_id"], seq=seq, array=PROFILE,
                             export_timing=dict(clock_id="virtual_seconds", end_s=t_s, sequence=seq, valid=True)),
                expected=["ot_" + k for k in TELEMETRY],
                samples={"ot_" + k: dict(value=values[k], observation_id=key, collected_at=ended, quality="good")
                         for k in TELEMETRY})


def archive(workbench, capture):
    """仅接受空工作台，或已安装相同只读目录的工作台。拒绝残缺、混用或跨来源写入。"""
    tree = workbench.get("/api/tree").raise_for_status().json()
    if not tree["nodes"]:
        workbench.post("/api/model/batch", json=catalog(tree, monitor=True)).raise_for_status()
    path = f"/api/sources/{MONITOR}"
    targets = workbench.get(path + "/targets", params={"include_specs": True}).raise_for_status().json()
    expected = {"ot_" + key for key in TELEMETRY}
    specs = targets.get("specifications", {})
    if (targets["model_id"] != tree["model_id"] or capture["source_id"] != MONITOR
            or set(targets["signals"]) != expected or set(capture["samples"]) != expected or set(specs) != expected):
        raise ValueError("目标工作台缺少完整的光镊只读目录，请使用空工作台")
    for key in TELEMETRY:
        _, _, spec, origin = CHANNELS[key]
        config = specs["ot_" + key]
        desired = {"semantic": None, "dimensions": [], **spec}
        if (config["origin"] != origin or config["unit"] != spec["unit"]
                or config["data_spec"] != desired):
            raise ValueError(f"光镊只读测点 ot_{key} 的规格、单位或出处不一致，已放弃归档")
    record = workbench.post("/api/captures", json=capture).raise_for_status().json()
    workbench.put(path + "/status", json={"error": None}).raise_for_status()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="上游仿真机 HTTP v1 端口")
    parser.add_argument("--apply", action="store_true", help="将本次遥测归档至指定的本地工作台")
    parser.add_argument("--workbench-port", type=int)
    args = parser.parse_args()
    if args.apply != (args.workbench_port is not None) or args.port == args.workbench_port:
        parser.error("归档必须同时指定 --apply 和 --workbench-port，且工作台和仿真机端口必须不同")
    try:
        destination = _local(args.workbench_port) if args.apply else None
        record = observe(args.port)
        if destination:
            with httpx.Client(base_url=destination, timeout=5, trust_env=False) as client:
                record = archive(client, record)
        print(json.dumps(record, ensure_ascii=False, indent=2))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        parser.error(f"旁听或归档失败，{exc}")


if __name__ == "__main__":
    main()
