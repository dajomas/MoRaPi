"""Parse, check and run MoRaPi command programs.

A program is a list of commands, each ``[<ORDER>, <COMMAND>, <OPTION>, ...]``
(see defaults.help_text). Options may be strings (from a script or the command
line) or already-typed values (from the web API).

All commands are defined once in COMMANDS, which is used both to check a
program and to run it.
"""
import json
import queue
import re
import shlex
import threading
from collections import namedtuple
from time import localtime, strftime

import script_yaml
from debuglog import DebugOutput
from defaults import parse_bool, parse_direction
from railway import Aborted
from script_yaml import Cmd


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


def _section_name(value):
    name = str(value).strip()
    if not name or any(c.isspace() for c in name):
        raise ValueError(f'invalid section name: {value!r}')
    return name


# Commands that only exist in programs (they need the program runner, not just a Track)
PROGRAM_COMMANDS = {
    'start_section':   Command([_opt('SECTION', _section_name)], None),
    'wait_section':    Command([_opt('SECTION', _section_name)], None),
    'wait_sections':   Command([], None),
}

# Commands that move a train or wait (anything a UI should not block on)
MOTION_COMMANDS = {'set_speed', 'run_for', 'run_until', 'pause', 'wait_for_sensor', 'stop', 'stop_all',
                   'wait_section', 'wait_sections'}

# Commands that drive the current track (a running section's track is off limits to the main script)
DRIVE_COMMANDS = {'set_speed', 'run_for', 'run_until', 'stop', 'force_stop', 'on', 'off'}

# Commands a parallel section may not use: it stays on its own track
NOT_IN_SECTION = {'set_track', 'add_track', 'add_sensor', 'add_point', 'stop_all'} | set(PROGRAM_COMMANDS)

POINT_COMMANDS = {'point_state_0', 'point_state_1', 'point_toggle'}


def usage(name):
    """One-line usage text for a command, e.g. 'run_for <SPEED> <DIRECTION> <DURATION>'."""
    parts = [name]
    for option in (COMMANDS.get(name) or PROGRAM_COMMANDS[name]).options:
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
    """Split script text (.scr or YAML, see script_yaml) into command lists.

    In .scr text empty lines and # comments are skipped.

    A section header ``[section NAME TRACK]`` becomes ``['section', NAME, TRACK]``;
    the commands after it, up to the next header, belong to that section.
    """
    if script_yaml.is_yaml_script(text):
        return script_yaml.to_commands(text, {**COMMANDS, **PROGRAM_COMMANDS}, split_command)
    commands = []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            words = split_command(line[1:-1])
            if words and words[0].lower() != 'section':
                words.insert(0, 'section')
            commands.append(Cmd(words or ['section'], line=number))
        else:
            commands.append(Cmd(split_command(line), line=number))
    return commands


ParsedCommand = namedtuple('ParsedCommand', 'order name args line text')
Section = namedtuple('Section', 'name track commands line')
Program = namedtuple('Program', 'commands sections errors')


def _is_section_header(cmd):
    return bool(cmd) and str(cmd[0]).lower() == 'section'


def _parse_command(cmd, line, orders, errors, where):
    """Check one [order, command, options...] list. Returns a ParsedCommand or None."""
    if len(cmd) < 2:
        errors.append(f'{line}: missing command after order {cmd[0]}')
        return None
    try:
        order = _non_negative_int(cmd[0])
    except (TypeError, ValueError):
        errors.append(f'{line}: invalid order {cmd[0]!r}, must be a number')
        return None
    if order in orders:
        errors.append(f'{line}: Order {order} already exists{where}.')
        return None
    orders.add(order)
    name = str(cmd[1]).lower()
    command = COMMANDS.get(name) or PROGRAM_COMMANDS.get(name)
    if command is None:
        errors.append(f'{line}: Unknown command {cmd[1]}.')
        return None
    options = command.options
    values = list(cmd[2:])
    if len(values) > len(options):
        errors.append(f'{line}: too many options for {name} (usage: {usage(name)})')
        return None
    args = []
    for index, option in enumerate(options):
        if index >= len(values) or values[index] in (None, ''):
            if option.required:
                errors.append(f'{line}: value for {option.name}: is missing')
                return None
            args.append(option.default)
            continue
        try:
            args.append(option.parse(values[index]))
        except (TypeError, ValueError):
            errors.append(f'{line}: invalid value for {option.name}: {values[index]}')
            return None
    text = ' '.join(f'"{word}"' if ' ' in str(word) or str(word) == '' else str(word) for word in cmd)
    return ParsedCommand(order, name, args, line, text)


