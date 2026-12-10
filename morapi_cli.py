#!/usr/bin/python3
"""Send commands to a running MoRaPi web server (`model_track.py -f web`).

Only needs Python 3, so it also works from cron on another machine.

Examples:
    morapi_cli.py run demo                 # run scripts/demo.scr (or demo.yml) on the Pi
    morapi_cli.py run --file evening.scr   # send a local script file
    morapi_cli.py run --text "1 run_for 0.5 f 10"
    morapi_cli.py run demo --wait          # wait until it's done; exit code 1 if it failed
    morapi_cli.py stop                     # cancel programs, slow down to a stop
    morapi_cli.py stop --after-step        # finish the current step first, then stop
    morapi_cli.py estop                    # emergency stop
    morapi_cli.py status [--json]
    morapi_cli.py scripts                  # list the scripts on the Pi
    morapi_cli.py unlock                   # re-enable starting scripts after a sensor timeout
    morapi_cli.py lock [--reason "..."]    # refuse script starts until unlocked

Settings: --url (or MORAPI_URL, default http://localhost:5000) and
--token (or MORAPI_API_TOKEN) when the server uses an API token.

Exit codes: 0 ok, 1 command or script failed, 2 cannot reach the server or bad request.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


class ApiError(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


class Client(object):
    def __init__(self, url, token=None, timeout=10):
        if '://' not in url:
            url = 'http://' + url
        self.url = url.rstrip('/')
        self.token = token
        self.timeout = timeout

    def request(self, method, path, payload=None):
        data = None
        headers = {'Accept': 'application/json'}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers['Content-Type'] = 'application/json'
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return json.loads(res.read().decode() or '{}')
        except urllib.error.HTTPError as exc:
            try:
                errors = json.loads(exc.read().decode()).get('errors') or [str(exc)]
            except ValueError:
                errors = [str(exc)]
            raise ApiError('\n'.join(errors), 2 if exc.code in (401, 404) else 1) from None
        except (urllib.error.URLError, OSError) as exc:
            raise ApiError('cannot reach MoRaPi at %s: %s' % (self.url, getattr(exc, 'reason', exc))) from None

    def get(self, path):
        return self.request('GET', path)

    def post(self, path, payload=None):
        return self.request('POST', path, payload if payload is not None else {})


def wait_for(client, job, timeout):
    """Wait until job `job` has finished. Returns True when it succeeded."""
    deadline = time.time() + timeout if timeout else None
    while True:
        state = client.get('/api/state')
        last = state.get('last_job') or {}
        if last.get('id', 0) >= job:
            if last.get('id') == job:
                return bool(last.get('ok'))
            return True     # a later job finished, so ours did too (its result is gone)
        if deadline and time.time() > deadline:
            raise ApiError('timed out waiting for job %d' % job, 1)
        time.sleep(0.5)


def lock_text(lock):
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(lock.get('since') or 0))
    return 'Remote starts LOCKED since %s: %s (by %s)' % (when, lock.get('reason'), lock.get('by'))


def print_status(state):
    if state.get('remote_lock'):
        print(lock_text(state['remote_lock']))
    if not state.get('ok'):
        print('Track not initialised')
        return
    pct = round((state.get('speed') or 0) * 100)
    print('Track %s: %d%% %s' % (state.get('active_track'), pct, state.get('direction_str')))
    print('Running: %s%s' % (state.get('busy') or 'idle',
                             ' (+%d queued)' % state['queued'] if state.get('queued') else ''))
    last = state.get('last_job')
    if last:
        print('Last job: #%d %s, %s' % (last['id'], last['label'], 'ok' if last['ok'] else 'FAILED'))
    for p in state.get('points', []):
        print('Point %d (GPIO%s): %s' % (p['index'], p['pin'], p['status']))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog='\n\n'.join(__doc__.split('\n\n')[1:]))
    parser.add_argument('--url', default=os.environ.get('MORAPI_URL', 'http://localhost:5000'),
                        help='MoRaPi web server (default: $MORAPI_URL or http://localhost:5000)')
    parser.add_argument('--token', default=os.environ.get('MORAPI_API_TOKEN'),
                        help='API token (default: $MORAPI_API_TOKEN)')
    sub = parser.add_subparsers(dest='command', required=True)

    run = sub.add_parser('run', help='run a script')
    src = run.add_mutually_exclusive_group(required=True)
    src.add_argument('name', nargs='?', help='name of a script in the scripts folder on the Pi')
    src.add_argument('--file', '-f', type=argparse.FileType('r'), help='local script file to send ("-" for stdin)')
    src.add_argument('--text', '-t', help='script text, lines separated by newlines or ";"')
    run.add_argument('--wait', '-w', action='store_true', help='wait until the script has finished')
    run.add_argument('--timeout', type=float, default=0, help='with --wait: give up after this many seconds')

    stop = sub.add_parser('stop', help='cancel running and queued programs, then slow down to a stop')
    stop.add_argument('--after-step', action='store_true', help='let the current step of the program finish first')
    sub.add_parser('estop', help='emergency stop')
    status = sub.add_parser('status', help='show what the track is doing')
    status.add_argument('--json', action='store_true', help='print the raw JSON state')
    sub.add_parser('scripts', help='list scripts on the Pi')
    sub.add_parser('unlock', help='re-enable starting scripts and programs (locked after a sensor timeout)')
    lock = sub.add_parser('lock', help='refuse starting scripts and programs until unlocked')
    lock.add_argument('--reason', default='locked by hand', help='shown on the dashboard')

    args = parser.parse_args(argv)
    client = Client(args.url, args.token)
    try:
        if args.command == 'run':
            if args.name:
                res = client.post('/api/scripts/%s/run' % urllib.parse.quote(args.name, safe=''))
                label = args.name
            else:
                text = args.file.read() if args.file else args.text.replace(';', '\n')
                payload = {'script': text}
                if args.file and args.file.name != '<stdin>':
                    payload['name'] = os.path.splitext(os.path.basename(args.file.name))[0]
                res = client.post('/api/script', payload)
                label = args.file.name if args.file else 'script'
            job = res.get('job')
            print('Queued %s (job %s)' % (label, job))
            if args.wait and job:
                ok = wait_for(client, job, args.timeout)
                print('Finished: %s' % ('ok' if ok else 'FAILED (see the dashboard log)'))
                return 0 if ok else 1
        elif args.command == 'stop':
            client.post('/api/stop', {'after_step': args.after_step})
            print('Stopping after the current step' if args.after_step else 'Stopping')
        elif args.command == 'estop':
            client.post('/api/estop')
            print('Emergency stop sent')
        elif args.command == 'status':
            state = client.get('/api/state')
            if args.json:
                print(json.dumps(state, indent=2))
            else:
                print_status(state)
        elif args.command == 'scripts':
            for name in client.get('/api/scripts').get('scripts', []):
                print(name)
        elif args.command == 'unlock':
            client.post('/api/remote-starts', {'enabled': True, 'source': 'CLI'})
            print('Remote starts enabled')
        elif args.command == 'lock':
            res = client.post('/api/remote-starts', {'enabled': False, 'source': 'CLI', 'reason': args.reason})
            print(lock_text(res.get('lock') or {}))
    except ApiError as exc:
        print('Error: %s' % exc, file=sys.stderr)
        return exc.code
    return 0


if __name__ == '__main__':
    sys.exit(main())
