#!/usr/bin/env python3
'''Amendments A1, A2 and A3 analysis: alive and active share per launchpad, with the token as the unit.

Read-only on cohort.db, or reads the published snapshot instead (--snapshot), so the analysis can be
rebuilt without an API key. All rules come from config.yaml (study, study_a1, study_a2, study_a3, analysis).

Per checkpoint it reports, for each launchpad group (fixed once from the whole cohort, A3):
  - primary (A1): alive share over all validly checked tokens (a token not returned counts as not alive)
  - secondary (A1): alive share among tokens still returned by the API
  - active (A2): share with 24 hour volume at or above each configured level
  - for every share a Wilson interval (naive) and a cluster bootstrap interval by launch hour (A3)
Graduation venues are reported in a separate block (A3). Tokens first seen later than
study.max_capture_lag_min after creation are excluded (A3, the registered cohort rule).
A check is valid only if it was made within max_check_delay_hours after the checkpoint.

Usage  python3 scripts/06_analyze_tokens.py [--db PATH | --snapshot FILE] [--out DIR]
'''
import csv
import datetime
import gzip
import json
import math
import os
import random
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def option(name):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return None


def wilson(k, n, z):
    if n == 0:
        return (None, None)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(centre - half, 4), round(centre + half, 4))


def cluster_bootstrap(flags, hours, a3, salt):
    '''Percentile interval of a share, resampling launch hours with replacement.'''
    clusters = {}
    for flag, hour in zip(flags, hours):
        cell = clusters.setdefault(hour, [0, 0])
        cell[0] += flag
        cell[1] += 1
    cells = list(clusters.values())
    if len(cells) < 2:
        return (None, None, len(cells))
    rng = random.Random('%s|%s' % (a3['bootstrap_seed'], salt))
    reps = a3['bootstrap_replicates']
    values = []
    for _ in range(reps):
        k = n = 0
        for _ in range(len(cells)):
            ck, cn = cells[rng.randrange(len(cells))]
            k += ck
            n += cn
        values.append(k / n if n else 0.0)
    values.sort()
    tail = (1 - a3['bootstrap_level']) / 2
    low = values[int(math.floor(tail * (reps - 1)))]
    high = values[int(math.ceil((1 - tail) * (reps - 1)))]
    return (round(low, 4), round(high, 4), len(cells))


def share(flags, hours, z, a3, salt):
    n = len(flags)
    k = sum(flags)
    if n == 0:
        return {'k': 0, 'n': 0, 'share': None, 'ci_low': None, 'ci_high': None,
                'boot_low': None, 'boot_high': None, 'clusters': 0}
    low, high = wilson(k, n, z)
    boot_low, boot_high, clusters = cluster_bootstrap(flags, hours, a3, salt)
    if k in (0, n):
        # A bootstrap of a share of 0 or 1 collapses to a point; the Wilson bound is the honest interval there.
        boot_low, boot_high = low, high
    return {'k': k, 'n': n, 'share': round(k / n, 4), 'ci_low': low, 'ci_high': high,
            'boot_low': boot_low, 'boot_high': boot_high, 'clusters': clusters}


SNAP_FIELDS = ['token', 'dex_id', 'created_at', 'first_seen_utc', 'checkpoint_days', 'ts_utc', 'present',
               'total_reserve_usd', 'volume_h24']


def load_db(path):
    db = sqlite3.connect('file:' + path + '?mode=ro', uri=True, timeout=30)
    tokens = {}
    rows = db.execute(
        'select base_token, dex_id, created_at, first_seen_utc from pools '
        "where source = 'new_pools' and base_token is not null and created_at is not null "
        'order by base_token, created_at, first_seen_utc')
    for token, dex, created, seen in rows:
        if token not in tokens:
            tokens[token] = (dex or 'unknown', created, seen)
    unmapped = db.execute("select count(*) from pools where source = 'new_pools' and base_token is null").fetchone()[0]
    checks = [tuple(r) for r in db.execute(
        'select base_token, checkpoint_days, ts_utc, present, total_reserve_usd, volume_h24 from token_checks')]
    return tokens, checks, unmapped


def to_num(value):
    return None if value in ('', None) else float(value)


def load_snapshot(path):
    tokens, checks = {}, []
    with gzip.open(path, 'rt', newline='') as handle:
        for row in csv.DictReader(handle):
            tokens.setdefault(row['token'], (row['dex_id'], row['created_at'], row['first_seen_utc']))
            if row['checkpoint_days']:
                checks.append((row['token'], int(row['checkpoint_days']), row['ts_utc'], int(row['present']),
                               to_num(row['total_reserve_usd']), to_num(row['volume_h24'])))
    return tokens, checks, None