def parse_full(cmd_list):
    """Check a program with its parallel sections. Returns a Program.

    Commands before the first section header are the main program. Each section
    has its own order numbers and runs on its own track when the main program
    starts it with start_section.
    """
    errors = []
    main, sections = [], {}
    current, orders = main, set()
    section = None
    for index, cmd in enumerate(cmd_list or [], start=1):
        line = getattr(cmd, 'line', None) or index      # the script line, when known
        if getattr(cmd, 'error', None):
            errors.append(f'{line}: {cmd.error}')
            if _is_section_header(cmd):
                current, orders, section = [], set(), None   # check its commands, but drop them
            continue
        if not cmd:
            continue
        if _is_section_header(cmd):
            if len(cmd) != 3:
                errors.append(f'{line}: a section header is [section <NAME> <TRACK>]')
                current, orders, section = [], set(), None   # check its commands, but drop them
                continue
            try:
                name, track = _section_name(cmd[1]), _track_ref(cmd[2])
            except ValueError as exc:
                errors.append(f'{line}: {exc}')
                current, orders, section = [], set(), None
                continue
            if name in sections:
                errors.append(f'{line}: section {name} already exists')
            current, orders, section = [], set(), name
            sections.setdefault(name, Section(name, track, current, line))
            continue
        where = f' in section {section}' if section else ''
        parsed = _parse_command(cmd, line, orders, errors, where)
        if parsed is None:
            continue
        if section is not None and parsed.name in NOT_IN_SECTION:
            errors.append(f'{line}: {parsed.name} can not be used in a section (section {section})')
            continue
        current.append(parsed)
    main.sort(key=lambda command: command.order)
    for item in sections.values():
        item.commands.sort(key=lambda command: command.order)
        if not item.commands:
            errors.append(f'{item.line}: section {item.name} has no commands')

    # start_section / wait_section must name a section
    for command in main:
        if command.name in ('start_section', 'wait_section') and command.args[0] not in sections:
            errors.append(f'{command.line}: unknown section {command.args[0]}')

    # Two sections may not drive the same track (checked again on the layout when they start)
    seen = {}
    for item in sections.values():
        key = str(item.track).casefold()
        if key in seen:
            errors.append(f'{item.line}: section {item.name} uses the same track as section {seen[key]}')
        else:
            seen[key] = item.name

    # A point belongs to one section at most, and then not to the main program
    owner = {}
    for item in sections.values():
        for command in item.commands:
            if command.name in POINT_COMMANDS:
                point = command.args[0]
                if owner.setdefault(point, item.name) != item.name:
                    errors.append(f'{command.line}: point {point} is already used by section {owner[point]}')
    if owner:
        for command in main:
            if command.name in POINT_COMMANDS and command.args[0] in owner:
                errors.append(f'{command.line}: point {command.args[0]} belongs to section {owner[command.args[0]]}')
    errors.sort(key=lambda error: int(error.split(':', 1)[0]) if error.split(':', 1)[0].isdigit() else 0)
    return Program(main, sections, errors)


def parse_program(cmd_list):
    """Check a program. Returns (list of ParsedCommand of the main program sorted by order,
    list of error strings). Use parse_full() for the sections too."""
    program = parse_full(cmd_list)
    return program.commands, program.errors


def program_section_tracks(cmd_list):
    """Track references (numbers or names) of the sections in a program."""
    return [section.track for section in parse_full(cmd_list).sections.values()]


_PLAIN = re.compile(r'[A-Za-z0-9_.+-]+')


def _yaml_value(word):
    """A script word as YAML, written as typed (quoted only when it has to be)."""
    word = str(word)
    if _PLAIN.fullmatch(word) and not word.startswith(('-', '.')) or re.fullmatch(r'-?\d+(\.\d+)?', word):
        return word
    return json.dumps(word)     # a JSON string is a valid double-quoted YAML string


def _yaml_step(command):
    words = split_command(command.text)[2:]
    names = [option.name.lower().replace(' ', '_')
             for option in (COMMANDS.get(command.name) or PROGRAM_COMMANDS[command.name]).options]
    if not words:
        return command.name
    if len(words) == 1:
        return f'{command.name}: {_yaml_value(words[0])}'
    pairs = [f'{name}: {_yaml_value(word)}' for name, word in zip(names, words) if word != '']
    return f'{command.name}: {{{", ".join(pairs)}}}'


