#!/usr/bin/python3
"""Web dashboard and HTTP API for MoRaPi.

Start it through model_track.py so it shares the Track that was built from
the command line and config file:

    python3 model_track.py -f web [--web-port 5000] [--mock] [--api-token ...] [--mqtt-host ...]

Running this file directly does the same thing (``-f web`` is added for you).

The UI is a Vue app (source in frontend/, built into static/ so the Pi only
needs Python) that gets live updates over Server-Sent Events from /api/events.
Commands run one after the other on a worker thread (see controller.py), so
HTTP requests return immediately. Stop and emergency stop bypass that queue.

When an API token is set, every /api/ request needs it, as
``Authorization: Bearer <token>``, an ``X-API-Token`` header or (for the
event stream only) ``?token=<token>``.
"""
import hmac
import json
import os
import sys
import time

from flask import Flask, Response, jsonify, request, send_from_directory

from controller import LOCK_SOURCES, ScriptError, TrackController
from defaults import help_text
from run import script_to_yaml

# The MoRaPi folder: this module lives in its python/ subfolder
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, 'static')


def create_app(controller, api_token=None):
    app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='/static')
    ctl = controller

    def body():
        return request.get_json(silent=True) or {}

    def error(message, status=400):
        return jsonify({'status': 'error', 'errors': message if isinstance(message, list) else [message]}), status

    def queued(result):
        errors, job_id = result
        if errors:
            return error(errors)
        return jsonify({'status': 'queued', 'job': job_id})

    @app.before_request
    def check_token():
        if not api_token or not request.path.startswith('/api/'):
            return None
        given = request.headers.get('X-API-Token', '')
        auth = request.headers.get('Authorization', '')
        if auth.lower().startswith('bearer '):
            given = auth[7:].strip()
        if not given and request.path == '/api/events':
            given = request.args.get('token', '')   # EventSource cannot send headers
        if not hmac.compare_digest(given.encode(), api_token.encode()):
            return error('missing or wrong API token', 401)
        return None

    @app.get('/')
    def index():
        # Always revalidate the page, so a new build is picked up right after an update.
        # The assets it loads have a hash in their name and can be cached.
        response = send_from_directory(STATIC_DIR, 'index.html')
        response.headers['Cache-Control'] = 'no-cache'
        return response

    @app.get('/api/state')
    def api_state():
        return jsonify(ctl.snapshot())

    @app.get('/api/info')
    def api_info():
        return jsonify({'name': ctl.track.name, 'help': help_text, 'mock': ctl.mock_factory is not None,
                        'scripts_dir': ctl.scripts_dir})

    @app.get('/api/logs')
    def api_logs():
        return jsonify(ctl.logs_since(request.args.get('since', 0, type=int)))

    @app.get('/api/events')
    def api_events():
        since = request.args.get('since', 0, type=int)

        def stream(log_seq):
            version = -1
            last_state = None
            last_sent = 0
            while not ctl.closed:
                version = ctl.wait(version, timeout=0.5)
                state = ctl.snapshot()
                logs = ctl.logs_since(log_seq)
                if logs:
                    log_seq = logs[-1]['seq']
                state_cmp = {k: v for k, v in state.items() if k != 'server_time'}
                now = time.time()
                if logs or state_cmp != last_state:
                    last_state = state_cmp
                    last_sent = now
                    yield 'data: %s\n\n' % json.dumps({'state': state, 'logs': logs})
                elif now - last_sent > 15:
                    last_sent = now
                    yield ': ping\n\n'

        headers = {'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'}
        return Response(stream(since), mimetype='text/event-stream', headers=headers)

    @app.post('/api/speed')
    def api_speed():
        data = body()
        try:
            speed = round(float(data.get('speed', 0)), 3)
            direction = int(data.get('direction', 1))
        except (TypeError, ValueError):
            return error('invalid speed or direction')
        force = bool(data.get('force', False))
        if speed <= 0 or direction == 0:
            return queued(ctl.submit([[0, 'stop']], 'stop', manual=True))
        return queued(ctl.submit([[0, 'set_speed', speed, direction, force]],
                                 'set speed %d%% %s' % (round(speed * 100), 'forward' if direction > 0 else 'reverse'),
                                 manual=True))

    @app.post('/api/stop')
    def api_stop():
        """Cancel the running program and anything queued, then slow down to a stop.
        With {"after_step": true} (or ?after_step=1) the current step finishes first."""
        after = body().get('after_step') or request.args.get('after_step') in ('1', 'true', 'yes')
        return queued(ctl.stop_after_step() if after else ctl.stop())

    @app.post('/api/convert')
    def api_convert():
        """Convert a .scr script to YAML: {"script": "..."} -> {"script": "<yaml>"}."""
        data = body()
        text = data.get('script') if isinstance(data, dict) else None
        if text is None:
            text = request.get_data(as_text=True)
        converted, errors = script_to_yaml(text or '')
        if errors:
            return jsonify({'status': 'error', 'errors': errors}), 400
        return jsonify({'status': 'ok', 'script': converted})

    @app.post('/api/estop')
    def api_estop():
        ctl.emergency_stop()
        return jsonify({'status': 'ok'})

    @app.post('/api/track')
    def api_track():
        idx = body().get('track', 0)
        return queued(ctl.submit([[0, 'set_track', idx]], 'switch to track %s' % idx, manual=True))

    @app.post('/api/point')
    def api_point():
        data = body()
        idx = data.get('point', 0)
        state = data.get('state', 'toggle')
        cmd = {0: 'point_state_0', 1: 'point_state_1'}.get(state, 'point_toggle')
        return queued(ctl.submit([[0, cmd, idx]], '%s %s' % (cmd, idx), manual=True))

    @app.post('/api/script')
    def api_script():
        """Run script text: JSON {"script": "..."} or a text/plain body."""
        name = request.args.get('name')
        if request.is_json:
            text = str(body().get('script', ''))
            name = body().get('name') or name
        else:
            text = request.get_data(as_text=True)
        return queued(ctl.submit_script(text, name=str(name) if name else None))

    @app.get('/api/scripts')
    def api_scripts():
        return jsonify({'scripts': ctl.list_scripts(), 'folder': ctl.scripts_dir})

    @app.get('/api/scripts/<name>')
    def api_script_get(name):
        try:
            name, text = ctl.read_script(name)
        except ScriptError as exc:
            return error(str(exc), 404)
        return jsonify({'name': name, 'script': text})

    @app.put('/api/scripts/<name>')
    def api_script_put(name):
        text = str(body().get('script', '')) if request.is_json else request.get_data(as_text=True)
        try:
            name, errors = ctl.save_script(name, text)
        except (ScriptError, OSError) as exc:
            return error(str(exc))
        if errors:
            return error(errors)
        return jsonify({'status': 'saved', 'name': name})

    @app.post('/api/scripts/<name>/run')
    def api_script_run(name):
        try:
            return queued(ctl.run_named(name))
        except ScriptError as exc:
            return error(str(exc), 404)

    @app.post('/api/command')
    @app.post('/command')  # kept for the old dashboard API
    def api_command():
        data = body()
        cmd = data.get('cmd')
        args = data.get('args', [])
        if not isinstance(args, list):
            args = [args]
        return queued(ctl.submit([[0, cmd] + args], str(cmd)))

    @app.get('/api/remote-starts')
    def api_remote_starts():
        lock = ctl.remote_lock
        return jsonify({'enabled': lock is None, 'lock': lock})

    @app.post('/api/remote-starts')
    def api_remote_starts_set():
        """{"enabled": false} locks remote starts of programs and scripts, {"enabled": true}
        re-enables them. Optional "reason" (when locking) and "source" ("dashboard" or "CLI")."""
        data = body()
        if not isinstance(data.get('enabled'), bool):
            return error('send {"enabled": true} or {"enabled": false}')
        by = data.get('source') if data.get('source') in LOCK_SOURCES else 'API'
        if data['enabled']:
            ctl.unlock_remote_starts(by=by)
        else:
            reason = str(data.get('reason') or 'locked by hand')[:200]
            ctl.lock_remote_starts(reason, by=by)
        lock = ctl.remote_lock
        return jsonify({'status': 'ok', 'enabled': lock is None, 'lock': lock})

    @app.post('/api/sensors/reset')
    def api_sensor_reset():
        ctl.reset_sensor_stats()
        return jsonify({'status': 'ok'})

    @app.post('/api/mock/sensor/<int:idx>')
    def api_mock_sensor(idx):
        if not ctl.simulate_sensor(idx):
            return error('not in mock mode or no such sensor')
        return jsonify({'status': 'ok'})

    return app


