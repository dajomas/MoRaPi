#!/usr/bin/python3
"""MoRaPi command line entry point."""
import argparse
import logging
import os
import sys
import textwrap

# The MoRaPi modules live in the python/ folder next to this script
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'python'))

import daemon  # noqa: E402
from version import version_string  # noqa: E402
import yaml  # noqa: E402

from config import (SECRET_SETTINGS, ConfigError, build_track, load_config, make_mock_factory,  # noqa: E402
                    merge_track_names, save_config)
from defaults import config_file_name, help_text, parse_direction, presets  # noqa: E402
from run import parse_script, run_track  # noqa: E402


# Demo program
def demo0(e):
    for speed, direction in [(0.2, e.GO_FORWARD), (0.3, e.GO_FORWARD), (0.9, e.GO_FORWARD),
                             (0.5, e.GO_FORWARD), (0.5, e.GO_BACKWARD), (0.4, e.GO_BACKWARD),
                             (0.2, e.GO_BACKWARD), (0.9, e.GO_BACKWARD), (0.5, e.GO_BACKWARD)]:
        if e.run_for(speed, direction, 5) is False:
            return
    e.stop()


def _direction(value):
    try:
        return parse_direction(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def process_args(dargs, argv=None):
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=textwrap.dedent(help_text))

    parser.add_argument('--version', action='version', version=f'MoRaPi {version_string()}')
    parser.add_argument('-c', '--config', dest='config', metavar='FILE', help=f'Read settings from this YAML file instead of {config_file_name} (see model_track.example.yml)')
    parser.add_argument('--save-config', dest='save_config', metavar='FILE', help='Save the current settings (config file plus command line options) to FILE and exit')
    parser.add_argument('-v', '--v', '--verbose', dest='debug', action='count', default=dargs['debug'], help="increase verbosity, more v's is more output (default: 0)")
    parser.add_argument('--name', dest='name', type=str, default=dargs['name'], help='Name of the track (default: track)')

    parser.add_argument('-f', '--f', '--function', choices=['set_speed', 'run_for', 'run_until', 'demo', 'program', 'script', 'interactive', 'curses', 'web'], type=str, dest='function', default=dargs['function'], help=f"Function to run (default: {dargs['function']})")

    parser.add_argument('--host', dest='host', type=str, default=dargs['host'], help=f"Name of the host that runs pigpiod (default: {dargs['host']})")
    parser.add_argument('--port', dest='port', type=int, default=dargs['port'], help=f"Port on which pigpio is listening (default: {dargs['port']})")
    parser.add_argument('--mock', dest='mock', action='store_true', default=dargs['mock'], help='Simulate the GPIO pins (no Raspberry Pi/pigpiod needed)')

    parser.add_argument('--steps', dest='steps', type=int, default=dargs['steps'], help=f"Number of steps to go from MIN/MAX to MAX/MIN (default: {dargs['steps']})")
    parser.add_argument('--ctime', dest='ctime', type=float, default=dargs['ctime'], help=f"Number of seconds to go from MIN/MAX to MAX/MIN (default: {dargs['ctime']})")
    parser.add_argument('--max-speed', dest='max_speed', type=float, default=dargs['max_speed'], help=f"Highest allowed speed, 0-1 (default: {dargs['max_speed']})")

    parser.add_argument('--list-presets', dest='list_presets', default=dargs['list_presets'], action='store_true', help='List all available presets (use the preset number with --preset)')
    parser.add_argument('--preset', dest='presets', action='append', type=int, default=dargs['presets'], help=f"use predefined presets to configure a track segment (can be used multiple times) (default: {dargs['presets']})")
    parser.add_argument('--fwd', dest='pin_fwd', type=int, default=dargs['pin_fwd'], help=f"GPIO number of the forward pin (default: {dargs['pin_fwd']}) (ignored if --track or --preset is used)")
    parser.add_argument('--rev', dest='pin_rev', type=int, default=dargs['pin_rev'], help=f"GPIO number of the backward pin (default: {dargs['pin_rev']}) (ignored if --track or --preset is used)")
    parser.add_argument('--enable', dest='pin_enable', type=int, default=dargs['pin_enable'], help=f"GPIO number of the enable pin (default: {dargs['pin_enable']}) (ignored if --track or --preset is used)")
    parser.add_argument('--track', nargs='+', type=int, action='append', dest='tracks', default=dargs['tracks'], help='Define track as <fwd-pin> <rev-pin> [<enable-pin>]')
    parser.add_argument('--track-name', '--track-names', dest='track_name_args', nargs='+', action='extend', metavar='[NR=]NAME', help='Name tracks: NAME names the next track (the first one is track 0), NR=NAME names track NR, e.g. --track-name 0=Main 1=Yard. Names may be used with set_track instead of the number')
    parser.add_argument('-s', '--s', '--sensor', dest='sensor_pins', type=int, action='append', default=dargs['sensor_pins'], help=f"GPIO number of a sensor, can be specified multiple times, for run_until uses the first sensor, so at least one is required (default: {dargs['sensor_pins']})")
    parser.add_argument('--sensor-timeout', dest='sensor_timeout', type=float, default=dargs['sensor_timeout'], help=f"Seconds to wait for a sensor before stopping the train, 0 = wait forever (default: {dargs['sensor_timeout']})")
    parser.add_argument('-p', '--p', '--point', '--switch', dest='point_pins', type=int, action='append', default=dargs['point_pins'], help=f"GPIO number of a point, can be specified multiple times (default: {dargs['point_pins']})")
    parser.add_argument('--servo', nargs='+', type=float, action='append', dest='servos', default=dargs['servos'], metavar='PIN [STRAIGHT] TURN', help='Servo point: GPIO number and positions (-1..1) for straight (default 0) and turn, can be specified multiple times')
    parser.add_argument('--speed', dest='speed', type=float, default=dargs['speed'], help=f"for set_speed, run_for and run_until (default: {dargs['speed']})")
    parser.add_argument('--direction', dest='direction', type=_direction, default=_direction(dargs['direction']), help=f"-1/b/r is backwards, 0/s is stop, 1/f is forward, for set_speed, run_for and run_until (default: {dargs['direction']})")
    parser.add_argument('--duration', dest='duration', type=float, default=dargs['duration'], help=f"duration in seconds, for run_for only (default: {dargs['duration']})")
    parser.add_argument('--count', dest='count', type=int, default=dargs['count'], help=f"Number of time the sensor should be passed before triggering, for run_until only (default: {dargs['count']})")

    parser.add_argument('--script', dest='script', type=argparse.FileType('r'), help='script file: a command per line, or a YAML script (See explanation below)')
    parser.add_argument('--program', nargs='*', action='append', dest='cmd_options', help='run set_speed, run_for or run_until with options. (See explanation below)')
    parser.add_argument('--save', dest='file', type=argparse.FileType('w'), help='Save program steps to file (only use with program)')

    parser.add_argument('--web-host', dest='web_host', type=str, default=dargs['web_host'], help=f"Address the web dashboard listens on (default: {dargs['web_host']})")
    parser.add_argument('--web-port', dest='web_port', type=int, default=dargs['web_port'], help=f"Port of the web dashboard (default: {dargs['web_port']})")
    parser.add_argument('--daemon', dest='daemon', action='store_true', default=dargs['daemon'], help='Run in the background (only with --function web). Output goes to --log-file')
    parser.add_argument('--log-file', dest='log_file', type=str, default=dargs['log_file'], help=f"Log file for --daemon (default: {dargs['log_file']} in the MoRaPi folder)")
    parser.add_argument('--pid-file', dest='pid_file', type=str, default=dargs['pid_file'], help=f"PID file for --daemon and --stop-daemon (default: {dargs['pid_file']} in the MoRaPi folder)")
    parser.add_argument('--state-file', dest='state_file', type=str, default=dargs['state_file'], help=f"File that keeps the remote starts lock across restarts (default: {dargs['state_file']} in the MoRaPi folder)")
    parser.add_argument('--lock-on-sensor-timeout', dest='lock_on_sensor_timeout', action=argparse.BooleanOptionalAction, default=dargs['lock_on_sensor_timeout'], help='Lock remote starts of programs and scripts (web, API, MQTT, CLI) when a sensor times out, until they are re-enabled (default: on)')
    parser.add_argument('--stop-daemon', dest='stop_daemon', action='store_true', help='Stop a MoRaPi that runs in the background and exit')
    parser.add_argument('--scripts-dir', dest='scripts_dir', type=str, default=dargs['scripts_dir'], help=f"Folder with .scr and .yml scripts that can be run by name over HTTP and MQTT (default: {dargs['scripts_dir']})")
    parser.add_argument('--api-token', dest='api_token', type=str, default=dargs['api_token'], help='Require this token for the web API (also read from the MORAPI_API_TOKEN environment variable)')
    parser.add_argument('--mqtt-host', dest='mqtt_host', type=str, default=dargs['mqtt_host'], help='MQTT broker to connect to with --function web (enables MQTT and Home Assistant discovery)')
    parser.add_argument('--mqtt-port', dest='mqtt_port', type=int, default=dargs['mqtt_port'], help=f"MQTT broker port (default: {dargs['mqtt_port']})")
    parser.add_argument('--mqtt-username', dest='mqtt_username', type=str, default=dargs['mqtt_username'], help='MQTT username')
    parser.add_argument('--mqtt-password', dest='mqtt_password', type=str, default=dargs['mqtt_password'], help='MQTT password (also read from the MORAPI_MQTT_PASSWORD environment variable)')
    parser.add_argument('--mqtt-prefix', dest='mqtt_prefix', type=str, default=dargs['mqtt_prefix'], help=f"Base MQTT topic (default: {dargs['mqtt_prefix']})")
    parser.add_argument('--mqtt-discovery-prefix', dest='mqtt_discovery_prefix', type=str, default=dargs['mqtt_discovery_prefix'], help=f"Home Assistant discovery prefix, empty to disable discovery (default: {dargs['mqtt_discovery_prefix']})")
    parser.add_argument('--mqtt-tls', dest='mqtt_tls', action='store_true', default=dargs['mqtt_tls'], help='Use TLS for the MQTT connection')

    args = parser.parse_args(argv)
    args.parser = parser
    # Values from the config file are copied too, so they don't share pin_factories etc.
    for key, value in dargs.items():
        if not hasattr(args, key):
            setattr(args, key, value)
    return args


