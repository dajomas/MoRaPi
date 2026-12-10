"""Run MoRaPi in the background (model_track.py -f web --daemon)."""
import atexit
import os
import signal
import sys
import time


def read_pid(pid_file):
    """PID from pid_file if that process is still running, else None."""
    try:
        with open(pid_file) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def daemonize(log_file, pid_file):
    """Detach from the terminal (double fork), send output to log_file and write pid_file.

    Must be called before any GPIO connections or threads are created: they don't
    survive a fork. Only returns in the daemon process; the starting process exits.
    """
    log_file, pid_file = os.path.abspath(log_file), os.path.abspath(pid_file)
    if os.fork() > 0:
        # Starting process: wait briefly for the pid file so we can report the PID
        for _ in range(50):
            pid = read_pid(pid_file)
            if pid:
                print(f'MoRaPi running in the background (PID {pid}), logging to {log_file}')
                os._exit(0)
            time.sleep(0.1)
        print(f'MoRaPi did not start, see {log_file}', file=sys.stderr)
        os._exit(1)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)

    os.umask(0o022)
    sys.stdout.flush()
    sys.stderr.flush()
    with open(os.devnull, 'rb') as devnull:
        os.dup2(devnull.fileno(), sys.stdin.fileno())
    log = open(log_file, 'ab', buffering=0)
    os.dup2(log.fileno(), sys.stdout.fileno())
    os.dup2(log.fileno(), sys.stderr.fileno())
    sys.stdout.reconfigure(line_buffering=True)   # a file is block-buffered by default

    with open(pid_file, 'w') as f:
        f.write(f'{os.getpid()}\n')

    def remove_pid_file():
        if read_pid(pid_file) == os.getpid():
            os.remove(pid_file)
    atexit.register(remove_pid_file)
    print(f'--- MoRaPi started {time.strftime("%Y-%m-%d %H:%M:%S")} (PID {os.getpid()}) ---', flush=True)


def stop_daemon(pid_file, timeout=10):
    """Ask a running daemon to stop (SIGTERM) and wait for it. Returns an exit code."""
    pid = read_pid(pid_file)
    if not pid:
        print(f'MoRaPi is not running (no live PID in {pid_file})', file=sys.stderr)
        return 1
    os.kill(pid, signal.SIGTERM)
    for _ in range(int(timeout * 10)):
        if read_pid(pid_file) != pid:
            print(f'MoRaPi (PID {pid}) stopped')
            return 0
        time.sleep(0.1)
    print(f'MoRaPi (PID {pid}) did not stop within {timeout} s', file=sys.stderr)
    return 1


def stop_on_sigterm():
    """Turn SIGTERM into KeyboardInterrupt so the motors are stopped on the way out."""
    def handler(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, handler)
