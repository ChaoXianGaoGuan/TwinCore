"""单次观测的类型、形状与载荷边界。"""

from base64 import b64encode
from struct import pack

import pytest
from pydantic import ValidationError

from twin_app.domain.archive import ArrayInput
from twin_app.domain.signals import DataSpec, SignalConfig


@pytest.mark.parametrize(("value_type", "dtype"), [
    ("boolean", "bool"), ("number", "float64"), ("string", "string"),
])
def test_legacy_signal_has_embedded_spec(value_type, dtype):
    config = SignalConfig(value_type=value_type, source_id="device")
    assert config.spec == DataSpec(dtype=dtype)
    assert config.origin == "instrument"
    assert SignalConfig.model_validate_json(config.model_dump_json()) == config


@pytest.mark.parametrize("spec", [
    dict(dtype="string", shape=[1]),
    dict(dtype="uint16", shape=[-1]),
    dict(dtype="uint8", shape=[1] * 9),
    dict(dtype="bool", shape=[True]),
    dict(dtype="float64", shape=[0, 1]),
    dict(dtype="float32", shape=[64], dimensions=["row", "col"]),
    dict(dtype="uint8", shape=[2, 2], dimensions=["row", "row"]),
    dict(dtype="float32", shape=[512, 512, 17]),
])
def test_bad_spec(spec):
    with pytest.raises(ValidationError):
        DataSpec(**spec)


def test_signal_and_embedded_spec_cannot_disagree():
    spec = DataSpec(dtype="uint16", shape=[2, 3], unit="count", dimensions=["row", "col"])
    with pytest.raises(ValidationError):
        SignalConfig(value_type="array")
    with pytest.raises(ValidationError):
        SignalConfig(value_type="number", data_spec=spec)
    with pytest.raises(ValidationError):
        SignalConfig(value_type="array", data_spec=spec, unit="V")
    signal = SignalConfig(value_type="array", data_spec=spec)
    assert signal.unit == "count" and signal.spec.shape == (2, 3)
    with pytest.raises(ValidationError):
        signal.spec.unit = "changed"
    with pytest.raises(ValueError):
        signal.check(1)


@pytest.mark.parametrize(("dtype", "valid", "invalid"), [
    ("uint8", 255, -1), ("uint16", 65535, 65536), ("int32", -2**31, 2**31),
    ("int32", 1, 1.5), ("float32", 0.5, 1e100), ("float64", 42, True),
])
def test_numeric_scalar_contract(dtype, valid, invalid):
    signal = SignalConfig(data_spec=DataSpec(dtype=dtype))
    signal.check(valid)
    with pytest.raises(ValueError):
        signal.check(invalid)


@pytest.mark.parametrize(("dtype", "raw"), [
    ("uint8", b""), ("uint16", b"x"), ("bool", b"\x02"),
    ("float32", pack("<f", float("nan"))), ("float64", pack("<d", float("-inf"))),
])
def test_array_bytes_and_numeric_values_are_checked(dtype, raw):
    request = ArrayInput(dtype=dtype, shape=[1], data_b64=b64encode(raw).decode())
    with pytest.raises(ValueError):
        request.materialize()
