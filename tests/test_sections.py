"""Parallel script sections."""
import threading
import time

from conftest import pass_sensor
from run import parse_full, parse_script, run_track

LAYOUT = dict(tracks=[[24, 23], [9, 11], [8, 7]], track_names=['Main', 'Yard', 'Shed'], point_pins=[20, 21])


def errors(text):
    return parse_full(parse_script(text)).errors


def test_parse_sections():
    program = parse_full(parse_script('1 start_section a\n2 wait_sections\n'
                                      '[section a "Main"]\n2 pause 0\n1 set_speed 0.5 f\n[b 1]\n1 pause 0'))
    assert program.errors == []
    assert [c.name for c in program.commands] == ['start_section', 'wait_sections']
    assert program.sections['a'].track == 'Main'
    assert [c.name for c in program.sections['a'].commands] == ['set_speed', 'pause']
    assert program.sections['b'].track == 1


def test_section_checks():
    assert 'unknown section x' in ' '.join(errors('1 start_section x'))
    assert 'can not be used in a section' in ' '.join(errors('[section a 0]\n1 set_track 1'))
    assert 'same track' in ' '.join(errors('[section a Main]\n1 pause 0\n[section b main]\n1 pause 0'))
    assert 'already used by section a' in ' '.join(
        errors('[section a 0]\n1 point_toggle 0\n[section b 1]\n1 point_toggle 0'))
    assert 'belongs to section a' in ' '.join(errors('1 point_toggle 0\n[section a 0]\n1 point_toggle 0'))
    assert 'has no commands' in ' '.join(errors('[section a 0]'))
    assert errors('[section a 0]\n1 point_toggle 0\n[section b 1]\n1 point_toggle 1') == []


def test_sections_run_in_parallel(make_track):
    t = make_track(**LAYOUT)
    script = ('1 start_section main\n2 start_section yard\n3 wait_sections\n'
              '[section main Main]\n1 set_speed 0.5 f true\n2 pause 0.3\n'
              '[section yard Yard]\n1 set_speed 0.4 r true\n2 point_state_1 1\n3 pause 0.3')
    seen = []
    watcher = threading.Thread(target=lambda: (time.sleep(0.15), seen.append([s['value'] for s in t.tracks])))
    watcher.start()
    started = time.monotonic()
    assert run_track().process_commands(t, parse_script(script), 0)
    watcher.join()
    assert time.monotonic() - started < 0.55       # not 0.6: the pauses ran side by side
    assert seen[0][:2] == [0.5, -0.4]
    assert t.points[1]['status'] == 1
    assert t.active_track == 0                     # sections don't change the active track


def test_main_waits_for_sections_at_the_end(make_track):
    t = make_track(**LAYOUT)
    script = '1 start_section yard\n[section yard Yard]\n1 pause 0.2\n2 set_speed 0.3 f true'
    assert run_track().process_commands(t, parse_script(script), 0)
    assert t.tracks[1]['value'] == 0.3


def test_main_can_not_drive_a_section_track(make_track):
    t = make_track(**LAYOUT)
    script = '1 start_section yard\n2 set_track Yard\n3 set_speed 0.5 f\n[section yard Yard]\n1 pause 0.3'
    assert not run_track().process_commands(t, parse_script(script), 0)
    assert t.tracks[1]['value'] == 0


def test_failing_section_stops_all(make_track):
    t = make_track(sensor_timeout=0.2, sensor_pins=[16], **LAYOUT)
    script = ('1 start_section main\n2 start_section yard\n3 wait_sections\n'
              '[section main Main]\n1 set_speed 0.5 f true\n2 pause 5\n'
              '[section yard Yard]\n1 run_until 0.4 r 0')
    started = time.monotonic()
    assert not run_track().process_commands(t, parse_script(script), 0)
    assert time.monotonic() - started < 2
    assert [s['value'] for s in t.tracks] == [0, 0, 0]     # sensor timeout: emergency stop of all tracks


def test_failing_main_slows_sections_down(make_track):
    t = make_track(**LAYOUT)
    script = ('1 start_section yard\n2 pause 0.1\n3 set_track Nowhere\n'
              '[section yard Yard]\n1 set_speed 0.4 f true\n2 pause 5')
    started = time.monotonic()
    assert not run_track().process_commands(t, parse_script(script), 0)
    assert time.monotonic() - started < 2
    assert t.tracks[1]['value'] == 0


def test_abort_stops_sections(make_track):
    t = make_track(**LAYOUT)
    runner = run_track()
    runner.submit(t, parse_script('1 start_section yard\n2 wait_sections\n'
                                  '[section yard Yard]\n1 set_speed 0.4 f true\n2 pause 5'))
    time.sleep(0.2)
    runner.abort(t)
    runner.wait_idle()
    assert t.tracks[1]['value'] == 0


def test_stop_after_step_in_sections(make_track):
    t = make_track(**LAYOUT)
    runner = run_track()
    runner.submit(t, parse_script('1 start_section yard\n2 wait_sections\n3 point_state_1 0\n'
                                  '[section yard Yard]\n1 pause 0.3\n2 set_speed 0.4 f true'))
    time.sleep(0.1)
    runner.finish_current_step()
    runner.wait_idle()
    assert t.tracks[1]['value'] == 0 and t.points[0]['status'] == 0


def test_sections_with_sensor(make_track, factory):
    t = make_track(sensor_pins=[16], **LAYOUT)
    script = ('1 start_section yard\n2 pause 0.1\n3 point_toggle 0\n4 wait_sections\n'
              '[section yard Yard]\n1 run_until 0.4 f 0')
    done = threading.Event()
    thread = threading.Thread(target=lambda: (run_track().process_commands(t, parse_script(script), 0), done.set()))
    thread.start()
    time.sleep(0.3)
    assert t.tracks[1]['value'] == 0.4
    pass_sensor(factory, 16)
    thread.join(3)
    assert done.is_set() and t.tracks[1]['value'] == 0 and t.points[0]['status'] == 1


def test_controller_stop_includes_section_tracks(make_track, tmp_path):
    from controller import TrackController
    t = make_track(**LAYOUT)
    ctl = TrackController(t, scripts_dir=str(tmp_path))
    assert ctl._tracks_of(parse_script('1 start_section y\n[section y Shed]\n1 pause 1')) == {0, 2}


def test_section_status_in_state(make_track, tmp_path):
    from controller import TrackController
    t = make_track(**LAYOUT)
    ctl = TrackController(t, scripts_dir=str(tmp_path))
    ctl.submit(parse_script('1 start_section yard\n2 wait_sections\n'
                            '[section yard Yard]\n1 set_speed 0.3 f true\n2 pause 0.4\n'
                            '[section later Shed]\n1 pause 0'), 'test')
    time.sleep(0.2)
    sections = {s['name']: s for s in ctl.snapshot()['sections']}
    assert sections['yard']['state'] == 'running' and sections['yard']['step'].startswith('2 pause')
    assert sections['yard']['track_label'] == 'Yard'
    assert sections['later']['state'] == 'waiting'
    time.sleep(0.5)
    assert {s['name']: s['state'] for s in ctl.snapshot()['sections']} == {'yard': 'done', 'later': 'waiting'}
