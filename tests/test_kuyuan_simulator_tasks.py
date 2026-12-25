import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from tools.kuyuan_simulator.tasks import parameter_schema

START = "laser.840.start.v1"
STOP = "laser.840.stop.v1"
AUTH = {"Authorization": "Bearer simulator-execute-token"}
READ = {"Authorization": "Bearer simulator-read-token"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("KUYUAN_SIMULATOR_EXECUTE_TOKEN", raising=False)
    monkeypatch.delenv("KUYUAN_SIMULATOR_READ_TOKEN", raising=False)
    app = create_app(SimulatorSettings(data_dir=tmp_path))
    app.state.simulator.start_all()
    return app


def post(client, operation=START, *, body=None, key="test-001"):
    body=body or {"systemId": "ultrastable-cavity"}
    plan=client.get(f'/api/v2/operations/{operation}/plan',params={'parameters':json.dumps(body.get('parameters') or {})}).json().get('data',{})
    return client.post(f"/api/v2/operations/{operation}/runs", json={**body,'expectedPlanRevision':plan.get('planRevision','0'*64)}, headers={**AUTH, "Idempotency-Key": key})


def wait(client, run_id, expected=None):
    for _ in range(500):
        data = client.get(f"/api/v2/runs/{run_id}", headers=AUTH).json()["data"]
        if expected and data["status"] == expected:
            return data
        if not expected and data["status"] not in {"queued", "running", "cancellation_requested"}:
            return data
        time.sleep(.01)
    raise AssertionError("task did not reach requested status")


def configure(client, **config):
    response = client.patch("/api/console/tasks/config", json=config)
    assert response.status_code == 200, response.text


def test_discovery_plan_and_exact_parameters(app):
    with TestClient(app) as client:
        assert client.get("/api/v2").json()["data"]["capabilities"]["operations"]
        assert client.get("/api/v2/health").json()["data"]["dispatchEnabled"]
        items = client.get("/api/v2/operations").json()["data"]["items"]
        assert {item["operationId"] for item in items} == {START, STOP}
        plan = client.get(f"/api/v2/operations/{START}/plan").json()["data"]
        assert len(plan["parameters"]) == 31 == len(parameter_schema())
        assert len(plan["actions"]) == 12
        assert len(plan["phases"]) == 4
        sweep = next(a for a in plan["actions"] if a["actionId"] == "configure-doubling-sweep")
        assert sweep["target"]["unit"] == "Vpp"
        assert client.get(f"/api/v2/operations/{STOP}/plan").json()["data"]["parameters"] == {}
        assert client.get(f"/api/v2/operations/{START}/plan", params={"parameters": "null"}).status_code == 422


@pytest.mark.parametrize('operation', [START, STOP])
def test_plan_matches_supplied_upstream_contract(app, operation):
    fixture = Path(__file__).resolve().parents[1]/'tools'/'kuyuan_simulator'/'fixtures'/f'{operation}-20261027.json'
    expected = json.loads(fixture.read_text(encoding='utf-8-sig'))['data']
    with TestClient(app) as client:
        actual = client.get(f'/api/v2/operations/{operation}/plan').json()['data']
        for action,live in zip(expected['actions'],actual['actions']):
            assert live['before']['connectionState']=='running'
            action['before']=live['before'] # Volatile device readback is not a static fixture.
        for field in ('actions','phases','parameters','policy','parameterEffects','schemaVersion','recipeVersion','monitoring','estimate','appliedParameters'):
            assert actual[field] == expected[field], field
        if operation == START:
            original = client.get(f'/api/v2/operations/{operation}/plan', params={'parameters':json.dumps({'roles.1844-seed.targetA':7,'doublingLock.sweepRangeVpp':.7})}).json()['data']
            ramp = next(a for a in original['actions'] if a['actionId']=='ramp-1844-seed')
            assert ramp['target']['value'] == ramp['command']['parameters']['value'] == 7
            assert '7 A' in ramp['displayName'] and '7 A' in ramp['phaseName']
            assert original['parameterEffects']['doublingLock.sweepRangeVpp']['currentVpp'] == .7
            refreshed=client.get(f'/api/v2/operations/{operation}/plan').json()['data']['actions']
            assert [{k:v for k,v in a.items() if k!='before'} for a in refreshed] == [{k:v for k,v in a.items() if k!='before'} for a in expected['actions']]


def test_each_action_returns_its_declared_simulated_signals(app):
    with TestClient(app) as client:
        configure(client, actionDurationSec=.01)
        for operation in (START, STOP):
            plan = client.get(f'/api/v2/operations/{operation}/plan').json()['data']
            for action in plan['actions']:
                created = post(client, operation, body={'systemId':'ultrastable-cavity','actionId':action['actionId']}, key=action['actionId'])
                assert created.status_code == 202, created.text
                rid = created.json()['data']['runId']
                assert wait(client,rid)['status'] == 'succeeded'
                focus = client.get(f'/api/v2/runs/{rid}/observation', headers=AUTH).json()['data']['focus']
                assert focus['deviceId'] == action['deviceId']
                readings = focus['device']['readings']
                assert set(readings) == set(action['readbackSignals'])
                for signal, sample in readings.items():
                    assert sample['signalId'] == action['deviceId']+':'+signal
                    assert sample['deviceId'] == action['deviceId']
                    assert sample['quality'] == 'good' and sample['stale'] is False and sample['at']
                if action['command']['name'] == 'ramp_to':
                    assert readings['amp_total_current']['value'] == action['target']['value']
                    assert readings['amp_total_current']['unit'] == 'A'
                if action['command']['name'] == 'gate':
                    assert focus['deviceId'] == '1-1844'
                    assert 400 <= readings['amp_pd1']['value'] <= 600
                if action['command']['name'] == 'set_sweeping_range':
                    assert readings['sweeping_range']['value'] == action['target']['value']
                    assert readings['sweeping_range']['unit'] == app.state.simulator.channels[action['deviceId']+':sweeping_range'].unit
                if 'is_lock' in readings:
                    assert type(readings['is_lock']['value']) is bool
                    assert readings['is_lock']['unit'] == ''
                    if operation == STOP:
                        assert readings['is_lock']['value'] is False


@pytest.mark.parametrize("params", [{"unknown": 1}, {"roles.1844-seed.targetA": True}, {"roles.1844-seed.targetA": .15}, {"autoLock.enabled": 1}, {"precilock.pip": 1}, {"doublingLock.lockThresholdPeakFraction.0": .8}])
def test_parameter_validation(app, params):
    with TestClient(app) as client:
        response = post(client, body={"systemId": "ultrastable-cavity", "parameters": params})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_parameters"


def test_permissions_idempotency_and_shutdown_contract(app):
    with TestClient(app) as client:
        assert client.get("/api/v2/runs").status_code == 401
        assert client.post(f"/api/v2/operations/{START}/runs", json={"systemId": "ultrastable-cavity"}, headers={**READ, "Idempotency-Key": "read"}).status_code == 403
        assert client.get("/api/v2/runs", headers=READ).status_code == 200
        configure(client, actionDurationSec=.02)
        first = post(client)
        assert first.status_code == 202
        run = first.json()["data"]
        assert run["status"] == "queued"
        assert post(client).json()["data"]["runId"] == run["runId"]
        changed = post(client, body={"systemId": "ultrastable-cavity", "parameters": {"doublingLock.sweepRangeVpp": .5}})
        assert changed.status_code == 409
        assert post(client, STOP, key="stop-invalid", body={"systemId": "ultrastable-cavity", "parameters": {"doublingLock.sweepRangeVpp": .5}}).status_code == 422
        assert wait(client, run["runId"])["status"] == "succeeded"
        report = client.get(first.json()["links"]["report"], headers=AUTH).json()["data"]
        assert report["schemaVersion"] == "run-report.v1"
        assert report["progress"]["completed"] == 4
        assert all(step["status"] == "completed" for step in report["steps"])
        evidence = report["steps"][-1]["evidence"][0]
        assert evidence['sampleCount'] > 0 and 0 < len(evidence['samples']) <= 512
        assert evidence['peak'] == max(evidence['samples']) or evidence['peak'] >= max(evidence['samples'])


def test_rejected_save_can_retry_same_key_and_release_device(app, monkeypatch):
    tasks = app.state.task_simulator
    save, execute = tasks.save, tasks.execute
    started = []

    def fail_once():
        monkeypatch.setattr(tasks, "save", save)
        raise OSError("模拟首次任务保存中断")

    async def counted(run_id):
        started.append(run_id)
        await execute(run_id)

    monkeypatch.setattr(tasks, "save", fail_once)
    monkeypatch.setattr(tasks, "execute", counted)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert post(client).status_code == 500
        assert not tasks.runs and not tasks.idempotency and not tasks.workers and not tasks.path.exists()
        run_id = post(client).json()["data"]["runId"]
        assert post(client).json()["data"]["runId"] == run_id
        assert client.post(f"/api/v2/runs/{run_id}/cancel", headers=AUTH).is_success
        assert wait(client, run_id)["status"] == "cancelled"
        assert started == [run_id]
        configure(client, actionDurationSec=.01)
        next_id = post(client, key="next", body={"actionId": "enable-1844-seed"}).json()["data"]["runId"]
        assert wait(client, next_id)["status"] == "succeeded"
        assert started == [run_id, next_id]
        saved = json.loads(tasks.path.read_text(encoding="utf-8"))
        assert set(saved["runs"]) == {run_id, next_id}
        assert len(saved["idempotency"]) == 2


def test_single_action_next_parameters_frozen(app):
    with TestClient(app) as client:
        configure(client, actionDurationSec=.04)
        body = {"systemId": "ultrastable-cavity", "actionId": "enable-1844-seed", "parameters": {"doublingLock.sweepRangeVpp": .7}}
        first = post(client, body=body).json()["data"]
        path = f"/api/v2/runs/{first['runId']}/next"
        assert client.post(path, headers={**AUTH, "Idempotency-Key": "next-001"}).status_code == 409
        assert wait(client, first["runId"])["status"] == "succeeded"
        next_info = client.get(path, headers=AUTH).json()["data"]
        assert next_info["nextAction"]["actionId"] == "ramp-1844-seed"
        next_run = client.post(path, headers={**AUTH, "Idempotency-Key": "next-001"}).json()["data"]
        assert next_run["runId"] != first["runId"]
        assert next_run["parameters"] == first["parameters"]
        assert next_run["parentRunId"] == first["runId"]
        assert client.post(path, headers={**AUTH, "Idempotency-Key": "next-001"}).json()["data"]["runId"] == next_run["runId"]


@pytest.mark.parametrize("scenario,expected", [("failed", "failed"), ("manual_recovery_required", "manual_recovery_required"), ("blocked", "blocked")])
def test_failure_and_blocked_states(app, scenario, expected):
    with TestClient(app) as client:
        configure(client, scenario=scenario, actionDurationSec=.01)
        run = post(client).json()["data"]
        result = wait(client, run["runId"])
        assert result["status"] == expected
        if expected == "blocked":
            assert result["progress"]["completed"] == 0
            assert app.state.task_simulator.get(run["runId"])["completedActionIds"] == []
        else:
            assert result["error"]["code"] == "readback_timeout"
            assert result["phases"][0]["status"] == "completed"
            assert result["phases"][2]["status"] == "not_executed"


def test_cancel_and_observation_loss_does_not_cancel(app):
    with TestClient(app) as client:
        configure(client, actionDurationSec=.1)
        run = post(client).json()["data"]
        base = f"/api/v2/runs/{run['runId']}"
        configure(client, observationAvailable=False)
        assert client.get(base+"/observation", headers=AUTH).status_code == 503
        assert client.get(base, headers=AUTH).json()["data"]["status"] in {"queued", "running"}
        configure(client, observationAvailable=True)
        assert client.get(base+"/observation", headers=AUTH).status_code == 200
        response = client.post(base+"/cancel", headers=AUTH)
        assert response.json()["data"]["status"] == "cancellation_requested"
        assert wait(client, run["runId"])["status"] == "cancelled"


def test_events_sse_resume_and_restart_no_replay(app):
    settings = app.state.simulator.settings
    with TestClient(app) as client:
        configure(client, actionDurationSec=.01)
        run = post(client).json()["data"]
        wait(client, run["runId"])
        base = f"/api/v2/runs/{run['runId']}"
        events = client.get(base+"/events?cursor=0", headers=AUTH).json()["data"]
        assert len(events["items"]) > 3
        assert client.get(base+"/events?cursor="+events["nextCursor"], headers=AUTH).json()["data"]["items"] == []
        stream = client.get(base+"/stream", headers={**AUTH, "Last-Event-ID": run["runId"]+":1"})
        assert stream.status_code == 200
        assert "retry: 2000" in stream.text and "event: observation" in stream.text
        assert '"resumed": true' in stream.text
        assert stream.text.count("event: observation") == 1
        configure(client, actionDurationSec=60)
        pending = post(client, key="pending").json()["data"]
    restarted = create_app(settings)
    with TestClient(restarted) as client:
        data = client.get(f"/api/v2/runs/{pending['runId']}", headers=AUTH).json()["data"]
        assert data["status"] == "failed" and data["error"]["code"] == "backend_restarted"
    persisted = (settings.data_dir / "tasks.json").read_text(encoding="utf-8")
    assert "simulator-execute-token" not in persisted and "simulator-read-token" not in persisted


def test_full_waveform_route_keeps_signal_shape(app):
    with TestClient(app) as client:
        service = app.state.simulator
        service.start_all()
        response = client.get("/api/v2/signals/precilock-com5:transmission/waveform")
        assert response.status_code == 200
        data = response.json()["data"]
        assert len(data["samples"]) == data["analysis"]["sampleCount"]


def test_failed_action_only_and_frozen_terminal_evidence(app):
    with TestClient(app) as client:
        configure(client, scenario="failed", failActionId="configure-doubling-sweep", actionDurationSec=.01)
        run = post(client).json()["data"]
        wait(client, run["runId"])
        url = f"/api/v2/runs/{run['runId']}/observation"
        first = client.get(url, headers=AUTH).json()["data"]
        phase = first["steps"][-1]
        assert [action["status"] for action in phase["actions"]] == ["failed"]+["not_executed"]*4
        assert first["focus"]["device"]["readings"]["sweeping_range"]["unit"] == app.state.simulator.channels['precilock-com5:sweeping_range'].unit
        time.sleep(.02)
        second = client.get(url, headers=AUTH).json()["data"]
        assert second["focus"] == first["focus"]
        assert second["lastCompleted"] == first["lastCompleted"]
        assert second["steps"][0]["readings"] == first["steps"][0]["readings"]


def test_shutdown_unassigned_readback_and_boolean_unit(app):
    with TestClient(app) as client:
        configure(client, actionDurationSec=.01)
        run = post(client, STOP).json()["data"]
        wait(client, run["runId"])
        obs = client.get(f"/api/v2/runs/{run['runId']}/observation", headers=AUTH).json()["data"]
        assert obs["focus"]["readbackSignals"] == []
        assert obs["focus"]["device"]["readings"] == {}
        configure(client, scenario="success")
        run = post(client, body={"systemId":"ultrastable-cavity","actionId":"verify-doubling-lock"}, key="last-step").json()["data"]
        result = wait(client, run["runId"])
        focus = client.get(f"/api/v2/runs/{run['runId']}/observation", headers=AUTH).json()["data"]["focus"]
        assert result['status'] == 'failed' and result['error']['code'] == 'lock_failed'
        assert focus["device"]["readings"]["is_lock"]["value"] is False
        assert focus["device"]["readings"]["is_lock"]["unit"] == ""


def test_run_cursor_is_stable_when_new_tasks_arrive(app):
    with TestClient(app) as client:
        configure(client, scenario="blocked", actionDurationSec=.01)
        ids = [post(client,key=f"page-{i}").json()["data"]["runId"] for i in range(3)]
        page = client.get("/api/v2/runs?limit=1",headers=READ).json()["data"]
        assert page["items"][0]["runId"] == ids[-1]
        post(client,key="new-between-pages")
        next_page = client.get("/api/v2/runs",params={"limit":1,"cursor":page["nextCursor"]},headers=READ).json()["data"]
        assert next_page["items"][0]["runId"] == ids[-2]
