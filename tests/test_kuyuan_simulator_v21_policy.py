import json
import time

from fastapi.testclient import TestClient

from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from tools.kuyuan_simulator.service import SimulatorService

START='laser.840.start.v1'


def setup(tmp_path,monkeypatch,*,testing=False):
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_AUTH','bearer')
    monkeypatch.setenv('KUYUAN_SIMULATOR_TEST_MODE','1' if testing else '0')
    app=create_app(SimulatorSettings(data_dir=tmp_path))
    return app


def headers(token):return {'Authorization':'Bearer '+token}


def from_address(app,address):
    async def wrapped(scope,receive,send):
        if scope['type']=='http':scope={**scope,'client':(address,50000)}
        await app(scope,receive,send)
    return wrapped


def issue(client,scopes,modules=None,actor='partner-test'):
    response=client.post('/api/console/auth/tokens',json={'actorId':actor,'scopes':scopes,'allowedModules':modules or ['laser-840'],'expiresInDays':30})
    assert response.status_code==200,response.text
    return response.json()


def test_auth_codes_request_ids_module_filter_and_revoke(tmp_path,monkeypatch):
    app=setup(tmp_path,monkeypatch)
    with TestClient(app) as client:
        missing=client.get('/api/v2',headers={'X-Request-ID':'acceptance-001'})
        assert missing.status_code==401 and missing.json()['error']['code']=='authentication_required'
        assert missing.headers['www-authenticate']=='Bearer'
        assert missing.headers['x-request-id']==missing.json()['requestId']=='acceptance-001'
        assert client.get('/api/v2',headers=headers('wrong')).json()['error']['code']=='invalid_credentials'
        issued=issue(client,['operations:read'])
        auth=headers(issued['token'])
        entry=client.get('/api/v2',headers=auth)
        assert entry.status_code==200 and entry.json()['data']['auth']['policyVersion']=='2.1'
        modules=[m['moduleId'] for s in entry.json()['data']['systems'] for m in s['modules']]
        assert modules==['laser-840']
        denied=client.get('/api/v2/signals/hanyu-seed-1013:seed_current_ma',headers=auth)
        assert denied.status_code==403 and denied.json()['error']['code']=='module_forbidden'
        forbidden=client.post('/api/v2/operations/'+START+'/runs',json={},headers=auth)
        assert forbidden.status_code==403 and forbidden.json()['error']['code']=='forbidden'
        assert not app.state.task_simulator.runs
        client.delete('/api/console/auth/tokens/'+issued['tokenId'])
        assert client.get('/api/v2',headers=auth).json()['error']['code']=='invalid_credentials'
        assert issued['token'] not in repr(app.state.task_simulator.partner_policy['grants'])
    assert all(issued['token'] not in p.read_text(encoding='utf-8') for p in tmp_path.glob('*.json'))


def test_extra_scopes_version_and_dispatch_are_checked_before_execution(tmp_path,monkeypatch):
    app=setup(tmp_path,monkeypatch)
    with TestClient(app) as client:
        issued=issue(client,['operations:read','operations:execute'])
        auth=headers(issued['token']);url='/api/v2/operations/'+START
        plan=client.get(url+'/plan',headers=auth).json()['data']
        base={'systemId':'ultrastable-cavity','expectedPlanRevision':plan['planRevision']}
        for extra in [{'parameters':{'doublingLock.sweepRangeVpp':.4}},{'actionId':plan['actions'][0]['actionId']}]:
            r=client.post(url+'/runs',json={**base,**extra},headers={**auth,'Idempotency-Key':'limited-001'})
            assert r.status_code==403 and r.json()['error']['code']=='forbidden'
        missing=client.post(url+'/runs',json={'systemId':'ultrastable-cavity'},headers=auth)
        assert missing.status_code==409 and missing.json()['error']['code']=='plan_confirmation_required'
        mismatch=client.post(url+'/runs',json={**base,'expectedPlanRevision':'f'*64},headers={**auth,'Idempotency-Key':'version-conflict'})
        assert mismatch.status_code==409 and mismatch.json()['error']['code']=='plan_revision_conflict'
        client.patch('/api/console/tasks/config',json={'dispatchEnabled':False})
        blocked=client.post(url+'/runs',json=base,headers={**auth,'Idempotency-Key':'dispatch-off'})
        assert blocked.status_code==403 and blocked.json()['error']['code']=='task_dispatch_disabled'
        assert not app.state.task_simulator.runs


