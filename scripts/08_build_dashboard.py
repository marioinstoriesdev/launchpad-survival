#!/usr/bin/env python3
'''Build the public results page of the study from the analysis output (read-only on cohort.db).

Inputs: the JSON written by 06_analyze_tokens.py, the collector tables in cohort.db.
Outputs: the static HTML page and a JSON file with the same numbers (paths in config.yaml, block dashboard).
No key or credential is read or written here.

Usage
  python3 scripts/08_build_dashboard.py
'''

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def median(values):
    values = sorted(values)
    if not values:
        return None
    return values[len(values) // 2]


def main():
    cfg = common.load_config()
    dash = cfg['dashboard']
    analysis_path = os.path.join(common.ROOT, cfg['analysis']['out_dir'], cfg['analysis']['file_stem'] + '.json')
    with open(analysis_path) as handle:
        analysis = json.load(handle)
    db = sqlite3.connect('file:' + os.path.join(common.ROOT, cfg['cohort']['db_path']) + '?mode=ro', uri=True, timeout=30)
    total, ok, failed, gaps, first, last = db.execute(
        'select count(*), sum(status = ?), sum(status != ?), sum(overlap = 0 and status = ?), min(ts_utc), max(ts_utc) from polls',
        ('ok', 'ok', 'ok')).fetchone()
    lags = []
    for seen, created in db.execute("select first_seen_utc, created_at from pools where source = 'new_pools' "
                                    'and created_at is not null order by rowid desc limit ?', (dash['lag_sample'],)):
        try:
            lags.append((common.parse_ts(seen) - common.parse_ts(created)).total_seconds() / 60.0)
        except Exception:
            continue
    lag = median(lags)
    data = {
        'meta': {
            'generated_utc': common.iso(common.now_utc()),
            'first_poll_utc': first,
            'last_poll_utc': last,
            'polls_ok': ok or 0,
            'polls_failed': failed or 0,
            'possible_gaps': gaps or 0,
            'tokens_in_cohort': analysis.get('tokens_in_cohort'),
            'capture_lag_median_min': round(lag, 1) if lag is not None else None},
        'alive_reserve_usd': analysis.get('alive_reserve_usd'),
        'active_volume_usd': analysis.get('active_volume_usd'),
        'min_tokens_per_launchpad': analysis.get('min_tokens_per_launchpad'),
        'checkpoints': analysis.get('checkpoints')}
    blob = json.dumps(data, separators=(',', ':')).replace('</', '<\\/')
    with open(os.path.join(common.ROOT, dash['template'])) as handle:
        html = handle.read()
    if '/*DATA*/null' not in html:
        print('template placeholder missing')
        sys.exit(1)
    html = html.replace('/*DATA*/null', blob)
    tmp = dash['out_html'] + '.tmp'
    with open(tmp, 'w') as handle:
        handle.write(html)
    os.replace(tmp, dash['out_html'])
    tmp = dash['out_json'] + '.tmp'
    with open(tmp, 'w') as handle:
        json.dump(data, handle, indent=1)
    os.replace(tmp, dash['out_json'])
    print('dashboard written', dash['out_html'], len(html), 'bytes')


if __name__ == '__main__':
    main()