def write_snapshot(path, tokens, checks):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    seen = set()
    with gzip.open(path + '.tmp', 'wt', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(SNAP_FIELDS)
        for token, days, ts, present, reserve, volume in sorted(checks, key=lambda r: (r[0], r[1])):
            if token not in tokens:
                continue
            dex, created, first_seen = tokens[token]
            seen.add(token)
            writer.writerow([token, dex, created, first_seen, days, ts, int(bool(present)),
                             '' if reserve is None else reserve, '' if volume is None else volume])
        for token, (dex, created, first_seen) in sorted(tokens.items()):
            if token not in seen:
                writer.writerow([token, dex, created, first_seen, '', '', '', '', ''])
    os.replace(path + '.tmp', path)


def main():
    cfg = common.load_config()
    study, a2, a3 = cfg['study'], cfg['study_a2'], cfg['study_a3']
    z = cfg['analysis']['ci_z']
    out_dir = option('--out') or os.path.join(common.ROOT, cfg['analysis']['out_dir'])
    snap = option('--snapshot')
    if snap:
        tokens, checks, unmapped = load_snapshot(snap)
    else:
        tokens, checks, unmapped = load_db(option('--db') or os.path.join(common.ROOT, cfg['cohort']['db_path']))

    lag_limit = study['max_capture_lag_min']
    venues = set(a3['graduation_venues'])
    cohort, late_capture = {}, 0
    for token, (dex, created, seen) in tokens.items():
        try:
            lag_min = (common.parse_ts(seen) - common.parse_ts(created)).total_seconds() / 60.0
        except Exception:
            lag_min = None
        if lag_min is None or lag_min > lag_limit:
            late_capture += 1
            continue
        created_ts = common.parse_ts(created)
        cohort[token] = (dex, created_ts, created_ts.strftime('%Y-%m-%dT%H'))

    counts = {}
    for dex, _, _ in cohort.values():
        if dex not in venues:
            counts[dex] = counts.get(dex, 0) + 1

    def group_of(dex):
        if dex in venues:
            return 'venue', dex
        return 'launchpad', dex if counts.get(dex, 0) >= study['min_pools_per_launchpad'] else study['other_group_label']

    thresholds = [study['alive_reserve_usd']] + list(study['sensitivity_reserve_usd'])
    result = {'unit': 'token', 'tokens_seen': len(tokens), 'tokens_in_cohort': len(cohort),
              'excluded_late_capture': late_capture, 'max_capture_lag_min': lag_limit,
              'pools_without_base_token': unmapped, 'alive_reserve_usd': study['alive_reserve_usd'],
              'sensitivity_usd': study['sensitivity_reserve_usd'], 'min_tokens_per_launchpad': study['min_pools_per_launchpad'],
              'active_volume_usd': a2['active_volume_usd'], 'graduation_venues': sorted(venues),
              'interval': {'naive': 'wilson', 'primary': 'cluster bootstrap by launch hour',
                           'replicates': a3['bootstrap_replicates'], 'level': a3['bootstrap_level']},
              'checkpoints': {}}
    rows_csv = []
    limit_h = study['max_check_delay_hours']

    for days in study['checkpoints_days']:
        buckets, valid, late = {}, 0, 0
        for token, cp, ts, present, reserve, volume in checks:
            if cp != days or token not in cohort:
                continue
            dex, created_ts, hour = cohort[token]
            delay_h = (common.parse_ts(ts) - (created_ts + datetime.timedelta(days=days))).total_seconds() / 3600.0
            if delay_h < 0 or delay_h > limit_h:
                late += 1
                continue
            valid += 1
            buckets.setdefault(group_of(dex), []).append((bool(present), reserve, volume, hour))
        block = {'valid_checks': valid, 'excluded_late_or_early': late, 'launchpads': {}, 'venues': {}}
        for (kind, name), items in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
            n = len(items)
            hours = [h for _, _, _, h in items]
            listed = [(r, h) for p, r, v, h in items if p]
            salt = '%s|%s|%s' % (days, kind, name)
            entry = {'tokens': n, 'listed': len(listed), 'primary': {}, 'secondary_listed': {}, 'active': {}}
            for usd in thresholds:
                entry['primary'][str(usd)] = share([int(p and r is not None and r >= usd) for p, r, v, h in items],
                                                   hours, z, a3, salt + '|p|%s' % usd)
                entry['secondary_listed'][str(usd)] = share([int(r is not None and r >= usd) for r, h in listed],
                                                            [h for r, h in listed], z, a3, salt + '|s|%s' % usd)
            for vol_usd in a2['active_volume_usd']:
                entry['active'][str(vol_usd)] = share([int(p and v is not None and v >= vol_usd) for p, r, v, h in items],
                                                      hours, z, a3, salt + '|a|%s' % vol_usd)
            reserves = sorted(r for p, r, v, h in items if p and r is not None)
            entry['reserve_diagnostic'] = {
                'median_reserve_usd': round(reserves[len(reserves) // 2], 2) if reserves else None,
                'share_zero_or_missing': round(sum(1 for p, r, v, h in items if not p or not r) / n, 4)}
            block['launchpads' if kind == 'launchpad' else 'venues'][name] = entry
            prim = entry['primary'][str(study['alive_reserve_usd'])]
            act = entry['active'][str(a2['active_volume_usd'][0])]
            rows_csv.append([days, kind, name, n, len(listed), prim['k'], prim['share'], prim['boot_low'], prim['boot_high'],
                             act['k'], act['share'], act['ci_low'], act['ci_high'], act['boot_low'], act['boot_high']])
        result['checkpoints'][str(days)] = block

    os.makedirs(out_dir, exist_ok=True)
    stem = cfg['analysis']['file_stem']
    with open(os.path.join(out_dir, stem + '.json'), 'w') as handle:
        json.dump(result, handle, indent=2)
    with open(os.path.join(out_dir, stem + '.csv'), 'w', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['checkpoint_days', 'group_kind', 'group', 'tokens', 'listed', 'alive', 'alive_share',
                         'alive_boot_low', 'alive_boot_high', 'active', 'active_share', 'active_wilson_low',
                         'active_wilson_high', 'active_boot_low', 'active_boot_high'])
        writer.writerows(rows_csv)
    if '--write-snapshot' in sys.argv and not snap:
        path = os.path.join(common.ROOT, cfg['snapshot']['path'])
        write_snapshot(path, tokens, checks)
        print('snapshot written', path)
    print('tokens seen', len(tokens), 'in cohort', len(cohort), 'excluded late capture', late_capture)
    for days, block in result['checkpoints'].items():
        print('checkpoint', days, 'valid checks', block['valid_checks'], 'excluded', block['excluded_late_or_early'],
              'launchpad groups', len(block['launchpads']), 'venues', len(block['venues']))


if __name__ == '__main__':
    main()
