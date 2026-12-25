"""独立的 Python 示例算法服务，仅监听本机。只读取请求内的观测，无法访问仿真器状态。"""

from array import array
from base64 import b64decode, b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import sys

from .catalog import BRIGHTNESS, CCD, CENTERS, POWER_COMMAND, RATIO


def definitions(port):
    common = dict(version="1.0", timeout_s=5, endpoint=f"http://127.0.0.1:{port}/predict")
    return [
        dict(**common, id="optical_power", name="光镊 · PD 功率建议",
             description="用随帧功率和当前倍率估算所需倍率，仅验证虚拟设备联调。不能估计原子处阱深。",
             inputs=dict(power_pd=RATIO, power_scale=RATIO, target_pd=RATIO),
             outputs=dict(suggested_power=POWER_COMMAND)),
        dict(**common, id="optical_spots", name="光镊 · 逐光斑特征",
             description="按参考格点坐标计算 15×15 区域的背景扣除积分和光斑质心。结果属于 CCD 成像平面。",
             inputs=dict(ccd=CCD, targets=CENTERS),
             outputs=dict(brightness=BRIGHTNESS, centers=CENTERS)),
    ]


def decode(value, spec, typecode):
    if (not isinstance(value, dict) or set(value) != {"dtype", "shape", "data_b64"}
            or value["dtype"] != spec["dtype"] or value["shape"] != spec["shape"]
            or any(type(n) is not int for n in value["shape"]) or not isinstance(value["data_b64"], str)):
        raise ValueError("数组类型与尺寸不符合模型定义")
    raw = b64decode(value["data_b64"], validate=True)
    result = array(typecode)
    if len(raw) != math.prod(spec["shape"]) * result.itemsize:
        raise ValueError("数组内容长度与形状不符")
    result.frombytes(raw)
    if sys.byteorder != "little":
        result.byteswap()
    if typecode == "f" and not all(map(math.isfinite, result)):
        raise ValueError("数组中存在非有限值")
    return result


def _floats(values, spec):
    data = array("f", values)
    if sys.byteorder != "little":
        data.byteswap()
    return dict(dtype="float32", shape=spec["shape"], data_b64=b64encode(data.tobytes()).decode("ascii"))


def _spots(inputs):
    image = decode(inputs["ccd"], CCD, "H")
    targets = decode(inputs["targets"], CENTERS, "f")
    centers, brightness = [], []
    height, width = CCD["shape"]
    # 仿真机给出 (col, row) 像素中心，原图按 [row, col] 访问。
    for i in range(0, len(targets), 2):
        x, y = round(targets[i]), round(targets[i + 1])
        if not (7 <= x < width - 7 and 7 <= y < height - 7):
            raise ValueError("参考格点超出有效图像区域")
        total = sx = sy = 0
        for row in range(y - 7, y + 8):
            for col in range(x - 7, x + 8):
                intensity = max(0, image[row * width + col] - 50)
                total += intensity
                sx += col * intensity
                sy += row * intensity
        if not total:
            raise ValueError("格点无有效光强，无法定位质心")
        centers.extend((sx / total, sy / total))
        brightness.append(total)
    return dict(brightness=_floats(brightness, BRIGHTNESS), centers=_floats(centers, CENTERS))


def predict(request):
    if not isinstance(request, dict) or request.get("version") != "1.0":
        raise ValueError("算法版本不匹配")
    model = request.get("model_id")
    inputs = request.get("inputs")
    if not isinstance(inputs, dict):
        raise ValueError("缺少输入")
    if model == "optical_power" and set(inputs) == {"power_pd", "power_scale", "target_pd"}:
        if any(type(v) not in (float, int) or not math.isfinite(v) or not 0 < v < 10
               for v in inputs.values()):
            raise ValueError("功率和倍率输入应为合理范围内的有限正数")
        # 仅演示随帧 PD 归一化功率反馈。动作上限与单步约束由操作适配器独立核验。
        suggested = inputs["power_scale"] * inputs["target_pd"] / inputs["power_pd"]
        if not math.isfinite(suggested):
            raise ValueError("功率建议无效")
        return dict(outputs=dict(suggested_power=round(suggested, 6)))
    if model == "optical_spots" and set(inputs) == {"ccd", "targets"}:
        return dict(outputs=_spots(inputs))
    raise ValueError("未识别的模型或输入端口")


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def do_POST(self):
        if self.path != "/predict":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2 * 1024 * 1024:
                return self.send_error(413)
            result = predict(json.loads(self.rfile.read(size)))
            raw = json.dumps(result, allow_nan=False, separators=(",", ":")).encode()
        except (ValueError, OverflowError, TypeError, RecursionError):
            return self.send_error(422, "Invalid model input")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_):
        pass


def make_server(port=0):
    return ThreadingHTTPServer(("127.0.0.1", port), _Handler)


def serve(port=0, *, report=print):
    """将随机端口报告给启动器。算法端没有设备操作路由。"""
    with make_server(port) as server:
        report(server.server_port)
        server.serve_forever()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9021)
    args = parser.parse_args()
    serve(args.port, report=lambda port: print(f"算法服务 http://127.0.0.1:{port}/predict", flush=True))
