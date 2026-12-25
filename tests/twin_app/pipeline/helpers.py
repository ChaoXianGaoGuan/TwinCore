import time

from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.server import create_app


def app(path, *, simulate=None, infer=None):
    return TestClient(create_app(Settings(db=str(path), algorithm_ports=(19023,)), simulate=simulate, infer=infer))


def initialize(http, signals=None):
    types = [dict(type_id="point", name="测点", capabilities=dict(timeseries_signal="required"),
                  properties=[dict(property_id="ratio", name="倍率", value_type="number")])]
    http.put("/api/schema", json=dict(name="测试", entity_types=types)).raise_for_status()
    for key, params in (signals or {"a": {}, "b": {}, "out": dict(source_id="pipeline")}).items():
        body = dict(type_id="point", node_id=key, name=key, source_id="lab",
                    value_type="number", properties={"ratio": 0.8}) | params
        http.post("/api/nodes", json=body).raise_for_status()


def ingest(http, stamp, values, *, quality="good", source="lab"):
    body = dict(source_id=source, samples={k: dict(value=v, collected_at=stamp, quality=quality)
                                         for k, v in values.items()})
    return http.post("/api/samples/batch", json=body).raise_for_status().json()


def session(http, key="session", start=1):
    return http.post("/api/sessions", json=dict(session_id=key, source_id="lab",
                                               name="试验", started_at=start)).raise_for_status().json()


def capture(http, key, values, stamp=None, *, valid=True, kind="fast", session_id="session"):
    stamp = time.time() if stamp is None else stamp
    body = dict(capture_id=key, session_id=session_id, source_id="lab", kind=kind, context=dict(valid=valid),
                started_at=stamp, ended_at=stamp, samples={k: dict(value=v, collected_at=stamp)
                                                          for k, v in values.items()})
    return http.post("/api/captures", json=body).raise_for_status().json()


def step(key, op, inputs=None, **params):
    endpoints = {}
    for name, ref in (inputs or {}).items():
        node, _, port = ref.partition(".")
        endpoints[name] = dict(node=node, port=port or "value")
    return dict(id=key, op=op, inputs=endpoints, params=params)


def source(key, node_id=None, **params):
    return step(key, "signal", node_id=node_id or key, **params)


def draft(nodes, key="example", **params):
    return dict(id=key, name="测试管道", nodes=nodes, **params)


def publish(http, nodes, key="example", **params):
    saved = http.put("/api/pipelines/" + key, json=draft(nodes, key, **params)).raise_for_status().json()
    return http.post(f"/api/pipelines/{key}/publish", json=dict(version=saved["version"])).raise_for_status().json()


def wait(http, key, timeout=5):
    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        run = http.get("/api/runs/" + key).raise_for_status().json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.02)
    raise AssertionError("未在预期时间内完成")


def run(http, key="example", *, status="succeeded", **params):
    job = http.post(f"/api/pipelines/{key}/runs", json=params).raise_for_status().json()
    result = wait(http, job["id"])
    assert result["status"] == status, result
    return result


def algorithm(**params):
    return dict(id="predict", name="模型", version="1.0", endpoint="http://127.0.0.1:19023/predict",
                inputs=dict(x={"dtype": "float64"}), outputs=dict(y={"dtype": "float64"})) | params
