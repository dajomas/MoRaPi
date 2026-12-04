import threading
import time

from conftest import pass_sensor
from run import parse_program, parse_script, run_track


def test_order_is_numeric():
    commands, errors = parse_program([['10', 'stop'], ['2', 'pause', '0'], ['1', 'on']])
    assert errors == []
    assert [c.order for c in commands] == [1, 2, 10]


def test_force_false_is_false():
    commands, _ = parse_program([['1', 'set_speed', '0.5', 'f', 'False']])
    assert commands[0].args == [0.5, 1, False]
    commands, _ = parse_program([['1', 'set_speed', '0.5', 'f']])
    assert commands[0].args == [0.5, 1, False]


def test_errors():
    _, errors = parse_program([['1', 'set_speed', '2', 'f'], ['1', 'stop'], ['x', 'stop'],
                               ['3', 'fly'], ['4', 'run_for', '0.5', 'sideways', '3'], ['5', 'pause']])
    assert len(errors) == 6


def test_web_style_typed_values():
    commands, errors = parse_program([[0, 'set_speed', 0.5, -1], [1, 'point_toggle', 0]])
    assert errors == []
    assert commands[0].args == [0.5, -1, False]


def test_parse_script():
    assert parse_script('# comment\n\n1 stop\n  2 pause 1\n') == [['1', 'stop'], ['2', 'pause', '1']]


def test_program_runs(make_track):
    t = make_track(point_pins=[20])
    runner = run_track()
    assert runner.process_commands(t, [['1', 'set_speed', '0.5', 'f', 'true'], ['2', 'point_toggle', '0'],
                                       ['3', 'add_track', '5', '6'], ['4', 'set_track', '1']], 0)
    assert t.speed == 0      # track 1 is now active
    assert t.tracks[0]['speed'] == 0.5
    assert t.points[0]['status'] == 1


def test_abort_stops_whole_program(make_track):
    t = make_track()
    runner = run_track()
    assert runner.submit(t, [[1, 'set_speed', 0.3, 1, True], [2, 'pause', 5], [3, 'set_speed', 1, 1, True]]) == []
    time.sleep(0.2)
    runner.abort(t)
    runner.wait_idle()
    assert t.speed == 0


def test_submit_rejects_invalid(make_track):
    t = make_track()
    assert run_track().submit(t, [[1, 'set_speed', 5, 1]])


def test_run_until_program(make_track, factory):
    t = make_track(sensor_pins=[16])
    threading.Timer(0.2, pass_sensor, (factory, 16)).start()
    assert run_track().process_commands(t, [['1', 'run_until', '0.4', 'f', '0', '1']], 0)
    assert t.speed == 0
