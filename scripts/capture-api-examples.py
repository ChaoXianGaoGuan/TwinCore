"""Capture isolated simulator responses and verify the documented HTTP contract.

Run from TwinCore: python scripts/capture-api-examples.py
Uses TestClient and temporary storage; never contacts a real Kuyuan server.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings


def main():
    # Fixed PUBLIC mock credentials; do not copy an operator's environment tokens.
    names = ('KUYUAN_SIMULATOR_DIRECTORY_AUTH', 'KUYUAN_SIMULATOR_DIRECTORY_TOKEN', 'KUYUAN_SIMULATOR_READ_TOKEN', 'KUYUAN_SIMULATOR_EXECUTE_TOKEN', 'KUYUAN_SIMULATOR_TEST_MODE', 'KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS')
    saved = {name: os.environ.get(name) for name in names}
    values = ('bearer', 'simulator-directory-token', 'simulator-read-token', 'simulator-execute-token', '1', '127.0.0.1/32')
    os.environ.update(dict(zip(names, values)))
    examples = {'description': '隔离TestClient实际响应。测试模式开启、Bearer模式；仅含公开模拟凭据，无真实硬件或网络请求。时间、编号和数值每次生成可变化。', 'items': []}
    spec = json.loads((ROOT / 'docs/api/openapi.json').read_text(encoding='utf-8'))
    def resolve(schema):
        while '$ref' in schema:
            target = spec
            for part in schema['$ref'][2:].split('/'): target = target[part]
            schema = target
        return schema
    def check(schema, value):
        # Validate the documented response subset, including nullable values.
        schema = resolve(schema)
        if 'anyOf' in schema:
            for option in schema['anyOf']:
                try: check(option, value); return
                except AssertionError: pass
            raise AssertionError('No anyOf match')
        types = schema.get('type')
        if types:
            types = [types] if isinstance(types, str) else types
            fits = {'null': value is None, 'object': isinstance(value, dict), 'array': isinstance(value, list), 'string': isinstance(value, str), 'boolean': type(value) is bool, 'integer': type(value) is int, 'number': type(value) in (int, float)}
            assert any(fits[t] for t in types), (types, type(value))
        if 'enum' in schema: assert value in schema['enum']
        if isinstance(value, dict):
            for key in schema.get('required', []): assert key in value, key
            for key, child in schema.get('properties', {}).items():
                if key in value: check(child, value[key])
        if isinstance(value, list) and 'items' in schema:
            for child in value: check(schema['items'], child)
    try:
        with tempfile.TemporaryDirectory(prefix='twincore-api-examples-') as temp:
            app = create_app(SimulatorSettings(data_dir=Path(temp)))
            async def local_app(scope, receive, send):
                if scope['type'] == 'http':
                    scope = {**scope, 'client': ('127.0.0.1', 50000)}
                await app(scope, receive, send)
            with TestClient(local_app) as client:
                read = {'Authorization': 'Bearer simulator-read-token'}
                execute = {'Authorization': 'Bearer simulator-execute-token'}
                def capture(name, method, path, expected, *, route=None, headers=None, **kwargs):
                    response = client.request(method, path, headers=headers, **kwargs)
                    assert response.status_code == expected, (name, response.status_code, response.text[:500])
                    operation = spec['paths'][route or path][method.lower()]
                    documented = operation['responses'][str(expected)]
                    data = response.json()
                    schema = documented.get('content', {}).get('application/json', {}).get('schema', {})
                    check(schema, data)
                    if len(json.dumps(data, ensure_ascii=False)) < 12000:
                        documented['content']['application/json'].setdefault('examples', {})[name] = {'summary': name, 'value': data}
                    examples['items'].append({'name': name, 'method': method, 'path': path, 'openapiPath': route or path, 'request': {k: v for k, v in kwargs.items() if k in ('json', 'params')}, 'status': expected, 'responseHeaders': {k: response.headers[k] for k in ('content-type', 'x-request-id', 'www-authenticate', 'retry-after') if k in response.headers}, 'response': data})
                    return data
                capture('缺少凭据', 'GET', '/api/v2', 401)
                capture('错误凭据', 'GET', '/api/v2', 401, headers={'Authorization': 'Bearer wrong-public-test-token'})
                capture('入口', 'GET', '/api/v2', 200, headers=read)
                capture('四级目录', 'GET', '/api/v2/twin', 200, headers=read)
                capture('启动全部通道', 'POST', '/api/console/start-all', 200)
                capture('通道配置', 'PATCH', '/api/console/channels/precilock-com5:sweeping_range', 200, route='/api/console/channels/{point_id}', json={'mode': 'constant', 'center': 2.0})
                for sid, title in [('precilock-com5:sweeping_range', '数值'), ('precilock-com5:is_lock', '布尔'), ('precilock-com5:transmission', '波形摘要')]:
                    capture(title, 'GET', '/api/v2/signals/' + sid, 200, route='/api/v2/signals/{signal_id}', headers=read)
                capture('完整波形', 'GET', '/api/v2/signals/precilock-com5:transmission/waveform', 200, route='/api/v2/signals/{signal_id}/waveform', headers=read)
                capture('批量部分失败', 'GET', '/api/v2/signals', 200, headers=read, params={'ids': 'precilock-com5:is_lock,missing:signal'})
                capture('未知测点', 'GET', '/api/v2/signals/missing:signal', 404, route='/api/v2/signals/{signal_id}', headers=read)
                capture('缺少批量参数', 'GET', '/api/v2/signals', 422, headers=read)
                capture('健康状态', 'GET', '/api/v2/health', 200, headers=read)
                capture('任务操作列表', 'GET', '/api/v2/operations', 200, headers=read)
                base = '/api/v2/operations/laser.840.start.v1'
                plan = capture('执行计划', 'GET', base + '/plan', 200, route='/api/v2/operations/{operation_id}/plan', headers=read)['data']
                payload = {'expectedPlanRevision': plan['planRevision'], 'systemId': 'ultrastable-cavity', 'actionId': plan['actions'][0]['actionId']}
                capture('读取令牌不能执行', 'POST', base + '/runs', 403, route='/api/v2/operations/{operation_id}/runs', headers={**read, 'Idempotency-Key': 'read-denied'}, json=payload)
                capture('缺少计划确认', 'POST', base + '/runs', 409, route='/api/v2/operations/{operation_id}/runs', headers={**execute, 'Idempotency-Key': 'missing-version'}, json={})
                capture('任务模拟配置', 'PATCH', '/api/console/tasks/config', 200, json={'actionDurationSec': .01})
                capture('准备演示设备', 'POST', '/api/console/demo/840/prepare', 200)
                accepted = capture('创建单动作任务', 'POST', base + '/runs', 202, route='/api/v2/operations/{operation_id}/runs', headers={**execute, 'Idempotency-Key': 'docs-one-action'}, json=payload)['data']
                run = accepted['runId']
                for _ in range(150):
                    current = client.get('/api/v2/runs/' + run, headers=read).json()['data']
                    if current['status'] not in ('queued', 'running', 'cancellation_requested'): break
                    time.sleep(.02)
                assert current['status'] == 'succeeded', current['status']
                capture('任务详情', 'GET', '/api/v2/runs/' + run, 200, route='/api/v2/runs/{run_id}', headers=read)
                capture('任务观测', 'GET', '/api/v2/runs/' + run + '/observation', 200, route='/api/v2/runs/{run_id}/observation', headers=read)
                capture('任务报告', 'GET', '/api/v2/runs/' + run + '/report', 200, route='/api/v2/runs/{run_id}/report', headers=read)
                capture('任务事件', 'GET', '/api/v2/runs/' + run + '/events', 200, route='/api/v2/runs/{run_id}/events', headers=read)
                capture('任务分页', 'GET', '/api/v2/runs', 200, headers=read)
                stream = client.get('/api/v2/runs/' + run + '/stream', headers=read)
                assert stream.status_code == 200 and stream.headers['content-type'].startswith('text/event-stream')
                examples['items'].append({'name': '终态SSE实际帧', 'method': 'GET', 'path': '/api/v2/runs/' + run + '/stream', 'status': 200, 'responseText': stream.text})
                capture('模拟调试能力', 'GET', '/api/v2/test/precilock-com5', 200, route='/api/v2/test/{device_id}', headers=execute)
                capture('模拟调试命令', 'POST', '/api/v2/test/precilock-com5/commands', 200, route='/api/v2/test/{device_id}/commands', headers=execute, json={'command': 'set_sweeping_range', 'value': 1.0, 'confirm': 'precilock-com5', 'reason': 'documentation example'})
                capture('开启限流', 'PATCH', '/api/console/auth', 200, json={'retryAfterSec': 5})
                capture('限流错误', 'GET', '/api/v2', 429, headers=read)
                client.patch('/api/console/auth', json={'retryAfterSec': 0, 'credentialsConfigured': False})
                capture('凭据未配置', 'GET', '/api/v2', 503, headers=read)
                client.patch('/api/console/auth', json={'credentialsConfigured': True})
        (ROOT / 'docs/api/examples.json').write_text(json.dumps(examples, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (ROOT / 'docs/api/openapi.json').write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'Captured {len(examples["items"])} actual examples; HTTP statuses and response schema subset checked.')
    finally:
        for name, value in saved.items():
            if value is None: os.environ.pop(name, None)
            else: os.environ[name] = value


if __name__ == '__main__':
    main()
