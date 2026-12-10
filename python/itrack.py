"""Interactive command line front end (python cmd module)."""
import textwrap
from cmd import Cmd

from defaults import help_text
from run import COMMANDS, parse_script, run_track, split_command, usage


class iTrack(Cmd):
    prompt = 'iTrack> '
    intro = ('Welcome to the Interactive Track operations! Type ? to list commands, or show_help for extensive help.\n'
             'Press Ctrl-C to stop all trains immediately.')

    def __init__(self, completekey='tab', stdin=None, stdout=None, track=None, debug=0):
        super().__init__(completekey, stdin, stdout)
        self.track = track
        self.track.bind_sensors(self._sensor_callback)
        self._show_sensor_trigger = False
        self.debug = debug
        self._run = run_track(debug)
        print('\n** Tracks:')
        for one_track in self.track.tracks:
            print(one_track)
        print('** Sensors:')
        print(self.track.sensors)
        print('** Points:')
        print(self.track.points)

    def cmdloop(self, intro=None):
        """Like Cmd.cmdloop, but Ctrl-C is an emergency stop instead of a crash."""
        while True:
            try:
                return super().cmdloop(intro)
            except KeyboardInterrupt:
                self.track.abort()
                print('\n! Emergency stop: all tracks stopped.')
                intro = ''

    def _sensor_callback(self, device):
        if self._show_sensor_trigger:
            nr = self.track.sensor_number(device)
            print(f'\n* Passing sensor: {nr} (GPIO{self.track.sensors[nr]})')

    def _process_command(self, inp, cmd):
        cmd_list = [[0, cmd] + split_command(inp)]
        if self.debug > 1:
            print(cmd_list)
        self._run.process_commands(self.track, cmd_list, self.debug)

    def precmd(self, line):
        """Allow spaces instead of underscores: 'run for 0.5 f 10', 'point state 0 1', ..."""
        words = line.split()
        for size in (3, 2):
            if len(words) >= size and hasattr(self, 'do_' + '_'.join(words[:size]).lower()):
                return ' '.join(['_'.join(words[:size]).lower()] + words[size:])
        return line

    def emptyline(self):
        # The cmd default repeats the last command, which could restart a train.
        pass

    def default(self, inp):
        if inp.strip() in ['x', 'q']:
            return self.do_exit(inp)
        print(f'\nInvalid command: {inp.split()[0]}\n')
        print('Type ? to list commands, or show_help for extensive help.')

    def do_exit(self, inp):
        """exit the application. Shorthand: exit, x, q or Ctrl-D."""
        print('\nChoo Choo, Bye Bye...\n')
        return True

    do_EOF = do_exit

    def do_abort(self, inp):
        """Emergency stop: stop all tracks immediately (same as Ctrl-C)."""
        self.track.abort()

    def do_toggle_sensor_display(self, inp):
        """Turn displaying a message when a sensor is triggered on or off."""
        self._show_sensor_trigger = not self._show_sensor_trigger
        print('Sensor display ' + ('on' if self._show_sensor_trigger else 'off'))

    def do_run_script(self, inp):
        """run_script <SCRIPTFILE>"""
        try:
            with open(inp.strip(), 'r') as script:
                cmd_list = parse_script(script.read())
        except OSError as exc:
            print(f'Unable to read script: {exc}')
            return
        self._run.process_commands(self.track, cmd_list, self.debug)

    def do_show_settings(self, inp):
        """Show current track settings and stats."""
        self.track.show_settings()

    do_show_status = do_show_settings

    def do_show_help(self, inp):
        """show extensive help"""
        print(textwrap.dedent(help_text))

    def do_show_track_help(self, inp):
        """show help from the track class"""
        self.track.help()


def _make_command(name):
    def command(self, inp):
        self._process_command(inp, name)
    command.__doc__ = usage(name)
    command.__name__ = 'do_' + name
    return command


for _name in COMMANDS:
    setattr(iTrack, 'do_' + _name, _make_command(_name))


if __name__ == '__main__':
    print('This Python script can not be used standalone.')
