#!/usr/bin/env python3
"""Exercise partition counts, Compose logging, and STOP/START on disposable tables.

Requires the provisioned Grafana and the bundled local-only test_admin user.
Creates a unique monitoring_smoke_* database and drops it in finally.
No SYSTEM command is run against pre-existing tables.
"""
import json
import math
import os
import subprocess
import time
import uuid

import check_grafana_dashboard as grafana


CONTAINER = os.getenv('CLICKHOUSE_TEST_CONTAINER', 'clickhouse-test')
ADMIN = os.getenv('CLICKHOUSE_ADMIN_USER', 'test_admin')
ADMIN_PASSWORD = os.getenv('CLICKHOUSE_ADMIN_PASSWORD', 'test_admin_only')
MONITOR = os.getenv('CLICKHOUSE_TEST_USER', 'grafana_monitor')
MONITOR_PASSWORD = os.getenv('CLICKHOUSE_TEST_PASSWORD', 'monitor_test_password')
DATABASE = 'monitoring_smoke_' + uuid.uuid4().hex[:10]
REQUIRED_LOGS = {
    'query_log', 'query_thread_log', 'query_views_log', 'part_log', 'metric_log',
    'asynchronous_metric_log', 'asynchronous_insert_log', 'background_schedule_pool_log',
    'error_log', 'text_log',
}


def execute(sql, admin=True, rows=False):
    command = ['docker', 'exec', CONTAINER, 'clickhouse-client', '--user', ADMIN if admin else MONITOR,
               '--password', ADMIN_PASSWORD if admin else MONITOR_PASSWORD, '--query',
               sql + (' FORMAT JSONEachRow' if rows else '')]
    result = subprocess.run(command, check=True, text=True, capture_output=True, timeout=60)
    return [json.loads(line) for line in result.stdout.splitlines()] if rows else result.stdout


def panel_rows(panel_id, dashboard, table_filter='.*'):
    panel = next(p for p in grafana.panels(dashboard['panels']) if p['id'] == panel_id)
    target = dict(panel['targets'][0])
    sql = target['rawSql']
    for name, value in {'cluster': os.getenv('CLICKHOUSE_CLUSTER', 'test-cluster'),
                        'database_filter': '^' + DATABASE + '$', 'table_filter': table_filter}.items():
        sql = sql.replace('${' + name + ':sqlstring}', "'" + value.replace("'", "\\'") + "'")
    target.update(rawSql=sql, datasource={'type': 'grafana-clickhouse-datasource', 'uid': 'clickhouse'},
                  intervalMs=60000, maxDataPoints=1000)
    now = int(time.time() * 1000)
    response = grafana.request('/api/ds/query', {'from': str(now - 3600000), 'to': str(now), 'queries': [target]})
    if response.get('message') or not response.get('results'):
        raise RuntimeError(response)
    rows = []
    for result in response['results'].values():
        if result.get('error'):
            raise RuntimeError(result['error'])
        for frame in result.get('frames', []):
            fields = [field['name'] for field in frame['schema']['fields']]
            rows.extend(dict(zip(fields, row)) for row in zip(*frame.get('data', {}).get('values', [])))
    return rows


def check_select_history(dashboard):
    for threshold in (0, 1, 2):
        execute(f'SELECT sum(id) FROM {DATABASE}.events WHERE id > {threshold}')
    try:
        execute(f'SELECT throwIf(id > 0) FROM {DATABASE}.events')
    except subprocess.CalledProcessError as error:
        assert 'FUNCTION_THROW_IF_VALUE_IS_NON_ZERO' in error.stderr, error.stderr
    else:
        raise AssertionError('Expected test SELECT to fail')
    execute('SYSTEM FLUSH LOGS')
    rate = panel_rows(98, dashboard, table_filter='^events$')
    assert math.isclose(sum(row['selects_per_second'] for row in rate), 4 / 60), rate
    assert any(row['error_percent'] > 0 for row in rate), rate
    latency = panel_rows(99, dashboard, table_filter='^events$')
    assert latency and all(0 <= row['p50_ms'] <= row['p95_ms'] <= row['p99_ms'] for row in latency), latency
    patterns = panel_rows(100, dashboard, table_filter='^events$')
    assert len(patterns) == 1 and patterns[0]['executions'] == 3, patterns
    print('OK: Grafana returns real SELECT throughput, errors, latency and query patterns')


