"""Production Kuyuan protocol validation; no simulator/runtime dependencies."""
from urllib.parse import quote
import math


def signal_metadata(signal, wire_kind):
    """Validate explicit semantic types without guessing from signal names/values."""
    kind = signal.get('valueType', 'waveform' if wire_kind == 'waveform' else 'number')
    if kind not in ('number', 'boolean', 'waveform') or (kind == 'waveform') != (wire_kind == 'waveform'):
        raise ValueError('valueType 与 dataType 不匹配或尚不支持')
    metadata = {'valueType': kind}
    if 'role' in signal:
        if not isinstance(signal['role'], str):
            raise ValueError('信号 role 必须为字符串')
        metadata['role'] = signal['role']
    for field, text_key in (('enum', 'label'), ('enumCode', 'code')):
        if field not in signal:
            continue
        entries = signal[field]
        if not isinstance(entries, list) or kind == 'waveform':
            raise ValueError(field + ' 必须为标量的枚举列表')
        result, seen = [], set()
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get(text_key), str) or not entry[text_key].strip():
                raise ValueError(field + ' 缺少有效文本')
            value = entry.get('value')
            if kind == 'boolean':
                if not (type(value) is bool or type(value) in (int, float) and value in (0, 1)):
                    raise ValueError('布尔枚举只接受 true/false 或 0/1')
                value = bool(value)
            elif type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError('数值枚举必须为有限数字')
            if value in seen:
                raise ValueError(field + ' 存在重复值')
            seen.add(value)
            result.append({'value': value, text_key: entry[text_key]})
        metadata[field] = result
    return kind, metadata

def normalize_legacy_catalog(raw: dict) -> dict:
    """Validate the complete batch before changing persistent state."""
    if not isinstance(raw, dict) or not isinstance(raw.get("modules"), list):
        raise ValueError("目录缺少模块列表")
    if not raw.get("system", {}).get("systemId"):
        raise ValueError("目录缺少系统标识，保留已有目录")
    result = {
        "system": raw["system"],
        "modules": [],
        "devices": [],
        "points": [],
        "links": raw.get("links", {}),
        "schemaVersion": raw.get("schemaVersion"),
    }
    seen = {kind: set() for kind in ("moduleId", "deviceId", "pointId")}

    def identity(item, key):
        value = item.get(key)
        if not isinstance(value, str) or not value.strip() or value in seen[key]:
            raise ValueError(f"目录存在空或重复 {key}")
        seen[key].add(value)
        if not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError("目录对象缺少名称")
        return value

    for module in raw["modules"]:
        mid = identity(module, "moduleId")
        if not isinstance(module.get("devices"), list):
            raise ValueError("模块设备列表不完整")
        result["modules"].append({k: v for k, v in module.items() if k != "devices"})
        for device in module["devices"]:
            did = identity(device, "deviceId")
            if not isinstance(device.get("points"), list):
                raise ValueError("设备测点列表不完整")
            if device.get("pointCount", len(device["points"])) != len(device["points"]):
                raise ValueError("设备声明的测点数量与目录不一致")
            result["devices"].append({**{k: v for k, v in device.items() if k != "points"}, "moduleId": mid})
            for point in device["points"]:
                identity(point, "pointId")
                if point.get("dataType") not in {"number", "boolean", "waveform"}:
                    raise ValueError("不支持的测点类型")
                if not isinstance(point.get("links"), dict) or not isinstance(point.get("access"), dict):
                    raise ValueError("测点缺少能力或链接")
                threshold = next(
                    (
                        s.get("telemetry", {}).get("staleAfterS")
                        for s in device.get("sources", [])
                        if s.get("dataSourceId") == point.get("sourceRef", {}).get("dataSourceId")
                    ),
                    None,
                )
                result["points"].append(
                    {
                        **{k: v for k, v in point.items() if k != "current"},
                        "deviceId": did,
                        "moduleId": mid,
                        "staleAfterS": threshold or 30,
                        "enum": {
                            str(e["value"]).lower(): e["label"]
                            for e in point.get("enum", [])
                            if isinstance(e, dict) and "value" in e and "label" in e
                        },
                    }
                )
        if module.get("deviceCount", len(module["devices"])) != len(module["devices"]):
            raise ValueError("模块设备数量不一致")
        if module.get("pointCount", sum(len(d["points"]) for d in module["devices"])) != sum(
            len(d["points"]) for d in module["devices"]
        ):
            raise ValueError("模块测点数量不一致")
    return result

def api_entry_url(value):
    from urllib.parse import urlsplit, urlunsplit
    p = urlsplit(value.strip())
    if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password or p.fragment:
        raise ValueError('请输入不含凭据的 HTTP/HTTPS API 地址')
    path = p.path.rstrip('/')
    if not path:
        path = '/api/v2'
    return urlunsplit((p.scheme, p.netloc, path, p.query, ''))


def is_v2_catalog(catalog):
    return catalog.get('protocolVersion') == 2


def unwrap_v2(raw):
    if not isinstance(raw, dict) or 'error' in raw or not isinstance(raw.get('data'), dict):
        raise ValueError('响应不是有效 v2 data 信封')
    if not isinstance(raw.get('meta', {}), dict):
        raise ValueError('响应 meta 必须为对象')
    version = raw.get('meta', {}).get('apiVersion')
    if version is not None and str(version) != '2':
        raise ValueError('不支持的 API 版本')
    return raw['data']


