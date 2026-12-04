import json

import pytest

pytest.importorskip('paho.mqtt')

from mqtt_bridge import MqttBridge  # noqa: E402
from test_web import wait_idle  # noqa: E402
from controller import TrackController  # noqa: E402


class Recorder:
    def __init__(self):
        self.messages = {}

    def publish(self, topic, payload=None, qos=0, retain=False):
        self.messages[topic] = payload


@pytest.fixture
def bridge(make_track, tmp_path):
    (tmp_path / 'demo.scr').write_text('1 point_toggle 0\n')
    ctl = TrackController(make_track(point_pins=[20], name='Main Line'), scripts_dir=str(tmp_path))
    b = MqttBridge(ctl, host='localhost')
    b.client = Recorder()
    return b


def test_discovery(bridge):
    bridge._publish_discovery()
    msgs = bridge.client.messages
    assert bridge.base == 'morapi/main_line'
    select = json.loads(msgs['homeassistant/select/morapi_main_line/script/config'])
    assert select['options'] == ['demo']
    assert 'homeassistant/switch/morapi_main_line/point_0/config' in msgs
    assert json.loads(msgs['homeassistant/button/morapi_main_line/estop/config'])['command_topic'] == 'morapi/main_line/estop'


def test_run_by_name_and_text(bridge):
    bridge._handle('/run', 'demo')
    assert wait_idle(bridge.ctl)['points'][0]['status'] == 1
    bridge._handle('/run', '1 point_state_0 0')
    assert wait_idle(bridge.ctl)['points'][0]['status'] == 0
    bridge._handle('/run', '1 fly')
    assert json.loads(bridge.client.messages['morapi/main_line/result'])['ok'] is False


def test_select_and_point_switch(bridge):
    bridge._publish_discovery()
    bridge._handle('/script/set', 'demo')
    bridge._handle('/run_selected', 'PRESS')
    assert wait_idle(bridge.ctl)['points'][0]['status'] == 1
    bridge._handle('/point/0/set', 'OFF')
    assert wait_idle(bridge.ctl)['points'][0]['status'] == 0


def test_state_published(bridge):
    bridge._publish_state(force=True)
    state = json.loads(bridge.client.messages['morapi/main_line/state'])
    assert state['speed_pct'] == 0 and state['running'] == 'OFF'