def script_to_yaml(text):
    """Convert a .scr script to a YAML script. Returns (yaml_text, errors).

    Full-line comments are kept, above the step that follows them. YAML text is
    returned unchanged.
    """
    text = str(text)
    if script_yaml.is_yaml_script(text):
        return text, []
    program = parse_full(parse_script(text))
    if program.errors:
        return None, program.errors
    lines = text.splitlines()
    comments = {number: line.strip() for number, line in enumerate(lines, start=1)
                if line.strip().startswith('#')}
    used = set()

    def comments_before(line, indent):
        """The comments between the previous step and this one."""
        out = []
        number = line - 1
        while number in comments and number not in used:
            used.add(number)
            out.insert(0, indent + comments[number])
            number -= 1
        return out

    out = []
    first = min([c.line for c in program.commands] + [s.line for s in program.sections.values()], default=1)
    for number in sorted(n for n in comments if n < first):     # the comments at the top
        used.add(number)
        out.append(comments[number])
    if program.commands:
        out.append('steps:')
        for command in program.commands:
            out += comments_before(command.line, '  ')
            out.append('  - ' + _yaml_step(command))
    if program.sections:
        out += ['', 'sections:']
        for section in program.sections.values():
            out += comments_before(section.line, '  ')
            out.append(f'  {section.name}:')
            out.append(f'    track: {_yaml_value(section.track)}')
            out.append('    steps:')
            for command in section.commands:
                out += comments_before(command.line, '      ')
                out.append('      - ' + _yaml_step(command))
    # Comments after the last step
    out += [comments[n] for n in sorted(comments) if n not in used]
    return '\n'.join(out) + '\n', []


_STOPPED = 'stopped'    # a step loop that ended because of "stop after step"


class _ProgramRun:
    """The state of one program run: its started sections and whether something failed."""

    def __init__(self, runner, t, program):
        self.runner, self.t, self.program = runner, t, program
        self.lock = threading.Lock()
        self.threads = {}       # section name -> Thread
        self.tracks = {}        # section name -> track number, while it runs
        self.results = {}       # section name -> True / False / None (interrupted) / _STOPPED
        self.steps = {}         # section name -> the command it runs now
        self.failed = False

    _RESULT_STATE = {True: 'done', False: 'failed', None: 'interrupted', _STOPPED: 'stopped'}

    def status(self):
        """Per section, in script order: name, track, state and the step it runs.
        state is waiting (not started), running, done, failed, stopped or interrupted."""
        out = []
        with self.lock:
            for name, section in self.program.sections.items():
                thread = self.threads.get(name)
                if thread is None:
                    state = 'waiting'
                elif thread.is_alive() and name not in self.results:
                    state = 'running'
                else:
                    state = self._RESULT_STATE.get(self.results.get(name), 'done')
                nr = self.tracks.get(name, self.t.track_number(section.track))
                out.append({'name': name, 'track': nr,
                            'track_label': self.t.track_label(nr) if nr is not None else str(section.track),
                            'state': state, 'step': self.steps.get(name) if state == 'running' else None})
        return out

    def step(self, name, command):
        with self.lock:
            self.steps[name] = command.text
        self.runner._changed()

    def fail(self, why):
        """A step failed: stop every section and the main program."""
        with self.lock:
            first = not self.failed
            self.failed = True
        if first:
            self.runner._log(f'{why}: stopping all sections', 0)
        self.t.cancel()

    def running(self, name=None):
        with self.lock:
            threads = [self.threads.get(name)] if name else list(self.threads.values())
        return any(thread.is_alive() for thread in threads if thread is not None)

    def reserved_tracks(self):
        with self.lock:
            return {self.tracks[name]: name for name, thread in self.threads.items()
                    if thread.is_alive() and name in self.tracks}

    def start(self, name):
        section = self.program.sections[name]
        nr = self.t.track_number(section.track)
        if nr is None:
            self.runner._log(f'Section {name}: unknown track {section.track}', 0)
            return False
        if self.running(name):
            self.runner._log(f'Section {name} is already running', 0)
            return False
        in_use = self.reserved_tracks()
        if nr in in_use:
            self.runner._log(f'Section {name}: track {self.t.track_label(nr)} is in use by section {in_use[nr]}', 0)
            return False
        thread = threading.Thread(target=self._run_section, args=(section, nr),
                                  name=f'morapi-section-{name}', daemon=True)
        with self.lock:
            self.threads[name], self.tracks[name] = thread, nr
            self.results.pop(name, None)
        self.runner._log(f'Starting section {name} on {self.t.track_label(nr)}', 1)
        thread.start()
        self.runner._changed()
        return True

    def _run_section(self, section, nr):
        result = None
        try:
            with self.t.parallel_session(nr):
                result = self.runner._run_steps(self.t, section.commands, self, section.name)
        except Aborted:
            result = None
        except Exception as exc:    # hardware errors must not kill the program silently
            self.runner._log(f'[{section.name}] stopped by an error: {exc}', 0)
            result = False
        with self.lock:
            self.results[section.name] = result
        self.runner._changed()
        if result is False:
            self.fail(f'Section {section.name} failed')
        elif result is True:
            self.runner._log(f'Section {section.name} finished', 1)

    def wait(self, name=None):
        """Wait (abortable) until the section, or every started section, has finished."""
        if name is not None and name not in self.threads:
            self.runner._log(f'Section {name} has not been started', 0)
            return False
        if not self.t.wait_until(lambda: not self.running(name)):
            raise Aborted()
        with self.lock:
            results = [self.results.get(name)] if name else list(self.results.values())
        return all(result is True for result in results)

    def join(self, timeout=5):
        """Wait for the section threads to end, after the program is done or interrupted."""
        with self.lock:
            threads = list(self.threads.values())
        for thread in threads:
            thread.join(timeout)

    def used_tracks(self):
        with self.lock:
            return set(self.tracks.values())


