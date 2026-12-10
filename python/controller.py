"""Thread-safe control of a running Track, shared by the web dashboard and MQTT.

All commands go through one worker thread, in order. Callers get a job id back
and can follow it in snapshot()['last_job'] (useful for `morapi_cli.py --wait`).
"""
import json
import os
import queue
import re
import threading
import time
from collections import deque

from run import parse_script, program_section_tracks, run_track
from script_yaml import is_yaml_script
from version import __version__, git_commit, ui_build

SCRIPT_EXT = '.scr'
YAML_EXTS = ('.yml', '.yaml')
SCRIPT_EXTS = (SCRIPT_EXT,) + YAML_EXTS
_SCRIPT_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')


class ScriptError(Exception):
    pass


# Who may be named as the one who locked or unlocked remote starts over HTTP
LOCK_SOURCES = ('dashboard', 'CLI')


def _pin_of(device):
    """'GPIO17' -> 17"""
    try:
        return int(str(device.pin)[4:])
    except (ValueError, AttributeError):
        return None


class TrackController(object):

    def __init__(self, track, debug=0, log_size=500, mock_factory=None, scripts_dir=None,
                 state_file=None, lock_on_sensor_timeout=True):
        self.track = track
        self.debug = debug
        self.mock_factory = mock_factory
        self.scripts_dir = os.path.abspath(scripts_dir) if scripts_dir else None
        self.version = {'version': __version__, 'commit': git_commit(), 'ui': ui_build()}
        self.closed = False
        self._last_snapshot_error = None

        self._cond = threading.Condition()
        self._version = 0
        self._log = deque(maxlen=log_size)
        self._log_seq = 0
        self._sensor_stats = {}
        self._queue = queue.Queue()
        self._busy = None
        self._queued = 0
        self._job_seq = 0
        self._last_job = None

        # Remote starts lock: set after a sensor timeout (or by hand), kept in state_file
        self.state_file = os.path.abspath(state_file) if state_file else None
        self.lock_on_sensor_timeout = bool(lock_on_sensor_timeout)
        self._remote_lock = self._load_lock()
        self._state_file_lock = threading.Lock()

        self._runner = run_track(debug)
        self._validator = run_track(0)
        self._validator.bind_debug(lambda msg: None)
        self._runner.bind_debug(self.log)
        self._runner.bind_sections(self.notify)
        track.bind_debug(self.log)
        track.bind_sensors(self._on_sensor)
        if hasattr(track, 'bind_faults'):
            track.bind_faults(self._on_fault)
        track.bind_speed(lambda *a: self.notify())
        track.bind_track(lambda *a: self.notify())

        self._worker = threading.Thread(target=self._work, name='morapi-cmd-worker', daemon=True)
        self._worker.start()
        if self._remote_lock:
            self.log('! Remote starts are locked: %s. Re-enable them on the dashboard, with '
                     'morapi_cli.py unlock or over MQTT.' % self._remote_lock['reason'])

    # ---- change notification -------------------------------------------
    def notify(self):
        with self._cond:
            self._version += 1
            self._cond.notify_all()

    def wait(self, version, timeout):
        """Block until something changed after `version` or timeout. Returns the current version."""
        with self._cond:
            self._cond.wait_for(lambda: self._version != version, timeout=timeout)
            return self._version

    # ---- log -------------------------------------------------------------
    def log(self, message):
        with self._cond:
            for line in str(message).splitlines() or ['']:
                self._log_seq += 1
                self._log.append({'seq': self._log_seq, 'ts': time.time(), 'msg': line})
            self._version += 1
            self._cond.notify_all()
        print(message, flush=True)

    def logs_since(self, seq):
        with self._cond:
            return [entry for entry in self._log if entry['seq'] > seq]

    # ---- sensors ---------------------------------------------------------
    def _on_sensor(self, press):
        pin = _pin_of(press)
        idx = self.track.sensor_id(pin=pin)
        now = time.time()
        with self._cond:
            stats = self._sensor_stats.setdefault(idx, {'last': None, 'lap': None, 'laps': 0})
            if stats['last'] is not None:
                stats['lap'] = round(now - stats['last'], 2)
            stats['last'] = now
            stats['laps'] += 1
        self.log('* Passing sensor: %s (GPIO%s)' % (idx, pin))

    def reset_sensor_stats(self):
        with self._cond:
            self._sensor_stats.clear()
        self.notify()

    # ---- remote starts lock ---------------------------------------------
    def _load_lock(self):
        if not self.state_file:
            return None
        try:
            with open(self.state_file) as f:
                lock = json.load(f).get('remote_starts_locked')
        except FileNotFoundError:
            return None
        except (OSError, ValueError, AttributeError) as exc:
            # Fail safe: if we cannot tell whether starts were locked, lock them
            print('Unable to read %s (%s): remote starts are locked' % (self.state_file, exc), flush=True)
            return {'reason': 'the state file could not be read', 'since': time.time(), 'by': 'MoRaPi'}
        return lock if isinstance(lock, dict) and lock.get('reason') else None

    def _save_lock(self):
        if not self.state_file:
            return
        try:
            with self._state_file_lock:
                lock = self.remote_lock     # the latest state, also if two changes race
                os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
                tmp = self.state_file + '.tmp'
                with open(tmp, 'w') as f:
                    json.dump({'remote_starts_locked': lock}, f, indent=2)
                    f.write('\n')
                os.replace(tmp, self.state_file)
        except OSError as exc:
            self.log('! Unable to save %s: %s' % (self.state_file, exc))

    @property
    def remote_lock(self):
        """Why remote starts are locked (dict with reason, since, by, ...), or None."""
        with self._cond:
            return dict(self._remote_lock) if self._remote_lock else None

    def lock_remote_starts(self, reason='locked by hand', by='dashboard', **info):
        """Refuse new programs and scripts until unlock_remote_starts(). Stops and manual
        control (speed, points, tracks) keep working. Returns False if already locked."""
        with self._cond:
            if self._remote_lock:
                return False
            self._remote_lock = dict(info, reason=str(reason), since=time.time(), by=str(by))
        self._save_lock()
        self.log('! Remote starts locked (%s, by %s)' % (reason, by))
        return True

    def unlock_remote_starts(self, by='dashboard'):
        with self._cond:
            if not self._remote_lock:
                return False
            self._remote_lock = None
        self._save_lock()
        self.log('Remote starts re-enabled by %s' % by)
        return True

    def _locked_error(self):
        lock = self.remote_lock
        if not lock:
            return None
        when = time.strftime('%H:%M', time.localtime(lock.get('since') or 0))
        return 'remote starts are locked: %s at %s. Re-enable them first.' % (lock['reason'], when)

    def _on_fault(self, kind, info):
        """Called by the Track (on the worker thread) when something goes wrong on the layout."""
        if kind != 'sensor_timeout' or not self.lock_on_sensor_timeout:
            return
        dropped = self._drop_queued()
        with self._cond:
            busy = self._busy or {}
        script = busy.get('name') or busy.get('label')
        sensor = info.get('sensor')
        reason = 'sensor %s timed out' % sensor if sensor is not None else 'a sensor timed out'
        if script:
            reason += ' while running %s' % script
        self.lock_remote_starts(reason, by='MoRaPi', sensor=sensor, script=script)
        if dropped:
            self.log('! %d queued program(s) dropped' % dropped)

    # ---- commands --------------------------------------------------------
    def submit(self, cmd_list, label, script=None, name=None, manual=False):
        """Validate and queue a program. Returns (errors, job_id); job_id is None on errors.

        script/name: the script text and file name, shown in the dashboard while it runs.
        manual: a single hand-control command (speed, stop, point, track); these are
        allowed while remote starts are locked."""
        locked = None if manual else self._locked_error()
        if locked:
            return [locked], None
        errors = self._validator.verify_program(cmd_list)
        if errors:
            return errors, None
        with self._cond:
            self._job_seq += 1
            job_id = self._job_seq
            self._queued += 1
        self._queue.put((job_id, label, cmd_list, script, name))
        self.notify()
        return [], job_id

    def submit_script(self, text, label=None, name=None):
        text = str(text)
        cmd_list = parse_script(text)
        if not cmd_list:
            return ['script is empty'], None
        label = label or ('script %s' % name if name else 'script (%d commands)' % len(cmd_list))
        return self.submit(cmd_list, label, script=text, name=name)

    def _submit_call(self, label, fn):
        """Queue a Python callable as a job (for internal commands like stopping several tracks)."""
        with self._cond:
            self._job_seq += 1
            job_id = self._job_seq
            self._queued += 1
        self._queue.put((job_id, label, fn, None, None))
        self.notify()
        return [], job_id

    def _program_tracks(self):
        """Tracks the running program uses (active track at its start plus every set_track),
        or the active track when nothing runs."""
        with self._cond:
            busy = self._busy
        if busy and busy.get('tracks') is not None:
            return sorted(busy['tracks'] | {self.track.active_track})
        return [self.track.active_track]

    def _stop_tracks(self, tracks):
        label = 'stop track%s %s' % ('s' if len(tracks) > 1 else '', ', '.join(map(str, tracks)))
        return self._submit_call(label, lambda: self.track.stop_tracks(tracks))

    def _drop_queued(self):
        dropped = 0
        while True:
            try:
                self._queue.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        with self._cond:
            self._queued = max(0, self._queued - dropped)
        return dropped

    def stop(self):
        """Cancel the running program and anything queued, then slow down to a stop."""
        tracks = self._program_tracks()
        dropped = self._drop_queued()
        self.track.cancel()
        self.log('Stop requested' + (' (%d queued program(s) dropped)' % dropped if dropped else ''))
        return self._stop_tracks(tracks)

    def stop_after_step(self):
        """Let the running program finish its current step, skip the rest and anything
        queued, then slow down to a stop."""
        tracks = self._program_tracks()
        dropped = self._drop_queued()
        self._runner.finish_current_step()
        self.log('Stopping after the current step' + (' (%d queued program(s) dropped)' % dropped if dropped else ''))
        return self._stop_tracks(tracks)

    def emergency_stop(self):
        dropped = self._drop_queued()
        self.track.abort()
        self.log('!! EMERGENCY STOP' + (' (%d queued program(s) dropped)' % dropped if dropped else ''))

    def _work(self):
        while True:
            job_id, label, cmd_list, script, name = self._queue.get()
            with self._cond:
                self._queued = max(0, self._queued - 1)
                self._busy = {'id': job_id, 'label': label, 'started': time.time(),
                              'script': script, 'name': name, 'tracks': self._tracks_of(cmd_list)}
            self.notify()
            ok = False
            try:
                if callable(cmd_list):
                    ok = bool(cmd_list())
                else:
                    ok = bool(self._runner.process_commands(self.track, cmd_list, self.debug))
            except Exception as err:  # keep the worker alive whatever happens
                self.log('Error while running %s: %r' % (label, err))
            finally:
                with self._cond:
                    self._busy = None
                    self._last_job = {'id': job_id, 'label': label, 'ok': ok, 'finished': time.time(),
                                      'script': script, 'name': name}
                self.notify()

    def _tracks_of(self, cmd_list):
        """Track numbers a program can drive: the active one plus every set_track target."""
        if callable(cmd_list):
            return None
        tracks = {self.track.active_track}
        for ref in program_section_tracks(cmd_list):
            nr = self.track.track_number(ref)
            if nr is not None:
                tracks.add(nr)
        for cmd in cmd_list:
            if len(cmd) > 2 and str(cmd[1]) == 'set_track':
                nr = self.track.track_number(cmd[2])
                if nr is not None:
                    tracks.add(nr)
        return tracks

    # ---- named scripts ---------------------------------------------------
    def _script_name(self, name):
        if not self.scripts_dir:
            raise ScriptError('no scripts folder configured')
        name = str(name).strip()
        for ext in SCRIPT_EXTS:
            if name.endswith(ext):
                name = name[:-len(ext)]
                break
        if not _SCRIPT_NAME.match(name) or name.endswith('.'):
            raise ScriptError('invalid script name %r (use letters, digits, "-", "_" and ".")' % name)
        return name

    def _script_path(self, name):
        """(name, path) of a script: the existing .scr, .yml or .yaml file, else the .scr path."""
        name = self._script_name(name)
        for ext in SCRIPT_EXTS:
            path = os.path.join(self.scripts_dir, name + ext)
            if os.path.isfile(path):
                return name, path
        return name, os.path.join(self.scripts_dir, name + SCRIPT_EXT)

    def list_scripts(self):
        if not self.scripts_dir or not os.path.isdir(self.scripts_dir):
            return []
        names = set()
        for f in os.listdir(self.scripts_dir):
            base, ext = os.path.splitext(f)
            if ext in SCRIPT_EXTS and os.path.isfile(os.path.join(self.scripts_dir, f)):
                names.add(base)
        return sorted(names)

    def read_script(self, name):
        name, path = self._script_path(name)
        try:
            with open(path, 'r') as f:
                return name, f.read()
        except FileNotFoundError:
            raise ScriptError('script %r not found' % name) from None

    def save_script(self, name, text):
        """Save a script as NAME.scr, or NAME.yml for YAML text. It replaces a script
        with the same name in the other format."""
        text = str(text)
        name, old_path = self._script_path(name)
        errors = self._validator.verify_program(parse_script(text))
        if errors:
            return name, errors
        os.makedirs(self.scripts_dir, exist_ok=True)
        if is_yaml_script(text):
            path = old_path if old_path.endswith(YAML_EXTS) else os.path.join(self.scripts_dir, name + '.yml')
        else:
            path = os.path.join(self.scripts_dir, name + SCRIPT_EXT)
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            f.write(text if text.endswith('\n') else text + '\n')
        os.replace(tmp, path)
        if old_path != path and os.path.isfile(old_path):
            os.remove(old_path)     # one script per name
        self.log('Saved script %s' % name)
        self.notify()
        return name, []

    def run_named(self, name):
        """Queue a script from the scripts folder. Returns (errors, job_id). Raises ScriptError."""
        name, text = self.read_script(name)
        return self.submit_script(text, name=name)

    def has_script(self, name):
        try:
            return os.path.isfile(self._script_path(name)[1])
        except ScriptError:
            return False

    # ---- state -----------------------------------------------------------
    def close(self):
        """Mark the controller as shutting down: snapshots stop reading the hardware
        and event streams end. Call before the Track is closed."""
        self.closed = True
        self.notify()

    def snapshot(self):
        try:
            return self._snapshot()
        except Exception as exc:
            # The pins can disappear under us (shutdown, pigpiod restart). Report
            # instead of crashing the caller; log each distinct error only once.
            msg = '%s: %s' % (type(exc).__name__, exc)
            if msg != self._last_snapshot_error:
                self._last_snapshot_error = msg
                if not self.closed:
                    self.log('! Unable to read the track state: ' + msg)
            return {'ok': False, 'error': msg, 'name': self.track.name, 'mock': self.mock_factory is not None,
                    'server_time': time.time(), 'version': self.version, 'remote_lock': self.remote_lock}

    def _snapshot(self):
        t = self.track
        state = {'ok': t.is_ok() and not self.closed, 'name': t.name, 'mock': self.mock_factory is not None,
                 'server_time': time.time(), 'version': self.version, 'remote_lock': self.remote_lock}
        if not state['ok']:
            return state
        try:
            points = t.points
        except Exception:
            points = []
        with self._cond:
            sensor_stats = {str(k): dict(v) for k, v in self._sensor_stats.items()}
            busy, queued, last_job = self._busy, self._queued, self._last_job
        state.update({
            'active_track': t.active_track,
            'active_track_name': t.active_track_name,
            'sections': self._runner.sections(),
            'tracks': t.tracks,
            'speed': t.speed,
            'direction': t.direction,
            'direction_str': t.direction_str,
            'sensors': [{'index': i, 'pin': str(p), 'stats': sensor_stats.get(str(i))}
                        for i, p in enumerate(t.sensors)],
            'points': [{'index': i, 'pin': p.get('GPIO'), 'status': p.get('status'), 'type': p.get('type')}
                       for i, p in enumerate(points)],
            'busy': busy['label'] if busy else None,
            'job': dict(busy, tracks=sorted(busy['tracks'])) if busy and busy.get('tracks') is not None else busy,
            'queued': queued,
            'last_job': last_job,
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
        pin = self.mock_factory.pin(sensors[idx])

        def blip():
            pin.drive_low()
            time.sleep(0.1)
            pin.drive_high()
        threading.Thread(target=blip, daemon=True).start()
        return True
