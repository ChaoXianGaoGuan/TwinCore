"""光镊仿真台与通用测点的对应关系。仅在演示脚本新建的空工作台中安装。"""

SOURCE = "optics"
MONITOR = "optical_monitor"
TELEMETRY = ("power_pd", "power_scale", "stage", "main_temp", "rear_temp", "ambient_temp", "slm_temp", "vibration")
PROFILE = "wide_64"
SHOTS = 16


def spec(dtype="float64", shape=(), unit="1", semantic="", dimensions=()):
    result = dict(dtype=dtype, shape=list(shape), unit=unit)
    if semantic:
        result["semantic"] = semantic
    if dimensions:
        result["dimensions"] = list(dimensions)
    return result


RATIO = spec()
TEMP = spec(unit="℃")
CCD = spec("uint16", (512, 512), "count", "image", ("row", "col"))
PHASE = spec("uint8", (128, 128), "code", "image", ("row", "col"))
CENTERS = spec("float32", (64, 2), "px", "coordinates", ("site", "xy"))
BRIGHTNESS = spec("float32", (64,), "count", "vector", ("site",))
WEIGHTS = spec("float32", (64,), dimensions=("site",))
ZERNIKE = spec("float32", (8,), "rad", "vector", ("coefficient",))
# 回读、估计与允许提交的量可能具有相同形状和单位。执行端只接受明确的操作参数。
POWER_COMMAND = spec(semantic="power_scale_command")
PARAMETERS = {
    "set_power": {"power_scale": POWER_COMMAND},
    "apply_slm": {"weights": dict(WEIGHTS, semantic="slm_weights_command"),
                  "zernike_coeffs": dict(ZERNIKE, semantic="slm_zernike_command")},
}
COUNTS = spec("float32", (SHOTS, 64), "count", dimensions=("shot", "site"))
PATCHES = spec("float32", (SHOTS, 64, 16, 16), "count", dimensions=("shot", "site", "row", "col"))

DEVICES = {
    "pd": "功率计与激光器",
    "post": "后置 CCD",
    "slm": "SLM 空间光调制器",
    "bench": "光学平台",
    "scmos": "荧光相机",
    "array": "8×8 光镊阵列",
    "truth": "仿真评分与标签",
}

# 统一前缀让预置流程能引用稳定 ID。模拟器内部状态只准作为独立标签。
CHANNELS = {
    "power_pd": ("pd", "随帧 PD 读数", RATIO, "instrument"),
    "power_scale": ("pd", "功率倍率回读", RATIO, "readback"),
    "ccd": ("post", "后置光斑原图", CCD, "instrument"),
    "targets": ("post", "参考格点坐标", CENTERS, "calibration"),
    "frame_valid": ("post", "曝光稳定", spec("bool", unit=""), "statistic"),
    "phase": ("slm", "当前相位灰度图", PHASE, "readback"),
    "weights": ("slm", "逐阱权重回读", WEIGHTS, "readback"),
    "zernike": ("slm", "像差系数回读", ZERNIKE, "readback"),
    "stage": ("bench", "实验阶段", spec("string", unit=""), "readback"),
    "main_temp": ("bench", "主物镜温度", TEMP, "instrument"),
    "rear_temp": ("bench", "后收集镜温度", TEMP, "instrument"),
    "ambient_temp": ("bench", "环境温度", TEMP, "instrument"),
    "slm_temp": ("bench", "SLM 温度", TEMP, "instrument"),
    "vibration": ("bench", "振动 RMS", spec(unit="mg"), "instrument"),
    "patches": ("scmos", "逐发荧光图块", PATCHES, "instrument"),
    "counts": ("scmos", "逐发荧光计数", COUNTS, "statistic"),
    "ramsey": ("array", "逐阱 Ramsey 抽样得分", WEIGHTS, "calibration"),
    "ramsey_mean": ("array", "Ramsey 抽样均值", RATIO, "calibration"),
    "mean_depth": ("truth", "平均相对阱深（仿真标签）", RATIO, "truth"),
    "depths": ("truth", "逐阱相对阱深（仿真标签）", spec("float64", (64,), dimensions=("site",)), "truth"),
    "valid_pct": ("truth", "有效光阱占比（仿真评分）", spec(unit="%"), "truth"),
    "loading": ("truth", "模拟占据统计（仿真标签）", WEIGHTS, "truth"),
    "suggested": ("pd", "建议功率倍率", POWER_COMMAND, "estimate"),
    "centers": ("array", "光斑中心（相机平面）", CENTERS, "estimate"),
    "brightness": ("array", "逐光斑积分亮度", BRIGHTNESS, "estimate"),
}


def catalog(snapshot, *, monitor=False):
    """只为新演示库创建目录。没有通过重用节点或跨来源覆盖旧模型的路径。"""
    if snapshot["nodes"] or snapshot["groups"] or snapshot["template"]["entity_types"]:
        raise ValueError("光镊示例只在新建空库中初始化")
    source = MONITOR if monitor else SOURCE
    channels = {k: CHANNELS[k] for k in TELEMETRY} if monitor else CHANNELS
    devices = {value[0] for value in channels.values()}
    groups = [dict(group_id="ot_demo", name="光镊 · 只读遥测" if monitor else "光镊稳控 · 虚拟实验台")]
    entries, relations = [], []
    for device, name in DEVICES.items():
        if device not in devices:
            continue
        group = "og_" + device
        groups.append(dict(group_id=group, name=name, parent_group_id="ot_demo"))
        entries.append(dict(node=dict(node_id="od_" + device, type_id="ot_device", name=name, group_id=group)))
    for key, (parent, name, data_spec, origin) in channels.items():
        node_id = "ot_" + key
        if monitor and key == "power_pd":
            name = "遥测 PD 读数"
        value_type = ("array" if data_spec["shape"] else
                      {"bool": "boolean", "string": "string"}.get(data_spec["dtype"], "number"))
        signal = dict(source_id="pipeline" if origin == "estimate" else source, value_type=value_type,
                      unit=data_spec["unit"], data_spec=data_spec, origin=origin)
        entries.append(dict(node=dict(node_id=node_id, type_id="ot_signal", name=name, group_id="og_" + parent),
                            signal=signal))
        relations.append(dict(relation_id="om_" + key, relation_type_id="measurement",
                              source_id=node_id, target_id="od_" + parent))
    return dict(
        model_id=snapshot["model_id"], revision=snapshot["structure_revision"], groups=groups,
        entity_types=[dict(type_id="ot_device", name="仿真实验对象"),
                      dict(type_id="ot_signal", name="光镊测点", capabilities={"timeseries_signal": "required"})],
        entries=entries, relations=relations,
    )
