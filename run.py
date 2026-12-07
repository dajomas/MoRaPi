"""Parse, check and run MoRaPi command programs.

A program is a list of commands, each ``[<ORDER>, <COMMAND>, <OPTION>, ...]``
(see defaults.help_text). Options may be strings (from a script or the command
line) or already-typed values (from the web API).

All commands are defined once in COMMANDS, which is used both to check a
program and to run it.
"""
import queue
import shlex
import threading
from collections import namedtuple
from time import localtime, strftime

from debuglog import DebugOutput
from defaults import parse_bool, parse_direction
from railway import Aborted


# ---------------------------------------------------------------- option types

def _speed(value):
    speed = float(value)
    if not 0 <= speed <= 1:
        raise ValueError(f'must be between 0 and 1, got {value}')
    return speed


def _non_negative_int(value):
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f'must be a whole number, got {value}')
    number = int(value)
    if number < 0:
        raise ValueError(f'must not be negative, got {value}')
    return number


def _non_negative_float(value):
    number = float(value)
    if number < 0:
        raise ValueError(f'must not be negative, got {value}')
    return number


def _track_ref(value):
    """A track number or a track name (checked against the layout when it runs)."""
    if isinstance(value, bool):
        raise ValueError(f'invalid track: {value}')
    if isinstance(value, (int, float)) or str(value).strip().isdigit():
        return _non_negative_int(value)
    name = ' '.join(str(value).split())
    if not name:
        raise ValueError('track name is empty')
    return name


def _track_name(value):
    name = ' '.join(str(value).split())
    if not name or name.isdigit():
        raise ValueError(f'invalid track name: {value!r}')
    return name


Option = namedtuple('Option', 'name parse required default')


def _opt(name, parse, required=True, default=None):
    return Option(name, parse, required, default)


SPEED = _opt('SPEED', _speed)
DIRECTION = _opt('DIRECTION', parse_direction)
DURATION = _opt('DURATION', _non_negative_float)
SENSOR = _opt('SENSOR', _non_negative_int)
COUNT = _opt('COUNT', _non_negative_int, False, 1)
POINT = _opt('POINT', _non_negative_int)

Command = namedtuple('Command', 'options run')

COMMANDS = {
    'set_track':       Command([_opt('TRACK', _track_ref)], lambda t, a: t.set_track(*a)),
    'set_speed':       Command([SPEED, DIRECTION, _opt('FORCE', parse_bool, False, False)],
                               lambda t, a: t.set_speed(*a)),
    'run_for':         Command([SPEED, DIRECTION, DURATION], lambda t, a: t.run_for(*a)),
    'run_until':       Command([SPEED, DIRECTION, SENSOR, COUNT], lambda t, a: t.run_until(*a)),
    'pause':           Command([DURATION], lambda t, a: t.pause(*a)),
    'wait_for_sensor': Command([SENSOR, COUNT], lambda t, a: t.wait_for_sensor(*a)),
    'point_state_0':   Command([POINT], lambda t, a: t.point_state_0(*a)),
    'point_state_1':   Command([POINT], lambda t, a: t.point_state_1(*a)),
    'point_toggle':    Command([POINT], lambda t, a: t.point_toggle(*a)),
    'on':              Command([], lambda t, a: t.on()),
    'off':             Command([], lambda t, a: t.off()),
    'stop':            Command([], lambda t, a: t.stop()),
    'force_stop':      Command([], lambda t, a: t.stop(t.FORCE_STOP)),
    'stop_all':        Command([], lambda t, a: t.stop_tracks()),
    'add_track':       Command([_opt('FORWARD PIN', _non_negative_int), _opt('REVERSE PIN', _non_negative_int),
                                _opt('ENABLE PIN', _non_negative_int, False, None),
                                _opt('NAME', _track_name, False, None)],
                               lambda t, a: t.add_track(a[0], a[1], a[2], name=a[3]) is not None),
    'add_sensor':      Command([_opt('SENSOR PIN', _non_negative_int)], lambda t, a: t.add_sensor(*a) is not None),
    'add_point':       Command([_opt('POINT PIN', _non_negative_int)], lambda t, a: t.add_point(*a) is not None),
}

# Commands that move a train or wait (anything a UI should not block on)
MOTION_COMMANDS = {'set_speed', 'run_for', 'run_until', 'pause', 'wait_for_sensor', 'stop', 'stop_all'}


def usage(name):
    """One-line usage text for a command, e.g. 'run_for <SPEED> <DIRECTION> <DURATION>'."""
    parts = [name]
    for option in COMMANDS[name].options:
        parts.append(f'<{option.name}>' if option.required else f'[<{option.name}>]')
    return ' '.join(parts)


def split_command(line):
    """Split one command line into words. Quotes group words, so a track name with
    spaces can be written as set_track "Main line"."""
    try:
        return shlex.split(line)
    except ValueError:      # unbalanced quote: fall back to plain words
        return line.split()


def parse_script(text):
    """Split script text into command lists, skipping empty lines and # comments."""
    commands = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            commands.append(split_command(line))
    return commands


ParsedCommand = namedtuple('ParsedCommand', 'order name args line')


