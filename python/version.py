"""MoRaPi version, shown in the dashboard and by model_track.py --version."""
import os
import re
import subprocess

__version__ = '0.2.0'

# The MoRaPi folder: this module lives in its python/ subfolder
_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git_commit():
    """Short git commit of the MoRaPi folder (with '+' when there are local changes), or None."""
    try:
        out = subprocess.run(['git', 'describe', '--always', '--dirty=+', '--abbrev=7'],
                             cwd=_HERE, capture_output=True, text=True, timeout=2)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def ui_build():
    """Name of the dashboard's JS bundle; it changes with every frontend build."""
    try:
        with open(os.path.join(_HERE, 'static', 'index.html')) as f:
            m = re.search(r'assets/(index-[^"\']+\.js)', f.read())
        return m.group(1) if m else None
    except OSError:
        return None


def version_string():
    commit = git_commit()
    return f'{__version__} ({commit})' if commit else __version__
