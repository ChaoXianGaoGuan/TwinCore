"""Generate documentation from the local simulator, without starting a server.

Run from TwinCore: python scripts/build-api-docs.py
Outputs: docs/api/openapi.json and docs/api/REFERENCE.md.
Uses a temporary simulator state directory; does not access external services.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from tools.kuyuan_simulator.tasks import parameter_schema


# Human-reviewed behavior supplements route introspection. Unknown new routes fail
# generation, so they cannot silently appear with invented descriptions.
NOTES = {
    '/api/v2': ('读取入口', '内嵌四级目录和能力；跟随 links.twin。入口不提供 signalsBatch。'),
    '/api/v2/twin': ('读取完整目录', '返回 systems/modules/devices/signals；links 提供单点及批量模板。没有 includeLatest 参数，不能依赖额外查询字段生效。'),
    '/api/v2/signals': ('批量读取测点', 'ids 为逗号分隔标识；去重保序后1至50项，字符串1至2000字符；不裁剪空格。HTTP 200也可能含ok=false项。任一测点模块越权会使整批403。'),
    '/api/v2/signals/{signal_id}': ('读取单个测点', 'signal_id使用目录返回的signalId。未启动、未知、no_data且没有可返回数据时404。波形在此仅返回preview。'),
    '/api/v2/signals/{signal_id}/waveform': ('读取完整波形', '返回samples和analysis；sampleRate为null，frameId为模拟帧编号。有缓存时故障可返回旧帧；no_data不返回缓存。'),
    '/api/v2/health': ('读取健康状态', '硬件就绪标志为false；devices.stale当前固定为0，详细新鲜度见devices.freshness。不是硬件连通证明，也未按模块授权过滤聚合统计。'),
    '/api/v2/operations': ('列出可用操作', '仅实现laser.840.start.v1和laser.840.stop.v1。systemId不匹配返回空列表；localExecution参数被接收但未用于筛选。'),
    '/api/v2/operations/{operation_id}': ('读取操作定义', '返回支持能力、阻断原因和plan链接；不是执行结果。'),
    '/api/v2/operations/{operation_id}/plan': ('读取执行计划', 'parameters是JSON对象编码后的查询字符串；systemId若提供只能为ultrastable-cavity。before是读取时的状态；planRevision用于后续确认，不含实时before。'),
    '/api/v2/operations/{operation_id}/runs': ('创建模拟任务', '202只表示受理。Idempotency-Key按actorId隔离；同键同请求返回原run，同键不同请求409。参数覆盖另需operations:parameters；actionId另需operations:step。fromActionId或skipCompleted=true仍不受支持。'),
    '/api/v2/runs': ('分页查询任务', '按创建顺序倒序。cursor是序号字符串，默认0；limit为1至100，默认50。nextCursor为null表示无后续页。当前列表未按allowedModules过滤，勿作生产租户隔离实现。'),
    '/api/v2/runs/{run_id}': ('读取任务详情', '未知run_id返回404；可用links继续读取观测、事件和报告。'),
    '/api/v2/runs/{run_id}/next': ('读取或执行下一动作', 'GET返回stepComplete/nextAction等。POST仅原actor可推进成功的单动作任务，需operations:step及新的Idempotency-Key；返回新的run，继承已确认计划及参数。全流程任务不能当作单步链推进。'),
    '/api/v2/runs/{run_id}/cancel': ('请求取消任务', '仅原actor可取消。协作式取消，返回200不保证已到cancelled，也不是急停。终态任务原样返回；不要求幂等键。'),
    '/api/v2/runs/{run_id}/observation': ('读取任务观测', '返回run、steps、focus、lastCompleted、pollAfterMs。关闭观测时503，但执行可能继续。'),
    '/api/v2/runs/{run_id}/steps': ('读取阶段和动作回执', 'data.steps[]为阶段列表，内含actions、状态、读数及证据。'),
    '/api/v2/runs/{run_id}/events': ('轮询任务事件', 'cursor为非负十进制偏移字符串，默认0；limit为1至500，默认100。按偏移切片，nextCursor为本次读取后的偏移。'),
    '/api/v2/runs/{run_id}/result': ('读取任务报告', '与report相同实现；schemaVersion=run-report.v1，包含阶段回执及summary。'),
    '/api/v2/runs/{run_id}/report': ('读取任务报告', '与result相同实现；任务未结束时也可返回当前报告。'),
    '/api/v2/runs/{run_id}/stream': ('订阅观测 SSE', 'event为observation，约每秒一帧，终态后关闭。Last-Event-ID仅影响帧序号和resumed标志，不重放历史帧；断线后用GET重新核对状态。'),
    '/api/v2/test': ('列出可调试模拟设备', '需要启动时启用测试模式、允许的来源地址和test:read。仅列出授权的precilock-*设备。'),
    '/api/v2/test/{device_id}': ('读取模拟调试能力', '仅启用测试模式时可用；目前commands只有set_sweeping_range。'),
    '/api/v2/test/{device_id}/commands': ('执行模拟调试命令', '需要test:execute。仅set_sweeping_range；value为0至6的有限数值，confirm必须等于路径device_id，reason去空白后非空且原长度不超过200。'),
    '/api/console/status': ('读取模拟器状态', '裸JSON对象，含runtimeId、channelCount、runningCount、counts、catalog和refreshHz。'),
    '/api/console/channels': ('列出通道', '裸JSON数组；包含pointId、设备信息、配置、running、lastValue、lastEmittedAt和emitCount。'),
    '/api/console/channels/{point_id}': ('修改通道配置', '部分更新，未知字段422；null字段忽略。配置会保存，运行开关不会在重启后自动恢复。模式限制及数值约束见 docs/api/README.md。'),
    '/api/console/channels/{point_id}/start': ('启动单个通道', '返回通道对象；重复启动不另建采样段。'),
    '/api/console/channels/{point_id}/stop': ('停止单个通道', '返回通道对象；v2随后可能读到标记过期的缓存。'),
    '/api/console/start-all': ('启动参与全部运行的通道', '仅启动participatesInAll=true的通道，返回状态对象。'),
    '/api/console/stop-all': ('停止全部运行通道', '停止所有运行通道，不受participatesInAll限制，返回状态对象。'),
    '/api/console/catalog/sync': ('从外部同步目录', 'baseUrl只允许无凭据、路径、查询和片段的HTTP(S)基地址；请求其/api/v2/twin。不携带Bearer、不使用环境代理、不跟随重定向。因此不能直接同步需要Bearer的正式来源；失败可能422或502。'),
    '/api/console/catalog/reset': ('恢复默认归档目录', '替换当前目录并删除catalog.json缓存；会改变runtimeId。修改前自行保存需要的自定义目录。'),
    '/api/console/auth': ('读取或配置认证模拟', 'GET返回本机模拟明文令牌，Cache-Control:no-store。PATCH配置目录认证、限流或未配置凭据情形；设置只作用于本次进程。'),
    '/api/console/auth/tokens': ('签发本机模拟令牌', '只在响应返回明文token；摘要和授权保留内存，重启失效。name字段可传入但未被保存。allowedModules不可为空或含*。不是酷原管理API。'),
    '/api/console/auth/tokens/{token_id}': ('吊销本机模拟令牌', '立即删除匹配令牌；不存在也返回200及revoked。'),
    '/api/console/tasks/config': ('读取或修改任务模拟配置', 'scenario为success/failed/blocked/manual_recovery_required；actionDurationSec为0.01至60；另可配置failActionId、dispatchEnabled、observationAvailable。'),
    '/api/console/tasks': ('列出本机最近任务', '返回items，最多最近50项，不要求Bearer。'),
    '/api/console/devices': ('列出模拟设备', '返回items，含deviceId、online、fault、connectionState、outputEnabled。'),
    '/api/console/devices/{device_id}': ('配置设备与故障', '只允许online、fault、outputEnabled，非空对象；设备未知404。fault支持none/current_stuck/lock_failure/connection_error/stale_data/bad_quality/no_data。'),
    '/api/console/demo/840/prepare': ('准备840演示场景', '本地复位指定模拟设备并启动必需通道，保留历史及无关通道；有活动任务409，缺少必需测点422。'),
    '/api/v1/bootstrap': ('读取旧版目录', '兼容层裸JSON；含runtimeId及各测点能力链接，不等同v2四级目录。'),
    '/api/v1/health': ('读取旧版健康', '兼容层裸JSON；固定ok/healthy=true，不代表硬件就绪。'),
    '/api/v1/discovery': ('读取旧版能力', '按当前目录汇总能力。至少一个测点支持时为 true，逐点查看 bootstrap 的 access。默认 v2 目录的 history 和 realtime 均为 false。'),
    '/api/v1/modules/{module_id}/latest': ('读取旧版模块数据', '返回timestamp/values/source；未启动的通道不在values中。'),
    '/api/v1/points/{point_id}/latest': ('读取旧版测点', '时间字段为timestamp，未知或没有当前数据404。'),
    '/api/v1/points/{point_id}/history': ('读取旧版模拟历史', 'start/end需带时区，区间为正且不超过24小时；limit为1至5000。仅access.history=true的非波形测点支持；根据本进程采样段按秒重建，不是历史数据库。'),
    '/api/v1/points/{point_id}/waveform': ('读取旧版波形', '返回pointId/samples/frameId/timestamp/source；无帧404，不支持波形422。'),
    '/api/v1/realtime-tickets': ('获取旧版实时票据', '返回ticket/expiresInS=30；一次性，仅用于WebSocket，不能代替v2 Bearer。'),
}


def obj(properties=None, required=(), extra=True):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required), 'additionalProperties': extra}


def ref(name):
    return {'$ref': '#/components/schemas/' + name}


def body(schema):
    return {'required': True, 'content': {'application/json': {'schema': schema}}}


def header(name, description, required=False, **schema):
    return {'name': name, 'in': 'header', 'required': required, 'description': description, 'schema': {'type': 'string', **schema}}


def main():
    output = ROOT / 'docs' / 'api'
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='twincore-openapi-') as temp:
        app = create_app(SimulatorSettings(data_dir=Path(temp)))
        spec = copy.deepcopy(app.openapi())
    spec['info'].update(title='TwinCore 酷原模拟器 API', description='直接由 FastAPI 路由与源码契约生成。业务路径 /api/v2，鉴权策略 v2.1，应用版本 2.1.0。详细概念、状态机、认证流水线与 WebSocket 协议见 docs/api/README.md。')
    spec['servers'] = [{'url': 'http://127.0.0.1:8790', 'description': '本机默认模拟器'}]
    spec['tags'] = [{'name': n} for n in ('目录与采样', '操作与任务', '受控模拟调试', '本机控制台', '旧版兼容')]
    spec['externalDocs'] = {'description': 'OpenAPI 3.1规范', 'url': 'https://spec.openapis.org/oas/v3.1.0.html'}
    schemas = spec.setdefault('components', {}).setdefault('schemas', {})
    spec['components'].setdefault('securitySchemes', {})['PartnerBearer'] = {'type': 'http', 'scheme': 'bearer', 'description': '本机模拟Bearer；scope由服务内存授权检查，非OAuth2授权服务器。目录模式none允许匿名GET，但携带凭据仍会校验。'}
    schemas['ApiError'] = obj({'error': obj({'code': {'type': 'string'}, 'message': {'type': 'string'}, 'details': {'type': 'array', 'items': {}}, 'retryable': {'type': 'boolean'}}, ('code', 'message')), 'requestId': {'type': 'string'}, 'meta': obj()}, ('error',))
    schemas['Envelope'] = obj({'data': {}, 'links': obj(), 'meta': obj({'apiVersion': {'type': 'string'}, 'requestId': {'type': 'string'}, 'generatedAt': {'type': 'string', 'format': 'date-time'}})}, ('data', 'links', 'meta'))
    schemas['SignalSample'] = obj({'signalId': {'type': 'string'}, 'deviceId': {'type': 'string'}, 'signal': {'type': 'string'}, 'value': {'type': ['number', 'boolean', 'null']}, 'unit': {'type': 'string'}, 'at': {'type': 'string', 'format': 'date-time'}, 'quality': {'type': 'string', 'enum': ['good', 'stale', 'bad']}, 'stale': {'type': 'boolean'}, 'dataType': {'type': 'string', 'enum': ['scalar', 'waveform']}, 'valueType': {'type': 'string', 'enum': ['number', 'boolean', 'waveform']}, 'preview': obj({'count': {'type': 'integer'}, 'min': {'type': 'number'}, 'max': {'type': 'number'}, 'mean': {'type': 'number'}})}, ('signalId', 'deviceId', 'value', 'at', 'quality', 'stale'))
    schemas['Waveform'] = obj({'signalId': {'type': 'string'}, 'samples': {'type': 'array', 'items': {'type': 'number'}}, 'at': {'type': 'string', 'format': 'date-time'}, 'sampleRate': {'type': 'null'}, 'frameId': {'type': ['string', 'null']}, 'analysis': obj(), 'quality': {'type': 'string'}, 'stale': {'type': 'boolean'}}, ('signalId', 'samples', 'at', 'sampleRate', 'analysis'))
    for name in ('SignalSample', 'Waveform'):
        schemas[name + 'Envelope'] = copy.deepcopy(schemas['Envelope'])
        schemas[name + 'Envelope']['properties']['data'] = ref(name)
    schemas['BatchEnvelope'] = copy.deepcopy(schemas['Envelope'])
    schemas['BatchEnvelope']['properties']['data'] = obj({'count': {'type': 'integer'}, 'items': {'type': 'array', 'items': obj({'signalId': {'type': 'string'}, 'ok': {'type': 'boolean'}, 'error': obj()}, ('signalId', 'ok'))}}, ('count', 'items'))
    schemas['SignalDefinition'] = obj({'signalId': {'type': 'string'}, 'signal': {'type': 'string'}, 'label': {'type': 'string'}, 'unit': {'type': 'string'}, 'dataType': {'enum': ['scalar', 'waveform']}, 'valueType': {'enum': ['number', 'boolean', 'waveform']}, 'pointId': {}, 'enum': {'type': 'array', 'items': obj()}, 'enumCode': {'type': 'array', 'items': obj()}}, ('signalId', 'signal', 'label', 'dataType', 'valueType'))
    schemas['Device'] = obj({'deviceId': {'type': 'string'}, 'displayName': {'type': 'string'}, 'connectionState': {'enum': ['running', 'disconnected', 'error']}, 'state': {'const': 'registered'}, 'assetId': {}, 'group': {'type': 'string'}, 'signals': {'type': 'array', 'items': ref('SignalDefinition')}}, ('deviceId', 'signals', 'connectionState'))
    schemas['Module'] = obj({'moduleId': {'type': 'string'}, 'name': {'type': 'string'}, 'configuration': obj(), 'devices': {'type': 'array', 'items': ref('Device')}, 'signalCount': {'type': 'integer'}, 'deviceCount': {'type': 'integer'}, 'endpointCount': {'type': 'integer'}, 'physicalDeviceCount': {'type': 'integer'}, 'connection': obj()}, ('moduleId', 'devices'))
    schemas['System'] = obj({'systemId': {'type': 'string'}, 'name': {'type': 'string'}, 'modules': {'type': 'array', 'items': ref('Module')}}, ('systemId', 'modules'))
    schemas['Twin'] = obj({'schemaVersion': {'const': 'twin.v1'}, 'systems': {'type': 'array', 'items': ref('System')}}, ('schemaVersion', 'systems'))
    schemas['Operation'] = obj({'operationId': {'type': 'string'}, 'displayName': {'type': 'string'}, 'systemId': {'type': 'string'}, 'canExecute': {'type': 'boolean'}, 'blockedReasons': {'type': 'array', 'items': obj()}, 'supports': obj(), 'links': obj()}, ('operationId', 'displayName', 'canExecute'))
    schemas['Plan'] = obj({'operationId': {'type': 'string'}, 'planRevision': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}, 'actions': {'type': 'array', 'items': obj()}, 'phases': {'type': 'array', 'items': obj()}, 'effectiveParameters': obj()}, ('operationId', 'planRevision', 'actions', 'phases'))
    schemas['Run'] = obj({'runId': {'type': 'string'}, 'operationId': {'type': 'string'}, 'systemId': {'type': 'string'}, 'requestedBy': {'type': 'string'}, 'status': {'enum': ['queued', 'running', 'cancellation_requested', 'succeeded', 'failed', 'blocked', 'cancelled', 'manual_recovery_required']}, 'createdAt': {'type': 'string', 'format': 'date-time'}, 'updatedAt': {'type': 'string', 'format': 'date-time'}, 'completedAt': {'type': ['string', 'null']}, 'progress': obj({'completed': {'type': 'integer'}, 'total': {'type': 'integer'}, 'percent': {'type': 'number'}}), 'phases': {'type': 'array', 'items': obj()}, 'nextAction': {'type': ['object', 'null']}, 'error': {'type': ['object', 'null']}, 'mode': {'enum': ['single', 'full']}, 'simulated': {'const': True}}, ('runId', 'status', 'progress', 'phases'))
    schemas['Observation'] = obj({'run': ref('Run'), 'steps': {'type': 'array', 'items': obj()}, 'focus': {'type': ['object', 'null']}, 'lastCompleted': {'type': ['object', 'null']}, 'pollAfterMs': {'type': 'integer'}}, ('run', 'steps', 'focus', 'lastCompleted', 'pollAfterMs'))
    schemas['Channel'] = obj({'pointId': {'type': 'string'}, 'deviceId': {'type': 'string'}, 'moduleId': {'type': 'string'}, 'dataType': {'enum': ['number', 'boolean', 'waveform']}, 'running': {'type': 'boolean'}, 'mode': {'type': 'string'}, 'center': {'type': 'number'}, 'amplitude': {'type': 'number'}, 'periodSec': {'type': 'number'}, 'sampleCount': {'type': 'integer'}, 'emitCount': {'type': 'integer'}, 'lastValue': {}, 'lastEmittedAt': {'type': ['string', 'null']}}, ('pointId', 'deviceId', 'dataType', 'running'))
    for name in ('Twin', 'Operation', 'Plan', 'Run', 'Observation'):
        schemas[name + 'Envelope'] = copy.deepcopy(schemas['Envelope'])
        schemas[name + 'Envelope']['properties']['data'] = ref(name)
    schemas['AuthPatch'] = obj({'mode': {'type': 'string', 'enum': ['none', 'bearer']}, 'retryAfterSec': {'type': 'number', 'minimum': 0, 'maximum': 3600}, 'credentialsConfigured': {'type': 'boolean'}}, extra=False)
    schemas['TokenInput'] = obj({'name': {}, 'actorId': {'type': 'string', 'minLength': 1, 'maxLength': 80}, 'scopes': {'type': 'array', 'minItems': 1, 'items': {'type': 'string', 'enum': ['operations:read', 'operations:execute', 'operations:parameters', 'operations:step', 'test:read', 'test:execute']}}, 'allowedModules': {'type': 'array', 'minItems': 1, 'items': {'type': 'string', 'minLength': 1, 'maxLength': 128, 'not': {'const': '*'}}}, 'expiresInDays': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 30, 'default': 30}}, ('actorId', 'scopes', 'allowedModules'), extra=False)
    schemas['DevicePatch'] = obj({'online': {'type': 'boolean'}, 'outputEnabled': {'type': 'boolean'}, 'fault': {'type': 'string', 'enum': ['none', 'current_stuck', 'lock_failure', 'connection_error', 'stale_data', 'bad_quality', 'no_data']}}, extra=False)
    schemas['TaskConfigPatch'] = obj({'scenario': {'type': 'string', 'enum': ['success', 'failed', 'blocked', 'manual_recovery_required']}, 'actionDurationSec': {'type': 'number', 'minimum': .01, 'maximum': 60}, 'failActionId': {'type': 'string'}, 'dispatchEnabled': {'type': 'boolean'}, 'observationAvailable': {'type': 'boolean'}}, extra=False)
    schemas['TestCommand'] = obj({'command': {'const': 'set_sweeping_range', 'type': 'string'}, 'value': {'type': 'number', 'minimum': 0, 'maximum': 6}, 'confirm': {'type': 'string'}, 'reason': {'type': 'string', 'maxLength': 200, 'minLength': 1}}, ('command', 'value', 'confirm', 'reason'), extra=False)
    for name in ('DevicePatch', 'AuthPatch'):
        schemas[name]['minProperties'] = 1
    dynamic = {('/api/console/auth', 'patch'): 'AuthPatch', ('/api/console/auth/tokens', 'post'): 'TokenInput', ('/api/console/devices/{device_id}', 'patch'): 'DevicePatch', ('/api/console/tasks/config', 'patch'): 'TaskConfigPatch', ('/api/v2/test/{device_id}/commands', 'post'): 'TestCommand'}
    source = ROOT / 'tools' / 'kuyuan_simulator'
    # Windows 工作区可能使用 CRLF。按仓库的 LF 计算，换机器复核时不产生伪差异。
    spec['x-source-normalization'] = 'CRLF to LF'
    spec['x-source-sha256'] = {
        p.name: hashlib.sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
        for p in sorted(source.glob('*.py'))
    }
    spec['x-documentation-date'] = '2026-12-25'
    spec['x-parameter-catalog'] = parameter_schema()
    source_routes = {(r.path_format, method.lower()) for r in app.routes if getattr(r, 'include_in_schema', False) for method in (getattr(r, 'methods', None) or [])}
    seen = set()
    for path, item in spec['paths'].items():
        assert path in NOTES, f'New route needs documentation: {path}'
        for method, op in item.items():
            if method not in {'get', 'post', 'patch', 'delete', 'put'}:
                continue
            seen.add((path, method))
            title, note = NOTES[path]
            op.update(summary=title, description=note)
            tag = '本机控制台' if path.startswith('/api/console') else '旧版兼容' if path.startswith('/api/v1') else '受控模拟调试' if path.startswith('/api/v2/test') else '操作与任务' if '/operations' in path or '/runs' in path else '目录与采样'
            op['tags'] = [tag]
            optional = path.startswith('/api/v2') and method == 'get' and not path.startswith(('/api/v2/runs', '/api/v2/test'))
            if path.startswith('/api/v2'):
                op['security'] = [{}, {'PartnerBearer': []}] if optional else [{'PartnerBearer': []}]
                scope = ('test:read' if method == 'get' else 'test:execute') if path.startswith('/api/v2/test') else ('operations:read' if method == 'get' else 'operations:execute')
                op['x-required-scopes'] = [scope]
                op['x-auth-mode'] = '目录none模式匿名可读；bearer模式必须认证' if optional else '必须Bearer'
                op.setdefault('parameters', []).append(header('X-Request-ID', '可选请求编号；最多128字符且只含字母数字或._:-，否则生成新编号。响应同名头可用于关联。', maxLength=128))
                for code, description in [('401', '缺少或无效凭据'), ('403', '权限或模块拒绝'), ('429', '模拟限流；按Retry-After等待'), ('503', '凭据未配置；观测接口也可能观测不可用')]:
                    op['responses'][code] = {'description': description, 'content': {'application/json': {'schema': ref('ApiError')}}}
                if method == 'post' and (path.endswith('/runs') or path.endswith('/next')):
                    op['responses']['409'] = {'description': '状态、计划或幂等冲突（详见 docs/api/README.md）', 'content': {'application/json': {'schema': ref('ApiError')}}}
            else:
                op['security'] = []
                op['x-auth-mode'] = '本机控制台/旧兼容接口不受v2认证中间件保护'
            not_found = ('{' in path and path != '/api/console/auth/tokens/{token_id}') or path.startswith('/api/v2/test')
            invalid = method in ('patch', 'post') and path not in ('/api/console/start-all', '/api/console/stop-all', '/api/console/catalog/reset', '/api/v1/realtime-tickets', '/api/v2/runs/{run_id}/cancel', '/api/v2/runs/{run_id}/next') or path in ('/api/v2/signals', '/api/v2/runs', '/api/v2/runs/{run_id}/events', '/api/v2/operations/{operation_id}/plan', '/api/v1/points/{point_id}/history', '/api/v1/points/{point_id}/waveform')
            for code, enabled in (('404', not_found), ('422', invalid)):
                if enabled:
                    op['responses'].setdefault(code, {'description': '资源不可用' if code == '404' else '请求校验失败；可能为error对象或FastAPI detail对象', 'content': {'application/json': {'schema': {}}}})
            if path == '/api/console/demo/840/prepare':
                op['responses']['409'] = {'description': '存在活动设备任务', 'content': {'application/json': {'schema': ref('ApiError')}}}
            if path == '/api/console/catalog/sync':
                op['responses']['502'] = {'description': '外部目录请求失败', 'content': {'application/json': {'schema': {}}}}
            success = '202' if method == 'post' and (path.endswith('/runs') or path.endswith('/next')) else '200'
            schema = ref('SignalSampleEnvelope') if path == '/api/v2/signals/{signal_id}' else ref('WaveformEnvelope') if path.endswith('/waveform') and path.startswith('/api/v2') else ref('BatchEnvelope') if path == '/api/v2/signals' else ref('Envelope') if path.startswith('/api/v2') else {'type': 'array', 'items': obj()} if path == '/api/console/channels' else obj()
            if path in ('/api/v2', '/api/v2/twin'): schema = ref('TwinEnvelope')
            if path == '/api/v2/operations/{operation_id}': schema = ref('OperationEnvelope')
            if path == '/api/v2/operations/{operation_id}/plan': schema = ref('PlanEnvelope')
            if path in ('/api/v2/runs/{run_id}', '/api/v2/runs/{run_id}/cancel', '/api/v2/operations/{operation_id}/runs') or path == '/api/v2/runs/{run_id}/next' and method == 'post': schema = ref('RunEnvelope')
            if path == '/api/v2/runs/{run_id}/observation': schema = ref('ObservationEnvelope')
            if path == '/api/console/channels': schema = {'type': 'array', 'items': ref('Channel')}
            if path.startswith('/api/console/channels/'): schema = ref('Channel')
            op['responses'][success] = {'description': '受理成功，需继续轮询或订阅任务状态' if success == '202' else '成功（完整字段见 openapi.json / examples.json）', 'content': {'application/json': {'schema': schema}}}
            if path.startswith('/api/v2'):
                op['responses'][success]['headers'] = {'X-Request-ID': {'description': '本次请求编号', 'schema': {'type': 'string'}}}
            if (path.endswith('/runs') and method == 'post') or (path.endswith('/next') and method == 'post'):
                op.setdefault('parameters', []).append(header('Idempotency-Key', '1至128字符；同actor同键只能绑定同一请求。', True, minLength=1, maxLength=128))
            if (path, method) in dynamic:
                op['requestBody'] = body(ref(dynamic[path, method]))
            for p in op.get('parameters', []):
                if p['in'] == 'path':
                    p['description'] = '使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。' if p['name'] in ('point_id', 'signal_id') else '资源标识；从对应列表或创建响应获取。'
                if p['name'] == 'limit':
                    p['schema'].update(minimum=1, maximum=500 if path.endswith('/events') else 5000 if path.endswith('/history') else 100)
            if path.endswith('/stream'):
                op.setdefault('parameters', []).append(header('Last-Event-ID', '格式runId:整数；仅延续编号，不重放历史。'))
                op['responses']['200']['content'] = {'text/event-stream': {'schema': {'type': 'string'}}}
    assert seen == source_routes, (seen ^ source_routes)
    # Verify local schema refs, operation IDs, and request-body schemas are resolved.
    ids = [op['operationId'] for item in spec['paths'].values() for op in item.values()]
    assert len(ids) == len(set(ids))
    def walk(value):
        if isinstance(value, dict):
            if '$ref' in value and value['$ref'].startswith('#/'):
                target = spec
                for bit in value['$ref'][2:].split('/'):
                    target = target[bit.replace('~1', '/').replace('~0', '~')]
            for child in value.values(): walk(child)
        elif isinstance(value, list):
            for child in value: walk(child)
    walk(spec)
    (output / 'openapi.json').write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def fmt_schema(s: dict) -> str:
        if '$ref' in s:
            return s['$ref'].rsplit('/', 1)[-1]
        if 'const' in s:
            return f"常量 `{s['const']}`"
        if 'anyOf' in s:
            parts = [fmt_schema(x) for x in s['anyOf'] if x.get('type') != 'null']
            nullable = any(x.get('type') == 'null' for x in s['anyOf'])
            base = ' / '.join(parts) or 'any'
            return f"{base}（可为 null）" if nullable else base
        t = s.get('type', 'any')
        if isinstance(t, list):
            t = ' / '.join(t)
        if t == 'array':
            item_t = fmt_schema(s.get('items', {})) if s.get('items') else 'any'
            t = f'array<{item_t}>'
        constraints = []
        if 'enum' in s:
            constraints.append('可选: ' + ' / '.join(f'`{v}`' for v in s['enum']))
        if 'minLength' in s or 'maxLength' in s:
            lo, hi = s.get('minLength', ''), s.get('maxLength', '')
            constraints.append(f'长度 {lo}～{hi}' if lo != '' and hi != '' else f'最长 {hi}' if hi != '' else f'最短 {lo}')
        if 'minimum' in s or 'maximum' in s or 'exclusiveMinimum' in s:
            lo = f'>{s["exclusiveMinimum"]}' if 'exclusiveMinimum' in s else (f'≥{s["minimum"]}' if 'minimum' in s else '')
            hi = f'≤{s["maximum"]}' if 'maximum' in s else ''
            constraints.append('范围 ' + '，'.join(x for x in (lo, hi) if x))
        if 'minItems' in s:
            constraints.append(f'至少 {s["minItems"]} 项')
        if 'default' in s and s['default'] is not None:
            constraints.append(f'默认 `{s["default"]}`')
        return f'`{t}`' + ('（' + '；'.join(constraints) + '）' if constraints else '')

    COMMON_V2_ERRORS = {'401', '403', '429', '503'}
    lines = [
        '# 模拟器 API 逐接口参考',
        '',
        '> 本文件由 `scripts/build-api-docs.py` 直接从 FastAPI 路由与源码契约自动生成，覆盖全部 '
        f'{len(seen)} 个 HTTP 接口与 31 项 840 启动参数。概念指南、认证流水线、状态机与 WebSocket 协议请先阅读 [API 开发指南](README.md)。',
        '>',
        '> 完整 JSON Schema 见 [openapi.json](openapi.json)，实测捕获响应与 SSE 帧见 [examples.json](examples.json)。',
        '',
        '## 通用约定',
        '',
        '- **媒体类型**：除 `GET /api/v2/runs/{run_id}/stream` 返回 `text/event-stream` 外，所有接口均使用 `application/json`。',
        '- **通用请求头（`/api/v2/*`）**：可选携带 `X-Request-ID`（最长 128 字符，仅允许字母、数字及 `._:-`），用于日志追踪。',
        '- **通用错误响应（`/api/v2/*`）**：`401` 缺少或无效凭据；`403` 权限或模块拒绝；`429` 限流（按 `Retry-After` 退避）；`503` 凭据未配置（观测接口亦可能表示观测暂时不可用）。下文各接口仅列出特定状态码。',
        '',
        '## 接口速查表',
        '',
        '| 分组 | 方法与路径 | 说明 | 认证 |',
        '| --- | --- | --- | --- |',
    ]
    for tag in [t['name'] for t in spec['tags']]:
        for path, item in spec['paths'].items():
            for method, op in item.items():
                if op['tags'] != [tag]:
                    continue
                auth_short = '无（本机）' if not path.startswith('/api/v2') else ('可选 / Bearer' if len(op.get('security', [])) > 1 else '必须 Bearer')
                lines.append(f"| {tag} | `{method.upper()} {path}` | {op['summary']} | {auth_short} |")
    lines += ['', '---', '']

    for tag in [t['name'] for t in spec['tags']]:
        lines += [f'## {tag}', '']
        for path, item in spec['paths'].items():
            for method, op in item.items():
                if op['tags'] != [tag]:
                    continue
                success = '202' if method == 'post' and (path.endswith('/runs') or path.endswith('/next')) else '200'
                scopes_txt = ('；基础 Scope：' + '、'.join(f'`{sc}`' for sc in op['x-required-scopes'])) if op.get('x-required-scopes') else ''
                lines += [
                    f'### `{method.upper()} {path}` — {op["summary"]}',
                    '',
                    op['description'],
                    '',
                    f"- **认证**：{op['x-auth-mode']}{scopes_txt}",
                ]
                if path.endswith('/stream'):
                    lines.append('- **响应类型**：`text/event-stream`')
                # Route-specific responses
                resp_parts = []
                for code, r in op['responses'].items():
                    if path.startswith('/api/v2') and code in COMMON_V2_ERRORS:
                        continue
                    resp_parts.append(f"`{code}` {r['description']}")
                if path.startswith('/api/v2'):
                    resp_parts.append('以及通用 v2 错误（`401`/`403`/`429`/`503`）')
                lines.append('- **状态码**：' + '；'.join(resp_parts))
                lines.append('')

                params = [p for p in op.get('parameters', []) if p['name'] != 'X-Request-ID']
                if params:
                    lines += ['**请求参数**', '', '| 参数 | 位置 | 必填 | 类型与约束 | 说明 |', '| --- | --- | --- | --- | --- |']
                    for p in params:
                        desc = p.get('description', '').replace('\n', ' ') or '—'
                        lines.append(f"| `{p['name']}` | {p['in']} | {'是' if p.get('required') else '否'} | {fmt_schema(p.get('schema', {}))} | {desc} |")
                    lines.append('')

                if 'requestBody' in op:
                    bs = op['requestBody']['content']['application/json']['schema']
                    resolved = schemas[bs['$ref'].rsplit('/', 1)[-1]] if '$ref' in bs else bs
                    props = resolved.get('properties', {})
                    req_fields = set(resolved.get('required', []))
                    if props:
                        lines += ['**JSON 请求体**', '', '| 字段 | 必填 | 类型与约束 |', '| --- | --- | --- |']
                        for fname, fschema in props.items():
                            lines.append(f"| `{fname}` | {'是' if fname in req_fields else '否'} | {fmt_schema(fschema)} |")
                        lines.append('')
                    else:
                        lines += ['**JSON 请求体**（动态 JSON 对象，详见 [API 开发指南](README.md)）', '']

    lines += [
        '---',
        '',
        '## 附录：`laser.840.start.v1` 可覆盖参数表（自动提取）',
        '',
        '> 以下 31 项参数直接从 `tools/kuyuan_simulator/tasks.py:parameter_schema()` 提取。`laser.840.stop.v1` 不接受任何非空参数覆盖。',
        '> 额外跨字段约束：`doublingLock.lockThresholdPeakFraction.0 < doublingLock.lockThresholdPeakFraction.1`。',
        '',
        '| 参数键 (`key`) | 名称 | 类型 | 默认值 | 约束 / 可选值 | 单位 |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for param in parameter_schema():
        default_val = '`null`' if param['default'] is None else f"`{param['default']}`"
        if param['type'] == 'enum':
            constraint = ' / '.join(f'`{c}`' for c in param['enum'])
        elif param['type'] == 'number':
            constraint = f"`{param['minimum']}`～`{param['maximum']}`（步长 `{param['step']}`）"
            if param.get('nullable'):
                constraint += '；可为 `null`'
        else:
            constraint = '`true` / `false`'
        unit = param.get('unit') or '—'
        lines.append(f"| `{param['key']}` | {param['label']} | `{param['type']}` | {default_val} | {constraint} | {unit} |")
    lines.append('')
    (output / 'REFERENCE.md').write_text('\n'.join(lines), encoding='utf-8')
    print(f'Generated {len(seen)} HTTP operations; refs and operationIds verified.')


if __name__ == '__main__':
    main()
