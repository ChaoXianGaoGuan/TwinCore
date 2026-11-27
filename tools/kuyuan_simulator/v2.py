"""V2 twin/signal facade for the independent local simulator."""
from __future__ import annotations

import copy
import uuid
from collections import OrderedDict
from urllib.parse import unquote

from fastapi import Query, Request
from fastapi.responses import JSONResponse

from elementary.services.kuyuan_catalog import normalize_catalog


def internal_catalog(raw):
    if isinstance(raw,dict) and 'modules' in raw and 'data' not in raw:
        return raw
    parsed = normalize_catalog(raw)
    source = raw.get('data', raw)
    source_modules = {m['moduleId']:m for s in source['systems'] for m in s['modules']}
    source_devices = {d['deviceId']:d for m in source_modules.values() for d in m['devices']}
    source_signals = {s['signalId']:s for d in source_devices.values() for s in d['signals']}
    systems = parsed['systems']
    result = {'system':systems[0] if systems else {'systemId':'simulator-empty','name':'模拟目录'},
              'v2Systems':copy.deepcopy(systems), 'modules':[], 'schemaVersion':'simulator.internal.v2'}
    for module in parsed['modules']:
        entry = {**module,'devices':[]}
        if 'configuration' in source_modules[module['moduleId']]:
            entry['configuration'] = copy.deepcopy(source_modules[module['moduleId']]['configuration'])
        for device in [d for d in parsed['devices'] if d['moduleId']==module['moduleId']]:
            node = {**device,'points':[]}
            node['assetId'] = source_devices[device['deviceId']].get('assetId', '')
            for point in [p for p in parsed['points'] if p['deviceId']==device['deviceId']]:
                item = {**point,'access':{'read':True,'history':False,'waveform':point['dataType']=='waveform'},'links':{}}
                for key in ('precision', 'range'):
                    if key in source_signals[point['pointId']]:
                        item[key] = copy.deepcopy(source_signals[point['pointId']][key])
                if 'pointId' in source_signals[point['pointId']]:
                    item['catalogPointId'] = copy.deepcopy(source_signals[point['pointId']]['pointId'])
                node['points'].append(item)
            node['pointCount'] = len(node['points'])
            entry['devices'].append(node)
        entry['deviceCount'] = len(entry['devices'])
        entry['pointCount'] = sum(len(d['points']) for d in entry['devices'])
        result['modules'].append(entry)
    return result


def endpoint_summary(devices):
    connected = sum(d['connectionState'] == 'running' for d in devices)
    total = len(devices)
    physical = {('asset', d['assetId']) if d.get('assetId') else ('device', d['deviceId']) for d in devices}
    return {'endpointCount':total, 'physicalDeviceCount':len(physical),
            'connection':{'state':'connected' if total and connected == total else 'partial' if connected else 'disconnected',
                          'connected':connected, 'total':total}}


def twin_and_ids(simulator):
    raw = simulator.raw_catalog
    if getattr(simulator,'v2_catalog_ref',None) is not raw:
        simulator.v2_catalog_ref=raw
        simulator.v2_sample_cache=OrderedDict()
        simulator.v2_frame_cache=OrderedDict()
    systems = copy.deepcopy(raw.get('v2Systems') or ([raw['system']] if raw.get('modules') else []))
    lookup = {}
    metadata = {}
    for system in systems:
        system['modules'] = []
        for module in raw['modules']:
            if module.get('systemId',raw['system']['systemId']) != system['systemId']:
                continue
            entry = {'moduleId':module['moduleId'],'name':module['name'],'template':module.get('template','custom'),
                     'ready':module.get('ready',bool(module['devices'])),'slots':module.get('slots',[]),
                     'workflowTargetIds':module.get('workflowTargetIds',[]),'devices':[]}
            entry['configuration'] = copy.deepcopy(module.get('configuration', {'complete':bool(entry['ready']), 'issues':[]}))
            for device in module['devices']:
                running = any(simulator.channels[p['pointId']].running for p in device['points'])
                if hasattr(simulator, 'devices'):
                    running = simulator.devices.online(device['deviceId'])
                node = {'deviceId':device['deviceId'],'displayName':device['name'],'driver':device.get('driver','simulator'),
                        'state':'registered','group':device.get('group',''),'assetId':device.get('assetId',''),
                        'connectionState':simulator.devices.connection_state(device['deviceId']) if hasattr(simulator,'devices') else 'running' if running else 'disconnected','signals':[]}
                for point in device['points']:
                    pid = point['pointId']
                    sid = point.get('signalId') or (device['deviceId'] + ':' + pid)
                    node['signals'].append({'signalId':sid,'signal':point.get('signal') or pid,'label':point['name'],
                                            'unit':point.get('unit',''),'dataType':'waveform' if point['dataType']=='waveform' else 'scalar',
                                            'valueType':point['dataType'],
                                            **{key:copy.deepcopy(point[key]) for key in ('enum','enumCode','role','precision','range') if key in point}})
                    node['signals'][-1]['pointId'] = copy.deepcopy(point.get('catalogPointId', pid))
                    lookup[sid] = pid
                    metadata[sid]=node['signals'][-1]
                entry['devices'].append(node)
            entry['deviceCount'] = len(entry['devices'])
            entry['signalCount'] = sum(len(d['signals']) for d in entry['devices'])
            entry.update(endpoint_summary(entry['devices']))
            system['modules'].append(entry)
        system['moduleCount'] = len(system['modules'])
        system['deviceCount'] = sum(len(m['devices']) for m in system['modules'])
        system.update(endpoint_summary([d for m in system['modules'] for d in m['devices']]))
    simulator.v2_signal_metadata=metadata
    return {'schemaVersion':'twin.v1','systems':systems}, lookup