def list_presets():
    for count, preset in enumerate(presets):
        enable = preset[3] if len(preset) == 4 else 'None'
        print(f'{count} => {preset[0]} (fwd: {preset[1]}, rev: {preset[2]}, enable: {enable})')


def run_function(args, t, mock_factory):
    debug = args.debug
    direction_name = {-1: 'backward', 0: 'stop', 1: 'forward'}[args.direction]

    if args.function == 'demo':
        print('Starting demo')
        demo0(t)
    elif args.function == 'set_speed':
        if debug > 0:
            print(f'Set speed to {args.speed:.3f} going {direction_name}')
        t.set_speed(args.speed, args.direction)
    elif args.function == 'run_for':
        if debug > 0:
            print(f'Set speed to {args.speed:.3f} going {direction_name} and run for {args.duration} seconds')
        t.run_for(args.speed, args.direction, args.duration)
    elif args.function == 'run_until':
        if not args.sensor_pins:
            print('At least one sensor should be defined if you use the run_until function')
            args.parser.print_help()
            return 1
        if debug > 0:
            print(f'Set speed to {args.speed:.3f} going {direction_name} until the sensor at GPIO pin '
                  f'{args.sensor_pins[0]} triggers {args.count} times')
        t.run_until(args.speed, args.direction, sensor_nr=0, count=args.count)
    elif args.function == 'program':
        if run_track(debug).process_commands(t, args.cmd_options, debug) and args.file is not None:
            args.file.write('\n'.join(' '.join(map(str, one_cmd)) for one_cmd in args.cmd_options) + '\n')
            args.file.close()
    elif args.function == 'script':
        if args.script is None:
            print('--script <file> is required with -f script')
            return 1
        cmd_list = parse_script(args.script.read())
        args.script.close()
        if debug > 1:
            print('Read commands from file:')
            print(cmd_list)
        run_track(debug).process_commands(t, cmd_list, debug)
    elif args.function == 'interactive':
        from itrack import iTrack
        print('Interactive mode...')
        iTrack(track=t, debug=debug).cmdloop()
    elif args.function == 'curses':
        from ctrack import cTrack
        print('Curses dashboard...')
        cTrack(track=t, debug=debug).main_loop()
    elif args.function == 'web':
        print('Starting web dashboard...')
        from web_track import serve     # lazy import: Flask is only needed for the web UI
        mqtt = None
        if args.mqtt_host:
            mqtt = {'host': args.mqtt_host, 'port': args.mqtt_port,
                    'username': args.mqtt_username,
                    'password': args.mqtt_password or os.environ.get('MORAPI_MQTT_PASSWORD'),
                    'prefix': args.mqtt_prefix, 'discovery_prefix': args.mqtt_discovery_prefix,
                    'tls': args.mqtt_tls}
        serve(t, host=args.web_host, port=args.web_port, debug=debug, mock_factory=mock_factory,
              scripts_dir=args.scripts_dir,
              api_token=args.api_token or os.environ.get('MORAPI_API_TOKEN'),
              mqtt=mqtt, state_file=args.state_path,
              lock_on_sensor_timeout=args.lock_on_sensor_timeout)
    return 0


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    # --config has to be known before the other options, whose defaults come from that file
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument('-c', '--config', dest='config')
    config_path = pre.parse_known_args(argv)[0].config
    try:
        config = load_config(config_path, required=True) if config_path else load_config()
        file_keys = load_config.last_keys
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    args = process_args(config, argv)

    if args.list_presets:
        list_presets()
        return 0

    here = os.path.dirname(os.path.abspath(__file__))
    log_file = os.path.join(here, os.path.expanduser(args.log_file))
    pid_file = os.path.join(here, os.path.expanduser(args.pid_file))
    # Resolved apart from args.state_file, so --save-config keeps the path as given
    args.state_path = os.path.join(here, os.path.expanduser(args.state_file)) if args.state_file else None
    if args.stop_daemon:
        return daemon.stop_daemon(pid_file)
    if args.daemon:
        if args.function != 'web':
            print('--daemon can only be used with --function web', file=sys.stderr)
            return 2
        running = daemon.read_pid(pid_file)
        if running:
            print(f'MoRaPi is already running in the background (PID {running})', file=sys.stderr)
            return 1

    for preset in args.presets:
        if not 0 <= preset < len(presets):
            print(f'Unknown preset {preset}, use --list-presets', file=sys.stderr)
            return 2
        args.tracks.append(presets[preset][1:])
    args.track_names = merge_track_names(args.track_names, args.track_name_args)

    if args.save_config:
        try:
            saved = save_config(args.save_config, args, keep=file_keys)
        except (OSError, yaml.YAMLError) as exc:
            print(f'Unable to save {args.save_config}: {exc}', file=sys.stderr)
            return 1
        print(f'Saved {len(saved)} settings to {args.save_config}. Use it with: model_track.py --config {args.save_config}')
        if any(k in saved for k in SECRET_SETTINGS):
            print('The file contains a password or API token and is only readable by you.')
        return 0

    if args.debug > 1:
        print(args)

    if args.daemon:
        daemon.daemonize(log_file, pid_file)   # before the lock, GPIO and threads: they don't survive fork
    daemon.stop_on_sigterm()

    # Only one process may drive the hardware at a time
    from tendo import singleton
    try:
        instance = singleton.SingleInstance()  # noqa: F841  (lock lives as long as this variable)
    except singleton.SingleInstanceException:
        print('MoRaPi is already running.', file=sys.stderr)
        return 1

    mock_factory = make_mock_factory() if args.mock else None
    t = build_track(args, mock_factory)
    if not t.is_ok():
        print('Failed to initialize. Exiting...', file=sys.stderr)
        return 1
    try:
        return run_function(args, t, mock_factory)
    except KeyboardInterrupt:
        print('\nInterrupted, stopping all tracks.')
        return 130
    finally:
        t.close()       # stop the motors whatever happens


# Run the main function when this program is run
if __name__ == '__main__':
    sys.exit(main())
