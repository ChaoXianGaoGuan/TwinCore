import time

from fastapi.testclient import TestClient

from test_kuyuan_simulator_tasks import AUTH, START, STOP, configure, post, wait, app


def signal(client, device, name):
    response = client.get('/api/v2/signals/'+device+':'+name)
    assert response.status_code == 200, response.text
    return response.json()['data']


def single(client, action, key, **extra):
    return post(client, body={'systemId':'ultrastable-cavity','actionId':action,**extra}, key=key).json()['data']['runId']


def test_action_and_telemetry_share_current_and_frozen_completion(app):
    with TestClient(app) as client:
        configure(client, actionDurationSec=.25)
        client.patch('/api/console/channels/precilasers-amp-com6:amp_total_current',json={'mode':'constant','center':0,'amplitude':0})
        client.patch('/api/console/devices/precilasers-amp-com6',json={'outputEnabled':True})
        rid = single(client,'ramp-1844-seed','current')
        observed = []
        while True:
            run = client.get('/api/v2/runs/'+rid,headers=AUTH).json()['data']
            observed.append(signal(client,'precilasers-amp-com6','amp_total_current')['value'])
            if run['status'] not in ('queued','running'):break
            time.sleep(.02)
        assert run['status']=='succeeded' and observed[-1]==6.5
        assert any(0 < v < 6.5 for v in observed)
        snapshot = client.get('/api/v2/runs/'+rid+'/observation',headers=AUTH).json()['data']['focus']
        assert snapshot['device']['readings']['amp_total_current']['value']==6.5
        assert signal(client,'1-1844','amp_pd1')['value']==500
        client.patch('/api/console/channels/precilasers-amp-com6:amp_total_current',json={'center':3})
        assert signal(client,'precilasers-amp-com6','amp_total_current')['value']==3
        assert client.get('/api/v2/runs/'+rid+'/observation',headers=AUTH).json()['data']['focus']==snapshot


def test_offline_blocks_and_online_without_telemetry_is_distinct(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.02)
        client.patch('/api/console/devices/precilasers-amp-com6',json={'online':False})
        assert client.get('/api/v2/signals/precilasers-amp-com6:amp_total_current').status_code==404
        plan=client.get('/api/v2/operations/'+START+'/plan').json()['data']
        assert plan['canExecute'] is False and any(b['code']=='device_offline' for b in plan['blockedReasons'])
        rid=single(client,'enable-1844-seed','offline')
        assert wait(client,rid)['status']=='blocked'
        client.patch('/api/console/devices/precilasers-amp-com6',json={'online':True})
        client.post('/api/console/channels/precilasers-amp-com6:amp_total_current/stop')
        rid=single(client,'enable-1844-seed','online-enable')
        assert wait(client,rid)['status']=='succeeded'  # Enable has no required telemetry.
        rid=single(client,'ramp-1844-seed','no-telemetry')
        result=wait(client,rid)
        assert result['status']=='blocked' and result['blockedReasons'][0]['code']=='readback_unavailable'


def test_next_and_inflight_recheck_availability_and_busy(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.2)
        rid=single(client,'enable-1844-seed','enable')
        assert post(client,key='concurrent').status_code==409
        assert wait(client,rid)['status']=='succeeded'
        client.patch('/api/console/devices/precilasers-amp-com6',json={'online':False})
        assert client.get('/api/v2/runs/'+rid+'/next',headers=AUTH).json()['data']['canExecute'] is False
        child=client.post('/api/v2/runs/'+rid+'/next',headers={**AUTH,'Idempotency-Key':'offline-next'}).json()['data']['runId']
        assert wait(client,child)['status']=='blocked'
        client.patch('/api/console/devices/precilasers-amp-com6',json={'online':True})
        rid=single(client,'ramp-1844-seed','running')
        wait(client,rid,'running')
        client.patch('/api/console/devices/precilasers-amp-com6',json={'online':False})
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='device_offline'
        assert not app.state.task_simulator.get(rid)['completedActionIds']


def test_gate_and_faults_use_actual_measurements(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.02)
        client.patch('/api/console/channels/1-1844:amp_pd1',json={'mode':'constant','center':700,'amplitude':0})
        rid=single(client,'verify-1844-amplifier-pd1','gate')
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='gate_failed'
        client.patch('/api/console/devices/precilasers-amp-com6',json={'fault':'current_stuck'})
        client.patch('/api/console/channels/precilasers-amp-com6:amp_total_current',json={'mode':'constant','center':1,'amplitude':0})
        rid=single(client,'ramp-1844-seed','stuck')
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='current_not_reached'
        assert signal(client,'precilasers-amp-com6','amp_total_current')['value']==1
        client.patch('/api/console/devices/precilock-com5',json={'fault':'lock_failure'})
        rid=single(client,'lock-doubling','lock-fail')
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='lock_failed'
        assert signal(client,'precilock-com5','is_lock')['value'] is False


def test_full_preflight_and_single_scope_and_inflight_capture_loss(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.2)
        client.patch('/api/console/devices/2-1544.amp',json={'online':False})
        rid=post(client,key='full-offline').json()['data']['runId']
        assert wait(client,rid)['status']=='blocked'
        rid=single(client,'enable-1844-seed','independent')
        assert wait(client,rid)['status']=='succeeded'
        rid=single(client,'ramp-1844-seed','capture-loss')
        wait(client,rid,'running')
        client.post('/api/console/channels/precilasers-amp-com6:amp_total_current/stop')
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='readback_unavailable'


def test_output_disabled_does_not_raise_current(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.02)
        client.patch('/api/console/devices/precilasers-amp-com6',json={'outputEnabled':False})
        rid=single(client,'ramp-1844-seed','disabled')
        result=wait(client,rid)
        assert result['status']=='failed' and result['error']['code']=='output_disabled'
        assert signal(client,'precilasers-amp-com6','amp_total_current')['value']==0


def test_start_stop_changes_shared_signals_and_waveforms(app):
    with TestClient(app) as client:
        configure(client,actionDurationSec=.01)
        rid=post(client).json()['data']['runId']
        assert wait(client,rid)['status']=='succeeded'
        for device,target in [('precilasers-amp-com6',6.5),('1-1844',10.5),('2-1544.amp',13)]:
            assert signal(client,device,'amp_total_current')['value']==target
        assert signal(client,'precilock-com5','is_lock')['value'] is True
        report=client.get('/api/v2/runs/'+rid+'/report',headers=AUTH).json()['data']
        evidence=report['steps'][-1]['evidence'][-1]
        assert evidence['signal']=='error' and 0<len(evidence['samples'])<=512
        locked=client.get('/api/v2/signals/precilock-com5:error/waveform').json()['data']
        rid=post(client,STOP,key='shutdown').json()['data']['runId']
        assert wait(client,rid)['status']=='succeeded'
        for device in ['precilasers-amp-com6','1-1844','2-1544.amp']:
            assert signal(client,device,'amp_total_current')['value']==0
        assert signal(client,'precilock-com5','is_lock')['value'] is False
        assert signal(client,'precilock-com5','sweeping_range')['value']==0
        unlocked=client.get('/api/v2/signals/precilock-com5:error/waveform').json()['data']
        assert locked['samples']!=unlocked['samples']