class run_track:
    """Checks and runs programs on a railway.Track."""

    def __init__(self, debug=0):
        self._out = DebugOutput(debug, 'morapi.run')
        self._queue = queue.Queue()
        self._worker = None
        self._worker_lock = threading.Lock()
        self._finish_step = threading.Event()
        self._run = None                # the _ProgramRun of the running or last program
        self._section_observers = []

    def bind_sections(self, callback):
        """callback() is called when a section starts, moves to its next step or ends."""
        self._section_observers.append(callback)

    def _changed(self):
        for callback in self._section_observers:
            callback()

    def sections(self):
        """Status of the sections of the running (or last) program, see _ProgramRun.status()."""
        run = self._run
        return run.status() if run is not None else []

    def _log(self, message, level=0):
        self._out(f"{strftime('%Y-%m-%d %H:%M:%S', localtime())} => {message}", level)

    def bind_debug(self, callback):
        self._out.bind(callback)

    def verify_program(self, cmd_line_options):
        """Return a list of error strings (empty when the program is valid)."""
        return parse_full(cmd_line_options).errors

    def _run_steps(self, t, commands, run, section=None):
        """Run commands in order. Returns True when all succeeded, False when one failed
        and _STOPPED after "stop after step"."""
        prefix = f'[{section}] ' if section else ''
        for nr, command in enumerate(commands):
            if nr and self._finish_step.is_set():
                self._log(f'{prefix}Program stopped after step {commands[nr - 1].order}, '
                          f'{len(commands) - nr} step(s) skipped', 0)
                return _STOPPED
            if section:
                run.step(section, command)
            self._log(prefix + 'Executing command: '
                      + ' '.join(map(str, [command.order, command.name] + command.args)), 1)
            if command.name == 'start_section':
                ok = run.start(command.args[0])
            elif command.name == 'wait_section':
                ok = run.wait(command.args[0])
            elif command.name == 'wait_sections':
                ok = run.wait()
            else:
                owner = None
                if section is None and command.name in DRIVE_COMMANDS:
                    owner = run.reserved_tracks().get(t.active_track)
                    if owner is not None:
                        self._log(f'Track {t.active_track_name} is in use by section {owner}', 0)
                ok = False if owner is not None else COMMANDS[command.name].run(t, command.args)
            if ok is False:
                self._log(f'{prefix}Command {command.order} {command.name} failed, '
                          + ('section' if section else 'program') + ' stopped', 0)
                return False
        return True

    def run_program(self, t, cmd_line_options):
        """Run a program (already checked), with its parallel sections. Stops at the first
        failing or interrupted command; a failing section stops every section.
        Returns True when every command succeeded."""
        program = parse_full(cmd_line_options)
        if program.errors:
            for error in program.errors:
                self._log(error, 0)
            return False
        self._finish_step.clear()
        run = _ProgramRun(self, t, program)
        self._run = run
        if program.sections:
            self._changed()
        result = False
        try:
            with t.session():
                result = self._run_steps(t, program.commands, run)
                if result is False:
                    if run.threads:
                        run.fail('The main program failed')
                elif run.running():
                    # The program is done when its sections are: wait for them, also after "stop after step"
                    self._log('Waiting for the running sections to finish', 1)
                    run.wait()
        except Aborted:
            if not run.failed:
                self._log('Program interrupted', 0)
            result = False
        except Exception as exc:    # hardware errors must not kill the UI
            self._log(f'Program stopped by an error: {exc}', 0)
            if run.threads:
                run.fail('Error in the main program')
            result = False
        finally:
            run.join()      # every way out above has already ended or interrupted the sections
        if run.failed:
            # Slow down every train the program drove (the ones that are still moving)
            tracks = run.used_tracks() | {t.active_track}
            t.stop_tracks(sorted(nr for nr in tracks if nr is not None))
            return False
        if result is not True:
            return False
        with run.lock:
            return all(value is True for value in run.results.values())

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
