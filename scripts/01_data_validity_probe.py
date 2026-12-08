#!/usr/bin/env python3
'''Probe 01: does the CoinGecko onchain index keep dead Solana pools?

Why it matters: the launchpad survival study compares pools by age. If pools that died
long ago are removed from the index, older cohorts look healthier than they were
(survivorship bias) and a retrospective study would be misleading.

All parameters and the decision rule come from config.yaml and were fixed before the
first run. The API key is read from the environment or from .env and is never printed.
Usage: python3 scripts/01_data_validity_probe.py [--dry-run]
'''
import collections
import datetime
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path):
    values = {}
    if os.path.exists(path):
        with open(path) as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    name, value = line.split('=', 1)
                    values[name.strip()] = value.strip().strip(chr(34) + chr(39))
    return values


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def call(cfg, key, path, params):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import common  # noqa: E402
    api = common.api_settings(cfg)
    url = api['base_url'] + path + '?' + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={api['header_name']: key, 'accept': 'application/json'})
    for attempt in range(api['max_retries'] + 1):
        try:
            with urllib.request.urlopen(request, timeout=api['timeout_s']) as response:
                return response.status, json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as error:
            retryable = error.code in (429, 500, 502, 503, 504)
            if retryable and attempt < api['max_retries']:
                time.sleep(api['backoff_base_s'] ** (attempt + 1))
                continue
            return error.code, {'error': error.read().decode('utf-8', 'replace')[:200]}
        except Exception as error:
            if attempt < api['max_retries']:
                time.sleep(api['backoff_base_s'] ** (attempt + 1))
                continue
            return 0, {'error': str(error)[:200]}


def sample_window(cfg, key, window):
    probe = cfg['probe_01']
    rows = {}
    pages_ok = 0
    last_status = None
    for page in range(1, probe['pages_per_window'] + 1):
        params = {
            'networks': cfg['network'],
            'sort': probe['sort'],
            'page': page,
            'pool_created_hour_min': window['hour_min'],
            'pool_created_hour_max': window['hour_max'],
        }
        status, body = call(cfg, key, '/onchain/pools/megafilter', params)
        last_status = status
        if status != 200:
            last_status = '%s %s' % (status, body.get('error', ''))
            break
        data = body.get('data') or []
        if not data:
            break
        pages_ok += 1
        for item in data:
            attrs = item.get('attributes') or {}
            dex = ((item.get('relationships') or {}).get('dex') or {}).get('data') or {}
            address = attrs.get('address')
            if address and address not in rows:
                rows[address] = {
                    'created': attrs.get('pool_created_at'),
                    'reserve': to_float(attrs.get('reserve_in_usd')),
                    'volume_h24': to_float((attrs.get('volume_usd') or {}).get('h24')),
                    'dex': dex.get('id'),
                }
        time.sleep(cfg['api']['delay_between_calls_s'])
    return rows, pages_ok, last_status


def summarize(rows, thresholds, pages_ok, last_status):
    values = list(rows.values())
    known = [row['reserve'] for row in values if row['reserve'] is not None]
    created = sorted(row['created'] for row in values if row['created'])
    summary = {
        'n_pools': len(values),
        'n_known_reserve': len(known),
        'pages_ok': pages_ok,
        'stopped_because': 'completed' if last_status is None or last_status == 200 else str(last_status),
        'null_reserve_share': ((len(values) - len(known)) / len(values)) if values else None,
        'median_reserve_usd': statistics.median(known) if known else None,
        'created_first': created[0] if created else None,
        'created_last': created[-1] if created else None,
        'top_dexes': collections.Counter(row['dex'] for row in values).most_common(8),
    }
    for threshold in thresholds:
        share = (sum(1 for x in known if x < threshold) / len(known)) if known else None
        summary['share_below_%d' % threshold] = share
    return summary


def decide(summaries, rule):
    ref = summaries.get(rule['reference_window'])
    test = summaries.get(rule['test_window'])
    field = 'share_below_%d' % rule['threshold_usd']
    if not ref or not test:
        return 'INCONCLUSIVE_SAMPLE', 'a required window has no data'
    if ref['n_known_reserve'] < rule['min_n'] or test['n_known_reserve'] < rule['min_n']:
        return 'INCONCLUSIVE_SAMPLE', 'fewer than %d pools with known reserve in a required window' % rule['min_n']
    share_ref = ref[field]
    share_test = test[field]
    if share_ref < rule['min_ref_share']:
        return 'INCONCLUSIVE_REFERENCE', 'reference window has too few dead pools (%.1f%%)' % (100 * share_ref)
    ratio = share_test / share_ref
    if ratio >= rule['min_ratio']:
        return 'RETAINED', 'dead-pool share in the test window is %.0f%% of the reference share' % (100 * ratio)
    return 'PRUNED', 'dead-pool share in the test window is only %.0f%% of the reference share' % (100 * ratio)


def pct(value):
    return 'n/a' if value is None else '%.1f%%' % (100 * value)


def main():
    with open(os.path.join(ROOT, 'config.yaml')) as handle:
        cfg = yaml.safe_load(handle)
    probe = cfg['probe_01']
    assert probe['decision']['threshold_usd'] in probe['reserve_thresholds_usd']
    calls = len(probe['windows']) * probe['pages_per_window']
    if '--dry-run' in sys.argv:
        print('windows:', [w['name'] for w in probe['windows']])
        print('max calls:', calls)
        print('decision rule:', probe['decision'])
        return
    env = load_env(os.path.join(ROOT, '.env'))
    key = os.environ.get(cfg['api']['key_env_var']) or env.get(cfg['api']['key_env_var'])
    if not key:
        sys.exit('Missing API key: set %s in .env' % cfg['api']['key_env_var'])
    summaries = {}
    raw = {}
    for window in probe['windows']:
        rows, pages_ok, last_status = sample_window(cfg, key, window)
        summaries[window['name']] = summarize(rows, probe['reserve_thresholds_usd'], pages_ok, last_status)
        raw[window['name']] = rows
        s = summaries[window['name']]
        print('%-8s pools=%-5d pages=%-3d null=%s <100=%s <1000=%s <10000=%s median=%s stop=%s' % (
            window['name'], s['n_pools'], s['pages_ok'], pct(s['null_reserve_share']),
            pct(s['share_below_100']), pct(s['share_below_1000']), pct(s['share_below_10000']),
            s['median_reserve_usd'], s['stopped_because']))
    verdict, reason = decide(summaries, probe['decision'])
    print('VERDICT:', verdict, '-', reason)
    result = {
        'run_utc': datetime.datetime.utcnow().replace(microsecond=0).isoformat() + 'Z',
        'network': cfg['network'],
        'decision_rule': probe['decision'],
        'windows': summaries,
        'verdict': verdict,
        'reason': reason,
    }
    out_dir = os.path.join(ROOT, probe['output_dir'])
    raw_dir = os.path.join(ROOT, probe['raw_dir'])
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(raw_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'probe_01_summary.json'), 'w') as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    with open(os.path.join(raw_dir, 'probe_01_raw.json'), 'w') as handle:
        json.dump(raw, handle)


if __name__ == '__main__':
    main()
