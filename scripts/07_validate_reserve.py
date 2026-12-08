#!/usr/bin/env python3
'''Reserve validation (Amendment A2, read-only): compare the reserve CoinGecko reports for a sample of pools with the
balances read from the chain.

pump-fun: the pool address is the bonding curve account; real and virtual SOL reserves are read from its data and
the reported reserve is expressed as a ratio of the virtual reserve.
pumpswap (Amendment A3): the mints are read first to find the wrapped SOL side (either side can hold it on chain), both
vaults are read and the reported reserve is compared with the two-sided value (token amount x token price + SOL amount
x SOL price).
Pools with an unexpected orientation or layout, RPC errors and ratios outside the configured range are flagged
and counted, never dropped silently.

All settings come from config.yaml (validation block). Nothing is written to cohort.db.

Usage
  python3 scripts/07_validate_reserve.py
'''

import datetime
import json
import os
import sqlite3
import struct
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

B58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'


def b58encode(raw):
    number = int.from_bytes(raw, 'big')
    out = ''
    while number > 0:
        number, rem = divmod(number, 58)
        out = B58[rem] + out
    pad = len(raw) - len(raw.lstrip(b'\0'))
    return '1' * pad + out


ERRORS = {'rpc': 0}


def rpc(val, method, params):
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
    request = urllib.request.Request(val['rpc_url'], data=body, headers={'Content-Type': 'application/json'})
    time.sleep(val['rpc_delay_s'])
    try:
        with urllib.request.urlopen(request, timeout=val['rpc_timeout_s']) as response:
            reply = json.loads(response.read().decode())
    except Exception as error:
        ERRORS['rpc'] += 1
        print('rpc error', method, type(error).__name__)
        return None
    if 'error' in reply:
        ERRORS['rpc'] += 1
        print('rpc error', method, str(reply['error'])[:120])
        return None
    return reply.get('result')


def account_bytes(val, address):
    result = rpc(val, 'getAccountInfo', [address, {'encoding': 'base64'}])
    value = (result or {}).get('value')
    if not value:
        return None
    import base64
    return base64.b64decode(value['data'][0])


def token_balance(val, vault):
    result = rpc(val, 'getTokenAccountBalance', [vault])
    return ((result or {}).get('value') or {}).get('uiAmount')


