import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)                            # model_track.py, morapi_cli.py
sys.path.insert(0, os.path.join(ROOT, 'python'))    # the MoRaPi modules

from gpiozero.pins.mock import MockFactory, MockPWMPin  # noqa: E402

from railway import Track  # noqa: E402


@pytest.fixture
def factory():
    f = MockFactory(pin_class=MockPWMPin)
    yield f
    f.reset()


@pytest.fixture
def make_track(factory):
    """Build a Track on mock pins with fast ramps (0.05 s from 0 to full speed)."""
    created = []

    def make(**kwargs):
        kwargs.setdefault('pin_factories', {'default': {'pin_factory': factory}})
        kwargs.setdefault('tracks', [[24, 23, 25]])
        kwargs.setdefault('steps', 5)
        kwargs.setdefault('ctime', 0.05)
        kwargs.setdefault('sensor_bounce_time', None)
        kwargs.setdefault('sensor_holdoff', 0)
        t = Track(**kwargs)
        created.append(t)
        return t

    yield make
    for t in created:
        t.close()


def pass_sensor(factory, pin):
    """Simulate a train passing a sensor (active low, triggers on release)."""
    p = factory.pin(pin)
    p.drive_low()
    p.drive_high()
