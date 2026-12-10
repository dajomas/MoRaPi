"""Loading model_track.yml and building a Track from the settings."""
import copy
import logging
import os

import yaml

from defaults import config_file_name, default_args, script_name
from railway import Track

log = logging.getLogger('morapi.config')


class ConfigError(Exception):
    pass


def load_config(path=config_file_name, required=False):
    load_config.last_keys = set()
    """Return the default settings updated with the ``model_track:`` section of the YAML file.

    A missing file means defaults, unless required (a file named with --config). A file that cannot be parsed raises ConfigError,
    so a typo never silently runs the layout with the wrong pins.
    """
    config = copy.deepcopy(default_args)
    try:
        with open(path, 'r') as config_file:
            content = yaml.safe_load(config_file) or {}
    except FileNotFoundError:
        if required:
            raise ConfigError(f'Config file {path} not found') from None
        log.info('No config file %s found, using default values.', path)
        return config
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f'Unable to read config file {path}: {exc}') from exc

    section = content.get(script_name) if isinstance(content, dict) else None
    if not isinstance(section, dict):
        raise ConfigError(f'Config file {path} has no "{script_name}:" section')
    for key, value in section.items():
        if key not in default_args:
            log.warning('Ignoring unknown setting %r in %s', key, path)
            continue
        config[key] = value
        load_config.last_keys.add(key)
    return config


# Settings that describe the layout and how MoRaPi runs; one-shot options such as
# --speed, --script or --daemon are not saved.
SAVED_SETTINGS = [
    'name', 'host', 'port', 'pin_factories', 'steps', 'ctime', 'max_speed',
    'tracks', 'track_names', 'sensor_pins', 'sensor_bounce_time', 'sensor_holdoff', 'sensor_timeout',
    'point_pins', 'servos', 'debug',
    'web_host', 'web_port', 'scripts_dir', 'api_token', 'log_file', 'pid_file',
    'state_file', 'lock_on_sensor_timeout',
    'mqtt_host', 'mqtt_port', 'mqtt_username', 'mqtt_password', 'mqtt_prefix',
    'mqtt_discovery_prefix', 'mqtt_tls',
]
SECRET_SETTINGS = ('api_token', 'mqtt_password')
# Saved in another form: --fwd/--rev/--enable and presets become the tracks list
REPLACED_SETTINGS = ('pin_fwd', 'pin_rev', 'pin_enable', 'presets', 'list_presets')


def _track_as_list(spec):
    """A track as [fwd, rev(, enable)(, pin_factory)], also when it was given as a dict."""
    if not isinstance(spec, dict):
        return list(spec)
    track = [spec.get('fwd'), spec.get('rev')]
    if spec.get('enable') is not None:
        track.append(spec['enable'])
    if spec.get('pin_factory') not in (None, 'default'):
        track.append(spec['pin_factory'])
    return track


def resolved_tracks(settings):
    """The track list as Track() will use it: --fwd/--rev/--enable become one track."""
    if settings.get('tracks'):
        return [_track_as_list(t) for t in settings['tracks']]
    track = [settings['pin_fwd'], settings['pin_rev']]
    if settings.get('pin_enable') is not None:
        track.append(settings['pin_enable'])
    return [track]


def resolved_track_names(settings):
    """One name (or None) per track: track_names first, else a name: in a track dict.
    Trailing None entries are left out, so no names at all gives []."""
    tracks = settings.get('tracks') or [None]
    given = list(settings.get('track_names') or [])
    names = []
    for nr, spec in enumerate(tracks):
        name = given[nr] if nr < len(given) else None
        if name in (None, '') and isinstance(spec, dict):
            name = spec.get('name')
        names.append(None if name in (None, '') else str(name))
    while names and names[-1] is None:
        names.pop()
    return names


