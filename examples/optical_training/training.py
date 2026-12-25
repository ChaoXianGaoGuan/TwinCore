"""离线训练。仅使用 TwinCore 导出的 ZIP，通过 NumPy 拟合一个含 4 个隐藏单元的回归网络。"""

import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile

from . import FEATURES, MODEL_ID, OUTPUT, model_version, predict

LABEL = "mean_depth_label"
UNITS = dict(power_pd="1", temperature_K="K", power_scale="1", mean_depth_label="1")
SOURCES = {
    "power_pd": ("ot_power_pd", "instrument", "1"),
    "temperature_K": ("ot_main_temp", "instrument", "℃"),
    "power_scale": ("ot_power_scale", "readback", "1"),
    LABEL: ("ot_mean_depth", "truth", "1"),
}


def _check_sources(manifest):
    """手工预览只实现一种特征图，两个无量纲输入互换也必须拒绝。"""
    steps = {item["id"]: item for item in manifest["pipeline"]["nodes"]}
    tables = [item for item in steps.values() if item["op"] == "dataset"]
    options = manifest["options"]
    if len(tables) != 1 or options.get("step_s") or options.get("fill") != "none":
        raise ValueError("示例仅支持快帧原始时间的训练表，不支持重采样或沿用值")

    def upstream(node, port):
        ref = node["inputs"][port]
        if ref["port"] != "value":
            raise ValueError("训练输入须使用测点或换算节点的默认输出")
        return steps[ref["node"]]

    signals = {}
    for name, (key, origin, unit) in SOURCES.items():
        source = upstream(tables[0], name)
        if name == "temperature_K":
            if source["op"] != "convert" or source["params"].get("unit") != "K":
                raise ValueError("主镜温度必须从摄氏度显式转换为 K")
            source = upstream(source, "x")
        params = source["params"]
        binding = manifest["trace"]["bindings"]["signals"][key]
        if (source["op"] != "signal" or params.get("node_id") != key
                or params.get("capture_kind") != "fast_loop" or params.get("aggregation", "last") != "last"
                or params.get("role", "feature") != ("label" if name == LABEL else "feature")
                or binding["source_id"] != "optics" or binding["origin"] != origin
                or binding["data_spec"]["unit"] != unit):
            raise ValueError(f"训练列 {name} 的测点来源或处理方式与预览图不一致，应来自 {key}")
        signals[source["id"]] = params
    # 旧版流程尚无同批开关，下面仍须核验每行的实际采集依据。
    if any("same_capture" in p for p in signals.values()) and not all(
            p.get("same_capture") is True for p in signals.values()):
        raise ValueError("训练列和预览图都必须使用同批快帧")
    return signals


def _check_frames(lineage, rows, signals):
    lines = lineage.splitlines()
    if len(lines) != len(rows):
        raise ValueError("采集依据与训练数据行数不一致")
    for index, (raw, row) in enumerate(zip(lines, rows), start=1):
        record = json.loads(raw)
        refs = [record["inputs"][key] for key in signals]
        frame = refs[0]["capture_id"]
        if (record["timestamp"] != row[0] or not frame or any(
                ref["capture_id"] != frame or ref["kind"] != "fast_loop"
                or ref["source_id"] != "optics" or ref["quality"] != "good" for ref in refs)):
            raise ValueError(f"训练数据第 {index} 行缺少同批快帧依据")


def read_dataset(path):
    """只核对训练表、清单和逐行依据，无需读入图像。"""
    with ZipFile(path) as bundle:
        for name, mib in (("manifest.json", 4), ("data.csv", 4), ("lineage.jsonl", 16)):
            if bundle.namelist().count(name) != 1 or bundle.getinfo(name).file_size > mib * 1024 * 1024:
                raise ValueError(f"示例要求唯一且不超过 {mib} MiB 的 {name}")
        manifest = json.loads(bundle.read("manifest.json"))
        data = bundle.read("data.csv")
        lineage = bundle.read("lineage.jsonl")
    if (manifest["schema_version"] != 1 or manifest["pipeline"]["id"] != "optical_dataset"
            or manifest["files"]["data.csv"] != sha256(data).hexdigest()
            or manifest["files"].get("lineage.jsonl") != sha256(lineage).hexdigest()):
        raise ValueError("请使用完整的光镊训练数据集 v1 ZIP")
    if (manifest["labels"] != [LABEL] or LABEL in manifest["features"]
            or not set(FEATURES).issubset(manifest["features"])):
        raise ValueError("训练标签与特征声明不匹配")
    for name, unit in UNITS.items():
        spec = manifest["field_specs"][name]
        if spec["dtype"] != "float64" or spec["shape"] != [] or spec["unit"] != unit:
            raise ValueError(f"请核对 {name} 的标量类型和单位")
    try:
        signals = _check_sources(manifest)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("训练包缺少可复核的特征来源或连线") from exc
    table = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if table.fieldnames != manifest["columns"] or len(set(table.fieldnames)) != len(table.fieldnames):
        raise ValueError("CSV 列名与清单不一致")
    rows = [[float(row[key]) for key in ("timestamp", *FEATURES, LABEL)] for row in table]
    if len(rows) < 3 or len(rows) != manifest["row_count"]:
        raise ValueError("示例至少需要 3 条完整记录，并且行数应与清单一致")
    try:
        _check_frames(lineage, rows, signals)
    except (KeyError, TypeError) as exc:
        raise ValueError("训练包缺少逐行采集依据") from exc
    return manifest, rows


