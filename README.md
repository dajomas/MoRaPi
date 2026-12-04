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

## Web dashboard

Run `python3 model_track.py -f web` (plus your usual track options) and open `http://<your-pi>:5000/` in a browser, on a laptop or a phone.
The dashboard shows every track, point and sensor live, has a throttle with acceleration ramps, an emergency stop (also `E` or `Esc`), a program runner for `.scr` scripts, and the same keyboard shortcuts as the curses UI (press `?` to see them).

* `--web-port 8080` changes the port and `--web-host 127.0.0.1` keeps it local to the Pi. There is no login, so anyone on your network who can reach the port can drive the trains.
* `--mock` uses simulated GPIO pins, so you can try the dashboard on any computer without a Pi or pigpiod. Sensors then get a "Pass" button that simulates a passing train.

The frontend is a Vue 3 app in `frontend/`. The built files are committed in `static/`, so the Pi only needs Python and Flask. To change the UI you need Node.js:

```bash
cd frontend
npm install
npm run dev     # live-reloading UI at http://localhost:5173/static/, talks to a running `model_track.py -f web`
npm run build   # writes the production build to ../static
```
