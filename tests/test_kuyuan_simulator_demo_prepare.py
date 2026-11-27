import pytest
from fastapi.testclient import TestClient

from test_kuyuan_simulator_tasks import app, configure, post, wait


def test_prepare_then_full_start_and_repeat(app):
    with TestClient(app) as client:
        simulator = app.state.simulator
        engine = app.state.task_simulator
        unrelated = simulator.channels['precilock-1013-ch1:is_lock']
        original = (unrelated.running, unrelated.config)
        simulator.stop_all()
        original = (unrelated.running, unrelated.config)
        for device in ('precilasers-amp-com6', '1-1844', '2-1544.amp', 'precilock-com5'):
            engine.devices.overrides[device] = False
            engine.devices.faults[device] = 'lock_failure'
        for attempt in range(2):
            response = client.post('/api/console/demo/840/prepare')
            assert response.status_code == 200, response.text
            values = {p['pointId']: p['value'] for p in response.json()['points']}
            assert response.json()['pointCount'] == 27
            for device in ('precilasers-amp-com6', '1-1844', '2-1544.amp'):
                assert values[device + ':amp_total_current'] == 0
                assert engine.devices.output(device) is False
            assert values['1-1844:amp_pd1'] == 0
            assert values['precilock-com5:is_lock'] is False
            assert values['precilock-com5:error_pp_v'] == pytest.approx(.2)
            assert values['precilock-com5:sweeping_range'] == 2
            assert (unrelated.running, unrelated.config) == original
            configure(client, actionDurationSec=.02)
            rid = post(client, key='prepared-' + str(attempt)).json()['data']['runId']
            assert wait(client, rid)['status'] == 'succeeded'
            assert simulator.sample('precilock-com5:error_pp_v')['value'] == pytest.approx(.03)
            assert simulator.sample('precilock-com5:is_lock')['value'] is True
            assert simulator.sample('1-1844:amp_pd1')['value'] == 500
        assert len(engine.runs) == 2


def test_active_task_and_missing_points_reject_without_mutation(app):
    with TestClient(app) as client:
        engine = app.state.task_simulator
        channel = app.state.simulator.channels['precilasers-amp-com6:amp_total_current']
        before = channel.config
        for status in ('queued', 'running', 'cancellation_requested'):
            engine.runs['busy'] = {'status': status}
            assert client.post('/api/console/demo/840/prepare').status_code == 409
            assert channel.config == before
        engine.runs.clear()
        del app.state.simulator.channels['precilock-com5:error']
        response = client.post('/api/console/demo/840/prepare')
        assert response.status_code == 422
        assert 'precilock-com5:error' in response.text
        assert channel.config == before
