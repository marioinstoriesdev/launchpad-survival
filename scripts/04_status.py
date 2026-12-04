#!/usr/bin/env python3
'''Read-only status of the forward collector: volume, coverage gaps, capture lag and checks.

Usage
  python3 scripts/04_status.py [--db PATH]
'''
import datetime
import os
import sqlite3
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402


def option(name):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return None


def main():
    cfg = common.load_config()
    path = option('--db') or os.path.join(common.ROOT, cfg['cohort']['db_path'])
    if not os.path.exists(path):
        sys.exit('No database yet: ' + path)
    db = sqlite3.connect('file:' + path + '?mode=ro', uri=True, timeout=30)
    now = common.now_utc()
    hour_ago = common.iso(now - datetime.timedelta(hours=1))
    print('now', common.iso(now))
    for source, count in db.execute('select source, count(*) from pools group by source'):
        print('pools', source, count)
    print('pools first seen in the last hour', db.execute(
        'select count(*) from pools where source = ? and first_seen_utc >= ?', ('new_pools', hour_ago)).fetchone()[0])
    total, ok, failed, gaps, first, last = db.execute(
        'select count(*), sum(status = ?), sum(status != ?), '
        'sum(overlap = 0 and status = ?), min(ts_utc), max(ts_utc) from polls', ('ok', 'ok', 'ok')).fetchone()
    print('polls', total, 'ok', ok, 'failed', failed, 'possible_gaps', gaps, 'first', first, 'last', last)
    lags = []
    for seen, created in db.execute(
            'select first_seen_utc, created_at from pools where source = ? and created_at is not null '
            'order by rowid desc limit 20000', ('new_pools',)):
        delta = (common.parse_ts(seen) - common.parse_ts(created)).total_seconds() / 60.0
        lags.append(delta)
    if lags:
        lags.sort()
        print('capture lag minutes: median %.1f p90 %.1f max %.1f (limit %s)' % (
            statistics.median(lags), lags[int(0.9 * (len(lags) - 1))], lags[-1], cfg['study']['max_capture_lag_min']))
    print('top launchpads (new_pools cohort)')
    for dex, count in db.execute(
            'select coalesce(dex_id, ?), count(*) from pools where source = ? group by 1 order by 2 desc limit 8',
            ('unknown', 'new_pools')):
        print('  ', dex, count)
    for days, checked, present in db.execute(
            'select checkpoint_days, count(*), sum(present) from checks group by 1 order by 1'):
        print('checks day', days, 'n', checked, 'listed_share_pct', round(100.0 * present / checked, 1))


    # Amendment A1: the token is the unit.
    distinct, unmapped = db.execute(
        'select count(distinct base_token), sum(base_token is null) from pools where source = ?', ('new_pools',)).fetchone()
    print('tokens (new_pools cohort)', distinct, 'pools without base_token', unmapped or 0)
    print('top launchpads by token (dex of the earliest pool of the token)')
    for dex, count in db.execute(
            'select coalesce(dex_id, ?), count(*) from (select base_token, dex_id, min(created_at) from pools '
            'where source = ? and base_token is not null group by base_token) group by 1 order by 2 desc limit 8',
            ('unknown', 'new_pools')):
        print('  ', dex, count)
    for days, checked, present in db.execute(
            'select checkpoint_days, count(*), sum(present) from token_checks '
            'where base_token in (select base_token from pools where source = ?) group by 1 order by 1', ('new_pools',)):
        print('token checks day', days, 'n', checked, 'listed_share_pct', round(100.0 * present / checked, 1))

if __name__ == '__main__':
    main()
