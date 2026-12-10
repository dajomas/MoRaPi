# ModelRailway for Pi controller (MoRaPi)

For detailed documentation, see the wiki at https://github.com/dajomas/MoRaPi/wiki

Prerequisites:
 * Raspberry Pi
   * pigpiod (https://abyz.me.uk/rpi/pigpio/)
   * An H-Bridge connected to te RPi (any L298N will work. I used the MotorShield from SB Components: https://shop.sb-components.co.uk/products/motorshield-for-raspberry-pi)
   * Optionally: A Relay board (like this https://www.amazon.com/4-channel-relay-module/s?k=4+channel+relay+module) if you want to use automated points
 * gpiozero (https://gpiozero.readthedocs.io/en/latest) installed on the machine from which you run the Python scripts (can be the RPi but can also be a remote machine)

First, let's give credit where credit is due. I started this project after following this page: https://www.penguintutor.com/projects/modelrailwayautomation and its accompanying Github repository https://github.com/penguintutor/model-railway/tree/main. I took it a bit further and here we are: MoRaPi

Installation is really simple.
* On you RPi, run the following commands:
```bash
sudo apt install -y pigpio
sudo systemctl start pigpiod
sudo systemctl enable pigpiod
```
* On the machine from which you will be running the Python3 scripts:
  * ensure you have Python 3 running (```python3 --version```) If you don't have Python3 running, please check you OS documentation for help
  * ensure gpiozero is installed (see https://gpiozero.readthedocs.io/en/latest/installing.html)
  * ensure git is installed (```sudo apt install -y git``` or ```sudo yum install -y git``` are the most common ways but check your OS documentation if you are unsure)
  * clone the MoRaPi repository: ```cd ~ && git clone https://github.com/dajomas/MoRaPi.git```
    * This will clone the repository into ~/MoRaPi
 
And that's it. Head over to the Wiki for detailed info on how to use MoRaPi

Have Fun (And please leave me some feedback, I am really looking forward to it!)

## Project layout

The scripts you start are in the MoRaPi folder: `model_track.py` (MoRaPi itself), `morapi_cli.py` (remote control over HTTP) and `restart_morapi.sh`. The Python modules they use are in `python/`; `model_track.py` finds them there by itself, whatever folder you start it from. Config files, `scripts/`, `static/`, `morapi.log`, `morapi.pid` and `morapi_state.json` stay in the MoRaPi folder.

## Configuration files

Settings are read from `model_track.yml` in the current folder if it exists (see `model_track.example.yml`). Command line options override them.

* `--config FILE` (or `-c FILE`) reads another file instead, e.g. `model_track.py -c shed.yml -f web`.
* `--save-config FILE` saves the current settings to FILE and exits. That's the config file you started with plus any command line options, with presets and `--fwd/--rev/--enable` turned into the `tracks` list. One-shot options like `--speed` or `--script` are not saved, but every setting that was in the config file you started with is kept, and so are `-f` and `--daemon`. A file that contains an API token or MQTT password is made readable only by you.

```bash
python3 model_track.py --preset 0 --preset 1 -s 16 -p 20 --name "Main line" --save-config main.yml
python3 model_track.py -c main.yml -f web --daemon
```

## Track names

Tracks can have names, which show up in the dashboard, the curses UI and Home Assistant, and can be used instead of the track number in scripts.

* In the config file, add a `track_names` list in track order (`track_names: [Main line, Branch line]`, use `null` to skip a track), or write a track as a dict with a name: `{fwd: 9, rev: 11, enable: 10, name: Yard}`.
* On the command line, `--track-name NAME` names the next track (the first one is track 0) and `--track-name NR=NAME` names track NR. One flag can take several: `--track-name 0=Main 1=Yard`. Command line names replace the config file's name for that track, and `--save-config` saves them.
* In a script, `set_track Branch` or `set_track "Main line"` (quotes for a name with spaces; names are not case-sensitive), and `add_track 5 6 "" Yard` adds a named track without an enable pin.

Names must be unique and can't be a plain number.

```bash
python3 model_track.py --preset 0 --preset 1 --track-name "Main line" --track-name Branch -f web
```

## Parallel sections

A script can drive several tracks at the same time with sections. A section starts with a `[section NAME TRACK]` line and has its own order numbers. The main program (the lines before the first section) starts it with `start_section NAME` and goes on right away; `wait_section NAME` or `wait_sections` waits for sections to finish.

```
1 point_state_1 0
2 start_section main
3 start_section yard
4 wait_sections
5 stop_all

[section main "Main line"]
1 run_until 0.6 f 0 3

[section yard Yard]
1 run_until 0.4 f 1
2 point_toggle 1
3 run_for 0.3 r 5
```

* Speed commands in a section drive the section's own track. `set_track`, `add_track` and `stop_all` can't be used in one.
* Two sections can't use the same track, and the main program can't drive a track while its section runs.
* A point used in a section can't be used by another section or the main program.
* If a section or the main program fails, every section stops and the trains slow down. A sensor timeout is an emergency stop of all tracks, since a stuck train may be on a crossing.
* Stop and Emergency stop act on all sections; Stop after step lets every section finish its current step.
* The program ends when the main program and every section it started are done. See `scripts/parallel_demo.scr`.

## YAML scripts

Scripts can also be written in YAML, next to the `.scr` format. A script with a top-level `steps:` or `sections:` key is read as YAML, wherever it comes from: `.yml`/`.yaml` files in the scripts folder, `--script`, the dashboard editor, `morapi_cli.py run --file`, the API or MQTT.

```yaml
steps:                        # the main program, runs top to bottom (no order numbers)
  - point_state_1: 0
  - start_section: main
  - start_section: yard
  - wait_sections

sections:
  main:
    track: Main line
    steps:
      - run_until: {speed: 0.6, direction: forward, sensor: 0, count: 3}
  yard:
    track: Yard
    steps:
      - run_until: [0.4, f, 1]      # options in the order of the help text
      - point_toggle: 1
      - pause 2                     # or a .scr line without its order number
```

Options by name use the names from `--help` in lower case (`speed`, `direction`, `duration`, `sensor`, `count`, `point`, `track`, `force`, ...). Errors name the line in the file. A script saved from the dashboard is stored as `.yml` when it is YAML; it replaces a `.scr` script with the same name. See `scripts/parallel_demo_yaml.yml`. The dashboard's **Convert to YAML** button (or `POST /api/convert`) rewrites a `.scr` script as YAML and keeps its comments.

## Web dashboard

Run `python3 model_track.py -f web` (plus your usual track options) and open `http://<your-pi>:5000/` in a browser, on a laptop or a phone.
The dashboard shows every track, point and sensor live, has a throttle with acceleration ramps, an emergency stop (also `E` or `Esc`), a program runner for `.scr` scripts, and the same keyboard shortcuts as the curses UI (press `?` to see them).

* `--web-port 8080` changes the port and `--web-host 127.0.0.1` keeps it local to the Pi.
* `--api-token <secret>` (or `api_token:` in the config, or the `MORAPI_API_TOKEN` environment variable) makes every API call need that token. The dashboard asks for it once. Without a token, anyone on your network who can reach the port can drive the trains.
* `--mock` uses simulated GPIO pins, so you can try the dashboard on any computer without a Pi or pigpiod. Sensors then get a "Pass" button that simulates a passing train.

The frontend is a Vue 3 app in `frontend/`. The built files are committed in `static/`, so the Pi only needs Python and Flask. To change the UI you need Node.js:

```bash
cd frontend
npm install
npm run dev     # live-reloading UI at http://localhost:5173/static/, talks to a running `model_track.py -f web`
npm run build   # writes the production build to ../static
```

## Running scripts from cron, the command line or Home Assistant

While `model_track.py -f web` is running, scripts can be started from outside. Put `.scr` files in the `scripts/` folder (change it with `--scripts-dir`), or save them from the dashboard's Programs card with "Save to Pi".

### Running in the background

`python3 model_track.py -f web --daemon` starts the web server in the background and returns to the prompt. Output goes to `morapi.log` and the process ID to `morapi.pid`, both in the MoRaPi folder (change with `--log-file` and `--pid-file`). Stop it with `python3 model_track.py --stop-daemon`, which stops the trains first. `--daemon` only works with `-f web`.

To restart a MoRaPi that runs in the background with a config file, use `./restart_morapi.sh` (it uses `christmas.yml`, or the config file you give it: `./restart_morapi.sh main.yml`). It runs `model_track.py --stop-daemon` and then `model_track.py --config <file>`, with `.venv/bin/python3` when there is a `.venv`.

### Locking remote starts after a sensor timeout

When a sensor isn't reached in time (`sensor_timeout`) a train is probably stuck or derailed. MoRaPi then stops the tracks, drops any queued programs and **locks remote starts**: scripts and programs from the dashboard, the HTTP API, MQTT/Home Assistant and `morapi_cli.py` (so also cron) are refused until you re-enable them. Stop, emergency stop, the throttle, points and switching tracks keep working, so you can move a train by hand.

The lock is saved in `morapi_state.json` in the MoRaPi folder (change with `--state-file`), so it stays after a restart or power cut. Re-enable starts in any of these ways:

* the **Re-enable** button in the red banner on the dashboard (the 🔓/🔒 button in the header locks and unlocks by hand),
* `morapi_cli.py unlock` (and `morapi_cli.py lock --reason "track work"` to lock),
* `POST /api/remote-starts` with `{"enabled": true}` (or `false` to lock),
* the "Remote starts" switch in Home Assistant, or `ON`/`OFF` to `<base>/remote_starts/set` over MQTT.

Turn the automatic lock off with `lock_on_sensor_timeout: false` in the config file (or `--no-lock-on-sensor-timeout`).

### Command line and cron

`morapi_cli.py` only needs Python, so it also works from another machine:

```bash
./morapi_cli.py run demo                    # run scripts/demo.scr
./morapi_cli.py run --file evening.scr      # send a local file
./morapi_cli.py run --text "1 run_for 0.5 f 10; 2 point_toggle 0"
./morapi_cli.py run demo --wait             # wait for it to finish, exit code 1 if it failed
./morapi_cli.py stop                        # cancel programs and slow down to a stop
./morapi_cli.py stop --after-step           # finish the current step first, then stop
./morapi_cli.py estop                       # emergency stop
./morapi_cli.py status
./morapi_cli.py scripts                     # list scripts on the Pi
```

Use `--url http://pi:5000` and `--token ...`, or set `MORAPI_URL` and `MORAPI_API_TOKEN`. Example crontab line, running the evening program at 19:00:

```
0 19 * * * MORAPI_API_TOKEN=secret /home/pi/MoRaPi/morapi_cli.py run evening
```

### HTTP API

All endpoints are under `/api/`. When a token is set, send `Authorization: Bearer <token>`.

| Method | Path | What it does |
|---|---|---|
| GET | `/api/state` | Speeds, points, sensors, running and last job |
| GET | `/api/scripts` | List scripts |
| GET / PUT | `/api/scripts/<name>` | Read or save a script (JSON `{"script": "..."}` or plain text) |
| POST | `/api/scripts/<name>/run` | Run a saved script, returns `{"job": id}` |
| POST | `/api/script` | Run script text (JSON `{"script": "..."}` or plain text) |
| POST | `/api/stop` | Cancel running and queued programs and slow every track the program used down to a stop. With `{"after_step": true}` the current step finishes first |
| POST | `/api/estop` | Emergency stop |
| POST | `/api/speed`, `/api/track`, `/api/point` | Throttle, switch track, set or toggle a point |
| GET / POST | `/api/remote-starts` | Remote starts lock: `{"enabled": false}` locks, `{"enabled": true}` re-enables (see above) |

For example: `curl -X POST -H "Authorization: Bearer secret" http://pi:5000/api/scripts/demo/run`

### MQTT and Home Assistant

`paho-mqtt` is in `requirements.txt`. Start with `--mqtt-host <broker>` (plus `--mqtt-username`, `--mqtt-password` or `MORAPI_MQTT_PASSWORD`, `--mqtt-port`, `--mqtt-tls` if needed). MoRaPi then shows up in Home Assistant by itself through MQTT discovery, as a device named "MoRaPi <track name>" with:

* a **Script** dropdown and a **Run script** button,
* **Stop**, **Stop after step** and **Emergency stop** buttons,
* a **Speed** slider and a switch per **point**,
* a **Remote starts** switch: off after a sensor timeout, turn it on to allow scripts again,
* **Direction**, **Active track**, **Running** and **Busy** sensors.

The topics live under `morapi/<track name>/` (change the prefix with `--mqtt-prefix`):

| Topic | Payload |
|---|---|
| `.../run` | a script name, or script text |
| `.../stop`, `.../estop` | anything |
| `.../finish` | anything: finish the current step, then stop |
| `.../speed/set` | 0–100 |
| `.../point/<n>/set` | `ON`, `OFF` or `TOGGLE` |
| `.../remote_starts/set` | `ON` re-enables starting scripts, `OFF` locks them |
| `.../state` | JSON state (retained) |
| `.../result` | `{"ok": ..., "errors": [...]}` after each command |
| `.../status` | `online` / `offline` |

A Home Assistant automation can run a script with the `mqtt.publish` action, topic `morapi/track/run` and payload `evening`.
