"""独立光镊训练交接示例。推理只用标准库，不导入工作台或仿真 SDK。"""

from hashlib import sha256
import json
import math

MODEL_ID = "optical_depth_estimator"
FEATURES = ("power_pd", "temperature_K", "power_scale")
OUTPUT = "estimated_mean_depth"


def model_version(parameters):
    payload = json.dumps(parameters, sort_keys=True, allow_nan=False).encode()
    return "v1-" + sha256(payload).hexdigest()[:16]


def predict(model, request):
    """输入为三个有明确顺序的标量。训练标签、场景信息和请求上下文均不参与计算。"""
    if (not isinstance(request, dict) or request.get("model_id") != MODEL_ID
            or model["model_id"] != MODEL_ID or request.get("version") != model["version"]
            or model["version"] != model_version(model["parameters"])):
        raise ValueError("模型或版本不匹配")
    inputs = request.get("inputs")
    if (not isinstance(inputs, dict) or set(inputs) != set(FEATURES)
            or any(type(n) not in (int, float) or not math.isfinite(n) for n in inputs.values())):
        raise ValueError("需要 power_pd、temperature_K、power_scale 三个有限数字")
    p = model["parameters"]
    x = [(inputs[key] - p["mean"][i]) / p["scale"][i] for i, key in enumerate(FEATURES)]
    h = [math.tanh(p["bias"][j] + sum(x[i] * p["weights"][i][j] for i in range(3))) for j in range(4)]
    y = p["offset"] + sum(h[j] * p["output"][j] for j in range(4))
    estimate = p["target_mean"] + p["target_scale"] * y
    if not math.isfinite(estimate):
        raise ValueError("估计结果无效")
    return {"outputs": {OUTPUT: estimate}}
