"""Control of a model railway: H-bridge track segments, sensors and points.

All hardware access goes through gpiozero. By default every pin factory is a
PiGPIOFactory talking to pigpiod, so the code can run on the Pi itself or on
another machine. Pass an already-built factory (for example gpiozero's
MockFactory) as ``pin_factories={'default': {'pin_factory': factory}}`` to run
without hardware.

Thread safety: motion commands (set_speed, stop, run_for, run_until, pause,
wait_for_sensor) are serialised by a lock. ``abort()`` and ``cancel()`` can be
called from any thread and interrupt the command that is running.
"""
import functools
import textwrap
import threading
from contextlib import contextmanager
from time import monotonic, time

from gpiozero import Button, Motor, OutputDevice, Servo
from gpiozero.exc import GPIOZeroError

from debuglog import DebugOutput
from defaults import parse_direction

# maximum value is 1
MAX_SPEED = 1.0

# How often blocking waits look at sensors and the abort flag (seconds)
_POLL_INTERVAL = 0.02


class TrackError(Exception):
    """Invalid configuration or hardware that cannot be initialised."""


class Aborted(Exception):
    """Raised inside a running command when abort() or cancel() is called."""


def _abortable(method):
    """Run a public motion method as a command that abort()/cancel() can interrupt.

    Called directly, the method returns False when it is interrupted. Called
    from inside another command (or a session()), the Aborted exception is
    passed on so the outer command stops as well.
    """
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            with self.session():
                return method(self, *args, **kwargs)
        except Aborted:
            if getattr(self._tls, 'depth', 0):
                raise
            self._log(f'{method.__name__} interrupted', 1)
            return False
    return wrapper


def _as_pin(value, what):
    """Return value as a GPIO number (int), accepting integral floats from the CLI."""
    if isinstance(value, bool):
        raise TrackError(f'invalid {what}: {value!r}')
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or value < 0:
        raise TrackError(f'invalid {what}: {value!r}')
    return value


class _RelayPoint:
    """Point driven by an (active-low) relay. State 0 = relay off, 1 = relay on."""
    kind = 'relay'

    def __init__(self, pin, pin_factory):
        self.pin = pin
        # Create it active-low and off from the start, so the relay never clicks on at startup.
        self.device = OutputDevice(pin, active_high=False, initial_value=False, pin_factory=pin_factory)

    @property
    def state(self):
        return int(self.device.value)

    def set_state(self, state):
        self.device.value = bool(state)


class _ServoPoint:
    """Point driven by a servo. State 0 = 'straight' position, 1 = 'turn' position."""
    kind = 'servo'

    def __init__(self, pin, pin_factory, straight, turn):
        self.pin = pin
        self.straight = straight
        self.turn = turn
        self._state = 0
        self.device = Servo(pin, initial_value=straight, pin_factory=pin_factory)

    @property
    def state(self):
        return self._state

    def set_state(self, state):
        self._state = 1 if state else 0
        self.device.value = self.turn if self._state else self.straight


