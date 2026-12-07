"""YAML scripts."""
import os

from run import parse_full, parse_script, run_track

LAYOUT = dict(tracks=[[24, 23], [9, 11]], track_names=['Main', 'Yard'], point_pins=[20, 21])

YAML = """\
# comment
steps:
  - point_state_1: 0
  - start_section: yard
  - wait_sections
  - set_speed 0.2 f true

sections:
  yard:
    track: Yard
    steps:
      - set_speed: {speed: 0.4, direction: reverse, force: true}
      - point_toggle: 1
      - run_for: [0.3, f, 0]
      - stop
"""


def test_yaml_gives_the_same_program_as_scr():
    scr = ('1 point_state_1 0\n2 start_section yard\n3 wait_sections\n4 set_speed 0.2 f true\n'
           '[section yard Yard]\n1 set_speed 0.4 reverse true\n2 point_toggle 1\n3 run_for 0.3 f 0\n4 stop')
    a, b = parse_full(parse_script(YAML)), parse_full(parse_script(scr))
    assert a.errors == b.errors == []
    assert [(c.order, c.name, c.args) for c in a.commands] == [(c.order, c.name, c.args) for c in b.commands]
    assert [(c.order, c.name, c.args) for c in a.sections['yard'].commands] == \
           [(c.order, c.name, c.args) for c in b.sections['yard'].commands]
    assert a.sections['yard'].track == 'Yard'


def test_yaml_runs(make_track):
    t = make_track(**LAYOUT)
    assert run_track().process_commands(t, parse_script(YAML), 0)
    assert t.points[0]['status'] == 1 and t.points[1]['status'] == 1
    assert t.tracks[0]['value'] == 0.2 and t.tracks[1]['value'] == 0


def test_yaml_errors_have_line_numbers():
    errors = parse_full(parse_script('steps:\n  - pause: 1\n  - set_speed: {speed: 2, direction: f}\n'
                                     '  - run_for: {speed: 0.5, sped: 1}\n  - jump\n')).errors
    assert errors[0].startswith('3: invalid value for SPEED')
    assert errors[1].startswith("4: unknown option 'sped' for run_for")
    assert errors[2] == '5: Unknown command jump.'
    assert parse_full(parse_script('steps:\n  - pause: [1\n')).errors[0].startswith('3: invalid YAML')
    assert 'has no track' in parse_full(parse_script('sections:\n  a:\n    steps: [stop]\n')).errors[0]
    assert "unknown key 'step'" in parse_full(parse_script('step:\n  - stop\nsteps: [stop]\n')).errors[0]


def test_scr_errors_use_file_lines():
    assert parse_full(parse_script('# c\n\n1 pause x')).errors == ['3: invalid value for DURATION: x']


def test_scripts_folder_with_yaml(make_track, tmp_path):
    from controller import TrackController
    ctl = TrackController(make_track(**LAYOUT), scripts_dir=str(tmp_path))
    (tmp_path / 'a.yml').write_text('steps:\n  - pause: 0\n')
    (tmp_path / 'b.scr').write_text('1 pause 0\n')
    assert ctl.list_scripts() == ['a', 'b']
    assert ctl.read_script('a.yml')[1].startswith('steps:')
    errors, job = ctl.run_named('a')
    assert errors == [] and job
    # Saving YAML under the name of a .scr script replaces it
    assert ctl.save_script('b', 'steps: [stop]') == ('b', [])
    assert sorted(os.listdir(tmp_path)) == ['a.yml', 'b.yml']
    assert ctl.save_script('a', '1 stop') == ('a', [])
    assert sorted(os.listdir(tmp_path)) == ['a.scr', 'b.yml']


def test_example_scripts_are_valid():
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts')
    for name in os.listdir(here):
        with open(os.path.join(here, name)) as f:
            assert parse_full(parse_script(f.read())).errors == [], name


def test_yaml_on_off_stay_commands(make_track):
    program = parse_full(parse_script('steps:\n  - off\n  - on\n  - set_speed: {speed: 0.5, direction: f, force: yes}\n'))
    assert program.errors == []
    assert [c.name for c in program.commands] == ['off', 'on', 'set_speed']
    assert program.commands[2].args == [0.5, 1, True]


def _same(a, b):
    key = lambda cmds: [(c.name, c.args) for c in cmds]   # noqa: E731  (YAML numbers steps 1, 2, ...)
    assert key(a.commands) == key(b.commands)
    assert {n: (s.track, key(s.commands)) for n, s in a.sections.items()} == \
           {n: (s.track, key(s.commands)) for n, s in b.sections.items()}


def test_convert_to_yaml_round_trip():
    from run import script_to_yaml
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts')
    texts = [open(os.path.join(here, n)).read() for n in sorted(os.listdir(here)) if n.endswith('.scr')]
    texts.append('# top\n2 set_track "Main line"\n1 add_track 5 6 "" Yard\n# before 3\n'
                 '3 set_speed 0.5 -1 true\n4 point_toggle 0\n[section a "Main line"]\n# in a\n1 on\n2 off\n# end')
    for text in texts:
        converted, errors = script_to_yaml(text)
        assert errors == [], text
        _same(parse_full(parse_script(converted)), parse_full(parse_script(text)))
    converted = script_to_yaml(texts[-1])[0]
    assert converted.startswith('# top\nsteps:\n')
    assert '  # before 3\n  - set_speed: {speed: 0.5, direction: -1, force: true}' in converted
    assert '    track: "Main line"' in converted and '      # in a\n      - on' in converted
    assert converted.endswith('# end\n')
    assert script_to_yaml('steps: [stop]\n') == ('steps: [stop]\n', [])
    assert script_to_yaml('1 pause x')[1] == ['1: invalid value for DURATION: x']


def test_convert_api(make_track, tmp_path):
    from controller import TrackController
    from web_track import create_app
    client = create_app(TrackController(make_track(**LAYOUT), scripts_dir=str(tmp_path))).test_client()
    res = client.post('/api/convert', json={'script': '1 pause 2\n2 stop'})
    assert res.status_code == 200 and res.get_json()['script'] == 'steps:\n  - pause: 2\n  - stop\n'
    res = client.post('/api/convert', json={'script': '1 jump'})
    assert res.status_code == 400 and res.get_json()['errors'] == ['1: Unknown command jump.']
