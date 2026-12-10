#!/bin/sh
# Restart MoRaPi: stop the one running in the background, then start it again
# with a config file.
#
#   ./restart_morapi.sh                  # uses christmas.yml
#   ./restart_morapi.sh other.yml        # another config file
#   ./restart_morapi.sh other.yml --mock # extra options go to model_track.py
#
# Works from any directory (also from cron). A lock on remote starts after a
# sensor timeout stays in place across the restart.
cd "$(dirname "$0")" || exit 2

PYTHON=.venv/bin/python3
[ -x "$PYTHON" ] || PYTHON=python3

CONFIG=${1:-christmas.yml}
[ $# -gt 0 ] && shift

if [ ! -f "$CONFIG" ]; then
    echo "Config file $CONFIG not found in $(pwd)" >&2
    exit 2
fi

# Fails (harmlessly) when MoRaPi isn't running
"$PYTHON" model_track.py --stop-daemon || true
exec "$PYTHON" model_track.py --config "$CONFIG" "$@"