def serve(track, host='0.0.0.0', port=5000, debug=0, mock_factory=None,
          scripts_dir=None, api_token=None, mqtt=None, state_file=None, lock_on_sensor_timeout=True):
    """Run the web dashboard for an initialised Track. Blocks until Ctrl-C.

    mqtt: optional dict of MQTT settings (see mqtt_bridge.MqttBridge) to also
    expose the track over MQTT with Home Assistant discovery.
    """
    if scripts_dir and not os.path.isabs(os.path.expanduser(scripts_dir)):
        # relative to the MoRaPi folder, so it works whatever directory cron starts us in
        scripts_dir = os.path.join(BASE_DIR, scripts_dir)
    elif scripts_dir:
        scripts_dir = os.path.expanduser(scripts_dir)
    controller = TrackController(track, debug=debug, mock_factory=mock_factory, scripts_dir=scripts_dir,
                                 state_file=state_file, lock_on_sensor_timeout=lock_on_sensor_timeout)
    app = create_app(controller, api_token=api_token or None)
    bridge = None
    if mqtt and mqtt.get('host'):
        from mqtt_bridge import MqttBridge   # lazy: paho-mqtt is only needed for MQTT
        bridge = MqttBridge(controller, **mqtt)
        bridge.start()
    shown = 'localhost' if host in ('0.0.0.0', '::') else host
    print('MoRaPi web dashboard on http://%s:%s/  (Ctrl-C to quit)' % (shown, port), flush=True)
    if not api_token:
        print('No API token set: anyone who can reach this port can drive the trains.', flush=True)
    try:
        # Never enable Flask's debugger here: it allows remote code execution.
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
    finally:
        controller.close()      # first: stop live updates from reading pins that are about to go
        if bridge:
            bridge.stop()
        track.abort()


if __name__ == '__main__':
    sys.path.insert(0, BASE_DIR)     # model_track.py is in the MoRaPi folder
    import model_track
    if not any(a in sys.argv for a in ('-f', '--f', '--function')):
        sys.argv[1:1] = ['-f', 'web']
    sys.exit(model_track.main())
