import pytest
from fastapi.testclient import TestClient

from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings


def test_directory_auth_modes_plaintext_copy_and_task_permissions(tmp_path,monkeypatch):
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_AUTH','none')
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_TOKEN','local-directory')
    monkeypatch.setenv('KUYUAN_SIMULATOR_READ_TOKEN','local-task-read')
    monkeypatch.setenv('KUYUAN_SIMULATOR_EXECUTE_TOKEN','local-task-execute')
    app=create_app(SimulatorSettings(data_dir=tmp_path))
    with TestClient(app) as client:
        assert client.get('/api/v2').status_code==200
        response=client.get('/api/console/auth');config=response.json()
        assert response.headers['cache-control']=='no-store'
        assert config=={'mode':'none','directoryToken':'local-directory','taskReadToken':'local-task-read','taskExecuteToken':'local-task-execute'}
        assert client.patch('/api/console/auth',json={'mode':'bearer'}).status_code==200
        for path in ['/api/v2','/api/v2/','/api/v2/twin','/api/v2/health','/api/v2/operations','/api/v2/operations/laser.840.start.v1/plan','/api/v2/signals?ids=precilock-com5:is_lock','/api/v2/signals/precilock-com5:transmission/waveform']:
            result=client.get(path)
            assert result.status_code==401 and result.headers['www-authenticate']=='Bearer'
        headers={'Authorization':'Bearer '+config['directoryToken']}
        assert client.get('/api/v2/twin',headers=headers).status_code==200
        assert client.get('/api/v2',headers={'Authorization':'Bearer wrong'}).status_code==401
        assert client.get('/api/v2/runs',headers=headers).status_code==200
        execute='/api/v2/operations/laser.840.start.v1/runs'
        body={'systemId':'ultrastable-cavity'}
        body['expectedPlanRevision']=client.get('/api/v2/operations/laser.840.start.v1/plan',headers=headers).json()['data']['planRevision']
        assert client.post(execute,json=body,headers={**headers,'Idempotency-Key':'directory-denied'}).status_code==403
        read={'Authorization':'Bearer '+config['taskReadToken']}
        assert client.get('/api/v2/runs',headers=read).status_code==200
        assert client.get('/api/v2/operations/laser.840.start.v1/plan',headers=read).status_code==200
        assert client.post(execute,json=body,headers={**read,'Idempotency-Key':'read-denied'}).status_code==403
        assert client.post(execute,json=body,headers={'Authorization':'Bearer '+config['taskExecuteToken'],'Idempotency-Key':'execute-allowed'}).status_code==202
        assert client.get('/').status_code==200 and client.get('/static/auth.js').status_code==200
        assert client.patch('/api/console/auth',json={'mode':'none'}).status_code==200
        assert client.get('/api/v2/twin').status_code==200
        assert client.get('/api/v2/runs').status_code==401,'task authorization never disabled by directory mode'
        assert client.patch('/api/console/auth',json={'mode':'bad'}).status_code==422


def test_directory_auth_environment_and_credentials_are_not_persisted(tmp_path,monkeypatch):
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_AUTH','bearer')
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_TOKEN','isolated-test-directory-token')
    app=create_app(SimulatorSettings(data_dir=tmp_path))
    with TestClient(app) as client:
        assert client.get('/api/v2').status_code==401
        assert client.get('/api/v2',headers={'Authorization':'Bearer isolated-test-directory-token'}).status_code==200
    for file in tmp_path.glob('*.json'):
        assert 'isolated-test-directory-token' not in file.read_text(encoding='utf-8')
    monkeypatch.setenv('KUYUAN_SIMULATOR_DIRECTORY_TOKEN','bad\nvalue')
    with pytest.raises(ValueError):create_app(SimulatorSettings(data_dir=tmp_path/'invalid'))
