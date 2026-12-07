"""Track names: config file, command line, scripts and state."""
import pytest

from config import merge_track_names, resolved_track_names, resolved_tracks
from run import parse_script, run_track


def test_names_from_track_names_and_dicts(make_track):
    t = make_track(tracks=[[24, 23, 25], {'fwd': 9, 'rev': 11, 'name': 'Yard'}, [8, 7]],
                   track_names=['Main line'])
    assert t.track_names == ['Main line', 'Yard', None]
    assert [s['label'] for s in t.tracks] == ['Main line', 'Yard', 'Track 2']
    assert t.active_track_name == 'Main line'
    assert t.track_number('yard') == 1 and t.track_number('1') == 1 and t.track_number(2) == 2
    assert t.track_number('nope') is None and t.track_number(3) is None


@pytest.mark.parametrize('names', [['Main', 'main'], ['42']])
def test_invalid_names_fail(make_track, names):
    t = make_track(tracks=[[24, 23], [9, 11]], track_names=names)
    assert not t.is_ok()


def test_set_track_by_name_in_script(make_track):
    t = make_track(tracks=[[24, 23], [9, 11]], track_names=['Main line', 'Branch'])
    script = '1 set_track "Main line"\n2 set_speed 0.5 f true\n3 set_track branch\n4 add_track 5 6 "" Yard\n5 set_track Yard'
    assert run_track().process_commands(t, parse_script(script), 0)
    assert t.tracks[0]['speed'] == 0.5
    assert t.active_track == 2 and t.active_track_name == 'Yard'
    assert not run_track().process_commands(t, [[1, 'set_track', 'Nowhere']], 0)


def test_merge_track_names():
    assert merge_track_names(['A', 'B'], None) == ['A', 'B']
    assert merge_track_names(['A', 'B'], ['X']) == ['X', 'B']
    assert merge_track_names([], ['2=Yard', 'Shed']) == [None, None, 'Yard', 'Shed']


def test_resolved_names_and_dict_tracks():
    settings = {'tracks': [[1, 2], {'fwd': 3, 'rev': 4, 'enable': 5, 'pin_factory': 'shed', 'name': 'Yard'}],
                'track_names': ['Main']}
    assert resolved_tracks(settings) == [[1, 2], [3, 4, 5, 'shed']]
    assert resolved_track_names(settings) == ['Main', 'Yard']
    assert resolved_track_names({'tracks': [[1, 2]], 'track_names': []}) == []


def test_command_line_names_are_saved(tmp_path):
    import model_track
    from config import load_config
    path = tmp_path / 'layout.yml'
    assert model_track.main(['--preset', '0', '--preset', '1', '--track-name', 'Main line',
                             '--track-name', '1=Branch', '--save-config', str(path)]) == 0
    cfg = load_config(str(path), required=True)
    assert cfg['track_names'] == ['Main line', 'Branch']
    again = tmp_path / 'again.yml'
    assert model_track.main(['-c', str(path), '--track-name', '1=Yard', '--save-config', str(again)]) == 0
    assert load_config(str(again))['track_names'] == ['Main line', 'Yard']


def test_state_has_names(make_track, tmp_path):
    from controller import TrackController
    t = make_track(tracks=[[24, 23], [9, 11]], track_names=[None, 'Branch'])
    state = TrackController(t, scripts_dir=str(tmp_path)).snapshot()
    assert state['active_track_name'] == 'Track 0'
    assert [s['name'] for s in state['tracks']] == [None, 'Branch']


def test_save_config_keeps_file_settings(tmp_path):
    import model_track
    from config import load_config
    path = tmp_path / 'christmas.yml'
    path.write_text('model_track:\n  function: web\n  daemon: true\n  mock: true\n  tracks:\n  - [24, 23]\n  - [9, 11]\n')
    assert model_track.main(['--config', str(path), '--track-name', '0=Christmas_track', '1=Station',
                             '--save-config', str(path)]) == 0
    cfg = load_config(str(path), required=True)
    assert cfg['function'] == 'web' and cfg['daemon'] is True and cfg['mock'] is True
    assert cfg['track_names'] == ['Christmas_track', 'Station']


def test_save_config_keeps_function_from_command_line(tmp_path):
    import model_track
    from config import load_config
    path = tmp_path / 'web.yml'
    assert model_track.main(['-f', 'web', '--daemon', '--save-config', str(path)]) == 0
    cfg = load_config(str(path), required=True)
    assert cfg['function'] == 'web' and cfg['daemon'] is True
