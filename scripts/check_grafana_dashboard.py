#!/usr/bin/env python3
"""Execute provisioned dashboard targets through Grafana (stdlib only)."""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.getenv('GRAFANA_URL', 'http://localhost:3000').rstrip('/')
DEFAULT_UID = 'clickhouse-monitoring-26-8-to-26-11'
AUTH = base64.b64encode((os.getenv('GRAFANA_USER', 'admin') + ':' + os.getenv('GRAFANA_PASSWORD', 'admin')).encode()).decode()


def request(path, data=None):
    req = urllib.request.Request(BASE + path, data=None if data is None else json.dumps(data).encode(), headers={'Authorization': 'Basic ' + AUTH, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return json.load(error)


def panels(items):
    for panel in items:
        yield panel
        yield from panels(panel.get('panels', []))


def provisioned_dashboard():
    uid = os.getenv('GRAFANA_DASHBOARD_UID', DEFAULT_UID)
    response = request('/api/dashboards/uid/' + urllib.parse.quote(uid, safe=''))
    if 'dashboard' not in response:
        raise RuntimeError(f'Cannot load provisioned dashboard {uid}: {response}')
    return response['dashboard']


def main():
    dashboard = provisioned_dashboard()
    print(f"Checking {dashboard['title']} ({dashboard['uid']})", flush=True)
    now = int(time.time() * 1000)
    failures = 0
    total = 0
    for panel in panels(dashboard['panels']):
        for original in panel.get('targets', []):
            target = dict(original)
            sql = target['rawSql']
            for name, value in {'cluster': os.getenv('CLICKHOUSE_CLUSTER', 'test-cluster'), 'database_filter': '.*', 'table_filter': '.*'}.items():
                sql = sql.replace('${' + name + ':sqlstring}', "'" + value.replace("'", "\\'") + "'")
            target.update(rawSql=sql, datasource={'type': 'grafana-clickhouse-datasource', 'uid': 'clickhouse'}, intervalMs=60000, maxDataPoints=1000)
            result = request('/api/ds/query', {'from': str(now - 3600000), 'to': str(now), 'queries': [target]})
            errors = [r['error'] for r in result.get('results', {}).values() if r.get('error')]
            if result.get('message'):
                errors.append(result['message'])
            if not result.get('results') and not errors:
                errors.append('Missing query results')
            if os.getenv('REQUIRE_BLOCK_DEVICE_DATA') == '1' and panel['id'] in (38, 39, 40, 41) and not errors:
                has_rows = any(
                    values and len(values[0]) > 0
                    for query_result in result.get('results', {}).values()
                    for frame in query_result.get('frames', [])
                    for values in [frame.get('data', {}).get('values', [])]
                )
                if not has_rows:
                    errors.append('No block-device samples returned; check metric names/key schema and log collection')
            total += 1
            failures += bool(errors)
            print(f"{'FAIL' if errors else 'OK'} {panel['id']} {panel['title']}", flush=True)
            for error in errors:
                print(error, flush=True)
    print(f'{total - failures}/{total} targets passed')
    return bool(failures)


if __name__ == '__main__':
    sys.exit(main())
