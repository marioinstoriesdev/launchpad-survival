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


def out_path(dash, key):
    '''Output path: the environment variable named in config wins, else the config value (relative to the repo).'''
    value = os.environ.get(dash.get(key + '_env_var') or '', '') or dash[key]
    return value if os.path.isabs(value) else os.path.join(common.ROOT, value)


def main():
    cfg = common.load_config()
    dash = cfg['dashboard']
    out_html, out_json = out_path(dash, 'out_html'), out_path(dash, 'out_json')
    analysis_path = os.path.join(common.ROOT, cfg['analysis']['out_dir'], cfg['analysis']['file_stem'] + '.json')
    with open(analysis_path) as handle:
        analysis = json.load(handle)
    db_path = os.path.join(common.ROOT, cfg['cohort']['db_path'])
    ok = failed = gaps = 0
    first = last = lag = None
    if os.path.exists(db_path):
        db = sqlite3.connect('file:' + db_path + '?mode=ro', uri=True, timeout=30)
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
    else:
        print('no cohort.db: collector statistics left empty (page built from the analysis only)')
    data = {
        'meta': {
            'generated_utc': common.iso(common.now_utc()),
            'first_poll_utc': first,
            'last_poll_utc': last,
            'polls_ok': ok or 0,
            'polls_failed': failed or 0,
            'possible_gaps': gaps or 0,
            'tokens_in_cohort': analysis.get('tokens_in_cohort'),
            'tokens_seen': analysis.get('tokens_seen'),
            'excluded_late_capture': analysis.get('excluded_late_capture'),
            'max_capture_lag_min': analysis.get('max_capture_lag_min'),
            'interval': analysis.get('interval'),
            'capture_lag_median_min': round(lag, 1) if lag is not None else None,
            'video_url': dash.get('video_url') or None},
        'alive_reserve_usd': analysis.get('alive_reserve_usd'),
        'active_volume_usd': analysis.get('active_volume_usd'),
        'min_tokens_per_launchpad': analysis.get('min_tokens_per_launchpad'),
        'checkpoints': analysis.get('checkpoints')}
    val_path = os.path.join(common.ROOT, cfg['analysis']['out_dir'], cfg['validation']['out_file'])
    if os.path.exists(val_path):
        with open(val_path) as handle:
            val = json.load(handle)
        data['validation'] = {'generated_utc': val.get('generated_utc'), 'rpc_errors': val.get('rpc_errors'),
                              'summary': val.get('summary')}
    blob = json.dumps(data, separators=(',', ':')).replace('</', '<\\/')
    with open(os.path.join(common.ROOT, dash['template'])) as handle:
        html = handle.read()
    if '/*DATA*/null' not in html:
        print('template placeholder missing')
        sys.exit(1)
    html = html.replace('/*DATA*/null', blob)
    for path in (out_html, out_json):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = out_html + '.tmp'
    with open(tmp, 'w') as handle:
        handle.write(html)
    os.replace(tmp, out_html)
    tmp = out_json + '.tmp'
    with open(tmp, 'w') as handle:
        json.dump(data, handle, indent=1)
    os.replace(tmp, out_json)
    print('dashboard written', out_html, len(html), 'bytes')


if __name__ == '__main__':
    main()