def median(values):
    values = sorted(v for v in values if v is not None)
    return values[len(values) // 2] if values else None


def main():
    cfg = common.load_config()
    key = common.load_key(cfg)
    val = cfg['validation']
    lo, hi = val['ratio_anomaly_range']
    vlo, vhi = val['pump_fun_virtual_sol_range']
    db = sqlite3.connect('file:' + os.path.join(common.ROOT, cfg['cohort']['db_path']) + '?mode=ro', uri=True, timeout=30)
    since = common.iso(common.now_utc() - datetime.timedelta(hours=val['max_age_hours']))
    sample = []
    for dex in val['launchpads']:
        rows = db.execute("select address, dex_id from pools where source = 'new_pools' and dex_id = ? "
                          'and first_seen_utc >= ? order by random() limit ?',
                          (dex, since, val['sample_per_launchpad'])).fetchall()
        sample.extend(rows)
    addresses = [a for a, _ in sample]
    dex_of = dict(sample)
    cg = {}
    for start in range(0, len(addresses), 50):
        batch = addresses[start:start + 50]
        path = cfg['cohort']['multi_path'].format(network=cfg['network'], addresses=','.join(batch))
        code, body = common.call(cfg, key, path, {})
        if code == 200:
            for item in body.get('data') or []:
                attrs = item.get('attributes') or {}
                cg[attrs.get('address')] = {
                    'reserve_usd': common.to_float(attrs.get('reserve_in_usd')),
                    'base_price_usd': common.to_float(attrs.get('base_token_price_usd')),
                    'quote_price_usd': common.to_float(attrs.get('quote_token_price_usd')),
                    'volume_h24': common.to_float((attrs.get('volume_usd') or {}).get('h24'))}
        else:
            print('coingecko pools/multi answered', code)
    results = []
    for address in addresses:
        dex = dex_of[address]
        entry = {'pool': address, 'dex': dex, 'coingecko': cg.get(address), 'flags': []}
        info = cg.get(address) or {}
        price, base_price, reported = info.get('quote_price_usd'), info.get('base_price_usd'), info.get('reserve_usd')
        data = account_bytes(val, address)
        if data is None:
            entry['flags'].append('account_unreadable')
        elif dex == 'pump-fun' and len(data) >= 40:
            virtual_sol, real_sol = struct.unpack_from('<Q', data, 16)[0] / 1e9, struct.unpack_from('<Q', data, 32)[0] / 1e9
            chain = {'virtual_sol': virtual_sol, 'real_sol': real_sol}
            if not vlo <= virtual_sol <= vhi:
                entry['flags'].append('virtual_sol_out_of_range')
            if price:
                chain['virtual_usd'] = round(virtual_sol * price, 2)
                chain['real_usd'] = round(real_sol * price, 2)
                if reported and chain['virtual_usd']:
                    chain['ratio_reported_to_virtual'] = round(reported / chain['virtual_usd'], 3)
            entry['chain'] = chain
        elif dex == 'pumpswap' and len(data) >= 203:
            base_mint, quote_mint = b58encode(data[43:75]), b58encode(data[75:107])
            base_amt = token_balance(val, b58encode(data[139:171]))
            quote_amt = token_balance(val, b58encode(data[171:203]))
            chain = {'quote_is_wsol': quote_mint == val['wsol_mint'], 'base_is_wsol': base_mint == val['wsol_mint'],
                     'base_amount': base_amt, 'quote_amount': quote_amt}
            if not (chain['base_is_wsol'] or chain['quote_is_wsol']):
                entry['flags'].append('no_wsol_side')
            elif None not in (base_amt, quote_amt, price, base_price):
                # The index lists the token as base and SOL as quote; on chain either side can hold wrapped SOL.
                sol_amt, tok_amt = (base_amt, quote_amt) if chain['base_is_wsol'] else (quote_amt, base_amt)
                chain['two_sided_usd'] = round(tok_amt * base_price + sol_amt * price, 2)
                if reported and chain['two_sided_usd']:
                    chain['ratio_reported_to_chain'] = round(reported / chain['two_sided_usd'], 3)
            entry['chain'] = chain
        else:
            entry['flags'].append('unexpected_layout')
        ratio = (entry.get('chain') or {}).get('ratio_reported_to_chain') or (entry.get('chain') or {}).get('ratio_reported_to_virtual')
        if ratio is not None and not lo <= ratio <= hi:
            entry['flags'].append('ratio_out_of_range')
        results.append(entry)
    summary = {}
    for dex in val['launchpads']:
        rows = [r for r in results if r['dex'] == dex]
        ratios = [(r.get('chain') or {}).get('ratio_reported_to_chain') or (r.get('chain') or {}).get('ratio_reported_to_virtual')
                  for r in rows]
        ratios = [x for x in ratios if x is not None]
        flags = {}
        for r in rows:
            for f in r['flags']:
                flags[f] = flags.get(f, 0) + 1
        summary[dex] = {'sampled': len(rows), 'with_ratio': len(ratios), 'median_ratio': median(ratios),
                        'wsol_as_chain_base': sum(1 for r in rows if (r.get('chain') or {}).get('base_is_wsol')),
                        'ratio_min': min(ratios) if ratios else None, 'ratio_max': max(ratios) if ratios else None,
                        'flags': flags}
    out_dir = os.path.join(common.ROOT, cfg['analysis']['out_dir'])
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, val['out_file']), 'w') as handle:
        json.dump({'generated_utc': common.iso(common.now_utc()), 'rpc_errors': ERRORS['rpc'], 'summary': summary,
                   'results': results}, handle, indent=2)
    print('rpc errors', ERRORS['rpc'])
    for dex, s in summary.items():
        print(dex, json.dumps(s))
        for r in [r for r in results if r['dex'] == dex][:val['print_rows']]:
            print('  cg_reserve', (r['coingecko'] or {}).get('reserve_usd'), 'chain', r.get('chain'), r['flags'])


if __name__ == '__main__':
    main()