def fit(rows):
    import numpy as np

    data = np.asarray(rows, dtype=np.float64)
    if not np.isfinite(data).all() or not (np.diff(data[:, 0]) > 0).all():
        raise ValueError("请使用时间严格递增且无缺失的有限数值样本")
    # 留出末行复核接口。归一化参数、权重、偏置全部只由更早的记录拟合。
    x, y = data[:-1, 1:4], data[:-1, 4]
    mean, scale = x.mean(axis=0), x.std(axis=0)
    constant = scale < 1e-12
    scale[constant] = 1
    x = (x - mean) / scale
    target_mean, target_scale = float(y.mean()), float(y.std()) or 1.0
    y = (y - target_mean) / target_scale
    rng = np.random.default_rng(42)
    w = rng.normal(0, 0.25, (3, 4))
    # 初始热漂样本的倍率恒为 1，不能从它学到功率倍率变化的效果。
    w[constant] = 0
    x[:, constant] = 0
    b, v, c = np.zeros(4), rng.normal(0, 0.25, 4), 0.0
    for _ in range(400):
        h = np.tanh(x @ w + b)
        dy = (h @ v + c - y) / len(y)
        dh = dy[:, None] * v * (1 - h**2)
        w -= 0.04 * (x.T @ dh)
        b -= 0.04 * dh.sum(axis=0)
        v -= 0.04 * (h.T @ dy)
        c -= 0.04 * dy.sum()
    return dict(mean=mean.tolist(), scale=scale.tolist(), target_mean=target_mean, target_scale=target_scale,
                weights=w.tolist(), bias=b.tolist(), output=v.tolist(), offset=float(c))


def preview(model):
    """用当前快环批次试算，保持连接器测点的实际单位，不使用任何仿真标签。"""
    def link(node, port="value"):
        return dict(node=node, port=port)

    nodes = [dict(id=key, op="signal", params=dict(node_id="ot_" + key, capture_kind="fast_loop", same_capture=True),
                  x=30, y=40 + 135 * i) for i, key in enumerate(("power_pd", "main_temp", "power_scale"))]
    nodes.extend([
        dict(id="kelvin", op="convert", params=dict(unit="K"), inputs=dict(x=link("main_temp")), x=265, y=175),
        dict(id="estimate", op="model", params=dict(model_id=MODEL_ID, version=model["version"]),
             inputs=dict(power_pd=link("power_pd"), temperature_K=link("kelvin"), power_scale=link("power_scale")),
             x=500, y=130),
        dict(id="result", op="preview", inputs=dict(x=link("estimate", OUTPUT)), x=740, y=130),
    ])
    pipeline = dict(id="optical_estimate_preview", version=0, name="光镊 · 外部网络估计", nodes=nodes)
    return dict(pipeline=pipeline, options=dict(mode="live", session_id=None, capture_id=None))


def train(path, destination, port):
    manifest, rows = read_dataset(path)
    parameters = fit(rows)
    version = model_version(parameters)
    model = dict(model_id=MODEL_ID, version=version, parameters=parameters, port=port)
    inputs = dict(zip(FEATURES, rows[-1][1:4], strict=True))
    request = dict(model_id=MODEL_ID, version=version, inputs=inputs, context={"test": True})
    response = predict(model, request)
    check = dict(dataset_id=manifest["dataset_id"], csv_sha256=manifest["files"]["data.csv"],
                 train_rows=len(rows) - 1, held_out_timestamp=rows[-1][0],
                 held_out_label=rows[-1][-1], estimated=response["outputs"][OUTPUT])
    registration = dict(
        id=MODEL_ID, version=version, name="光镊 · 平均相对阱深估计",
        description="外部训练交接示例，仅用于检查数据流。不得用于设备操作。",
        endpoint=f"http://127.0.0.1:{port}/predict", timeout_s=5,
        inputs={key: dict(dtype="float64", shape=[], unit=UNITS[key]) for key in FEATURES},
        outputs={OUTPUT: dict(dtype="float64", shape=[], unit="1", semantic="relative_depth_estimate")},
    )
    artifacts = dict(model=model, registration=registration, request=request, response=response,
                     check=check, preview=preview(model))
    out = Path(destination)
    out.mkdir(parents=True, exist_ok=False)
    for name, obj in artifacts.items():
        (out / f"{name}.json").write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False),
                                          encoding="utf-8")
    return check
