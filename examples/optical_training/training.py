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


def read_dataset(path):
    """只读两个指定成员，核对数据集契约，避免误把标签或图像文件名当成特征。"""
    with ZipFile(path) as bundle:
        for name in ("manifest.json", "data.csv"):
            if bundle.namelist().count(name) != 1 or bundle.getinfo(name).file_size > 4 * 1024 * 1024:
                raise ValueError(f"示例要求唯一且不超过 4 MiB 的 {name}")
        manifest = json.loads(bundle.read("manifest.json"))
        data = bundle.read("data.csv")
    if (manifest["schema_version"] != 1 or manifest["pipeline"]["id"] != "optical_dataset"
            or manifest["files"]["data.csv"] != sha256(data).hexdigest()):
        raise ValueError("请使用完整的光镊训练数据集 v1 ZIP")
    if (manifest["labels"] != [LABEL] or LABEL in manifest["features"]
            or not set(FEATURES).issubset(manifest["features"])):
        raise ValueError("训练标签与特征声明不匹配")
    for name, unit in UNITS.items():
        spec = manifest["field_specs"][name]
        if spec["dtype"] != "float64" or spec["shape"] != [] or spec["unit"] != unit:
            raise ValueError(f"请核对 {name} 的标量类型和单位")
    table = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if table.fieldnames != manifest["columns"] or len(set(table.fieldnames)) != len(table.fieldnames):
        raise ValueError("CSV 列名与清单不一致")
    rows = [[float(row[key]) for key in ("timestamp", *FEATURES, LABEL)] for row in table]
    if len(rows) < 3 or len(rows) != manifest["row_count"]:
        raise ValueError("示例至少需要 3 条完整记录，并且行数应与清单一致")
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

    nodes = [dict(id=key, op="signal", params=dict(node_id="ot_" + key, capture_kind="fast_loop"),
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
