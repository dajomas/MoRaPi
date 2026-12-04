#!/usr/bin/python3
"""Web dashboard for MoRaPi.

Start it through model_track.py so it shares the Track that was built from
the command line and config file:

    python3 model_track.py -f web [--web-port 5000] [--mock]

Running this file directly does the same thing (``-f web`` is added for you).

The UI is a Vue app (source in frontend/, built into static/ so the Pi only
needs Python) that gets live updates over Server-Sent Events from /api/events. Commands that take time
(speed ramps, run_for, scripts) run one after the other on a worker thread, so
HTTP requests return immediately. Emergency stop bypasses that queue.
"""
import json
import os
import queue
import sys
import threading
import time
from collections import deque

from flask import Flask, Response, jsonify, request, send_from_directory

from defaults import help_text
from run import run_track

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')


def _pin_of(device):
    """'GPIO17' -> 17"""
    try:
        return int(str(device.pin)[4:])
    except (ValueError, AttributeError):
        return None


def parse_script(text):
    """Turn script text into a command list, same rules as model_track --script."""
    cmd_list = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            cmd_list.append(line.split())
    return cmd_list


def _abort(track):
    """Emergency stop: interrupt running ramps/waits when the Track supports it."""
    if hasattr(track, 'abort'):
        track.abort()
    elif track.is_ok():
        track.stop(track.force_stop)


def _new_runner(debug=0):
    runner = run_track()
    # verify_program() needs the debug level, which older run.py only sets in process_commands()
    if not hasattr(runner, '_run_track__debug'):
        runner._run_track__debug = debug
    return runner


class TrackController(object):
    """Thread-safe wrapper around a railway.Track for the web UI."""

    def __init__(self, track, debug=0, log_size=500, mock_factory=None):
        self.track = track
        self.debug = debug
        self.mock_factory = mock_factory

        self.__cond = threading.Condition()
        self.__version = 0
        self.__log = deque(maxlen=log_size)
        self.__log_seq = 0
        self.__sensor_stats = {}
        self.__queue = queue.Queue()
        self.__busy = None
        self.__queued = 0

        self.__runner = _new_runner(debug)
        self.__validator = _new_runner(0)
        self.__validator.bind_debug(lambda msg: None)
        self.__runner.bind_debug(self.log)
        track.bind_debug(self.log)
        track.bind_sensors(self.__on_sensor)
        track.bind_speed(lambda *a: self.notify())
        track.bind_track(lambda *a: self.notify())

        self.__worker = threading.Thread(target=self.__work, name='web-cmd-worker', daemon=True)
        self.__worker.start()

    # ---- change notification -------------------------------------------
    def notify(self):
        with self.__cond:
            self.__version += 1
            self.__cond.notify_all()

    def wait(self, version, timeout):
        """Block until something changed after `version` or timeout. Returns current version."""
        with self.__cond:
            self.__cond.wait_for(lambda: self.__version != version, timeout=timeout)
            return self.__version

    # ---- log -------------------------------------------------------------
    def log(self, message):
        with self.__cond:
            for line in str(message).splitlines() or ['']:
                self.__log_seq += 1
                self.__log.append({'seq': self.__log_seq, 'ts': time.time(), 'msg': line})
            self.__version += 1
            self.__cond.notify_all()
        print(message, flush=True)

    def logs_since(self, seq):
        with self.__cond:
            return [entry for entry in self.__log if entry['seq'] > seq]

    # ---- sensors ---------------------------------------------------------
    def __on_sensor(self, press):
        pin = _pin_of(press)
        idx = self.track.sensor_id(pin=pin)
        now = time.time()
        with self.__cond:
            stats = self.__sensor_stats.setdefault(idx, {'last': None, 'lap': None, 'laps': 0})
            if stats['last'] is not None:
                stats['lap'] = round(now - stats['last'], 2)
            stats['last'] = now
            stats['laps'] += 1
        self.log('* Passing sensor: %s (GPIO%s)' % (idx, pin))

    def reset_sensor_stats(self):
        with self.__cond:
            self.__sensor_stats.clear()
        self.notify()

    # ---- commands --------------------------------------------------------
    def submit(self, cmd_list, label):
        """Validate and queue a list of [order, cmd, *args]. Returns a list of errors."""
        errors = self.__validator.verify_program(cmd_list)
        if errors:
            return errors
        with self.__cond:
            self.__queued += 1
        self.__queue.put((label, cmd_list))
        self.notify()
        return []

    def emergency_stop(self):
        _abort(self.track)
        dropped = 0
        while True:
            try:
                self.__queue.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        with self.__cond:
            self.__queued = max(0, self.__queued - dropped)
        self.log('!! EMERGENCY STOP' + (' (%d queued command(s) dropped)' % dropped if dropped else ''))

    def __work(self):
        while True:
            label, cmd_list = self.__queue.get()
            with self.__cond:
                self.__queued = max(0, self.__queued - 1)
                self.__busy = label
            self.notify()
            try:
                self.__runner.process_commands(self.track, cmd_list, self.debug)
            except Exception as err:  # keep the worker alive whatever happens
                self.log('Error while running %s: %r' % (label, err))
            finally:
                with self.__cond:
                    self.__busy = None
                self.notify()

    # ---- state -----------------------------------------------------------
    def snapshot(self):
        t = self.track
        state = {'ok': t.is_ok(), 'name': t.name, 'mock': self.mock_factory is not None,
                 'server_time': time.time()}
        if not state['ok']:
            return state
        try:
            points = t.points
        except Exception:
            points = []
        with self.__cond:
            sensor_stats = {str(k): dict(v) for k, v in self.__sensor_stats.items()}
            busy, queued = self.__busy, self.__queued
        state.update({
            'active_track': t.active_track,
            'tracks': t.tracks,
            'speed': t.speed,
            'direction': t.direction,
            'direction_str': t.direction_str,
            'sensors': [{'index': i, 'pin': str(p), 'stats': sensor_stats.get(str(i))}
                        for i, p in enumerate(t.sensors)],
            'points': [{'index': i, 'pin': p.get('GPIO'), 'status': p.get('status'), 'type': p.get('type')}
                       for i, p in enumerate(points)],
            'busy': busy,
            'queued': queued,
            'aborted': bool(getattr(t, 'aborted', False)),
        })
        return state

    def simulate_sensor(self, idx):
        """Mock mode only: pretend a train passes sensor `idx`."""
        if self.mock_factory is None:
            return False
        sensors = list(self.track.sensors)
        if not 0 <= idx < len(sensors):
            return False
        pin_nr = sensors[idx]
        if isinstance(pin_nr, (list, tuple)):
            pin_nr = pin_nr[0]
        elif isinstance(pin_nr, dict):
            pin_nr = pin_nr.get('pin')
        pin = self.mock_factory.pin(pin_nr)

        def blip():
            pin.drive_low()
            time.sleep(0.1)
            pin.drive_high()
        threading.Thread(target=blip, daemon=True).start()
        return True


