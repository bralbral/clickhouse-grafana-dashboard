#!/usr/bin/env python3
"""Print the dashboard's system-table schema from a running Compose test server as JSON.

Run smoke_test_monitoring.py first so the lazily created log tables exist.
Use CLICKHOUSE_TEST_CONTAINER, CLICKHOUSE_TEST_USER and CLICKHOUSE_TEST_PASSWORD
for non-default test containers or credentials.
"""
import json
import re

from check_grafana_dashboard import DEFAULT_UID, panels
from generate_grafana_dashboards import DASHBOARDS
from smoke_test_monitoring import execute


def main():
    dashboard = json.loads((DASHBOARDS / f'{DEFAULT_UID}.json').read_text(encoding='utf-8'))
    names = sorted({table for p in panels(dashboard['panels']) for t in p.get('targets', [])
                    for table in re.findall(r'\bsystem\.([a-z_]+)\b', t['rawSql'])}
                   | {'asynchronous_metrics'})
    names_sql = ', '.join(f"'{name}'" for name in names)
    limits = 'SETTINGS max_execution_time = 30, max_rows_to_read = 1000000'
    version, = execute(f'SELECT version() AS version LIMIT 1 {limits}', admin=False, rows=True)
    tables = execute(f"SELECT name, engine, partition_key, sorting_key FROM system.tables WHERE database = 'system' "
                     f'AND name IN ({names_sql}) ORDER BY name LIMIT 100 {limits}', admin=False, rows=True)
    columns = execute(f"SELECT table, name, type, compression_codec FROM system.columns WHERE database = 'system' "
                      f'AND table IN ({names_sql}) ORDER BY table, name LIMIT 10000 {limits}', admin=False, rows=True)
    missing = sorted(set(names) - {t['name'] for t in tables})
    print(json.dumps({**version, 'missing': missing, 'tables': tables, 'columns': columns}, indent=2))
    return bool(missing)


if __name__ == '__main__':
    raise SystemExit(main())