def merge_track_names(names, cli_values):
    """Apply --track-name values to the track_names list from the config file.

    Each value is NAME (names the next track, starting with track 0) or NR=NAME
    (names track NR; the next plain NAME names track NR+1). Returns a new list.
    """
    names = list(names or [])
    position = 0
    for value in cli_values or []:
        nr, sep, name = str(value).partition('=')
        if sep and nr.strip().isdigit():
            position = int(nr)
        else:
            name = value
        while len(names) <= position:
            names.append(None)
        names[position] = name.strip() or None
        position += 1
    return names


def save_config(path, settings, keep=None):
    """Write the settings (dict or argparse Namespace) as a config file that load_config() reads back.

    Settings that equal the defaults and are empty are left out, to keep the file short.
    keep: keys that were in the config file the settings came from; they are saved too,
    even when they are not in SAVED_SETTINGS (such as function), so a load-and-save
    round trip never drops a setting. Returns the list of keys written.
    """
    if not isinstance(settings, dict):
        settings = vars(settings)
    section = {}
    extra = [key for key in default_args if key in (keep or ()) and key not in SAVED_SETTINGS
             and key not in REPLACED_SETTINGS]
    # How MoRaPi starts is worth keeping too: -f web --daemon
    for key in ('function', 'daemon'):
        if settings.get(key) not in (None, default_args[key]) and key not in extra:
            extra.append(key)
    for key in SAVED_SETTINGS + extra:
        if key == 'tracks':
            value = resolved_tracks(settings)
        elif key == 'track_names':
            value = resolved_track_names(settings)
        else:
            value = settings.get(key, default_args.get(key))
        if value is None or value == [] or value == {}:
            continue
        if key == 'debug' and not value:
            continue
        if key.startswith('mqtt_') and not settings.get('mqtt_host'):
            continue    # MQTT is off: its settings would only be noise
        if key == 'pin_factories':
            # Only host/port can be saved, not live factory objects
            value = {name: {k: v for k, v in (item or {}).items() if k in ('host', 'port')}
                     for name, item in value.items()}
        if isinstance(value, tuple):
            value = list(value)
        section[key] = value
    header = ('# MoRaPi configuration, saved with model_track.py --save-config.\n'
              '# Load it with: model_track.py --config %s\n' % os.path.basename(path))
    text = header + yaml.safe_dump({script_name: section}, default_flow_style=None, sort_keys=False)
    has_secrets = any(section.get(k) for k in SECRET_SETTINGS)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if has_secrets else 0o644)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    if has_secrets:
        os.chmod(path, 0o600)   # also when the file already existed
    return list(section)


def make_mock_factory():
    """A gpiozero MockFactory that supports PWM, for running without hardware."""
    from gpiozero.pins.mock import MockFactory, MockPWMPin
    return MockFactory(pin_class=MockPWMPin)


def build_track(settings, mock_factory=None):
    """Create a Track from a settings dict (or argparse Namespace).

    With mock_factory every pin factory is replaced by it, so no pigpiod is needed.
    """
    if not isinstance(settings, dict):
        settings = vars(settings)
    pin_factories = copy.deepcopy(settings.get('pin_factories')) or {}
    if mock_factory is not None:
        pin_factories = {name: {'pin_factory': mock_factory} for name in set(pin_factories) | {'default'}}
    return Track(
        name=settings['name'],
        host=settings['host'], port=settings['port'],
        pin_factories=pin_factories,
        pin_enable=settings['pin_enable'], pin_fwd=settings['pin_fwd'], pin_rev=settings['pin_rev'],
        tracks=settings['tracks'], track_names=settings.get('track_names'),
        max_speed=settings['max_speed'], steps=settings['steps'], ctime=settings['ctime'],
        sensor_pins=settings['sensor_pins'], point_pins=settings['point_pins'], servos=settings['servos'],
        sensor_bounce_time=settings['sensor_bounce_time'],
        sensor_holdoff=settings['sensor_holdoff'],
        sensor_timeout=settings['sensor_timeout'],
        debug=settings['debug'],
    )
