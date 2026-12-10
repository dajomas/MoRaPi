"""MQTT interface for MoRaPi, with Home Assistant MQTT discovery.

Started by web_track.serve() when --mqtt-host is given. Needs `pip install paho-mqtt`.

Topics (base = <prefix>/<node>, e.g. morapi/track):
  <base>/status           online/offline (retained, last will)
  <base>/state            JSON snapshot (retained), same shape as GET /api/state
  <base>/run              payload: a script name from the scripts folder, or script text
  <base>/script/set       select the script for <base>/run_selected (Home Assistant select)
  <base>/script           selected script (retained)
  <base>/run_selected     run the selected script (any payload)
  <base>/stop             cancel running/queued programs and slow down to a stop
  <base>/finish           let the running program finish its current step, then stop
  <base>/estop            emergency stop
  <base>/speed/set        0-100 (percent), direction stays the same (forward when stopped)
  <base>/point/<n>/set    ON / OFF / TOGGLE
  <base>/remote_starts/set  ON re-enables starting programs and scripts, OFF locks them
                          (a sensor timeout locks them too; state: "remote_starts" in <base>/state)
  <base>/result           JSON {"ok": bool, "errors": [...], "job": id} after each command
"""
import json
import logging
import re
import threading
import time

import paho.mqtt.client as mqtt

log = logging.getLogger('morapi.mqtt')


def slug(text):
    return re.sub(r'[^a-z0-9_]+', '_', str(text).lower()).strip('_') or 'track'