def normalize_catalog(raw, discovery_links=None):
    """Validate a complete authoritative tree; never infer absence from bad data."""
    if isinstance(raw, dict) and 'modules' in raw and 'data' not in raw:
        result = normalize_legacy_catalog(raw)
        result['protocolVersion'] = 1
        result['systems'] = []
        return result
    data = unwrap_v2(raw)
    if data.get('schemaVersion') != 'twin.v1' or not isinstance(data.get('systems'), list):
        raise ValueError('v2 目录必须包含 twin.v1 和完整 systems 列表')
    links = dict(discovery_links or {})
    if not isinstance(raw.get('links', {}), dict):
        raise ValueError('目录 links 格式错误')
    links.update(raw.get('links', {}))
    template = links.get('signals')
    if not isinstance(template, str) or '{signalId}' not in template:
        raise ValueError('目录缺少 signals 查询链接')
    result = {'protocolVersion': 2, 'schemaVersion':'twin.v1', 'systems':[], 'modules':[], 'devices':[], 'points':[], 'links':links, 'tree':[]}
    seen = {kind:set() for kind in ('systemId','moduleId','deviceId','signalId')}

    def identity(item, field, name_field='name'):
        if not isinstance(item, dict):
            raise ValueError('目录项必须为对象')
        key, name = item.get(field), item.get(name_field)
        if not isinstance(key, str) or not key.strip() or key != key.strip() or len(key) > 500 or key in seen[field]:
            raise ValueError('空或重复的 ' + field)
        if not isinstance(name, str) or not name.strip():
            raise ValueError('目录对象缺少名称 ' + field)
        seen[field].add(key)
        return key, name.strip()

    def children(item, field):
        value = item.get(field)
        if not isinstance(value, list):
            raise ValueError('目录缺少完整 ' + field + ' 列表')
        if len(value) > 5000:
            raise ValueError('目录超过 5000 项限制')
        return value

    def count(item, field, value):
        if field in item and (type(item[field]) is not int or item[field] != value):
            raise ValueError('目录声明的 ' + field + ' 与实际不一致')

    for system in data['systems']:
        sid, sname = identity(system, 'systemId')
        modules = children(system, 'modules')
        result['systems'].append({'systemId':sid, 'name':sname})
        stree = {'systemId':sid, 'name':sname, 'modules':[]}
        system_devices = 0
        for module in modules:
            mid, mname = identity(module, 'moduleId')
            devices = children(module, 'devices')
            result['modules'].append({'moduleId':mid, 'systemId':sid, 'name':mname, **{key:module[key] for key in ('template','ready','slots','workflowTargetIds') if key in module}})
            mtree = {'moduleId':mid, 'name':mname, 'devices':[]}
            module_signals = 0
            for device in devices:
                did, dname = identity(device, 'deviceId', 'displayName')
                signals = children(device, 'signals')
                state = device.get('state')
                if state not in ('registered','connected','verified'):
                    raise ValueError('设备 state 不符合可见性约定')
                shared = {'deviceId':did, 'moduleId':mid, 'systemId':sid, 'connectionState':device.get('connectionState','unknown')}
                result['devices'].append({**shared, 'name':dname, **{key:device[key] for key in ('state','driver','group') if key in device}})
                dtree = {'deviceId':did, 'name':dname, 'points':[]}
                for signal in signals:
                    pid, pname = identity(signal, 'signalId', 'label')
                    signal_key = signal.get('signal')
                    if not isinstance(signal_key, str) or not signal_key.strip() or pid != did + ':' + signal_key or ',' in pid:
                        raise ValueError('signalId 必须与所属 deviceId 和 signal 一致，且不含逗号')
                    wire_kind = signal.get('dataType')
                    if wire_kind not in ('scalar','waveform'):
                        raise ValueError('不支持的信号 dataType')
                    unit = signal.get('unit', '')
                    if not isinstance(unit, str):
                        raise ValueError('信号 unit 必须为字符串')
                    value_kind, metadata = signal_metadata(signal, wire_kind)
                    point = {**shared, 'pointId':pid, 'signalId':pid, 'signal':signal.get('signal'), 'name':pname, 'unit':unit,
                             'dataType':value_kind, 'wireDataType':wire_kind, **metadata,
                             'links':{'latest':template.replace('{signalId}',quote(pid, safe=':'))},
                             'access':{'read':True, 'waveform':False, 'preview':wire_kind=='waveform'}, 'staleAfterS':30}
                    if wire_kind == 'waveform':
                        signal_links = signal.get('links', {})
                        if not isinstance(signal_links, dict):
                            raise ValueError('波形信号 links 格式错误')
                        link = signal_links.get('waveform') or point['links']['latest'].rstrip('/') + '/waveform'
                        if not isinstance(link, str):
                            raise ValueError('波形查询链接格式错误')
                        point['links']['waveform'] = link
                        point['access']['waveform'] = True
                    result['points'].append(point)
                    dtree['points'].append({'name':pname,'unit':unit,'dataType':point['dataType']})
                mtree['devices'].append(dtree)
                module_signals += len(signals)
            stree['modules'].append(mtree)
            system_devices += len(devices)
            count(module,'deviceCount',len(devices))
            count(module,'signalCount',module_signals)
        count(system,'moduleCount',len(modules))
        count(system,'deviceCount',system_devices)
        result['tree'].append(stree)
    if any(len(result[k]) > 5000 for k in ('systems','modules','devices','points')):
        raise ValueError('目录超过 5000 项限制')
    return result
