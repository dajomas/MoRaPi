import threading
import time

from conftest import pass_sensor


def test_track_without_enable_pin(make_track):
    t = make_track(tracks=[[24, 23]])
    assert t.is_ok()
    assert t.set_speed(0.5, 1)
    assert t.speed == 0.5 and t.direction == 1


def test_ramp_reaches_exact_target(make_track):
    t = make_track()
    t.set_speed(0.25, 1)
    assert t.speed == 0.25
    t.set_speed(0.5, 1)
    t.set_speed(0.25, 1)
    assert t.speed == 0.25


def test_reverse_goes_through_zero(make_track):
    t = make_track()
    values = []
    t.bind_speed(lambda nr, speed: values.append(t.tracks[nr]['value']))
    t.set_speed(0.4, 1)
    t.set_speed(0.4, -1)
    assert t.direction == -1 and t.speed == 0.4
    assert 0.0 in values
    i = values.index(0.0)
    assert all(v >= 0 for v in values[:i]) and all(v <= 0 for v in values[i:])


def test_max_speed_and_string_direction(make_track):
    t = make_track(max_speed=0.6)
    t.set_speed(1, 'f', True)
    assert t.speed == 0.6
    t.set_speed(0.3, 'backward', True)
    assert t.direction == -1


def test_disabled_track_does_not_move(make_track):
    t = make_track()
    t.off()
    assert t.set_speed(0.5, 1) is False
    assert t.speed == 0


def test_abort_interrupts_running_command(make_track):
    t = make_track(ctime=2, steps=20)
    result = {}
    worker = threading.Thread(target=lambda: result.setdefault('ok', t.run_for(1, 1, 10)))
    worker.start()
    time.sleep(0.3)
    assert t.is_busy
    started = time.monotonic()
    t.abort()
    worker.join(2)
    assert not worker.is_alive()
    assert time.monotonic() - started < 0.5
    assert result['ok'] is False
    assert t.speed == 0
    time.sleep(0.2)
    assert t.speed == 0          # the ramp must not restart the train
    assert t.set_speed(0.2, 1, True)    # abort clears for the next command


def test_points_relay_and_servo(make_track, factory):
    t = make_track(point_pins=[20], servos=[{'pin': 21, 'straight': -0.5, 'turn': 0.5}])
    assert factory.pin(20).state == 1        # active-low relay is off at start
    assert t.points == [{'GPIO': 20, 'status': 0, 'type': 'relay'},
                        {'GPIO': 21, 'status': 0, 'type': 'servo'}]
    assert t.point_toggle(0)
    assert factory.pin(20).state == 0
    assert t.point_state_1(1)
    assert t.points[1]['status'] == 1
    assert t.point_toggle(5) is False


def test_track_specs(make_track):
    t = make_track(tracks=[[5, 6], [7, 8, 9], [10, 11, 'default'], {'fwd': 12, 'rev': 13}])
    assert [tr['enable_pin'] for tr in t.tracks] == [None, 9, None, None]


def test_duplicate_pins_fail(make_track):
    t = make_track(tracks=[[5, 6]], sensor_pins=[6])
    assert not t.is_ok()


def test_unknown_pin_factory_fails(make_track):
    t = make_track(tracks=[[5, 6, 'other']])
    assert not t.is_ok()


def test_add_devices(make_track):
    t = make_track()
    assert t.add_track(5, 6) == 1
    assert t.add_track(7, 8, 9) == 2
    assert t.add_sensor(16) == 0
    assert t.add_point(20) == 0
    assert t.add_point(20) is None       # duplicate
    assert t.set_track(2)
    assert t.set_speed(0.3, 1, True)


def test_wait_for_sensor_and_stats(make_track, factory):
    t = make_track(sensor_pins=[16])
    passed = []
    t.bind_sensors(lambda dev: passed.append(t.sensor_number(dev)))
    threading.Timer(0.1, pass_sensor, (factory, 16)).start()
    threading.Timer(0.2, pass_sensor, (factory, 16)).start()
    assert t.wait_for_sensor(0, 2, timeout=2)
    assert passed == [0, 0]
    assert t.sensor_stats[0]['count'] == 2
    assert t.sensor_stats[0]['last_lap'] is not None


def test_sensor_holdoff(make_track, factory):
    t = make_track(sensor_pins=[16], sensor_holdoff=5)
    pass_sensor(factory, 16)
    pass_sensor(factory, 16)
    time.sleep(0.05)
    assert t.sensor_stats[0]['count'] == 1


def test_run_until_timeout_stops_train(make_track):
    t = make_track(sensor_pins=[16])
    assert t.run_until(0.5, 1, 0, 1, timeout=0.2) is False
    assert t.speed == 0


def test_help_does_not_crash():
    from railway import Track
    t = Track(help=True, debug=-1)
    assert not t.is_ok()


def test_close_stops_and_is_idempotent(make_track):
    t = make_track()
    t.set_speed(0.5, 1, True)
    t.close()
    t.close()
    assert not t.is_ok()


def test_wait_for_sensor_timeout_stops_all_tracks(make_track):
    t = make_track(tracks=[[24, 23, 25], [27, 22, 17]], sensor_pins=[16])
    t.set_track(1)
    assert t.set_speed(0.5, 1, True)
    t.set_track(0)
    assert t.set_speed(0.5, 1, True)
    assert t.wait_for_sensor(0, 1, timeout=0.2) is False
    assert [tr['speed'] for tr in t.tracks] == [0, 0]


def test_wait_for_sensor_timeout_in_program_stops_trains(make_track):
    from run import run_track
    t = make_track(sensor_pins=[16], point_pins=[20], sensor_timeout=0.2)
    ok = run_track().process_commands(t, [['1', 'set_speed', '0.5', 'f', 'true'],
                                          ['2', 'wait_for_sensor', '0', '1'],
                                          ['3', 'point_toggle', '0']])
    assert ok is False
    assert t.speed == 0
    assert t.points[0]['status'] == 0     # the rest of the program did not run
