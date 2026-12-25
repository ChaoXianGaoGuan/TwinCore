"""计算服务协议。调用者仅在锁外提供固定的数值输入和最少的运行上下文。"""

from ..domain.core import Missing
from ..domain.operators import check_value, from_wire, to_wire
from ..domain.signals import ResourceRef


class Inference:
    def __init__(self, service, archive, allowed_ports, infer):
        self.service = service
        self.archive = archive
        self.allowed_ports = allowed_ports if infer else ()
        self._infer = infer

    def register(self, algorithm):
        algorithm.check_endpoint(self.allowed_ports)
        return self.service.register_algorithm(algorithm)

    def test(self, key, version, inputs):
        algorithm = next((a for a in self.service.algorithms() if (a.id, a.version) == (key, version)), None)
        if not algorithm:
            raise Missing("算法版本不存在")
        if inputs.keys() != algorithm.inputs.keys():
            raise ValueError("测试数据与算法输入名称不符")
        values = {}
        for name, spec in algorithm.inputs.items():
            value = inputs[name]
            if spec.shape and isinstance(value, dict) and "resource_id" in value:
                ref = ResourceRef.model_validate(value)
                if (ref.dtype, ref.shape) != (spec.dtype, spec.shape):
                    raise ValueError(f"{name} 资源与输入格式不符")
                try:
                    values[name] = self.archive.resource_bytes(ref.resource_id)
                except KeyError:
                    raise Missing("测试数组不存在") from None
            else:
                values[name] = from_wire(spec, value)
        outputs = self.call(algorithm, values, {"test": True})
        return {"outputs": {name: to_wire(algorithm.outputs[name], value) for name, value in outputs.items()}}

    def call(self, algorithm, values, context):
        algorithm.check_endpoint(self.allowed_ports)
        inputs = {}
        for name, spec in algorithm.inputs.items():
            check_value(spec, values[name])
            inputs[name] = to_wire(spec, values[name])
        # 上下文仅含标量。适配器补充请求字段时不能改写本行后续窗口的时间。
        payload = dict(model_id=algorithm.id, version=algorithm.version, inputs=inputs, context=context.copy())
        response = self._infer(algorithm.endpoint, payload, algorithm.timeout_s)
        outputs = response.get("outputs") if isinstance(response, dict) else None
        if not isinstance(outputs, dict) or outputs.keys() != algorithm.outputs.keys():
            raise ValueError("算法响应缺失输出或端口名不一致")
        return {name: from_wire(spec, outputs[name]) for name, spec in algorithm.outputs.items()}