class Track:
    """A model railway with one or more track segments, sensors and points."""

    GO_BACKWARD = -1
    GO_STOP = 0
    GO_FORWARD = 1
    FORCE_STOP = 99

    # Lower-case aliases kept for scripts written against older versions
    go_backward = GO_BACKWARD
    go_stop = GO_STOP
    go_forward = GO_FORWARD
    force_stop = FORCE_STOP

    _DIRECTION_NAMES = {-1: 'backward', 0: 'stop', 1: 'forward'}

    def __init__(self, name='track',
                 host='localhost', port=8888,
                 pin_factories=None,
                 pin_enable=None, pin_fwd=17, pin_rev=18, tracks=None,
                 max_speed=MAX_SPEED, steps=10, ctime=5,
                 sensor_pins=None, point_pins=None, servos=None,
                 sensor_bounce_time=0.05, sensor_holdoff=1.0, sensor_timeout=None,
                 track_names=None, debug=0, help=False):

        self._log = DebugOutput(debug, 'morapi.track')
        self._name = name
        self._host = host
        self._port = port
        self._max_speed = min(max(float(max_speed), 0.0), MAX_SPEED)
        self._steps = max(int(steps), 1)
        self._ctime = max(float(ctime), 0.0)
        self._speed_change = self._max_speed / self._steps
        self._acc_delay = self._ctime / self._steps
        self._bounce_time = sensor_bounce_time or None
        self._sensor_holdoff = sensor_holdoff or 0
        self._sensor_timeout = sensor_timeout or None

        self._factories = {}          # name -> gpiozero pin factory
        self._own_factories = []      # factories created here (closed in close())
        self._tracks = []             # dicts: fwd, rev, enable, pin_factory, motor, enable_dev
        self._sensors = []            # dicts: pin, pin_factory, device, stats
        self._points = []             # _RelayPoint / _ServoPoint
        self._used_pins = set()       # (pin_factory, pin)
        self._current = None
        self._closed = False

        self._track_observers = []
        self._speed_observers = []
        self._direction_observers = []
        self._sensor_observers = []
        self._fault_observers = []

        # Locking: _motion_lock serialises commands, _io_lock guards motor writes,
        # _abort_lock guards the abort generation counter.
        self._motion_lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._abort_lock = threading.Lock()
        self._sensor_lock = threading.Lock()
        self._abort_event = threading.Event()
        self._abort_gen = 0
        self._busy = 0
        self._busy_lock = threading.Lock()
        self._parallel = 0            # number of running parallel sections
        self._tls = threading.local()

        if help:
            self.help()
            return

        if not tracks:
            tracks = [[pin_fwd, pin_rev] + ([pin_enable] if pin_enable is not None else [])]

        try:
            self._init_pin_factories(pin_factories)
            track_names = list(track_names or [])
            for nr, spec in enumerate(tracks):
                conf = self._parse_track(spec)
                if nr < len(track_names) and track_names[nr] not in (None, ''):
                    conf['name'] = self._check_track_name(track_names[nr])
                self._add_track(conf)
            for spec in sensor_pins or []:
                self._add_sensor(self._parse_simple_pin(spec, 'sensor'))
            for spec in point_pins or []:
                self._add_relay_point(self._parse_simple_pin(spec, 'point'))
            for spec in servos or []:
                self._add_servo_point(self._parse_servo(spec))
            self.set_track(0)
        except (TrackError, GPIOZeroError, OSError) as exc:
            self._log(f'! Unable to initialize the track: {exc}', 0)
            self.close()

    # ------------------------------------------------------------------ properties

    @property
    def name(self) -> str:
        """Return the name of the track"""
        return self._name

    @property
    def _cur(self):
        """The track commands act on: the section's own track inside a parallel
        section, otherwise the active track."""
        track = getattr(self._tls, 'track', None)
        return self._current if track is None else track

    @property
    def _motor(self):
        return self._tracks[self._cur]['motor'] if self._cur is not None else None

    @property
    def speed(self) -> float:
        motor = self._motor
        return round(abs(motor.value), 3) if motor is not None else 0.0

    @property
    def direction(self) -> int:
        motor = self._motor
        if motor is None or round(motor.value, 3) == 0:
            return self.GO_STOP
        return self.GO_FORWARD if motor.value > 0 else self.GO_BACKWARD

    @property
    def direction_str(self) -> str:
        return self._DIRECTION_NAMES[self.direction]

    @property
    def active_track(self):
        return self._current

    @property
    def active_track_name(self) -> str:
        """Name of the active track ('Track <nr>' when it has none), or None."""
        return None if self._current is None else self.track_label(self._current)

    @property
    def track_names(self) -> list:
        """The configured track names, None for a track without one."""
        return [track['name'] for track in self._tracks]

    def track_label(self, track_nr):
        """Name of track track_nr, or 'Track <nr>' when it has none."""
        name = self._tracks[track_nr]['name']
        return name if name else f'Track {track_nr}'

    def track_number(self, track):
        """Return the number of a track given by number or by name (case-insensitive), or None."""
        if isinstance(track, bool):
            return None
        if isinstance(track, int) or (isinstance(track, float) and track.is_integer()):
            nr = int(track)
            return nr if 0 <= nr < len(self._tracks) else None
        text = str(track).strip()
        if text.isdigit():
            nr = int(text)
            return nr if 0 <= nr < len(self._tracks) else None
        for nr, conf in enumerate(self._tracks):
            if conf['name'] and conf['name'].casefold() == text.casefold():
                return nr
        return None

    @property
    def max_speed(self) -> float:
        return self._max_speed

    @property
    def use_enable_pin(self) -> bool:
        return self._cur is not None and self._tracks[self._cur]['enable_dev'] is not None

    @property
    def tracks(self) -> list:
        return [self.get_track_status(nr) for nr in range(len(self._tracks))]

    @property
    def sensors(self) -> list:
        """GPIO numbers of the sensors, in sensor-number order."""
        return [sensor['pin'] for sensor in self._sensors]

    @property
    def sensor_stats(self) -> list:
        """Per sensor: GPIO, trigger count, last trigger (epoch seconds) and last lap time (seconds)."""
        with self._sensor_lock:
            return [{'sensor': nr, 'GPIO': s['pin'], 'count': s['count'],
                     'last_triggered': s['last_triggered'], 'last_lap': s['last_lap']}
                    for nr, s in enumerate(self._sensors)]

    @property
    def points(self) -> list:
        return [{'GPIO': point.pin, 'status': point.state, 'type': point.kind} for point in self._points]

    @property
    def is_busy(self) -> bool:
        """True while a motion command or program is running."""
        return self._busy > 0

    @property
    def aborted(self) -> bool:
        """True after abort()/cancel() until the next command starts."""
        return self._abort_event.is_set()

    # ------------------------------------------------------------------ configuration parsing

    def _init_pin_factories(self, pin_factories):
        conf = {name: dict(item or {}) for name, item in (pin_factories or {}).items()}
        conf.setdefault('default', {})
        for name, item in conf.items():
            factory = item.get('pin_factory')
            if factory is None:
                host = item.get('host') or self._host
                port = item.get('port') or self._port
                try:
                    from gpiozero.pins.pigpio import PiGPIOFactory
                    factory = PiGPIOFactory(host=host, port=port)
                except Exception as exc:  # pigpio raises plain OSError/IOError subclasses
                    raise TrackError(f'unable to connect to pigpiod on {host}:{port} '
                                     f'(pin factory {name!r}): {exc}') from exc
                self._own_factories.append(factory)
            self._factories[name] = factory

    def _factory(self, name):
        if name not in self._factories:
            raise TrackError(f'unknown pin factory {name!r}')
        return self._factories[name]

    def _claim_pin(self, pin, pin_factory, what):
        key = (pin_factory, pin)
        if key in self._used_pins:
            raise TrackError(f'duplicate pin GPIO{pin} ({what}, pin factory {pin_factory!r})')
        self._used_pins.add(key)

    def _check_track_name(self, name):
        """Return name as a clean track name. Names may not be a number (that would be
        ambiguous in set_track) and must be unique, ignoring case."""
        if name is None:
            return None
        name = ' '.join(str(name).split())
        if not name:
            return None
        if name.isdigit():
            raise TrackError(f'track name {name!r} can not be a number')
        for nr, conf in enumerate(self._tracks):
            if conf['name'] and conf['name'].casefold() == name.casefold():
                raise TrackError(f'track name {name!r} is already used by track {nr}')
        return name

    def _parse_track(self, spec):
        """Accept [fwd, rev], [fwd, rev, enable], [fwd, rev, 'factory'],
        [fwd, rev, enable, 'factory'] or a dict with those keys plus an optional name."""
        name = None
        if isinstance(spec, dict):
            fwd, rev = spec.get('fwd'), spec.get('rev')
            enable = spec.get('enable')
            pin_factory = spec.get('pin_factory') or 'default'
            name = spec.get('name')
        elif isinstance(spec, (list, tuple)) and len(spec) >= 2:
            fwd, rev = spec[0], spec[1]
            enable, pin_factory = None, 'default'
            for item in spec[2:]:
                if isinstance(item, str):
                    pin_factory = item
                elif item is not None:
                    enable = item
        else:
            raise TrackError(f'invalid track definition: {spec!r}')
        return {
            'fwd': _as_pin(fwd, 'forward pin'),
            'rev': _as_pin(rev, 'reverse pin'),
            'enable': None if enable is None else _as_pin(enable, 'enable pin'),
            'pin_factory': pin_factory,
            'name': self._check_track_name(name),
        }

    def _parse_simple_pin(self, spec, what):
        """Accept pin, [pin], [pin, 'factory'] or {'pin': pin, 'pin_factory': 'factory'}."""
        if isinstance(spec, dict):
            pin, pin_factory = spec.get('pin'), spec.get('pin_factory')
        elif isinstance(spec, (list, tuple)) and spec:
            pin = spec[0]
            pin_factory = spec[1] if len(spec) > 1 else None
        else:
            pin, pin_factory = spec, None
        return {'pin': _as_pin(pin, f'{what} pin'), 'pin_factory': pin_factory or 'default'}

    def _parse_servo(self, spec):
        """Accept {'pin', 'straight', 'turn', 'pin_factory'}, [pin, turn],
        [pin, straight, turn] or [pin, straight, turn, 'factory'].
        Positions are servo values from -1 to 1."""
        if isinstance(spec, dict):
            pin = spec.get('pin')
            straight = spec.get('straight', -1.0)
            turn = spec.get('turn', 1.0)
            pin_factory = spec.get('pin_factory') or 'default'
        elif isinstance(spec, (list, tuple)) and len(spec) >= 2:
            values = [item for item in spec if not isinstance(item, str)]
            names = [item for item in spec if isinstance(item, str)]
            pin_factory = names[0] if names else 'default'
            if len(values) == 2:
                pin, straight, turn = values[0], 0.0, values[1]
            elif len(values) == 3:
                pin, straight, turn = values
            else:
                raise TrackError(f'invalid servo definition: {spec!r}')
        else:
            raise TrackError(f'invalid servo definition: {spec!r}')
        try:
            straight, turn = float(straight), float(turn)
        except (TypeError, ValueError):
            raise TrackError(f'invalid servo positions: {spec!r}') from None
        if not (-1 <= straight <= 1 and -1 <= turn <= 1):
            raise TrackError(f'servo positions must be between -1 and 1: {spec!r}')
        return {'pin': _as_pin(pin, 'servo pin'), 'pin_factory': pin_factory,
                'straight': straight, 'turn': turn}

    # ------------------------------------------------------------------ device creation

    def _add_track(self, conf):
        nr = len(self._tracks)
        factory = self._factory(conf['pin_factory'])
        pins = [conf['fwd'], conf['rev']] + ([conf['enable']] if conf['enable'] is not None else [])
        for pin in pins:
            self._claim_pin(pin, conf['pin_factory'], f'track {nr}')
        label = f" ({conf['name']})" if conf.get('name') else ''
        self._log(f"* Initializing track {nr}{label} on pins GPIO{conf['fwd']} and GPIO{conf['rev']}", 0)
        conf['motor'] = Motor(conf['fwd'], conf['rev'], pin_factory=factory, pwm=True)
        conf['enable_dev'] = None
        if conf['enable'] is not None:
            self._log(f"* Initializing track {nr} enable pin GPIO{conf['enable']}", 0)
            conf['enable_dev'] = OutputDevice(conf['enable'], pin_factory=factory)
        self._tracks.append(conf)
        return nr

    def _add_sensor(self, conf):
        nr = len(self._sensors)
        factory = self._factory(conf['pin_factory'])
        self._claim_pin(conf['pin'], conf['pin_factory'], f'sensor {nr}')
        self._log(f"* Initializing sensor {nr} on pin GPIO{conf['pin']}", 0)
        device = Button(conf['pin'], pin_factory=factory, bounce_time=self._bounce_time)
        conf.update(device=device, count=0, last_triggered=None, last_lap=None, last_mono=None)
        device.when_released = lambda dev, nr=nr: self._on_sensor(nr, dev)
        self._sensors.append(conf)
        return nr

    def _add_relay_point(self, conf):
        nr = len(self._points)
        factory = self._factory(conf['pin_factory'])
        self._claim_pin(conf['pin'], conf['pin_factory'], f'point {nr}')
        self._log(f"* Initializing point {nr} on pin GPIO{conf['pin']}", 0)
        self._points.append(_RelayPoint(conf['pin'], factory))
        return nr

    def _add_servo_point(self, conf):
        nr = len(self._points)
        factory = self._factory(conf['pin_factory'])
        self._claim_pin(conf['pin'], conf['pin_factory'], f'servo point {nr}')
        self._log(f"* Initializing servo point {nr} on pin GPIO{conf['pin']}", 0)
        self._points.append(_ServoPoint(conf['pin'], factory, conf['straight'], conf['turn']))
        return nr

    # ------------------------------------------------------------------ callbacks

    def _on_sensor(self, nr, device):
        now = monotonic()
        with self._sensor_lock:
            sensor = self._sensors[nr]
            last = sensor['last_mono']
            if last is not None and now - last < self._sensor_holdoff:
                return  # same train still passing (gaps between carriages)
            if last is not None:
                sensor['last_lap'] = now - last
            sensor['last_mono'] = now
            sensor['last_triggered'] = time()
            sensor['count'] += 1
        for callback in self._sensor_observers:
            callback(device)

    def _notify_speed(self, nr, old_direction):
        status = self.get_track_status(nr)
        for callback in self._speed_observers:
            callback(nr, status['speed'])
        if status['direction'] != old_direction:
            for callback in self._direction_observers:
                callback(nr, status['direction'])

    # ------------------------------------------------------------------ command plumbing

    def _add_busy(self, delta):
        with self._busy_lock:
            self._busy += delta

    @contextmanager
    def parallel_session(self, track_nr):
        """Run commands in this thread on track track_nr, alongside the program that
        holds the session() and started it. Speed commands in it act on track_nr
        only; set_track must not be used. abort()/cancel() interrupt it like any
        other command. Raises Aborted when interrupted."""
        if getattr(self._tls, 'depth', 0):
            raise RuntimeError('parallel_session() must run on its own thread')
        nr = self.track_number(track_nr)
        if nr is None:
            raise TrackError(f'invalid track: {track_nr}')
        if self._abort_event.is_set():
            raise Aborted()
        self._tls.parallel, self._tls.track, self._tls.depth = True, nr, 1
        self._add_busy(1)
        with self._busy_lock:
            self._parallel += 1
        try:
            yield self
        finally:
            with self._busy_lock:
                self._parallel -= 1
            self._add_busy(-1)
            self._tls.parallel, self._tls.track, self._tls.depth = False, None, 0

    @contextmanager
    def session(self):
        """Run a group of commands as one command: abort()/cancel() stops all of them.

        Raises Aborted when interrupted.
        """
        if getattr(self._tls, 'parallel', False):
            # Inside a parallel section: no lock (the program that started it holds it)
            if self._abort_event.is_set():
                raise Aborted()
            depth = self._tls.depth
            self._tls.depth = depth + 1
            try:
                yield self
            finally:
                self._tls.depth = depth
            return
        with self._abort_lock:
            generation = self._abort_gen
        with self._motion_lock:
            depth = getattr(self._tls, 'depth', 0)
            if depth == 0:
                with self._abort_lock:
                    if generation != self._abort_gen:
                        raise Aborted()     # aborted while waiting for the previous command
                    self._abort_event.clear()
            elif self._abort_event.is_set():
                raise Aborted()
            self._tls.depth = depth + 1
            self._add_busy(1)
            try:
                yield self
            finally:
                self._add_busy(-1)
                self._tls.depth = depth

    def _sleep(self, seconds):
        if seconds > 0 and self._abort_event.wait(seconds):
            raise Aborted()
        if self._abort_event.is_set():
            raise Aborted()

    def _apply(self, nr, value):
        """Set the signed motor value of track nr (-1..1)."""
        with self._io_lock:
            if self._abort_event.is_set():
                raise Aborted()
            motor = self._tracks[nr]['motor']
            old_direction = self.get_track_status(nr)['direction']
            if value == 0:
                motor.stop()
            else:
                motor.value = value
        self._notify_speed(nr, old_direction)

    def _ramp(self, nr, target, force=False):
        """Move the motor of track nr to the signed value target, max_speed_change per step."""
        motor = self._tracks[nr]['motor']
        if force:
            self._apply(nr, target)
            return
        while True:
            current = round(motor.value, 3)
            if abs(current - target) < 1e-3:
                return
            # When reversing, first slow down to a stop
            goal = 0.0 if current * target < 0 else target
            if abs(goal - current) <= self._speed_change + 1e-9:
                new = goal
            else:
                new = current + self._speed_change * (1 if goal > current else -1)
            self._apply(nr, round(new, 3))
            if abs(new - target) < 1e-3:
                return
            self._sleep(self._acc_delay)

    def _is_enabled(self):
        if not self.use_enable_pin:
            return True
        return bool(self._tracks[self._cur]['enable_dev'].value)

    def _check_index(self, value, count, what):
        try:
            index = int(value)
        except (TypeError, ValueError):
            index = -1
        if not 0 <= index < count:
            self._log(f'Invalid {what}: {value}', 0)
            return None
        return index

    # ------------------------------------------------------------------ public: setup

    def add_track(self, fwd_pin=None, rev_pin=None, enable_pin=None, pin_factory='default', name=None):
        """Add a track segment after initialisation. Returns its number, or None on error."""
        return self._try_add(self._add_track, self._parse_track,
                             {'fwd': fwd_pin, 'rev': rev_pin, 'enable': enable_pin,
                              'pin_factory': pin_factory, 'name': name}, 'track')

    def add_sensor(self, sensor_pin=None):
        """Add a sensor after initialisation. Returns its number, or None on error."""
        return self._try_add(self._add_sensor, lambda spec: self._parse_simple_pin(spec, 'sensor'),
                             sensor_pin, 'sensor')

    def add_point(self, point_pin=None):
        """Add a relay point after initialisation. Returns its number, or None on error."""
        return self._try_add(self._add_relay_point, lambda spec: self._parse_simple_pin(spec, 'point'),
                             point_pin, 'point')

    def _try_add(self, add, parse, spec, what):
        try:
            return add(parse(spec))
        except (TrackError, GPIOZeroError, OSError) as exc:
            self._log(f'Unable to add {what}: {exc}', 0)
            return None

    def sensor_id(self, pin=None):
        """Return the sensor number for a GPIO number, or -1."""
        for nr, sensor in enumerate(self._sensors):
            if sensor['pin'] == pin:
                return nr
        return -1

    def sensor_number(self, device):
        """Return the sensor number for a sensor device (as passed to bind_sensors callbacks), or -1."""
        for nr, sensor in enumerate(self._sensors):
            if sensor['device'] is device:
                return nr
        return -1

    def is_ok(self):
        return not self._closed and self._current is not None

    def set_track(self, track_nr=0):
        """Make a track (by number or name) the track that speed commands act on.
        Other tracks keep running."""
        nr = self.track_number(track_nr)
        if nr is None:
            self._log(f'Invalid track: {track_nr}', 0)
            return False
        self._current = nr
        if self.use_enable_pin:
            self.on()
        for callback in self._track_observers:
            callback(nr)
        return True

    def bind_track(self, callback):
        self._track_observers.append(callback)

    def bind_sensors(self, callback):
        self._sensor_observers.append(callback)

    bind_sensor = bind_sensors

    def bind_faults(self, callback):
        """callback(kind, info) is called when something goes wrong on the layout,
        such as kind 'sensor_timeout' with info {'sensor': nr}."""
        self._fault_observers.append(callback)

    def _notify_fault(self, kind, **info):
        for callback in self._fault_observers:
            try:
                callback(kind, info)
            except Exception as err:   # an observer must never break the stop that follows
                self._log(f'! Fault observer failed: {err!r}', 0)

    def bind_speed(self, callback):
        self._speed_observers.append(callback)

    def bind_direction(self, callback):
        self._direction_observers.append(callback)

    def bind_debug(self, callback):
        self._log.bind(callback)

    def on(self):
        """Switch the enable pin of the current track on (if it has one)."""
        if self.use_enable_pin and not self._is_enabled():
            self._log('Turn track on', 1)
            self._tracks[self._cur]['enable_dev'].on()
        return True

    def off(self):
        """Switch the enable pin of the current track off (if it has one)."""
        if self.use_enable_pin and self._is_enabled():
            self._log('Turn track off', 1)
            self._tracks[self._cur]['enable_dev'].off()
        return True

    # ------------------------------------------------------------------ public: motion

    @_abortable
    def set_speed(self, speed=0, direction=GO_FORWARD, force=False):
        """Change speed (0..max_speed) and direction (-1, 0, 1), gradually unless force."""
        if not self._is_enabled():
            self._log('Track is switched off, not changing speed', 1)
            return False
        try:
            direction = parse_direction(direction)
            speed = float(speed)
        except (TypeError, ValueError) as exc:
            self._log(f'Invalid speed/direction: {exc}', 0)
            return False
        speed = min(max(speed, 0.0), self._max_speed)
        target = round(speed * direction, 3)
        self._log(f'Set speed {speed:.0%}; direction: {self._DIRECTION_NAMES[direction]}', 2)
        self._ramp(self._cur, target, force)
        return True

    def stop(self, force=0):
        """Slow the current track down to a stop. stop(FORCE_STOP) stops immediately
        and interrupts the running command."""
        if force == self.FORCE_STOP or force is True:
            if getattr(self._tls, 'depth', 0):
                self._hard_stop([self._cur])     # inside a program: stop, keep running it
            else:
                self.abort(all_tracks=False)
            return True
        return self._soft_stop()

    @_abortable
    def _soft_stop(self):
        self._ramp(self._cur, 0.0)
        return True

    @_abortable
    def stop_tracks(self, track_nrs=None):
        """Slow several tracks down to a stop at the same time (default: every track)."""
        if track_nrs is None:
            track_nrs = range(len(self._tracks))
        nrs = sorted({nr for nr in (self._check_index(n, len(self._tracks), 'track') for n in track_nrs)
                      if nr is not None})
        self._log('Slowing down track(s) ' + ', '.join(map(str, nrs)), 1)
        while True:
            moving = [nr for nr in nrs if abs(round(self._tracks[nr]['motor'].value, 3)) >= 1e-3]
            if not moving:
                return True
            for nr in moving:
                current = round(self._tracks[nr]['motor'].value, 3)
                step = min(abs(current), self._speed_change)
                self._apply(nr, round(current - step * (1 if current > 0 else -1), 3))
            self._sleep(self._acc_delay)

    @_abortable
    def wait_until(self, condition):
        """Wait until condition() is true. Returns False when interrupted."""
        while not condition():
            self._sleep(_POLL_INTERVAL)
        return True

    @_abortable
    def pause(self, delay):
        self._log(f'Wait for {delay} seconds', 1)
        self._sleep(float(delay))
        return True

    @_abortable
    def run_for(self, speed=1, direction=GO_FORWARD, delay=10):
        if not self.set_speed(speed, direction):
            return False
        self.pause(delay)
        return self.stop()

    @_abortable
    def run_until(self, speed=1, direction=GO_FORWARD, sensor_nr=0, count=1, timeout=None):
        """Run until sensor_nr has been passed count times, then slow down to a stop.
        If the sensor is not passed within the timeout, the track stops immediately."""
        if self._check_index(sensor_nr, len(self._sensors), 'sensor') is None:
            return False
        if not self.set_speed(speed, direction):
            return False
        if self._wait_for_sensor(sensor_nr, count, timeout):
            return self.stop()
        # With parallel sections running, a stuck train may block another one (on a crossing)
        all_tracks = self._parallel > 0
        self._log('! Sensor not reached in time: emergency stop' + (' of all tracks' if all_tracks else ''), 0)
        self.abort(all_tracks=all_tracks)
        self._notify_fault('sensor_timeout', sensor=self._check_index(sensor_nr, len(self._sensors), 'sensor'))
        return False

    @_abortable
    def wait_for_sensor(self, sensor_nr=0, count=1, timeout=None):
        """Wait until sensor_nr has been passed count times.

        timeout (seconds per pass, default the sensor_timeout setting) limits the
        wait. When it expires a train is probably stuck or derailed, and we can't
        tell which track it is on, so every track is stopped immediately and
        False is returned.
        """
        if self._wait_for_sensor(sensor_nr, count, timeout):
            return True
        nr = self._check_index(sensor_nr, len(self._sensors), 'sensor')
        if nr is not None:
            self._log('! Sensor not reached in time: emergency stop of all tracks', 0)
            self.abort(all_tracks=True)
            self._notify_fault('sensor_timeout', sensor=nr)
        return False

    def _wait_for_sensor(self, sensor_nr, count, timeout):
        """Wait for count passes. False on a timeout or an invalid sensor; never stops a motor."""
        nr = self._check_index(sensor_nr, len(self._sensors), 'sensor')
        if nr is None:
            return False
        timeout = self._sensor_timeout if timeout is None else timeout
        sensor = self._sensors[nr]
        for remaining in range(int(count), 0, -1):
            self._log(f'sensor {nr} to pass {remaining} times', 1)
            with self._sensor_lock:
                start_count = sensor['count']
            started = monotonic()
            while True:
                with self._sensor_lock:
                    if sensor['count'] > start_count:
                        break
                if timeout and monotonic() - started > timeout:
                    self._log(f'! Timeout waiting for sensor {nr}', 0)
                    return False
                self._sleep(_POLL_INTERVAL)
        return True

    def cancel(self):
        """Interrupt the running command (and the rest of its program). Motors keep their speed."""
        with self._abort_lock:
            self._abort_gen += 1
            self._abort_event.set()

    def abort(self, all_tracks=True):
        """Emergency stop: interrupt the running command and stop motors immediately."""
        self.cancel()
        self._hard_stop(range(len(self._tracks)) if all_tracks else [self._cur])
        self._log('! Emergency stop' + (' (all tracks)' if all_tracks else ''), 0)
        return True

    def _hard_stop(self, track_nrs):
        track_nrs = [nr for nr in track_nrs if nr is not None]
        old = {nr: self.get_track_status(nr)['direction'] for nr in track_nrs}
        with self._io_lock:
            for nr in track_nrs:
                self._tracks[nr]['motor'].stop()
        for nr in track_nrs:
            self._notify_speed(nr, old[nr])

    # ------------------------------------------------------------------ public: points

    def _point(self, point_nr):
        nr = self._check_index(point_nr, len(self._points), 'point')
        return None if nr is None else (nr, self._points[nr])

    def point_state_0(self, point_nr):
        found = self._point(point_nr)
        if found is None:
            return False
        self._log(f'Point {found[0]} to state 0', 1)
        found[1].set_state(0)
        return True

    def point_state_1(self, point_nr):
        found = self._point(point_nr)
        if found is None:
            return False
        self._log(f'Point {found[0]} to state 1', 1)
        found[1].set_state(1)
        return True

    def point_toggle(self, point_nr):
        found = self._point(point_nr)
        if found is None:
            return False
        nr, point = found
        self._log(f'Point {nr} to toggle (from state {point.state})', 1)
        point.set_state(0 if point.state else 1)
        return True

    # ------------------------------------------------------------------ public: status

    def get_track_status(self, track_nr):
        if not 0 <= track_nr < len(self._tracks):
            return None
        track = self._tracks[track_nr]
        value = round(track['motor'].value, 3)
        speed = abs(value)
        direction = 0 if speed == 0 else (1 if value > 0 else -1)
        return {
            'name': track['name'],
            'label': self.track_label(track_nr),
            'value': value,
            'forward_pin': track['fwd'],
            'reverse_pin': track['rev'],
            'enable_pin': track['enable'],
            'enabled': True if track['enable_dev'] is None else bool(track['enable_dev'].value),
            'pin_factory': track['pin_factory'],
            'speed': speed,
            'direction': direction,
            'direction_str': self._DIRECTION_NAMES[direction],
        }

    def show_settings(self):
        log = self._log
        log('Settings:')
        log(f'  Track name:                        {self._name}')
        log(f'  Host:                              {self._host}')
        log(f'  Port:                              {self._port}')
        log(f'  Current track:                     {self._current}')
        log(f'  Max speed:                         {self._max_speed}')
        log(f'  Acceleration/Deceleration steps:   {self._steps}')
        log(f'  Acceleration/Deceleration time:    {self._ctime}')
        log(f'  - Speed change per step:           {self._speed_change:.3f}')
        log(f'  - Delay per speed change step:     {self._acc_delay:.3f}')
        log(f'  Sensor timeout:                    {self._sensor_timeout}')
        log(f'  Debug level:                       {self._log.verbosity}')
        log('')
        log('Current stats:')
        log('  Available tracks:')
        for nr, track in enumerate(self.tracks):
            log(f'    track: {nr}' + (f" ({track['name']})" if track['name'] else '')
                + (' (active)' if nr == self._current else ''))
            log(f"      Forward GPIO pin: {track['forward_pin']}")
            log(f"      Reverse GPIO pin: {track['reverse_pin']}")
            if track['enable_pin'] is not None:
                log(f"      Enable GPIO pin:  {track['enable_pin']} (enabled: {track['enabled']})")
            log(f"      Speed           : {track['speed']}")
            log(f"      Direction       : {track['direction_str']}")
        log('  Available sensors:')
        for stats in self.sensor_stats:
            log(f"    sensor {stats['sensor']} on GPIO{stats['GPIO']} (triggered {stats['count']} times)")
        log('  Available points:')
        for nr, point in enumerate(self.points):
            log(f"    Point {nr} on GPIO{point['GPIO']} ({point['type']}, status {point['status']})")

    def close(self):
        """Stop all motors, switch enable pins off and release all pins. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        with self._abort_lock:
            self._abort_gen += 1
            self._abort_event.set()
        devices = []
        for track in self._tracks:
            devices += [track['motor'], track['enable_dev']]
        devices += [sensor['device'] for sensor in self._sensors]
        devices += [point.device for point in self._points]
        with self._io_lock:
            for track in self._tracks:
                try:
                    track['motor'].stop()
                    if track['enable_dev'] is not None:
                        track['enable_dev'].off()
                except GPIOZeroError:
                    pass
        for device in devices:
            if device is not None:
                try:
                    device.close()
                except Exception:   # best effort while shutting down
                    pass
        for factory in self._own_factories:
            try:
                factory.close()
            except Exception:
                pass
        self._current = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def help(self):
        self._log(textwrap.dedent("""\
            Initialize a track:

            t = Track(name, host, port, pin_factories, pin_enable, pin_fwd, pin_rev, tracks, max_speed,
                      steps, ctime, sensor_pins, point_pins, servos, sensor_bounce_time,
                      sensor_holdoff, sensor_timeout, debug, help)
            Where:
                name of the instance (default=track)
                host is the system running pigpiod (default=localhost)
                port is the port pigpiod listens to (default=8888)
                pin_factories is a dict of named pigpiod connections: {name: {host:, port:}}
                    tracks, sensors and points can refer to them by name ('default' is host/port)
                pin_enable is the gpio pin# to enable the motor (default=None)
                pin_fwd is the gpio pin# for forward (default=17)
                pin_rev is the gpio pin# for backward (default=18)
                tracks is a list of [fwd, rev], [fwd, rev, enable] or [fwd, rev, enable, pin_factory]
                    or {fwd:, rev:, enable:, pin_factory:, name:}
                    if empty, pin_fwd, pin_rev and pin_enable will be used
                track_names is a list of names for the tracks, in track order (overrides a name in tracks)
                max_speed is the highest allowed speed setting (default=1)
                steps is the number of steps taken to accelerate from 0 to max_speed and
                    to decelerate from max_speed to 0
                ctime is the number of seconds taken to accelerate from 0 to max_speed and
                    to decelerate from max_speed to 0
                sensor_pins is a list of gpio pin numbers that are connected to sensors (default empty)
                point_pins is a list of gpio pin numbers that are connected to point motor relays (default empty)
                servos is a list of {pin, straight, turn} servo points (positions -1..1)
                sensor_bounce_time is the sensor debounce time in seconds (default 0.05)
                sensor_holdoff ignores repeated triggers of a sensor within this many seconds (default 1)
                sensor_timeout is the max seconds to wait for a sensor pass (default None = no limit)
                if debug is greater than 0 messages are printed (higher number is more messages)

            * <direction> can be t.GO_FORWARD, t.GO_BACKWARD or t.GO_STOP
            > Set track speed and direction
                t.set_speed(<Speed>, <direction>, <force>)
            > Run for a specific time and slow to stop
                t.run_for(<Speed (1)>,<direction (t.GO_FORWARD)>,<duration is seconds> (10))
            > Run until a sensor is passed 'count' number of times
                t.run_until(<Speed (1)>,<direction (t.GO_FORWARD)>,<sensor# (0)>,<count (1)>,<timeout>)
            > slow the track down to stop
                t.stop()
            > emergency stop (current track / all tracks); also interrupts a running command
                t.stop(t.FORCE_STOP)
                t.abort()
            > interrupt the running command without stopping the train
                t.cancel()
            > wait for a specific time
                t.pause(<duration in seconds>)

            > Set point to state 0
                t.point_state_0(<point_nr>)
            > Set point to state 1
                t.point_state_1(<point_nr>)
            > Toggle point state
                t.point_toggle(<point_nr>)

            > Add another track, sensor or point after initialization
                t.add_track(<forward pin>, <reverse pin>[, <enable pin>][, name=<name>])
                t.add_sensor(<sensor pin>)
                t.add_point(<point pin>)

            > Add callback function to monitor track, sensors, speed and direction.
              Can be called multiple times to add multiple callback functions.
                t.bind_track(<function(track_nr)>)
                t.bind_sensors(<function(sensor_device)>)
                t.bind_speed(<function(track_nr, speed)>)
                t.bind_direction(<function(track_nr, direction)>)

            > Show current settings
                t.show_settings()
            > Select the track that speed commands act on (by number or name)
                t.set_track(<track_nr or name>)
            > Turn track on/off if an enable pin is used
                t.on()
                t.off()
            > Stop everything and release the pins
                t.close()
        """), 0)
