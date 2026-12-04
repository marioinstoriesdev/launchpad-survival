#!/usr/bin/env python3
'''Forward collector: record every new Solana pool when it appears and re-check due pools.

Runs until stopped. Every poll is logged to the polls table; a poll that does not overlap with
earlier ones is flagged as a possible coverage gap. Never prints the API key.

Usage
  python3 scripts/02_collect_new_pools.py            run until stopped
  python3 scripts/02_collect_new_pools.py --once     one poll and a dry run of the re-check
  python3 scripts/02_collect_new_pools.py --db PATH  use another database file (tests)
'''
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cohort  # noqa: E402
import common  # noqa: E402


def option(name):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return None


def main():
    cfg = common.load_config()
    key = common.load_key(cfg)
    c = cfg['cohort']
    once = '--once' in sys.argv
    path = option('--db') or os.path.join(common.ROOT, c['db_path'])
    db = cohort.init_db(path)
    last_recheck = 0.0
    while True:
        started = time.time()
        try:
            result = cohort.poll_once(cfg, key, db)
            print('poll %(poll_id)s %(ts)s pages=%(pages)s fresh=%(fresh)s prior=%(prior_seen)s overlap=%(overlap)s status=%(status)s' % result, flush=True)
        except Exception as error:
            print('poll error', type(error).__name__, str(error)[:120], flush=True)
        if once or time.time() - last_recheck >= c['recheck_interval_min'] * 60:
            try:
                summary = cohort.recheck_due(cfg, key, db, dry_run=once)
                print('recheck', summary, flush=True)
            except Exception as error:
                print('recheck error', type(error).__name__, str(error)[:120], flush=True)
            last_recheck = time.time()
        if once:
            break
        time.sleep(max(1.0, c['poll_interval_s'] - (time.time() - started)))


if __name__ == '__main__':
    main()