def parse_program(cmd_list):
    """Check a program. Returns (list of ParsedCommand sorted by order, list of error strings)."""
    parsed, errors, orders = [], [], set()
    for line, cmd in enumerate(cmd_list or [], start=1):
        if not cmd:
            continue
        if len(cmd) < 2:
            errors.append(f'{line}: missing command after order {cmd[0]}')
            continue
        try:
            order = _non_negative_int(cmd[0])
        except (TypeError, ValueError):
            errors.append(f'{line}: invalid order {cmd[0]!r}, must be a number')
            continue
        if order in orders:
            errors.append(f'{line}: Order {order} already exists.')
            continue
        orders.add(order)
        name = str(cmd[1]).lower()
        if name not in COMMANDS:
            errors.append(f'{line}: Unknown command {cmd[1]}.')
            continue
        options = COMMANDS[name].options
        values = list(cmd[2:])
        if len(values) > len(options):
            errors.append(f'{line}: too many options for {name} (usage: {usage(name)})')
            continue
        args = []
        for index, option in enumerate(options):
            if index >= len(values) or values[index] in (None, ''):
                if option.required:
                    errors.append(f'{line}: value for {option.name}: is missing')
                    break
                args.append(option.default)
                continue
            try:
                args.append(option.parse(values[index]))
            except (TypeError, ValueError):
                errors.append(f'{line}: invalid value for {option.name}: {values[index]}')
                break
        else:
            parsed.append(ParsedCommand(order, name, args, line))
    parsed.sort(key=lambda command: command.order)
    return parsed, errors


class run_track:
    """Checks and runs programs on a railway.Track."""

    def __init__(self, debug=0):
        self._out = DebugOutput(debug, 'morapi.run')
        self._queue = queue.Queue()
        self._worker = None
        self._worker_lock = threading.Lock()
        self._finish_step = threading.Event()

    def _log(self, message, level=0):
        self._out(f"{strftime('%Y-%m-%d %H:%M:%S', localtime())} => {message}", level)

    def bind_debug(self, callback):
        self._out.bind(callback)

    def verify_program(self, cmd_line_options):
        """Return a list of error strings (empty when the program is valid)."""
        return parse_program(cmd_line_options)[1]

    def run_program(self, t, cmd_line_options):
        """Run a program (already checked). Stops at the first failing or interrupted
        command. Returns True when every command succeeded."""
        commands, errors = parse_program(cmd_line_options)
        if errors:
            for error in errors:
                self._log(error, 0)
            return False
        self._finish_step.clear()
        try:
            with t.session():
                for nr, command in enumerate(commands):
                    if nr and self._finish_step.is_set():
                        self._log(f'Program stopped after step {commands[nr - 1].order}, '
                                  f'{len(commands) - nr} step(s) skipped', 0)
                        return False
                    self._log('Executing command: ' + ' '.join(map(str, [command.order, command.name] + command.args)), 1)
                    if COMMANDS[command.name].run(t, command.args) is False:
                        self._log(f'Command {command.order} {command.name} failed, program stopped', 0)
                        return False
        except Aborted:
            self._log('Program interrupted', 0)
            return False
        except Exception as exc:    # hardware errors must not kill the UI
            self._log(f'Program stopped by an error: {exc}', 0)
            return False
        return True

    def process_commands(self, t, cmd_options, debug=None):
        """Check and run a program, blocking until it is done. Returns True on success."""
        if debug is not None:
            self._out.verbosity = debug
        errors = self.verify_program(cmd_options)
        if errors:
            self._log('Errors found in commands:', 0)
            for error in errors:
                self._log(error, 0)
            return False
        return self.run_program(t, cmd_options)

    # ------------------------------------------------------------ background worker

    def submit(self, t, cmd_options, debug=None):
        """Check a program and queue it to run on a background thread.

        Returns the list of errors; the program is only queued when it is empty.
        """
        if debug is not None:
            self._out.verbosity = debug
        errors = self.verify_program(cmd_options)
        if errors:
            for error in errors:
                self._log(error, 0)
            return errors
        self._queue.put((t, cmd_options))
        with self._worker_lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name='morapi-runner', daemon=True)
                self._worker.start()
        return []

    def _work(self):
        while True:
            t, cmd_options = self._queue.get()
            try:
                self.run_program(t, cmd_options)
            finally:
                self._queue.task_done()

    def finish_current_step(self):
        """Let the running program finish its current command, then skip the rest."""
        self._finish_step.set()

    def cancel_pending(self):
        """Drop programs that are queued but not started yet."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return
            self._queue.task_done()

    def abort(self, t):
        """Emergency stop: drop queued programs and stop every track immediately."""
        self.cancel_pending()
        t.abort()

    def interrupt(self, t):
        """Drop queued programs and interrupt the running one, then slow down to a stop."""
        self.cancel_pending()
        t.cancel()
        self.submit(t, [[0, 'stop']])

    def wait_idle(self):
        """Block until all queued programs are done (mainly for tests)."""
        self._queue.join()


if __name__ == '__main__':
    print('This Python script can not be used standalone.')
