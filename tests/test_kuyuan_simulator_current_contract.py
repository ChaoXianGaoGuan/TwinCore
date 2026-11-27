import copy
import json

from fastapi.testclient import TestClient

from test_kuyuan_simulator_tasks import app, AUTH, START, configure, wait


def test_inline_entry_batch_shape_faults_and_stale_cache(app):
    with TestClient(app) as client:
        entry=client.get('/api/v2').json()
        assert entry['data']['systems'] and entry['links']['twin']=='/api/v2/twin'
        assert 'signalsBatch' not in entry['links']
        assert 'signalsBatch' in client.get(entry['links']['twin']).json()['links']
        pid='2-1544.amp:amp_total_current';device='2-1544.amp'
        first=client.get('/api/v2/signals',params={'ids':pid}).json()['data']['items'][0]
        assert first['ok'] and first['quality']=='good' and first['valueType']=='number'
        assert 'data' not in first
        client.patch('/api/console/devices/'+device,json={'online':False})
        cached=client.get('/api/v2/signals/'+pid).json()['data']
        assert cached['quality']=='stale' and cached['stale']
        assert cached['at']==first['at'] and cached['value']==first['value']
        for fault,quality in [('connection_error','stale'),('stale_data','stale'),('bad_quality','bad')]:
            assert client.patch('/api/console/devices/'+device,json={'online':True,'fault':fault}).status_code==200
            sample=client.get('/api/v2/signals/'+pid).json()['data']
            assert sample['quality']==quality and sample['at']==first['at']
            tree=client.get('/api/v2/twin').json()['data']
            actual=next(d for s in tree['systems'] for m in s['modules'] for d in m['devices'] if d['deviceId']==device)
            assert actual['connectionState']==('error' if fault=='connection_error' else 'running')
        client.patch('/api/console/devices/'+device,json={'fault':'no_data'})
        assert client.get('/api/v2/signals/'+pid).status_code==404
        client.patch('/api/console/devices/'+device,json={'fault':'none'})
        assert client.get('/api/v2/signals/'+pid).json()['data']['quality']=='good'
        assert client.get('/api/v2/signals',params={'ids':','.join('D:'+str(n) for n in range(51))}).status_code==422


def test_plan_revision_is_stable_but_required_and_checks_confirmed_parameters(app,monkeypatch):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.01)
        url='/api/v2/operations/'+START
        plan=client.get(url+'/plan').json()['data'];revision=plan['planRevision']
        assert len(revision)==64
        client.patch('/api/console/channels/precilasers-amp-com6:amp_total_current',json={'center':4.0})
        assert client.get(url+'/plan').json()['data']['planRevision']==revision
        overrides={'doublingLock.sweepRangeVpp':.4}
        changed=client.get(url+'/plan',params={'parameters':json.dumps(overrides)}).json()['data']
        assert changed['planRevision']!=revision
        headers={**AUTH,'Idempotency-Key':'revision-missing'}
        assert client.post(url+'/runs',json={'systemId':'ultrastable-cavity'},headers=headers).status_code==422
        body={'systemId':'ultrastable-cavity','actionId':plan['actions'][0]['actionId'],'parameters':overrides,'expectedPlanRevision':revision}
        response=client.post(url+'/runs',json=body,headers=headers)
        assert response.status_code==409 and response.json()['error']['code']=='plan_revision_conflict'
        assert not app.state.task_simulator.runs
        body['expectedPlanRevision']=changed['planRevision']
        response=client.post(url+'/runs',json=body,headers=headers)
        assert response.status_code==202,response.text
        rid=response.json()['data']['runId'];assert wait(client,rid)['status']=='succeeded'
        engine=app.state.task_simulator;original=engine.plan
        def updated(*args,**kwargs):
            value=original(*args,**kwargs);value['planRevision']='f'*64;return value
        monkeypatch.setattr(engine,'plan',updated)
        assert client.post(url+'/runs',json=body,headers=headers).json()['data']['runId']==rid
        assert client.post(url+'/runs',json=body,headers={**AUTH,'Idempotency-Key':'changed-intent'}).status_code==409
        assert client.post('/api/v2/runs/'+rid+'/next',headers={**AUTH,'Idempotency-Key':'changed-next'}).status_code==409
        engine.get(rid)['plan'].pop('planRevision')
        legacy=client.post('/api/v2/runs/'+rid+'/next',headers={**AUTH,'Idempotency-Key':'legacy-next'})
        assert legacy.status_code==409 and legacy.json()['error']['code']=='plan_revision_missing'


def test_cached_waveform_keeps_capture_time_and_fault_blocks_task(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.01)
        path='/api/v2/signals/precilock-com5:transmission/waveform'
        first=client.get(path).json()['data']
        assert first['quality']=='good' and first['samples'] and first['sampleRate'] is None
        client.patch('/api/console/devices/precilock-com5',json={'fault':'connection_error'})
        cached=client.get(path).json()['data']
        assert cached['quality']=='stale' and cached['at']==first['at'] and cached['samples']==first['samples']
        plan=client.get('/api/v2/operations/'+START+'/plan').json()['data']
        body={'systemId':'ultrastable-cavity','expectedPlanRevision':plan['planRevision']}
        result=client.post('/api/v2/operations/'+START+'/runs',json=body,headers={**AUTH,'Idempotency-Key':'fault-blocked'})
        assert result.status_code==202
        assert wait(client,result.json()['data']['runId'])['status']=='blocked'
        health=client.get('/api/v2/health').json()['data']['devices']
        assert health['byState']['error']==1 and not health['hardwareReady']
