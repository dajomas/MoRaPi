"""Loading model_track.yml and building a Track from the settings."""
import copy
import logging

import yaml

from defaults import config_file_name, default_args, script_name
from railway import Track

log = logging.getLogger('morapi.config')


class ConfigError(Exception):
    pass


def load_config(path=config_file_name):
    """Return the default settings updated with the ``model_track:`` section of the YAML file.

    A missing file means defaults. A file that cannot be parsed raises ConfigError,
    so a typo never silently runs the layout with the wrong pins.
    """
    config = copy.deepcopy(default_args)
    try:
        with open(path, 'r') as config_file:
            content = yaml.safe_load(config_file) or {}
    except FileNotFoundError:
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
    return config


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
        tracks=settings['tracks'],
        max_speed=settings['max_speed'], steps=settings['steps'], ctime=settings['ctime'],
        sensor_pins=settings['sensor_pins'], point_pins=settings['point_pins'], servos=settings['servos'],
        sensor_bounce_time=settings['sensor_bounce_time'],
        sensor_holdoff=settings['sensor_holdoff'],
        sensor_timeout=settings['sensor_timeout'],
        debug=settings['debug'],
    )
