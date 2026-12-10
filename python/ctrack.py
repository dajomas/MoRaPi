"""Curses dashboard.

All drawing happens on the main thread: commands run on the run_track worker
thread and log messages from other threads go through a queue, because curses
is not thread-safe. Keys are read with a short timeout so the status keeps
updating and 'e' (emergency stop) always works, even while a train is ramping.
"""
import curses
import queue
from collections import deque
from datetime import timedelta
from time import monotonic, time

from run import parse_script, run_track

LEFT_WIDTH = 70
MIN_LINES, MIN_COLS = 24, 90
KEY_TIMEOUT_MS = 200
STATUS_INTERVAL = 0.5


class cTrack:

    def __init__(self, track=None, debug=0):
        if track is None:
            raise ValueError('cTrack needs a Track')
        self._track = track
        self.debug = debug
        self._log_queue = queue.Queue()
        self._msgs = deque(maxlen=1000)
        self._program = []
        self._do_run = True
        self._last_status = 0.0
        self._screen = None
        self._wins = {}

        self._track.bind_debug(self._writelog)
        self._track.bind_sensors(self._sensor_callback)
        self._run = run_track(debug)
        self._run.bind_debug(self._writelog)

        self._cmd_help = [
            "1-9,0: set speed for current track 1=10%, 0=100%",
            "r:     set direction and speed for current track",
            "d:     toggle direction for current track (slow down/speed up)",
            "s:     stop (slow down) current track",
            "e:     EMERGENCY STOP all tracks",
            "t:     switch active track",
            "p:     toggle point",
            "m:     programming mode",
            "i:     display status info",
            "x/q:   Exit",
        ]
        self._prg_help = [
            "l:   load program script",
            "t:   list program script",
            "r:   run program script",
            "c:   clear program script",
            "e:   EMERGENCY STOP all tracks",
            "x/q: Exit programming mode",
        ]

    # ------------------------------------------------------------------ output (any thread)

    def _writelog(self, message):
        for line in str(message).splitlines() or ['']:
            self._log_queue.put(line)

    def _sensor_callback(self, device):
        nr = self._track.sensor_number(device)
        self._writelog(f'* Passing sensor: {nr} (GPIO{self._track.sensors[nr]})')

    # ------------------------------------------------------------------ drawing (main thread only)

    @staticmethod
    def _put(win, y, x, text, attr=0):
        """addstr that clips to the window instead of raising curses.error."""
        height, width = win.getmaxyx()
        if not 0 <= y < height or not 0 <= x < width - 1:
            return
        try:
            win.addstr(y, x, str(text)[:width - 1 - x], attr)
        except curses.error:
            pass

    def _layout(self):
        screen = self._screen
        lines, cols = screen.getmaxyx()
        screen.erase()
        screen.refresh()
        self._too_small = lines < MIN_LINES or cols < MIN_COLS
        if self._too_small:
            self._put(screen, 0, 0, f'Terminal too small ({cols}x{lines}), need {MIN_COLS}x{MIN_LINES}. '
                                    "'e' = emergency stop, 'q' = quit")
            screen.refresh()
            self._wins = {'cmds': screen}
            return
        cmds_height = len(self._cmd_help) + 6
        stat_height = lines - cmds_height - 3
        self._wins = {
            'stat': curses.newwin(stat_height, LEFT_WIDTH, 1, 1),
            'cmds': curses.newwin(cmds_height, LEFT_WIDTH, stat_height + 2, 1),
            'outp': curses.newwin(lines - 2, cols - LEFT_WIDTH - 4, 1, LEFT_WIDTH + 3),
        }
        self._wins['cmds'].keypad(True)
        self._draw_log()
        self._draw_status()

    def _frame(self, name, title):
        win = self._wins.get(name)
        if win is None:
            return None
        win.border(0)
        self._put(win, 0, 2, f'| {title} |')
        return win

    def _draw_log(self):
        win = self._wins.get('outp')
        if win is None:
            return
        height, _ = win.getmaxyx()
        win.erase()
        visible = list(self._msgs)[-(height - 3):] if height > 3 else []
        for row, message in enumerate(visible):
            self._put(win, row + 2, 2, message)
        self._frame('outp', 'Output')
        win.refresh()

    def _draw_status(self):
        win = self._wins.get('stat')
        if win is None:
            return
        win.erase()
        put = self._put
        put(win, 2, 2, "Track  Speed  Direction    Reverse   S   Forward    Name")
        put(win, 3, 2, "-----  -----  -----------  ---------------------  ----")
        row = 4
        for nr, one_track in enumerate(self._track.tracks):
            bars = '=' * max(int(round(one_track['speed'] * 10)) - 1, 0)
            if one_track['direction'] == -1:
                graph = ('<' + bars).rjust(10) + '|' + ' ' * 10
            elif one_track['direction'] == 1:
                graph = ' ' * 10 + '|' + (bars + '>').ljust(10)
            else:
                graph = ' ' * 10 + '|' + ' ' * 10
            active = '*' if nr == self._track.active_track else ' '
            put(win, row, 2, f"{active}{nr:>2}   {one_track['speed']:>6.0%}   {one_track['direction_str']:<10}")
            put(win, row, 29, graph[:10], curses.color_pair(1))
            put(win, row, 39, graph[10], curses.color_pair(2))
            put(win, row, 40, graph[11:], curses.color_pair(3))
            if one_track.get('name'):
                put(win, row, 52, one_track['name'][:20])
            row += 1
        stats = self._track.sensor_stats
        if stats:
            row += 1
            put(win, row, 2, "Sensor  Last triggered  Last lap time  Laps")
            put(win, row + 1, 2, "------  --------------  -------------  ----")
            row += 2
            for sensor in stats:
                if sensor['last_triggered'] is None:
                    ago = '---'
                else:
                    secs = int(time() - sensor['last_triggered'])
                    ago = f'{secs} sec ago' if secs < 60 else f'{secs // 60} min ago'
                lap = '---' if sensor['last_lap'] is None else str(timedelta(seconds=round(sensor['last_lap'])))
                put(win, row, 2, f"GPIO{sensor['GPIO']:02d}  {ago:<14}  {lap:<13}  {sensor['count']:>4}")
                row += 1
        points = self._track.points
        if points:
            row += 1
            put(win, row, 2, 'Points: ' + '  '.join(f"{nr}:{p['status']}" for nr, p in enumerate(points)))
            row += 1
        if self._track.is_busy:
            put(win, row + 1, 2, 'Running command...', curses.A_BOLD)
        self._frame('stat', 'Status')
        win.refresh()

    def _show_help(self, helplist):
        win = self._wins.get('cmds')
        if win is None or self._too_small:
            return
        win.erase()
        for row, text in enumerate(helplist):
            self._put(win, row + 2, 2, text)
        self._frame('cmds', 'Command')
        win.refresh()

    def _tick(self):
        """Update the screen: new log lines, and the status every STATUS_INTERVAL."""
        changed = False
        while True:
            try:
                self._msgs.append(self._log_queue.get_nowait())
                changed = True
            except queue.Empty:
                break
        if self._too_small:
            return
        if changed:
            self._draw_log()
        if monotonic() - self._last_status >= STATUS_INTERVAL:
            self._last_status = monotonic()
            self._draw_status()

    # ------------------------------------------------------------------ input

    def _get_key(self, prompt):
        """Show prompt and wait for one key while keeping the screen up to date."""
        win = self._wins['cmds']
        if not self._too_small:
            height, _ = win.getmaxyx()
            self._put(win, height - 3, 2, prompt)
            win.clrtoeol()
            win.border(0)
            self._put(win, 0, 2, '| Command |')
            win.refresh()
        win.timeout(KEY_TIMEOUT_MS)
        while True:
            self._tick()
            try:
                key = win.getkey()
            except curses.error:
                continue        # timeout: no key pressed
            if key == 'KEY_RESIZE':
                curses.update_lines_cols()
                self._layout()
                return None
            return key.lower() if len(key) == 1 else key

    def _get_text(self, prompt):
        """Read a line of text (used for file names)."""
        if self._too_small:
            return ''
        win = self._wins['cmds']
        height, width = win.getmaxyx()
        self._put(win, height - 3, 2, prompt)
        win.clrtoeol()
        win.timeout(-1)
        curses.echo()
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        try:
            text = win.getstr(height - 2, 2, width - 5).decode(errors='replace').strip()
        finally:
            curses.noecho()
            try:
                curses.curs_set(0)
            except curses.error:
                pass
        self._show_help(self._cmd_help)
        return text

    def _submit(self, *commands):
        self._run.submit(self._track, [[nr, cmd] + list(args) for nr, (cmd, args) in enumerate(commands)], self.debug)

    def _emergency_stop(self):
        self._writelog('Emergency Stop')
        self._run.abort(self._track)

    def _choose(self, prompt, count):
        """Ask for a number 0..count-1 (single key). Returns the number or None."""
        if count == 0:
            return None
        choices = [str(n) for n in range(min(count, 10))]
        key = self._get_key(f"{prompt} ({'/'.join(choices)})")
        return int(key) if key in choices else None

    # ------------------------------------------------------------------ commands

    def _do_digit(self, key):
        speed = 1.0 if key == '0' else int(key) / 10
        direction = self._track.direction or 1
        self._writelog(f'Set speed: {speed:.0%}')
        self._submit(('set_speed', [speed, direction]))

    def _do_toggle_direction(self):
        if self._track.direction == 0:
            self._writelog("Track is stopped; use 'r' to pick a direction and speed")
            return
        self._writelog('Toggle direction')
        self._submit(('set_speed', [self._track.speed, -self._track.direction]))

    def _do_r(self):
        self._writelog('Setting speed')
        direction = self._get_key('Direction (Forward/Stop/Reverse)')
        if direction in ('f', 'r'):
            self._writelog(f' * Direction: {direction}')
            key = self._get_key('Speed (1 (10%) - 0 (100%))')
            if key is not None and key.isdigit():
                speed = 1.0 if key == '0' else int(key) / 10
                self._writelog(f' * Speed: {speed:.0%}')
                self._submit(('set_speed', [speed, direction]))
        elif direction == 's':
            self._writelog(' * Stopping')
            self._run.interrupt(self._track)

    def _do_switch_track(self):
        count = len(self._track.tracks)
        if count < 2:
            self._writelog('No other tracks to switch to.')
            return
        nr = self._choose('Select track', count)
        if nr is not None:
            self._writelog(f' * set track: {nr}')
            self._submit(('set_track', [nr]))

    def _do_toggle_point(self):
        count = len(self._track.points)
        if count == 0:
            self._writelog('No points to toggle.')
            return
        nr = self._choose('Select point', count)
        if nr is not None:
            self._writelog(f' * toggle point: {nr}')
            self._track.point_toggle(nr)     # immediate, even while a train is running

    def _do_programming(self):
        while True:
            self._show_help(self._prg_help)
            key = self._get_key('Programming:')
            if key in ('x', 'q', '\x1b'):
                return
            if key == 'e':
                self._emergency_stop()
            elif key == 'l':
                name = self._get_text('Script file: ')
                if not name:
                    continue
                try:
                    with open(name) as script:
                        program = parse_script(script.read())
                except OSError as exc:
                    self._writelog(f'Unable to read {name}: {exc}')
                    continue
                errors = self._run.verify_program(program)
                if errors:
                    self._writelog(f'Errors in {name}:')
                    for error in errors:
                        self._writelog(f'  {error}')
                else:
                    self._program = program
                    self._writelog(f'Loaded {len(program)} commands from {name}')
            elif key == 't':
                if not self._program:
                    self._writelog('No program loaded')
                for command in self._program:
                    self._writelog('  ' + ' '.join(map(str, command)))
            elif key == 'r':
                if self._program:
                    self._writelog('Running program')
                    self._run.submit(self._track, self._program, self.debug)
                else:
                    self._writelog('No program loaded')
            elif key == 'c':
                self._program = []
                self._writelog('Program cleared')
            elif key is not None:
                self._writelog(f'Unknown command: {key}')

    def run_loop(self):
        actions = {
            'r': self._do_r,
            'd': self._do_toggle_direction,
            's': lambda: (self._writelog('Stop'), self._run.interrupt(self._track)),
            'e': self._emergency_stop,
            't': self._do_switch_track,
            'p': self._do_toggle_point,
            'm': self._do_programming,
            'i': self._track.show_settings,
        }
        while self._do_run:
            self._show_help(self._cmd_help)
            key = self._get_key('Command:')
            if key is None:
                continue
            if key in ('x', 'q', '\x1b'):
                self._writelog('Bye, bye, Choo-choo!')
                self._do_run = False
            elif key.isdigit() and len(key) == 1:
                self._do_digit(key)
            elif key in actions:
                actions[key]()
            else:
                self._writelog(f'Unknown command: {key}')

    def _main(self, screen):
        self._screen = screen
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_RED, -1)
        curses.init_pair(2, curses.COLOR_YELLOW, -1)
        curses.init_pair(3, curses.COLOR_GREEN, -1)
        self._layout()
        self.run_loop()

    def main_loop(self):
        """Run the dashboard. curses.wrapper restores the terminal even after an error."""
        try:
            curses.wrapper(self._main)
        finally:
            self._run.abort(self._track)     # never leave a train running when the UI goes away


if __name__ == '__main__':
    print('This Python script can not be used standalone.')