def signal_sample(simulator, signal_id, timestamp=None, frames=None):
    _, lookup = twin_and_ids(simulator)
    pid = lookup.get(signal_id)
    if pid is None:
        return None
    timestamp = simulator.clock() if timestamp is None else timestamp
    channel = simulator.channels[pid]
    fault = simulator.devices.faults.get(channel.deviceId) if hasattr(simulator,'devices') else None
    if fault == 'no_data':
        return None
    sample = None if fault in ('stale_data','bad_quality') else simulator.sample(pid,timestamp,count=True,waveforms=frames)
    if sample is None:
        cached=simulator.v2_sample_cache.get(signal_id)
        if not cached:
            return None
        return {**copy.deepcopy(cached),'quality':'bad' if fault=='bad_quality' else 'stale','stale':fault!='bad_quality'}
    result = {'signalId':signal_id,'deviceId':channel.deviceId,'signal':signal_id.partition(':')[2],
              'value':sample['value'],
              'unit':channel.unit,'at':sample['timestamp'],'quality':'good','stale':False,
              'dataType':'waveform' if channel.dataType=='waveform' else 'scalar','valueType':channel.dataType,
              'role':'waveform' if channel.dataType=='waveform' else 'monitor','simulated':True}
    result.update({key:copy.deepcopy(simulator.v2_signal_metadata[signal_id][key]) for key in ('label','role','precision','range','enum','enumCode') if key in simulator.v2_signal_metadata[signal_id]})
    if channel.dataType=='waveform':
        values = simulator.waveform_samples(pid,timestamp,frames)
        if not values:
            return None
        result['preview'] = {'count':len(values),'min':min(values),'max':max(values),'mean':sum(values)/len(values)}
    simulator.v2_sample_cache[signal_id]=copy.deepcopy(result)
    simulator.v2_sample_cache.move_to_end(signal_id)
    while len(simulator.v2_sample_cache)>5000:
        simulator.v2_sample_cache.popitem(last=False)
    return result


