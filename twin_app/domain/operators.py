"""无 I/O 的数值算子。公式只遍历允许的语法树，永不执行用户脚本。"""

import ast
import base64
import math
import operator
import statistics
import struct

from .signals import DataSpec, array_size

# 量纲、相对基础单位的比例与偏移。未知单位不做隐式换算。
UNITS = {
    "W": ("power", 1, 0), "mW": ("power", 1e-3, 0), "µW": ("power", 1e-6, 0),
    "kW": ("power", 1e3, 0), "A": ("current", 1, 0), "mA": ("current", 1e-3, 0),
    "µA": ("current", 1e-6, 0), "V": ("voltage", 1, 0), "mV": ("voltage", 1e-3, 0),
    "s": ("time", 1, 0), "ms": ("time", 1e-3, 0), "µs": ("time", 1e-6, 0),
    "ns": ("time", 1e-9, 0), "min": ("time", 60, 0), "h": ("time", 3600, 0),
    "K": ("temperature", 1, 0), "℃": ("temperature", 1, 273.15),
    "°C": ("temperature", 1, 273.15), "°F": ("temperature", 5 / 9, 273.15 - 32 * 5 / 9),
    "m": ("length", 1, 0), "cm": ("length", 1e-2, 0), "mm": ("length", 1e-3, 0),
    "µm": ("length", 1e-6, 0), "nm": ("length", 1e-9, 0),
    "Hz": ("frequency", 1, 0), "kHz": ("frequency", 1e3, 0),
    "MHz": ("frequency", 1e6, 0), "GHz": ("frequency", 1e9, 0),
    "1": ("ratio", 1, 0), "%": ("ratio", 1e-2, 0),
    "rad": ("angle", 1, 0), "°": ("angle", math.pi / 180, 0),
    "Pa": ("pressure", 1, 0), "kPa": ("pressure", 1000, 0), "bar": ("pressure", 100000, 0),
}


def conversion(source, target):
    def lookup(key):
        return UNITS.get(key.replace("μ", "µ").replace("u", "µ"))
    a, b = lookup(source), lookup(target)
    if not a or not b or a[0] != b[0]:
        raise ValueError(f"不支持从 {source or '未知单位'} 转换到 {target}")
    return a[1] / b[1], (a[2] - b[2]) / b[1]


def finite(value):
    if not math.isfinite(value):
        raise ValueError("结果超出有限数值范围")
    return value


_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_COMPARE = {ast.Gt: operator.gt, ast.Lt: operator.lt, ast.GtE: operator.ge, ast.LtE: operator.le,
            ast.Eq: operator.eq, ast.NotEq: operator.ne}
_FUNCTIONS = {"abs": abs, "min": min, "max": max, "sqrt": math.sqrt}


def formula(expression, ports):
    """编译为只捕获数值和白名单操作的函数。限制复杂度和每项计算的数值范围。"""
    try:
        root = ast.parse(expression.strip(), mode="eval").body
    except (SyntaxError, RecursionError, ValueError):
        raise ValueError("公式语法错误") from None
    if sum(1 for _ in ast.walk(root)) > 128:
        raise ValueError("公式过于复杂")
    used = set()

    def visit(node):
        if isinstance(node, ast.Name) and node.id in ports:
            used.add(node.id)
            return lambda args: float(args[node.id])
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            value = finite(float(node.value))
            return lambda args: value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            op = _BINARY[type(node.op)]
            left, right = visit(node.left), visit(node.right)
            return lambda args: finite(op(left(args), right(args)))
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.USub, ast.UAdd):
            sign, get = (-1 if isinstance(node.op, ast.USub) else 1), visit(node.operand)
            return lambda args: sign * get(args)
        if (isinstance(node, ast.Call) and not node.keywords and isinstance(node.func, ast.Name)
                and node.func.id in _FUNCTIONS):
            f = _FUNCTIONS[node.func.id]
            if (len(node.args) < 2 if f in (min, max) else len(node.args) != 1):
                raise ValueError("min、max 至少需要两项，abs、sqrt 只接收一项")
            getters = [visit(arg) for arg in node.args]
            return lambda args: f(*(get(args) for get in getters))
        raise ValueError("公式仅允许已连接变量、有限常数、四则运算、abs/min/max/sqrt 和最外层比较")

    if isinstance(root, ast.Compare) and len(root.ops) == 1 and type(root.ops[0]) in _COMPARE:
        compare = _COMPARE[type(root.ops[0])]
        a, b = visit(root.left), visit(root.comparators[0])

        def compute(args):
            return compare(a(args), b(args))
        dtype = "bool"
    else:
        compute, dtype = visit(root), "float64"
    if used != set(ports):
        raise ValueError("公式中有未使用的输入端口")
    return compute, dtype


CODES = {"bool": "?", "int32": "i", "uint8": "B", "uint16": "H", "float32": "f", "float64": "d"}


def check_value(spec: DataSpec, value):
    """数组在计算引擎内是小端连续字节，只有读写端点负责编解码。"""
    if not spec.shape:
        spec.check_scalar(value)
        return
    if not isinstance(value, bytes) or len(value) != array_size(spec.dtype, spec.shape):
        raise ValueError("数组内容与声明的形状不符")
    if spec.dtype.startswith("float"):
        for item in elements(spec, value):
            finite(item)
    if spec.dtype == "bool" and max(value) > 1:
        raise ValueError("布尔数组只接受 0/1")


def from_wire(spec, value):
    if spec.shape:
        if (not isinstance(value, dict) or set(value) != {"dtype", "shape", "data_b64"}
                or value["dtype"] != spec.dtype or value["shape"] != list(spec.shape)
                or any(type(axis) is not int for axis in value["shape"])
                or not isinstance(value["data_b64"], str)):
            raise ValueError("算法数组类型或形状与端口不符")
        if len(value["data_b64"]) != ((array_size(spec.dtype, spec.shape) + 2) // 3) * 4:
            raise ValueError("算法数组长度与端口不符")
        try:
            value = base64.b64decode(value["data_b64"], validate=True)
        except ValueError:
            raise ValueError("数组编码无效") from None
    check_value(spec, value)
    return value


def to_wire(spec, value):
    if spec.shape and value is not None:
        return dict(dtype=spec.dtype, shape=list(spec.shape), data_b64=base64.b64encode(value).decode("ascii"))
    return value


def elements(spec, raw):
    return (v for v, in struct.iter_unpack("<" + CODES[spec.dtype], raw))


def at(spec, raw, indices):
    index = 0
    for width, i in zip(spec.shape, indices, strict=True):
        index = index * width + i
    fmt = "<" + CODES[spec.dtype]
    return struct.unpack_from(fmt, raw, index * struct.calcsize(fmt))[0]


def summarize(method, items):
    func = {"min": min, "max": max, "mean": statistics.fmean, "std": statistics.pstdev, "sum": math.fsum}
    return finite(float(func[method](items)))