def main():
    dashboard = grafana.provisioned_dashboard()
    try:
        execute(f'CREATE DATABASE {DATABASE}')
        execute(f'CREATE TABLE {DATABASE}.events (id UInt64) ENGINE=MergeTree PARTITION BY id % 2 ORDER BY id')
        execute(f'CREATE TABLE {DATABASE}.view_target (id UInt64) ENGINE=MergeTree ORDER BY id')
        execute(f'CREATE MATERIALIZED VIEW {DATABASE}.view TO {DATABASE}.view_target AS SELECT id FROM {DATABASE}.events')
        execute(f'INSERT INTO {DATABASE}.events VALUES (1), (3), (4)')
        execute(f'INSERT INTO {DATABASE}.events SETTINGS async_insert=1, wait_for_async_insert=1 VALUES (2), (5)')
        parts = panel_rows(97, dashboard, table_filter='^events$')
        assert len({row['part_name'] for row in parts}) == len(parts), parts
        assert all(row['bytes_on_disk'] > 0 and row['disk_name'] for row in parts), parts
        assert {partition: sum(row['rows'] for row in parts if row['active'] and row['partition'] == partition)
                for partition in ('0', '1')} == {'0': 2, '1': 3}, parts
        print('OK: Grafana returns individual parts totaling 2 and 3 active rows in the two partitions')
        check_select_history(dashboard)
        execute(f"CREATE TABLE {DATABASE}.distributed AS {DATABASE}.events ENGINE=Distributed('test-cluster', '{DATABASE}', 'events', rand())")
        execute(f'SYSTEM STOP DISTRIBUTED SENDS {DATABASE}.distributed')
        execute(f'INSERT INTO {DATABASE}.distributed SETTINGS distributed_foreground_insert=0, prefer_localhost_replica=0 VALUES (3)')
        stopped = panel_rows(91, dashboard)
        assert any(row['is_blocked'] and row['data_files'] > 0 for row in stopped), stopped
        # On a fresh volume the alert's log tables may not exist until the first flush.
        execute('SYSTEM FLUSH LOGS')
        findings = panel_rows(78, dashboard)
        assert any(row['check_name'] == 'distributed_queue' and row['database'] == DATABASE for row in findings), findings
        print('OK: stopped Distributed sends have a blocked queue and an attention finding')

        execute(f'SYSTEM START DISTRIBUTED SENDS {DATABASE}.distributed')
        resumed = panel_rows(91, dashboard)
        assert resumed and all(not row['is_blocked'] for row in resumed), resumed
        # This stand deliberately uses a read-only remote-cluster account.
        # We test the lock state, not delivery into the remote target table.
        execute(f'SYSTEM STOP MERGES {DATABASE}.events')
        execute(f'SYSTEM START MERGES {DATABASE}.events')
        execute('SYSTEM FLUSH LOGS')
        audit = [row for row in panel_rows(92, dashboard) if DATABASE in row['query']]
        for command in ('STOP DISTRIBUTED SENDS', 'START DISTRIBUTED SENDS', 'STOP MERGES', 'START MERGES'):
            assert any(command in row['query'] and row['type'] == 'QueryFinish' for row in audit), (command, audit)
        print('OK: START clears the block; successful STOP/START commands appear in Grafana audit')

        logs = execute("SELECT name, engine_full FROM system.tables WHERE database='system'", admin=False, rows=True)
        logs = {row['name']: row['engine_full'] for row in logs}
        assert REQUIRED_LOGS <= logs.keys(), REQUIRED_LOGS - logs.keys()
        assert all('TTL' in logs[name] and '7' in logs[name] for name in REQUIRED_LOGS), logs
        for name in ('query_thread_log', 'query_views_log', 'asynchronous_insert_log', 'part_log'):
            rows = execute(f"SELECT count() AS rows FROM system.{name} WHERE " +
                           (f"database = '{DATABASE}'" if name in ('asynchronous_insert_log', 'part_log')
                            else (f"view_name LIKE '%{DATABASE}%'" if name == 'query_views_log' else f"query LIKE '%{DATABASE}%'")),
                           admin=False, rows=True)
            assert rows[0]['rows'] > 0, name
        print('OK: all ten logs exist with TTL; thread/view/async/part events were collected')
        grants = execute('CHECK GRANT SYSTEM STOP DISTRIBUTED SENDS ON *.*', admin=False).strip()
        assert grants == '0', grants
        print('OK: datasource cannot run SYSTEM STOP DISTRIBUTED SENDS')
        return 0
    finally:
        execute(f'DROP DATABASE IF EXISTS {DATABASE} SYNC')
        print('Removed disposable database:', DATABASE)


if __name__ == '__main__':
    raise SystemExit(main())
