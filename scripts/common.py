'''Shared helpers: config, API key, HTTP calls with retry, time parsing.

No secrets are stored here. The API key is read from the environment or from .env and is
never printed or logged.
'''
import datetime
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config():
    with open(os.path.join(ROOT, 'config.yaml')) as handle:
        return yaml.safe_load(handle)


def load_key(cfg):
    name = cfg['api']['key_env_var']
    value = os.environ.get(name)
    if not value:
        path = os.path.join(ROOT, '.env')
        if os.path.exists(path):
            with open(path) as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith(name + '='):
                        value = line.split('=', 1)[1].strip().strip(chr(34) + chr(39))
    if not value:
        raise SystemExit('Missing API key: set ' + name + ' in .env')
    return value


def call(cfg, key, path, params):
    api = cfg['api']
    url = api['base_url'] + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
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


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_ts(text):
    return datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
