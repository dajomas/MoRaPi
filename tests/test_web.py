import json
import time

import pytest

from controller import ScriptError, TrackController
from web_track import create_app


def wait_idle(ctl, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = ctl.snapshot()
        if not s['busy'] and not s['queued']:
            return s
        time.sleep(0.02)
    raise AssertionError('controller still busy')


@pytest.fixture
def ctl(make_track, tmp_path):
    t = make_track(point_pins=[20])
    return TrackController(t, scripts_dir=str(tmp_path))


@pytest.fixture
def client(ctl):
    return create_app(ctl, api_token='s3cret').test_client()


AUTH = {'Authorization': 'Bearer s3cret'}


def test_token_required(client):
    assert client.get('/api/state').status_code == 401
    assert client.get('/api/state', headers={'Authorization': 'Bearer nope'}).status_code == 401
    assert client.get('/api/state', headers=AUTH).status_code == 200
    assert client.get('/api/state', headers={'X-API-Token': 's3cret'}).status_code == 200
    assert client.get('/').status_code == 200          # the page itself loads, then asks for the token


def test_no_token_configured(ctl):
    assert create_app(ctl).test_client().get('/api/state').status_code == 200


def test_save_list_and_run_named_script(client, ctl):
    r = client.put('/api/scripts/evening', json={'script': '1 point_toggle 0\n'}, headers=AUTH)
    assert r.status_code == 200
    assert client.get('/api/scripts', headers=AUTH).get_json()['scripts'] == ['evening']
    assert client.get('/api/scripts/evening.scr', headers=AUTH).get_json()['script'] == '1 point_toggle 0\n'
    r = client.post('/api/scripts/evening/run', headers=AUTH)
    assert r.status_code == 200
    job = r.get_json()['job']
    state = wait_idle(ctl)
    assert state['last_job'] == {**state['last_job'], 'id': job, 'ok': True}
    assert state['points'][0]['status'] == 1


def test_invalid_scripts_rejected(client):
    assert client.put('/api/scripts/bad', json={'script': '1 fly'}, headers=AUTH).status_code == 400
    assert client.post('/api/scripts/missing/run', headers=AUTH).status_code == 404
    assert client.post('/api/script', json={'script': ''}, headers=AUTH).status_code == 400


@pytest.mark.parametrize('name', ['../etc/passwd', '.hidden', 'a/b', 'x' * 80, ''])
def test_script_names_cannot_escape_folder(ctl, name):
    with pytest.raises(ScriptError):
        ctl._script_path(name)


def test_plain_text_script(client, ctl):
    r = client.post('/api/script', data='1 point_state_1 0\n', content_type='text/plain', headers=AUTH)
    assert r.status_code == 200
    assert wait_idle(ctl)['points'][0]['status'] == 1


def test_stop_cancels_running_and_queued(client, ctl):
    client.post('/api/script', json={'script': '1 run_for 0.5 f 30'}, headers=AUTH)
    client.post('/api/script', json={'script': '1 run_for 0.5 f 30'}, headers=AUTH)
    time.sleep(0.2)
    assert ctl.snapshot()['speed'] > 0
    client.post('/api/stop', headers=AUTH)
    state = wait_idle(ctl)
    assert state['speed'] == 0
    assert state['last_job']['label'] == 'stop track 0'


def test_estop(client, ctl):
    client.post('/api/script', json={'script': '1 run_for 0.5 f 30'}, headers=AUTH)
    time.sleep(0.2)
    client.post('/api/estop', headers=AUTH)
    state = wait_idle(ctl)
    assert state['speed'] == 0
    assert state['last_job']['ok'] is False


def test_daemon_only_with_web(capsys):
    import model_track
    assert model_track.main(['-f', 'curses', '--daemon']) == 2
    assert '--daemon can only be used with --function web' in capsys.readouterr().err


def test_stop_daemon_when_not_running(tmp_path):
    import daemon
    assert daemon.stop_daemon(str(tmp_path / 'none.pid')) == 1


def test_save_and_load_config(tmp_path):
    import model_track
    from config import load_config
    path = tmp_path / 'layout.yml'
    assert model_track.main(['--preset', '0', '-s', '16', '-p', '20', '--name', 'Shed',
                             '--web-port', '8080', '--save-config', str(path)]) == 0
    cfg = load_config(str(path), required=True)
    assert cfg['name'] == 'Shed' and cfg['tracks'] == [[27, 22, 17]]
    assert cfg['sensor_pins'] == [16] and cfg['point_pins'] == [20] and cfg['web_port'] == 8080
    assert 'mqtt_port' not in path.read_text()
    # --config reads it back; a second save keeps the same layout
    again = tmp_path / 'again.yml'
    assert model_track.main(['-c', str(path), '--api-token', 'x', '--save-config', str(again)]) == 0
    assert load_config(str(again))['tracks'] == [[27, 22, 17]]
    assert (again.stat().st_mode & 0o777) == 0o600


def test_missing_named_config(tmp_path, capsys):
    import model_track
    assert model_track.main(['-c', str(tmp_path / 'nope.yml')]) == 2
    assert 'not found' in capsys.readouterr().err


def test_stop_after_step_finishes_current_step(client, ctl):
    client.post('/api/script', json={'script': '1 pause 0.4\n2 point_state_1 0\n3 run_for 0.5 f 30'}, headers=AUTH)
    time.sleep(0.1)
    r = client.post('/api/stop', json={'after_step': True}, headers=AUTH)
    assert r.status_code == 200
    state = wait_idle(ctl)
    assert state['points'][0]['status'] == 0      # step 2 was skipped
    assert state['speed'] == 0
    msgs = [l['msg'] for l in ctl.logs_since(0)]
    assert any('2 step(s) skipped' in m for m in msgs)
    assert not any('interrupted' in m for m in msgs)   # step 1 ran to the end


def test_running_job_includes_script_text(client, ctl):
    client.put('/api/scripts/slow', json={'script': '# slow\n1 pause 0.5\n'}, headers=AUTH)
    client.post('/api/scripts/slow/run', headers=AUTH)
    time.sleep(0.15)
    job = ctl.snapshot()['job']
    assert job['name'] == 'slow' and job['script'] == '# slow\n1 pause 0.5\n'
    wait_idle(ctl)
    client.post('/api/script', json={'script': '1 pause 0.5', 'name': 'evening'}, headers=AUTH)
    time.sleep(0.15)
    assert ctl.snapshot()['job']['name'] == 'evening'
    wait_idle(ctl)


def test_version_in_state(client):
    from version import __version__
    v = client.get('/api/state', headers=AUTH).get_json()['version']
    assert v['version'] == __version__ and v['ui'].startswith('index-')


def _two_track_ctl(make_track, tmp_path):
    t = make_track(tracks=[[24, 23, 25], [27, 22, 17], [9, 11, 10]])
    return TrackController(t, scripts_dir=str(tmp_path))


SCRIPT_2_TRACKS = '1 set_track 1\n2 set_speed 0.5 f true\n3 set_track 0\n4 set_speed 0.5 f true\n5 pause 30'


@pytest.mark.parametrize('after_step', [False, True])
def test_stop_stops_every_track_of_the_program(make_track, tmp_path, after_step):
    ctl = _two_track_ctl(make_track, tmp_path)
    t = ctl.track
    t.set_track(2)
    t.set_speed(0.3, 1, True)              # moving, but not part of the program
    t.set_track(0)
    ctl.submit_script(SCRIPT_2_TRACKS)
    time.sleep(0.3)
    assert [tr['speed'] for tr in t.tracks] == [0.5, 0.5, 0.3]
    if after_step:
        ctl.track.cancel()                 # don't wait 30 s for the pause; the stop must still follow
        ctl.stop_after_step()
    else:
        ctl.stop()
    state = wait_idle(ctl)
    assert [tr['speed'] for tr in state['tracks']] == [0, 0, 0.3]
    assert state['last_job']['label'] == 'stop tracks 0, 1'


def test_stop_without_program_stops_active_track(make_track, tmp_path):
    ctl = _two_track_ctl(make_track, tmp_path)
    ctl.track.set_speed(0.4, 1, True)
    ctl.stop()
    assert wait_idle(ctl)['tracks'][0]['speed'] == 0


def test_stop_all_command(make_track):
    from run import run_track
    t = make_track(tracks=[[24, 23, 25], [27, 22, 17]])
    t.set_track(1); t.set_speed(0.5, -1, True); t.set_track(0); t.set_speed(0.5, 1, True)
    assert run_track().process_commands(t, [['1', 'stop_all']])
    assert [tr['speed'] for tr in t.tracks] == [0, 0]


def test_snapshot_survives_closed_or_failing_pins(ctl, monkeypatch):
    def broken():
        raise RuntimeError('GPIO is not in use for PWM')
    monkeypatch.setattr(type(ctl.track), 'direction_str', property(lambda self: broken()))
    state = ctl.snapshot()
    assert state['ok'] is False and 'not in use for PWM' in state['error']
    monkeypatch.undo()
    assert ctl.snapshot()['ok'] is True
    ctl.close()
    ctl.track.close()
    assert ctl.snapshot()['ok'] is False
