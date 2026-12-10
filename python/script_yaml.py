"""YAML scripts: the same programs as .scr files, written as YAML.

    steps:                          # the main program, runs top to bottom
      - point_state_1: 0
      - start_section: yard
      - wait_sections
    sections:
      yard:
        track: Yard
        steps:
          - run_until: {speed: 0.4, direction: forward, sensor: 1}
          - run_for: [0.3, reverse, 5]
          - pause 2                 # a plain .scr line (without order number) works too

A step is a command name, a ``.scr`` line without its order number, or a
mapping ``command: options`` where the options are one value, a list in the
order of the help text, or a mapping by option name (speed, direction, ...).

to_commands() turns the text into the same command lists as a .scr script
(see run.parse_script), with the YAML line numbers, so checking and running
programs works the same for both formats.
"""
import re

import yaml

_TOP_KEYS = ('steps', 'sections')
_LOOKS_LIKE_YAML = re.compile(r'^(steps|sections)\s*:', re.MULTILINE)


class Cmd(list):
    """A command list with the script line it came from, and an error found while reading it."""

    def __init__(self, items=(), line=None, error=None):
        super().__init__(items)
        self.line = line
        self.error = error


def is_yaml_script(text):
    """True when the text is a YAML script (it has a top-level steps: or sections: key)."""
    return bool(_LOOKS_LIKE_YAML.search(str(text)))


def _key(name):
    return re.sub(r'[\s_-]+', '_', str(name).strip().lower())


def _line(node):
    return node.start_mark.line + 1


def _scalar(node):
    """The text of a scalar, as written. YAML would turn on/off/yes/no into true/false
    and 0.50 into 0.5; the command options parse the text themselves."""
    if isinstance(node, yaml.ScalarNode):
        return node.value
    return yaml.safe_load(yaml.serialize(node)) if node is not None else None


def to_commands(text, commands, split_command):
    """Return the command lists of a YAML script.

    commands maps a command name to its Command (with .options), split_command
    splits a .scr line. Problems are returned as Cmd(error=...) entries, which
    run.parse_full reports as errors with their line number.
    """
    try:
        root = yaml.compose(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, 'problem_mark', None)
        line = mark.line + 1 if mark is not None else 1
        problem = getattr(exc, 'problem', None) or str(exc)
        return [Cmd(line=line, error=f'invalid YAML: {problem}')]
    if not isinstance(root, yaml.MappingNode):
        return [Cmd(line=1, error='a YAML script needs "steps:" and/or "sections:"')]

    out = []
    for key_node, value in root.value:
        key = _key(_scalar(key_node))
        if key == 'steps':
            out += _steps(value, commands, split_command)
        elif key == 'sections':
            if not isinstance(value, yaml.MappingNode):
                out.append(Cmd(line=_line(value), error='sections: must be a mapping of section names'))
                continue
            for name_node, section in value.value:
                out += _section(name_node, section, commands, split_command)
        else:
            out.append(Cmd(line=_line(key_node), error=f'unknown key {key!r}, use steps: or sections:'))
    # The main program has to come before the sections (as in a .scr script)
    out.sort(key=lambda cmd: 1 if getattr(cmd, 'section', False) else 0)
    return out


def _section(name_node, node, commands, split_command):
    line = _line(name_node)
    name = _scalar(name_node)
    if not isinstance(node, yaml.MappingNode):
        cmd = Cmd(line=line, error=f'section {name} needs track: and steps:')
        cmd.section = True
        return [cmd]
    fields = {_key(_scalar(k)): v for k, v in node.value}
    unknown = set(fields) - {'track', 'steps'}
    header = Cmd(['section', name, _scalar(fields['track']) if 'track' in fields else None], line=line)
    if 'track' not in fields:
        header.error = f'section {name} has no track:'
    elif unknown:
        header.error = f'unknown key {sorted(unknown)[0]!r} in section {name}, use track: and steps:'
    out = [header] + (_steps(fields['steps'], commands, split_command) if 'steps' in fields else [])
    for cmd in out:
        cmd.section = True
    return out


def _steps(node, commands, split_command):
    if not isinstance(node, yaml.SequenceNode):
        return [Cmd(line=_line(node), error='steps: must be a list')]
    out = []
    for order, item in enumerate(node.value, start=1):
        cmd = _step(order, item, commands, split_command)
        cmd.section = False
        out.append(cmd)
    return out


def _step(order, node, commands, split_command):
    line = _line(node)
    if isinstance(node, yaml.ScalarNode):
        words = split_command(str(_scalar(node)))
        if not words:
            return Cmd(line=line, error='empty step')
        return Cmd([order] + words, line=line)
    if not isinstance(node, yaml.MappingNode) or len(node.value) != 1:
        return Cmd(line=line, error='a step is "command", "command options" or "command: options"')
    name_node, value = node.value[0]
    name = str(_scalar(name_node))
    if isinstance(value, yaml.ScalarNode):
        option = _scalar(value)
        return Cmd([order, name] + ([option] if option not in (None, '') else []), line=line)
    if isinstance(value, yaml.SequenceNode):
        return Cmd([order, name] + [_scalar(item) for item in value.value], line=line)
    # Options by name
    command = commands.get(_key(name))
    if command is None:
        return Cmd([order, name], line=line)    # parse_full reports the unknown command
    names = [_key(option.name) for option in command.options]
    given = {}
    for key_node, option_node in value.value:
        key = _key(_scalar(key_node))
        if key not in names:
            return Cmd(line=_line(key_node), error=f'unknown option {key!r} for {name} '
                                                    f'(options: {", ".join(names) or "none"})')
        given[key] = _scalar(option_node)
    args = [given.get(option) for option in names]
    while args and args[-1] is None:
        args.pop()
    return Cmd([order, name] + args, line=line)
