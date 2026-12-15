import argparse
import os
import signal
import sys
from datetime import datetime, timezone
from threading import Event
from urllib.error import URLError

from watchdog import run


def main():
    parser = argparse.ArgumentParser(description='Periodically check and recover the Smol Cloud site.')
    parser.add_argument('--check-only', action='store_true', help='Never start the machine or web server.')
    parser.add_argument('--once', action='store_true', help='Run a single check and return its exit status.')
    args = parser.parse_args()
    for setting in ('SMOL_CLOUD_TOKEN', 'SMOL_SITE_URL'):
        if not os.environ.get(setting, '').strip():
            parser.error(f'Missing {setting}')
    try:
        interval = int(os.environ.get('CHECK_INTERVAL_SECONDS', '600'))
    except ValueError:
        parser.error('CHECK_INTERVAL_SECONDS must be a whole number')
    if interval < 60:
        parser.error('CHECK_INTERVAL_SECONDS must be at least 60')

    shutdown = Event()

    def stop(_signum, _frame):
        shutdown.set()

    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, stop)

    while not shutdown.is_set():
        print(f'{datetime.now(timezone.utc).isoformat(timespec="seconds")} Checking site', flush=True)
        exit_code = 0
        try:
            run(recover=not args.check_only)
        except SystemExit as error:
            exit_code = 1
            print(error.code, file=sys.stderr, flush=True)
        except (URLError, TimeoutError):
            exit_code = 1
            print('Network request failed or timed out.', file=sys.stderr, flush=True)
        if args.once:
            return exit_code
        delay = max(interval, 900) if exit_code else interval
        if exit_code:
            print(f'Check failed; next attempt in {delay} seconds.', flush=True)
        shutdown.wait(delay)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
