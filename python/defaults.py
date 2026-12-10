"""Shared constants, default settings and small parsing helpers for MoRaPi."""

dir_rev = ['-1', 'r', 'reverse', 'b', 'back', 'backward']
dir_stop = ['0', 's', 'stop']
dir_fwd = ['1', 'f', 'forward']

valid_direction = dir_rev + dir_stop + dir_fwd


def parse_direction(value):
    """Convert a direction given as int or text (see the dir_* lists) to -1, 0 or 1.

    Raises ValueError for anything else.
    """
    text = str(value).strip().lower()
    if text in dir_rev:
        return -1
    if text in dir_stop:
        return 0
    if text in dir_fwd:
        return 1
    raise ValueError(f'invalid direction: {value!r}')


def parse_bool(value):
    """Convert True/False given as bool or text ('true', 'yes', '1', ...) to a bool.

    Raises ValueError for anything else.
    """
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 't', 'true', 'y', 'yes', 'on'):
        return True
    if text in ('0', 'f', 'false', 'n', 'no', 'off'):
        return False
    raise ValueError(f'invalid true/false value: {value!r}')


help_text = """--script and --program command format:
    <ORDER> <COMMAND> <OPTION> [<OPTION> ...]
    Where:
        <ORDER>     Number to designate the order of execution,
                    execution will run from the lowest to the highest number
        <COMMAND>   One of the commands:
                        set_speed, run_for, run_until,
                        pause, wait_for_sensor,
                        point_state_0, point_state_1, point_toggle,
                        set_track, on, off,
                        stop, force_stop, stop_all,
                        add_track, add_sensor, add_point,
                        start_section, wait_section, wait_sections
        <OPTION>    Each command requires specific options ([...] is optional):
                    set_speed:          <SPEED> <DIRECTION> [<FORCE>]
                    run_for:            <SPEED> <DIRECTION> <DURATION>
                    run_until:          <SPEED> <DIRECTION> <SENSOR> [<COUNT>]
                    pause:              <DURATION>
                    wait_for_sensor:    <SENSOR> [<COUNT>]
                    point_state_0:      <POINT>
                    point_state_1:      <POINT>
                    point_toggle:       <POINT>
                    set_track:          <TRACK>
                    on, off:            no options (enable pin of the current track)
                    stop:               no options (slow down to a stop)
                    force_stop:         no options (immediate stop)
                    stop_all:           no options (slow every track down to a stop)
                    add_track           <FORWARD PIN> <REVERSE PIN> [<ENABLE PIN>] [<NAME>]
                    add_sensor          <SENSOR PIN>
                    add_point           <POINT PIN>
                    start_section       <SECTION> (start a section, the program goes on)
                    wait_section        <SECTION> (wait until that section is done)
                    wait_sections       no options (wait until every started section is done)
                    Where:
                        SPEED       float value between 0 (stop) and 1 (full speed)
                        DIRECTION   -1,back,b,reverse,r (backwards),
                                    0,s,stop (stop) or
                                    1,f,forward (forward)
                        FORCE       true/false (default false). If false, change speed gradually
                        DURATION    number of seconds (may be a fraction)
                        SENSOR      sensor number as defined by the --sensor options.
                                    0-based so the first --sensor option is sensor 0
                        POINT       Point number as defined by the --point options.
                                    0-based so the first --point option is POINT 0
                        TRACK       Track number (0-based) or track name. Put a name
                                    with spaces in quotes: set_track "Main line"
                        COUNT       Number of times the sensor should be triggered (default 1)
                        FORWARD PIN GPIO number of the forward pin
                        REVERSE PIN GPIO number of the reverse pin
                        ENABLE PIN  GPIO number of the enable pin
                        NAME        Name for the new track (not a number)
                        SENSOR PIN  GPIO number of the sensor pin
                        POINT PIN   GPIO number of the point pin
                        SECTION     Name of a section (see below)

    Parallel sections (scripts only): a line [section <NAME> <TRACK>] starts a section,
    the commands below it (with their own order numbers) belong to it. The main program
    (the commands before the first section) starts it with start_section; it then runs
    alongside the main program and other sections. Rules:
        - every speed command in a section drives the section's TRACK (number or name);
          set_track, add_* and stop_all can't be used in a section
        - two sections can't use the same track, and the main program can't drive a
          track while its section runs
        - a point used in a section can't be used anywhere else
        - when a section or the main program fails, every section stops; a sensor
          timeout is an emergency stop of all tracks
        - the program ends when the main program and all its sections are done

    YAML scripts: a script with a top-level steps: and/or sections: key is read as YAML.
    Steps run in list order (no order numbers). A step is a command, a command line
    without order number, or "command: options" with the options as one value, a list
    in the order above or a mapping by option name (lower case, _ for spaces):
        steps:
          - point_state_1: 0
          - start_section: yard
          - wait_sections
        sections:
          yard:
            track: Yard
            steps:
              - run_until: {speed: 0.4, direction: forward, sensor: 1}
              - run_for: [0.3, reverse, 5]
              - pause 2
                        """

presets = [
    ['MotorShield Motor A', 27, 22, 17],
    ['MotorShield Motor B', 24, 23, 25],
    ['MotorShield Motor C', 9, 11, 10],
    ['MotorShield Motor D', 8, 7, 12],
]

script_name = 'model_track'
config_file_name = script_name + '.yml'

# Never mutate this dict; config.load_config() returns a deep copy.
default_args = {
    'debug': 0,
    'name': 'track',
    'function': 'interactive',
    'host': 'localhost',
    'port': 8888,
    'pin_factories': None,
    'steps': 10,
    'ctime': 5,
    'max_speed': 1.0,
    'list_presets': False,
    'presets': [],
    'pin_fwd': 17,
    'pin_rev': 18,
    'pin_enable': None,
    'tracks': [],
    'track_names': [],
    'sensor_pins': [],
    'sensor_bounce_time': 0.05,
    'sensor_holdoff': 1.0,
    'sensor_timeout': 120,
    'point_pins': [],
    'servos': [],
    'speed': 1,
    'direction': 1,
    'duration': 10,
    'count': 1,
    'script': None,
    'cmd_options': None,
    'file': None,
    'web_host': '0.0.0.0',
    'web_port': 5000,
    'mock': False,
    'daemon': False,
    'log_file': 'morapi.log',
    'pid_file': 'morapi.pid',
    'state_file': 'morapi_state.json',
    'lock_on_sensor_timeout': True,
    'scripts_dir': 'scripts',
    'api_token': None,
    'mqtt_host': None,
    'mqtt_port': 1883,
    'mqtt_username': None,
    'mqtt_password': None,
    'mqtt_prefix': 'morapi',
    'mqtt_discovery_prefix': 'homeassistant',
    'mqtt_tls': False,
}