def create_app(controller):
    app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='/static')
    ctl = controller

    def body():
        return request.get_json(silent=True) or {}

    def queued(cmd_list, label):
        errors = ctl.submit(cmd_list, label)
        if errors:
            return jsonify({'status': 'error', 'errors': errors}), 400
        return jsonify({'status': 'queued'})

    @app.get('/')
    def index():
        return send_from_directory(STATIC_DIR, 'index.html')

    @app.get('/api/state')
    def api_state():
        return jsonify(ctl.snapshot())

    @app.get('/api/info')
    def api_info():
        return jsonify({'name': ctl.track.name, 'help': help_text, 'mock': ctl.mock_factory is not None})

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
            while True:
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
            return jsonify({'status': 'error', 'errors': ['invalid speed or direction']}), 400
        force = bool(data.get('force', False))
        if speed <= 0 or direction == 0:
            return queued([[0, 'stop']], 'stop')
        return queued([[0, 'set_speed', speed, direction, force]],
                      'set speed %d%% %s' % (round(speed * 100), 'forward' if direction > 0 else 'reverse'))

    @app.post('/api/stop')
    def api_stop():
        return queued([[0, 'stop']], 'stop')

    @app.post('/api/estop')
    def api_estop():
        ctl.emergency_stop()
        return jsonify({'status': 'ok'})

    @app.post('/api/track')
    def api_track():
        idx = body().get('track', 0)
        return queued([[0, 'set_track', idx]], 'switch to track %s' % idx)

    @app.post('/api/point')
    def api_point():
        data = body()
        idx = data.get('point', 0)
        state = data.get('state', 'toggle')
        cmd = {0: 'point_state_0', 1: 'point_state_1'}.get(state, 'point_toggle')
        return queued([[0, cmd, idx]], '%s %s' % (cmd, idx))

    @app.post('/api/script')
    def api_script():
        cmd_list = parse_script(str(body().get('script', '')))
        if not cmd_list:
            return jsonify({'status': 'error', 'errors': ['script is empty']}), 400
        return queued(cmd_list, 'script (%d commands)' % len(cmd_list))

    @app.post('/api/command')
    @app.post('/command')  # kept for the old dashboard API
    def api_command():
        data = body()
        cmd = data.get('cmd')
        args = data.get('args', [])
        if not isinstance(args, list):
            args = [args]
        return queued([[0, cmd] + args], str(cmd))

    @app.post('/api/sensors/reset')
    def api_sensor_reset():
        ctl.reset_sensor_stats()
        return jsonify({'status': 'ok'})

    @app.post('/api/mock/sensor/<int:idx>')
    def api_mock_sensor(idx):
        if not ctl.simulate_sensor(idx):
            return jsonify({'status': 'error', 'errors': ['not in mock mode or no such sensor']}), 400
        return jsonify({'status': 'ok'})

    return app


def serve(track, host='0.0.0.0', port=5000, debug=0, mock_factory=None):
    """Run the web dashboard for an initialised Track. Blocks until Ctrl-C."""
    controller = TrackController(track, debug=debug, mock_factory=mock_factory)
    app = create_app(controller)
    shown = 'localhost' if host in ('0.0.0.0', '::') else host
    print('MoRaPi web dashboard on http://%s:%s/  (Ctrl-C to quit)' % (shown, port), flush=True)
    try:
        # Never enable Flask's debugger here: it allows remote code execution.
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
    finally:
        _abort(track)


if __name__ == '__main__':
    import model_track
    if not any(a in sys.argv for a in ('-f', '--f', '--function')):
        sys.argv[1:1] = ['-f', 'web']
    model_track.main()