class MqttBridge(object):

    def __init__(self, controller, host, port=1883, username=None, password=None,
                 prefix='morapi', discovery_prefix='homeassistant', node_id=None, tls=False):
        self.ctl = controller
        self.node = slug(node_id or controller.track.name)
        self.base = '%s/%s' % (prefix.strip('/'), self.node)
        self.discovery_prefix = (discovery_prefix or '').strip('/')
        self.host, self.port = host, int(port)
        self._selected = None
        self._published_scripts = None
        self._running = False
        self._thread = None

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='morapi-%s' % self.node)
        if username:
            self.client.username_pw_set(username, password)
        if tls:
            self.client.tls_set()
        self.client.will_set(self.base + '/status', 'offline', qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)

    # ---- lifecycle -------------------------------------------------------
    def start(self):
        self._running = True
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        self._thread = threading.Thread(target=self._publish_loop, name='morapi-mqtt', daemon=True)
        self._thread.start()
        self.ctl.log('MQTT: connecting to %s:%s, topics under %s/' % (self.host, self.port, self.base))

    def stop(self):
        self._running = False
        try:
            self.client.publish(self.base + '/status', 'offline', qos=1, retain=True).wait_for_publish(2)
        except Exception:
            pass
        self.client.disconnect()
        self.client.loop_stop()

    # ---- incoming --------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            self.ctl.log('MQTT: connection refused: %s' % reason_code)
            return
        self.ctl.log('MQTT: connected to %s:%s' % (self.host, self.port))
        client.subscribe([(self.base + t, 1) for t in
                          ('/run', '/run_selected', '/script/set', '/stop', '/finish', '/estop', '/speed/set', '/point/+/set',
                           '/remote_starts/set')])
        client.publish(self.base + '/status', 'online', qos=1, retain=True)
        self._published_scripts = None   # force re-publishing discovery + state
        self._publish_discovery()
        self._publish_state(force=True)

    def _on_message(self, client, userdata, msg):
        topic = msg.topic[len(self.base):]
        payload = msg.payload.decode('utf-8', 'replace').strip()
        try:
            self._handle(topic, payload)
        except Exception as exc:  # never let a bad message kill the MQTT thread
            self._result(['%s: %s' % (topic, exc)])

    def _handle(self, topic, payload):
        ctl = self.ctl
        if topic == '/estop':
            ctl.emergency_stop()
            self._result([])
        elif topic == '/stop':
            after = payload.lower() in ('after_step', 'finish', 'finish_step')
            self._result(*(ctl.stop_after_step() if after else ctl.stop()))
        elif topic == '/finish':
            self._result(*ctl.stop_after_step())
        elif topic == '/run':
            if ctl.has_script(payload):
                self._result(*ctl.run_named(payload))
            else:
                self._result(*ctl.submit_script(payload, 'MQTT script'))
        elif topic == '/script/set':
            if payload in ctl.list_scripts():
                self._selected = payload
                self.client.publish(self.base + '/script', payload, qos=1, retain=True)
            else:
                self._result(['unknown script %r' % payload])
        elif topic == '/run_selected':
            if not self._selected:
                self._result(['no script selected'])
            else:
                self._result(*ctl.run_named(self._selected))
        elif topic == '/speed/set':
            pct = max(0.0, min(100.0, float(payload)))
            state = ctl.snapshot()
            direction = state.get('direction') or 1
            if pct <= 0:
                self._result(*ctl.submit([[0, 'stop']], 'stop', manual=True))
            else:
                self._result(*ctl.submit([[0, 'set_speed', round(pct / 100, 3), direction]],
                                         'set speed %d%%' % round(pct), manual=True))
        elif topic.startswith('/point/') and topic.endswith('/set'):
            idx = int(topic.split('/')[2])
            cmd = {'ON': 'point_state_1', '1': 'point_state_1',
                   'OFF': 'point_state_0', '0': 'point_state_0'}.get(payload.upper(), 'point_toggle')
            self._result(*ctl.submit([[0, cmd, idx]], '%s %s' % (cmd, idx), manual=True))
        elif topic == '/remote_starts/set':
            value = payload.strip().upper()
            if value in ('ON', '1', 'TRUE', 'ENABLE', 'UNLOCK'):
                ctl.unlock_remote_starts(by='MQTT')
            elif value in ('OFF', '0', 'FALSE', 'DISABLE', 'LOCK'):
                ctl.lock_remote_starts('locked by hand', by='MQTT')
            else:
                self._result(['remote_starts/set: send ON or OFF, not %r' % payload])
                return
            self._result([])

    def _result(self, errors, job=None):
        if errors:
            self.ctl.log('MQTT: ' + '; '.join(map(str, errors)))
        self.client.publish(self.base + '/result', json.dumps({'ok': not errors, 'errors': errors, 'job': job}))

    # ---- outgoing --------------------------------------------------------
    def _publish_loop(self):
        version = -1
        last_scripts_check = 0
        while self._running:
            version = self.ctl.wait(version, timeout=1.0)
            if not self.client.is_connected():
                continue
            self._publish_state()
            if time.time() - last_scripts_check > 30:
                last_scripts_check = time.time()
                self._publish_discovery()   # only re-sent when the script list changed

    _last_state = None

    def _publish_state(self, force=False):
        state = self.ctl.snapshot()
        state.pop('server_time', None)
        state.pop('job', None)
        if state.get('last_job'):
            state['last_job'] = {k: v for k, v in state['last_job'].items() if k != 'script'}
        state['speed_pct'] = round((state.get('speed') or 0) * 100)
        state['running'] = 'ON' if state.get('busy') or state.get('queued') else 'OFF'
        state['remote_starts'] = 'OFF' if state.get('remote_lock') else 'ON'
        payload = json.dumps(state, sort_keys=True)
        if force or payload != self._last_state:
            self._last_state = payload
            self.client.publish(self.base + '/state', payload, qos=0, retain=True)

    def _publish_discovery(self):
        scripts = self.ctl.list_scripts()
        if scripts == self._published_scripts or not self.discovery_prefix:
            return
        self._published_scripts = scripts
        if self._selected not in scripts:
            self._selected = scripts[0] if scripts else None
        if self._selected:
            self.client.publish(self.base + '/script', self._selected, qos=1, retain=True)

        b, node = self.base, self.node
        device = {'identifiers': ['morapi_' + node], 'name': 'MoRaPi %s' % self.ctl.track.name,
                  'manufacturer': 'MoRaPi', 'model': 'Model railway controller',
                  'sw_version': self.ctl.version['version'] + (f" ({self.ctl.version['commit']})" if self.ctl.version['commit'] else '')}
        common = {'availability_topic': b + '/status', 'device': device}
        state = {'state_topic': b + '/state'}

        def cfg(component, obj, conf):
            conf = dict(common, unique_id='morapi_%s_%s' % (node, obj), **conf)
            topic = '%s/%s/morapi_%s/%s/config' % (self.discovery_prefix, component, node, obj)
            self.client.publish(topic, json.dumps(conf) if conf is not None else '', qos=1, retain=True)

        cfg('button', 'estop', {'name': 'Emergency stop', 'command_topic': b + '/estop', 'icon': 'mdi:alert-octagon'})
        cfg('button', 'stop', {'name': 'Stop', 'command_topic': b + '/stop', 'icon': 'mdi:stop'})
        cfg('button', 'finish', {'name': 'Stop after step', 'command_topic': b + '/finish', 'icon': 'mdi:skip-next-circle'})
        cfg('button', 'run_script', {'name': 'Run script', 'command_topic': b + '/run_selected', 'icon': 'mdi:play'})
        if scripts:
            cfg('select', 'script', {'name': 'Script', 'command_topic': b + '/script/set',
                                     'state_topic': b + '/script', 'options': scripts, 'icon': 'mdi:script-text'})
        else:   # a select needs options: remove it while the scripts folder is empty
            topic = '%s/select/morapi_%s/script/config' % (self.discovery_prefix, node)
            self.client.publish(topic, '', qos=1, retain=True)
        cfg('switch', 'remote_starts', dict(state, name='Remote starts', command_topic=b + '/remote_starts/set',
                                            value_template='{{ value_json.remote_starts }}',
                                            state_on='ON', state_off='OFF', payload_on='ON', payload_off='OFF',
                                            icon='mdi:lock-open-variant'))
        cfg('number', 'speed', dict(state, name='Speed', command_topic=b + '/speed/set',
                                    value_template='{{ value_json.speed_pct }}', min=0, max=100, step=10,
                                    unit_of_measurement='%', mode='slider', icon='mdi:speedometer'))
        cfg('sensor', 'direction', dict(state, name='Direction', value_template='{{ value_json.direction_str }}',
                                        icon='mdi:swap-horizontal'))
        cfg('sensor', 'active_track', dict(state, name='Active track', value_template='{{ value_json.active_track }}',
                                           icon='mdi:train'))
        cfg('sensor', 'active_track_name', dict(state, name='Active track name',
                                                value_template='{{ value_json.active_track_name }}',
                                                icon='mdi:train'))
        cfg('sensor', 'job', dict(state, name='Running', value_template="{{ value_json.busy or 'idle' }}",
                                  icon='mdi:script-text-play'))
        cfg('binary_sensor', 'busy', dict(state, name='Busy', value_template='{{ value_json.running }}',
                                          device_class='running'))
        for point in self.ctl.snapshot().get('points', []):
            i = point['index']
            cfg('switch', 'point_%d' % i, dict(state, name='Point %d' % i, command_topic='%s/point/%d/set' % (b, i),
                                               value_template='{{ value_json.points[%d].status }}' % i,
                                               state_on='1', state_off='0', payload_on='ON', payload_off='OFF',
                                               icon='mdi:source-branch'))
