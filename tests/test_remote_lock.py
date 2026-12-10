"""Remote starts lock: a sensor timeout refuses new programs until they are re-enabled."""
import json

import pytest

from controller import TrackController
from test_web import wait_idle
from web_track import create_app


@pytest.fixture
def state_file(tmp_path):
    return tmp_path / 'state.json'


@pytest.fixture
def make_ctl(make_track, tmp_path, state_file):
    def make(**kwargs):
        t = make_track(point_pins=[20], sensor_pins=[16], sensor_timeout=0.1)
        kwargs.setdefault('state_file', str(state_file))
        return TrackController(t, scripts_dir=str(tmp_path), **kwargs)
    return make


def time_out(ctl, script='1 wait_for_sensor 0'):
    errors, job = ctl.submit_script(script, name='evening')
    assert not errors
    return wait_idle(ctl)


def test_sensor_timeout_locks_remote_starts(make_ctl, state_file):
    ctl = make_ctl()
    state = time_out(ctl)
    lock = state['remote_lock']
    assert lock['sensor'] == 0 and lock['script'] == 'evening' and lock['by'] == 'MoRaPi'
    assert 'sensor 0 timed out while running evening' == lock['reason']
    errors, job = ctl.submit_script('1 point_toggle 0')
    assert job is None and 'remote starts are locked' in errors[0]
    # The lock is saved
    assert json.loads(state_file.read_text())['remote_starts_locked']['sensor'] == 0


def test_run_until_timeout_locks_too(make_ctl):
    ctl = make_ctl()
    assert time_out(ctl, '1 run_until 0.5 forward 0 1')['remote_lock']


def test_manual_control_still_works_while_locked(make_ctl):
    ctl = make_ctl()
    time_out(ctl)
    assert ctl.submit([[0, 'point_toggle', 0]], 'toggle', manual=True)[1]
    assert wait_idle(ctl)['points'][0]['status'] == 1
    assert ctl.stop()[1]


def test_unlock_and_relock(make_ctl, state_file):
    ctl = make_ctl()
    time_out(ctl)
    assert ctl.unlock_remote_starts(by='CLI')
    assert ctl.remote_lock is None
    assert json.loads(state_file.read_text())['remote_starts_locked'] is None
    assert ctl.submit_script('1 point_toggle 0')[1]
    assert ctl.lock_remote_starts('track work', by='dashboard')
    assert not ctl.lock_remote_starts('again')      # already locked: first reason kept
    assert ctl.remote_lock['reason'] == 'track work'


def test_lock_survives_restart(make_ctl, state_file):
    time_out(make_ctl())
    again = make_ctl()
    assert again.remote_lock['sensor'] == 0
    assert any('Remote starts are locked' in e['msg'] for e in again.logs_since(0))


def test_unreadable_state_file_locks(make_ctl, state_file):
    state_file.write_text('{not json')
    assert make_ctl().remote_lock['reason'] == 'the state file could not be read'


def test_auto_lock_can_be_turned_off(make_ctl):
    ctl = make_ctl(lock_on_sensor_timeout=False)
    assert time_out(ctl)['remote_lock'] is None


def test_timeout_drops_queued_programs(make_ctl):
    ctl = make_ctl()
    ctl.submit_script('1 wait_for_sensor 0')
    ctl.submit_script('1 point_toggle 0')
    state = wait_idle(ctl)
    assert state['remote_lock'] and state['points'][0]['status'] == 0


def test_http_api(make_ctl):
    ctl = make_ctl()
    client = create_app(ctl).test_client()
    assert client.get('/api/remote-starts').get_json() == {'enabled': True, 'lock': None}
    r = client.post('/api/remote-starts', json={'enabled': False, 'reason': 'shunting', 'source': 'dashboard'})
    assert r.get_json()['lock']['by'] == 'dashboard'
    assert client.post('/api/script', json={'script': '1 point_toggle 0'}).status_code == 400
    assert client.post('/api/point', json={'point': 0}).status_code == 200    # manual control
    assert client.post('/api/speed', json={'speed': 0.3, 'direction': 1}).status_code == 200
    assert client.post('/api/stop').status_code == 200
    r = client.post('/api/remote-starts', json={'enabled': True, 'source': 'somebody'})
    assert r.get_json()['enabled'] is True
    assert ctl.logs_since(0)[-1]['msg'] == 'Remote starts re-enabled by API'
    assert client.post('/api/remote-starts', json={'enabled': 'yes'}).status_code == 400


def test_cli_lock_and_unlock(make_ctl, monkeypatch, capsys):
    import morapi_cli
    ctl = make_ctl()
    client = create_app(ctl).test_client()

    def request(self, method, path, payload=None):
        res = client.open(path, method=method, json=payload)
        if res.status_code >= 400:
            raise morapi_cli.ApiError('\n'.join(res.get_json()['errors']), 1)
        return res.get_json()
    monkeypatch.setattr(morapi_cli.Client, 'request', request)
    assert morapi_cli.main(['lock', '--reason', 'cleaning']) == 0
    assert ctl.remote_lock == {**ctl.remote_lock, 'reason': 'cleaning', 'by': 'CLI'}
    assert morapi_cli.main(['run', '--text', '1 point_toggle 0']) == 1
    assert 'remote starts are locked' in capsys.readouterr().err
    assert morapi_cli.main(['unlock']) == 0
    assert ctl.remote_lock is None


def test_mqtt_switch(make_ctl):
    pytest.importorskip('paho.mqtt')
    from mqtt_bridge import MqttBridge
    from test_mqtt import Recorder
    ctl = make_ctl()
    bridge = MqttBridge(ctl, host='localhost')
    bridge.client = Recorder()
    bridge._publish_discovery()
    conf = json.loads(bridge.client.messages['homeassistant/switch/morapi_track/remote_starts/config'])
    assert conf['command_topic'].endswith('/remote_starts/set')
    bridge._handle('/remote_starts/set', 'OFF')
    assert ctl.remote_lock['by'] == 'MQTT'
    bridge._publish_state(force=True)
    assert json.loads(bridge.client.messages[bridge.base + '/state'])['remote_starts'] == 'OFF'
    bridge._handle('/run', '1 point_toggle 0')
    assert json.loads(bridge.client.messages[bridge.base + '/result'])['ok'] is False
    bridge._handle('/remote_starts/set', 'ON')
    assert ctl.remote_lock is None
