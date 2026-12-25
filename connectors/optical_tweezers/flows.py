"""三条演示流程都走普通的保存、发布和执行接口，画布可直接编辑副本。"""

from .catalog import SOURCE


def _step(key, op, title, col, row, links=None, **params):
    inputs = {}
    for port, value in (links or {}).items():
        node, _, source_port = value.partition(".")
        inputs[port] = dict(node=node, port=source_port or "value")
    return dict(id=key, op=op, name=title, x=40 + col * 242, y=32 + row * 132, params=params, inputs=inputs)


def _signal(key, name, row, *, role="feature"):
    return _step(key, "signal", name, 0, row, node_id="ot_" + key, capture_kind="fast_loop",
                 same_capture=True, role=role)


def flows():
    trigger = dict(kind="capture", source_id=SOURCE, capture_kind="fast_loop")
    columns = ["power_pd", "temperature_K", "power_scale", "ccd", "mean_depth_label"]
    dataset = dict(
        id="optical_dataset", name="光镊 · 训练数据集", version=0,
        description="选择主物镜热慢漂会话并按历史运行。每个快环批次对应一行，保留原始 CCD 和独立仿真标签。",
        nodes=[
            _signal("power_pd", "随帧 PD", 0),
            _signal("main_temp", "主镜温度", 1),
            _step("kelvin", "convert", "摄氏度转 K", 1, 1.4, {"x": "main_temp"}, unit="K"),
            _signal("power_scale", "功率倍率回读", 2),
            _signal("ccd", "后置 CCD", 3),
            _signal("mean_depth", "平均阱深 · 标签", 4, role="label"),
            _step("training", "dataset", "训练集与原图", 3, 1.5,
                  dict(power_pd="power_pd", temperature_K="kelvin", power_scale="power_scale",
                       ccd="ccd", mean_depth_label="mean_depth"),
                  name="光镊阵列 · 图像与相对阱深", columns=columns),
        ],
    )
    analysis = dict(
        id="optical_analysis", name="光镊 · 逐光斑分析", version=0, trigger=trigger,
        description="依据格点参考坐标提取后置 CCD 的 64 个积分亮度和质心。光斑亮度不能直接代表阱深。",
        nodes=[
            _signal("ccd", "后置 CCD", 0),
            _signal("targets", "参考格点坐标", 1),
            _step("extract", "model", "逐光斑特征", 1, 0.5, dict(ccd="ccd", targets="targets"),
                  model_id="optical_spots", version="1.0"),
            _step("write_brightness", "write", "积分亮度", 2, 0, {"x": "extract.brightness"},
                  node_id="ot_brightness"),
            _step("write_centers", "write", "光斑中心", 2, 1, {"x": "extract.centers"},
                  node_id="ot_centers"),
            _step("mean", "stats", "平均亮度", 2, 2, {"x": "extract.brightness"}, method="mean"),
        ],
    )
    control = dict(
        id="optical_control", name="光镊 · PD 功率稳控", version=0, trigger=trigger,
        description="按随帧功率估算倍率，记录建议。仅可人工确认最新快环建议，执行对象为本示例的独立仿真机。",
        nodes=[
            _signal("power_pd", "随帧 PD", 0),
            _signal("power_scale", "功率倍率回读", 1),
            _step("target", "constant", "目标 PD 读数", 0, 2, value=1.0, unit="1"),
            _step("power", "model", "PD 功率建议", 1, 0.8,
                  dict(power_pd="power_pd", power_scale="power_scale", target_pd="target"),
                  model_id="optical_power", version="1.0"),
            _signal("frame_valid", "曝光稳定", 3),
            _step("save", "write", "记录倍率建议", 2, 0.5, {"x": "power.suggested_power"},
                  node_id="ot_suggested"),
            _step("apply", "action", "仿真调节 · 待确认", 2, 2,
                  dict(power_scale="power.suggested_power", allow="frame_valid"),
                  operation="set_power", mode="review"),
        ],
    )
    return [dataset, analysis, control]