def test_limit_unconfigured_and_expiry(tmp_path,monkeypatch):
    app=setup(tmp_path,monkeypatch)
    with TestClient(app) as client:
        issued=issue(client,['operations:read']);auth=headers(issued['token'])
        client.patch('/api/console/auth',json={'retryAfterSec':10})
        limited=client.get('/api/v2',headers=auth)
        assert limited.status_code==429 and int(limited.headers['retry-after'])>0
        client.patch('/api/console/auth',json={'retryAfterSec':0,'credentialsConfigured':False})
        assert client.get('/api/v2',headers=auth).json()['error']['code']=='credentials_not_configured'
        client.patch('/api/console/auth',json={'credentialsConfigured':True})
        record=next(r for r in app.state.task_simulator.partner_policy['grants'].values() if r['tokenId']==issued['tokenId'])
        record['expiresAt']=0
        assert client.get('/api/v2',headers=auth).json()['error']['code']=='invalid_credentials'


def test_mock_test_commands_require_scope_ip_device_and_confirmation(tmp_path,monkeypatch):
    app=setup(tmp_path,monkeypatch,testing=True)
    with TestClient(from_address(app,'127.0.0.1')) as client:
        reader=issue(client,['test:read']);read=headers(reader['token'])
        assert client.get('/api/v2/test',headers=read).status_code==200
        path='/api/v2/test/precilock-com5/commands'
        body={'command':'set_sweeping_range','value':1.,'confirm':'precilock-com5','reason':'isolated mock acceptance'}
        assert client.post(path,json=body,headers=read).status_code==403
        writer=issue(client,['test:read','test:execute']);auth=headers(writer['token'])
        assert client.post(path,json={**body,'confirm':'wrong'},headers=auth).status_code==422
        assert client.post(path,json=body,headers=auth).status_code==200
        assert app.state.simulator.channels['precilock-com5:sweeping_range'].config.center==1.
        denied=client.get('/api/v2/test/1-1844',headers=auth)
        assert denied.status_code==403 and denied.json()['error']['code']=='test_device_denied'
    with TestClient(from_address(app,'192.0.2.1')) as client:
        denied=client.get('/api/v2/test',headers=auth)
        assert denied.status_code==403 and denied.json()['error']['code']=='test_ip_denied'


def test_mock_single_step_idempotency_rotation_next_and_cancel(tmp_path,monkeypatch):
    app=setup(tmp_path,monkeypatch)
    scopes=['operations:read','operations:execute','operations:parameters','operations:step']
    with TestClient(app) as client:
        client.post('/api/console/start-all')
        client.patch('/api/console/tasks/config',json={'actionDurationSec':.01})
        issued=issue(client,scopes);auth=headers(issued['token']);url='/api/v2/operations/'+START
        plan=client.get(url+'/plan',headers=auth).json()['data']
        body={'systemId':'ultrastable-cavity','expectedPlanRevision':plan['planRevision'],'actionId':plan['actions'][0]['actionId']}
        response=client.post(url+'/runs',json=body,headers={**auth,'Idempotency-Key':'mock-first'})
        assert response.status_code==202,response.text
        rid=response.json()['data']['runId']
        assert client.post(url+'/runs',json=body,headers={**auth,'Idempotency-Key':'mock-first'}).json()['data']['runId']==rid
        def wait(run_id):
            for _ in range(200):
                response=client.get('/api/v2/runs/'+run_id,headers=auth)
                assert response.status_code==200,response.text
                run=response.json()['data']
                if run['status'] in ('succeeded','failed','cancelled','blocked'):return run
                time.sleep(.01)
            raise AssertionError('mock run did not finish')
        assert wait(rid)['status']=='succeeded'
        assert client.get('/api/v2/runs/'+rid+'/observation',headers=auth).status_code==200
        replacement=issue(client,scopes)
        client.delete('/api/console/auth/tokens/'+issued['tokenId'])
        assert client.get('/api/v2/runs/'+rid,headers=auth).status_code==401
        auth=headers(replacement['token'])
        assert client.post(url+'/runs',json=body,headers={**auth,'Idempotency-Key':'mock-first'}).json()['data']['runId']==rid
        response=client.post('/api/v2/runs/'+rid+'/next',json={},headers={**auth,'Idempotency-Key':'mock-next'})
        assert response.status_code==202,response.text
        next_id=response.json()['data']['runId'];assert wait(next_id)['status']=='succeeded'
        client.patch('/api/console/tasks/config',json={'actionDurationSec':.2})
        full={k:v for k,v in body.items() if k!='actionId'}
        response=client.post(url+'/runs',json=full,headers={**auth,'Idempotency-Key':'mock-cancel'})
        assert response.status_code==202,response.text
        cancel_id=response.json()['data']['runId']
        assert client.post('/api/v2/runs/'+cancel_id+'/cancel',json={},headers=auth).status_code==200
        assert wait(cancel_id)['status']=='cancelled'
