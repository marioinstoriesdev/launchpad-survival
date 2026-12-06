#!/usr/bin/env python3
'''Reserve validation (Amendment A2, read-only): compare the reserve CoinGecko reports for a sample of pools with the
balances read from the chain.

pump-fun: the pool address is the bonding curve account; real and virtual SOL reserves are read from its data.
pumpswap: the quote vault of the pool account is read and its SOL balance is compared.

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


def rpc(url, method, params, delay):
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
    request = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
    time.sleep(delay)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode()).get('result')
    except Exception:
        return None


def account_bytes(url, address, delay):
    result = rpc(url, 'getAccountInfo', [address, {'encoding': 'base64'}], delay)
    value = (result or {}).get('value')
    if not value:
        return None
    import base64
    return base64.b64decode(value['data'][0])


def main():
    cfg = common.load_config()
    key = common.load_key(cfg)
    val = cfg['validation']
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
                    'quote_price_usd': common.to_float(attrs.get('quote_token_price_usd')),
                    'volume_h24': common.to_float((attrs.get('volume_usd') or {}).get('h24'))}
    results = []
    for address in addresses:
        dex = dex_of[address]
        entry = {'pool': address, 'dex': dex, 'coingecko': cg.get(address)}
        data = account_bytes(val['rpc_url'], address, val['rpc_delay_s'])
        price = (cg.get(address) or {}).get('quote_price_usd')
        if data and dex == 'pump-fun' and len(data) >= 40:
            virtual_sol, real_sol = struct.unpack_from('<QQ', data, 16)[0], struct.unpack_from('<Q', data, 32)[0]
            entry['chain'] = {'virtual_sol': virtual_sol / 1e9, 'real_sol': real_sol / 1e9}
            if price:
                entry['chain']['virtual_usd'] = round(virtual_sol / 1e9 * price, 2)
                entry['chain']['real_usd'] = round(real_sol / 1e9 * price, 2)
        elif data and dex == 'pumpswap' and len(data) >= 203:
            vault = b58encode(data[171:203])
            bal = rpc(val['rpc_url'], 'getTokenAccountBalance', [vault], val['rpc_delay_s'])
            ui = ((bal or {}).get('value') or {}).get('uiAmount')
            entry['chain'] = {'quote_vault_sol': ui}
            if ui is not None and price:
                entry['chain']['quote_usd'] = round(ui * price, 2)
        results.append(entry)
    out_dir = os.path.join(common.ROOT, cfg['analysis']['out_dir'])
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, val['out_file']), 'w') as handle:
        json.dump({'generated_utc': common.iso(common.now_utc()), 'results': results}, handle, indent=2)
    for dex in val['launchpads']:
        rows = [r for r in results if r['dex'] == dex and r.get('coingecko') and r.get('chain')]
        print(dex, 'checked', len(rows), 'of', sum(1 for r in results if r['dex'] == dex))
        for r in rows[:val['print_rows']]:
            print('  cg_reserve', r['coingecko']['reserve_usd'], 'chain', r['chain'])


if __name__ == '__main__':
    main()