def attach_v2(app, simulator):
    from .service import utc_iso
    def envelope(data, links=None):
        from .partner_policy import current_request_id
        return {'data':data,'links':links or {},'meta':{'requestId':current_request_id(),'apiVersion':'2','generatedAt':utc_iso(simulator.clock())}}

    def visible(tree,request):
        grant=getattr(request.state,'partner_grant',None)
        if not grant or grant.get('allowedModules') is None:return tree
        result=copy.deepcopy(tree)
        for system in result['systems']:
            for module in system['modules']:
                module['devices']=[d for d in module['devices'] if app.state.partner_module_allowed(grant,d['deviceId'])]
                module['deviceCount']=len(module['devices'])
                module['signalCount']=sum(len(d['signals']) for d in module['devices'])
                module.update(endpoint_summary(module['devices']))
            system['modules']=[m for m in system['modules'] if m['devices'] or m['moduleId'] in grant['allowedModules']]
            system['moduleCount']=len(system['modules'])
            system['deviceCount']=sum(m['deviceCount'] for m in system['modules'])
            system.update(endpoint_summary([d for m in system['modules'] for d in m['devices']]))
        result['systems']=[s for s in result['systems'] if s['modules']]
        return result

    @app.get('/api/v2')
    async def entry(request:Request):
        with simulator.lock:
            tree,_=twin_and_ids(simulator)
            tree=visible(tree,request)
        policy=app.state.partner_auth_policy()
        testing=app.state.task_simulator.partner_policy['testMode']
        return envelope({**tree,'name':'酷原 v2 本机模拟器','apiVersion':'2','capabilities':{'twin':True,'signals':True,'operations':True,'tasks':True,'observation':True,
                         'design':False,'statePreview':False,'skipCompleted':False,'testMode':testing,'debug':False},'auth':policy,
                         'dispatchableOperations':['laser.840.start.v1','laser.840.stop.v1'],'supportedSystemIds':['ultrastable-cavity'],
                         'conventions':{'envelope':'{data, links, meta}','time':'ISO-8601 UTC',
                                        'error':'{error:{code,message,details,retryable}, meta}','plannedDevicesVisible':False}},
                        {'self':'/api/v2','health':'/api/v2/health','operations':'/api/v2/operations','runs':'/api/v2/runs','twin':'/api/v2/twin','signals':'/api/v2/signals/{signalId}','openapi':'/openapi.json'})

    @app.get('/api/v2/twin')
    async def twin(request:Request):
        with simulator.lock:
            tree, _ = twin_and_ids(simulator)
            tree=visible(tree,request)
            return envelope(tree,{'self':'/api/v2/twin','signals':'/api/v2/signals/{signalId}','signalsBatch':'/api/v2/signals?ids={deviceId}:{signal},{deviceId}:{signal}'})

    @app.get('/api/v2/signals')
    async def batch(ids: str = Query(min_length=1,max_length=2000)):
        with simulator.lock:
            requested=list(dict.fromkeys(ids.split(',')))
            if len(requested)>50 or any(not sid for sid in requested):
                return JSONResponse({'error':{'code':'invalid_parameters','message':'每批必须为1至50个有效信号标识','details':[],'retryable':False},'meta':envelope({})['meta']},status_code=422)
            items = []
            now, frames = simulator.clock(), {}
            for sid in requested:
                sample = signal_sample(simulator,sid,now,frames)
                items.append({**sample,'signalId':sid,'ok':True} if sample is not None else
                             {'signalId':sid,'ok':False,'error':{'code':'signal_unavailable','message':'该模拟信号未启动或不存在','details':[],'retryable':False}})
            return envelope({'items':items,'count':len(items)})

    @app.get('/api/v2/signals/{signal_id:path}/waveform')
    async def waveform(signal_id: str):
        with simulator.lock:
            sid = unquote(signal_id)
            _, lookup = twin_and_ids(simulator)
            try:
                channel=simulator.channels[lookup[sid]]
                if hasattr(simulator,'devices') and simulator.devices.faults.get(channel.deviceId) in ('stale_data','bad_quality','no_data'):
                    raise LookupError('模拟信号不可用')
                frame = simulator.waveform(lookup[sid])
            except (KeyError, ValueError, LookupError):
                cached=simulator.v2_frame_cache.get(sid)
                fault=simulator.devices.faults.get(simulator.channels[lookup[sid]].deviceId) if sid in lookup and hasattr(simulator,'devices') else None
                if cached and fault!='no_data':
                    return envelope({**copy.deepcopy(cached),'quality':'bad' if fault=='bad_quality' else 'stale','stale':fault!='bad_quality'})
                return JSONResponse({'error':{'code':'signal_unavailable','message':'该模拟波形未启动或不存在','details':[],'retryable':False},'meta':envelope({})['meta']},status_code=404)
            values = frame['samples']
            channel = simulator.channels[lookup[sid]]
            result={'signalId':sid,'deviceId':channel.deviceId,'at':frame['timestamp'],
                             'unit':channel.unit,'samples':values,'source':frame['source'],
                             'dataType':'waveform','valueType':'waveform','quality':'good','stale':False,
                             'role':'waveform','label':channel.name,'signal':sid.partition(':')[2],
                             'sampleRate':None,'frameId':frame.get('frameId'),
                             'analysis':{'peak':max(values),'peakIndex':values.index(max(values)),
                                         'minimum':min(values),'maximum':max(values),'peakToPeak':max(values)-min(values),
                                         'mean':sum(values)/len(values),'sampleCount':len(values)}}
            simulator.v2_frame_cache[sid]=copy.deepcopy(result)
            simulator.v2_frame_cache.move_to_end(sid)
            while len(simulator.v2_frame_cache)>32:simulator.v2_frame_cache.popitem(last=False)
            return envelope(result)

    @app.get('/api/v2/signals/{signal_id:path}')
    async def signal(signal_id: str):
        with simulator.lock:
            sample = signal_sample(simulator,unquote(signal_id))
            if sample is None:
                return JSONResponse({'error':{'code':'signal_unavailable','message':'该模拟信号未启动或不存在','details':[],'retryable':False},'meta':envelope({})['meta']},status_code=404)
            return envelope(sample)
