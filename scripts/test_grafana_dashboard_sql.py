#!/usr/bin/env python3
"""Optional SQL regression tests against synthetic data on a Docker ClickHouse.

CLICKHOUSE_TEST_CONTAINER=clickhouse-test python3 -m unittest discover -s scripts -p 'test_*.py'
No tables or log entries are created. Fixture subqueries replace remote sources.
"""
import json
import os
from pathlib import Path
import subprocess
import unittest

from check_grafana_dashboard import panels
from generate_grafana_dashboards import BLOCK_DEVICE_PANELS, LEGACY_UID, MERGE_STATES_UID


DASHBOARD = Path(__file__).resolve().parents[1] / 'grafana/dashboards/clickhouse-ingestion-performance.json'
CONTAINER = os.getenv('CLICKHOUSE_TEST_CONTAINER')
FIXTURES = {
    'replicas': """SELECT 'test' AS database, 'events' AS table, 'replica-1' AS replica_name,
        1 AS is_readonly, 0 AS is_session_expired, '' AS last_queue_update_exception, '' AS zookeeper_exception""",
    'mutations': """SELECT 'test' AS database, 'events' AS table, 'mutation-1' AS mutation_id,
        0 AS is_done, 'fixture mutation failure' AS latest_fail_reason""",
    'replication_queue': """SELECT 'test' AS database, 'events' AS table, 'part-1' AS new_part_name,
        now() - INTERVAL 10 MINUTE AS create_time, 2 AS num_tries,
        '' AS last_exception, 'fixture postponed' AS postpone_reason""",
    'parts': """SELECT 'test' AS database, 'events' AS table, 'partition-1' AS partition,
        1 AS active FROM numbers(1001)""",
    'disks': """SELECT 'disk-1' AS name, toUInt64(1000) AS total_space,
        toUInt64(100) AS free_space, toUInt64(100) AS unreserved_space, toUInt64(0) AS keep_free_space""",
    'asynchronous_insert_log': """SELECT 'test' AS database, 'events' AS table,
        'FlushError' AS status, now() AS event_time, 'fixture async failure' AS exception""",
    'distribution_queue': """SELECT 'test' AS database, 'events' AS table, '/queue/fixture' AS data_path,
        1 AS is_blocked, 1 AS data_files, 100 AS data_compressed_bytes,
        0 AS broken_data_files, '' AS last_exception""",
    'query_log': """SELECT now() AS event_time, 'ExceptionWhileProcessing' AS type,
        1 AS is_initial_query, 'Insert' AS query_kind, map('async_insert', '0') AS Settings,
        ['test'] AS databases, ['test.events'] AS tables, 241 AS exception_code,
        'fixture sync failure' AS exception""",
}


SELECT_HISTORY = {'query_log': """SELECT toStartOfMinute(now()) - INTERVAL 1 MINUTE AS event_time,
        toDate(event_time) AS event_date, type, is_initial_query, query_kind, databases, tables,
        query_duration_ms, read_bytes, normalized_query_hash, query
    FROM values('type String, is_initial_query UInt8, query_kind String, databases Array(String),
        tables Array(String), query_duration_ms UInt64, read_bytes UInt64, normalized_query_hash UInt64, query String',
        ('QueryFinish', 1, 'Select', ['test'], ['test.events'], 100, 1024, 9223372036854775809, 'SELECT 5 FROM test.events'),
        ('QueryFinish', 1, 'Select', ['test'], ['test.events'], 100, 2048, 9223372036854775809, 'SELECT 6 FROM test.events'),
        ('QueryFinish', 1, 'Select', ['test'], ['test.other'], 700, 100, 2, 'SELECT * FROM test.other'),
        ('QueryFinish', 1, 'Select', ['other'], ['other.events'], 800, 100, 3, 'SELECT * FROM other.events'),
        ('ExceptionWhileProcessing', 1, 'Select', ['test'], ['test.events'], 900, 0, 9223372036854775809, 'SELECT 7 FROM test.events'),
        ('ExceptionBeforeStart', 1, 'Select', [], [], 0, 0, 4, 'SELECT * FROM missing'),
        ('QueryFinish', 0, 'Select', ['test'], ['test.events'], 1000, 0, 9223372036854775809, 'SELECT 8 FROM test.events'),
        ('QueryStart', 1, 'Select', ['test'], ['test.events'], 1100, 0, 9223372036854775809, 'SELECT 9 FROM test.events'),
        ('QueryFinish', 1, 'Insert', ['test'], ['test.events'], 1200, 0, 5, 'INSERT INTO test.events VALUES (1)'),
        ('QueryFinish', 1, 'Select', ['system'], ['system.parts'], 1300, 0, 6, 'SELECT * FROM system.parts'))"""}


@unittest.skipUnless(CONTAINER, 'set CLICKHOUSE_TEST_CONTAINER to execute SQL fixture tests')
class DashboardSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.by_id = {}
        for dashboard_path in (DASHBOARD, *(DASHBOARD.with_name(uid + '.json') for uid in (LEGACY_UID, MERGE_STATES_UID))):
            cls.by_id[dashboard_path.stem] = {p['id']: p for p in panels(json.loads(dashboard_path.read_text(encoding='utf-8'))['panels'])}

    def run_sql(self, panel_id, database='.*', table='.*', fixtures=None, empty=False, uid=DASHBOARD.stem):
        sql = self.by_id[uid][panel_id]['targets'][0]['rawSql']
        for name, fixture in (FIXTURES if fixtures is None else fixtures).items():
            if empty:
                fixture = f'SELECT * FROM ({fixture}) WHERE 0'
            sql = sql.replace('clusterAllReplicas(${cluster:sqlstring}, system.' + name + ')', f'({fixture})')
        for name, value in {'database_filter': database, 'table_filter': table}.items():
            sql = sql.replace('${' + name + ':sqlstring}', "'" + value.replace("'", "\\'") + "'")
        sql = sql.replace('$__dateTimeFilter(event_date, event_time)',
                          'event_date >= today() - 1 AND $__timeFilter(event_time)')
        sql = sql.replace('$__timeFilter(event_time)', 'event_time >= now() - INTERVAL 1 HOUR')
        sql = sql.replace('$__timeInterval(event_time)', 'toStartOfMinute(event_time)').replace('$__interval_s', '60')
        result = subprocess.run(
            ['docker', 'exec', CONTAINER, 'clickhouse-client', '--user', os.getenv('CLICKHOUSE_TEST_USER', 'grafana_monitor'),
             '--password', os.getenv('CLICKHOUSE_TEST_PASSWORD', 'monitor_test_password'), '--query', sql + ' FORMAT JSONEachRow'],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_attention_finds_every_problem_category(self):
        rows = self.run_sql(78)
        self.assertEqual({row['check_name'] for row in rows}, {
            'replica', 'mutation', 'replication_queue', 'partition_parts',
            'disk_space', 'async_insert_period', 'sync_insert_period', 'distributed_queue',
        })
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row['details'] for row in rows))

    def test_attention_filters_tables_but_not_disks(self):
        rows = self.run_sql(78, database='^other$')
        self.assertEqual([row['check_name'] for row in rows], ['disk_space'])
        self.assertEqual(self.run_sql(78, empty=True), [])

    def test_parts_detail_returns_all_matching_parts_including_inactive(self):
        fixtures = {'parts': """SELECT if(number = 125, 'other', 'test') AS database,
            if(number = 126, 'other', 'events') AS table, 'p1' AS partition,
            concat('p1_', toString(number)) AS name, toUInt8(number % 2) AS active,
            number + 1 AS rows, toUInt64(1024) AS bytes_on_disk, 'default' AS disk_name,
            toUInt32(0) AS level, toDateTime(0) AS modification_time FROM numbers(127)"""}
        parts = self.run_sql(97, database='^test$', table='^events$', fixtures=fixtures)
        self.assertEqual(len(parts), 125)
        self.assertEqual({row['part_name']: (row['active'], row['rows']) for row in parts},
                         {f'p1_{i}': (i % 2, i + 1) for i in range(125)})

    def test_block_devices_with_and_without_key_column(self):
        samples = """SELECT toStartOfMinute(now()) - INTERVAL 1 MINUTE + toIntervalSecond(n) AS event_time,
            metric_name, n * 10. AS value
        FROM values('metric_name String', ('BlockReadBytes'), ('BlockWriteBytes'), ('BlockReadOps'),
            ('BlockWriteOps'), ('BlockReadTime'), ('BlockWriteTime'), ('BlockActiveTime'),
            ('BlockQueueTime'), ('BlockInFlightOps'))
        ARRAY JOIN [0, 10] AS n"""
        fixtures = {'asynchronous_metric_log': f"SELECT event_time, concat(metric_name, '_sda') AS metric, value FROM ({samples})"}
        keyed = {'asynchronous_metric_log': f"SELECT event_time, metric_name AS metric, 'sda' AS key, value FROM ({samples})"}
        for panel_id, count in zip(BLOCK_DEVICE_PANELS, (2, 2, 2, 3)):
            with self.subTest(panel_id=panel_id):
                old = self.run_sql(panel_id, fixtures=fixtures, uid=LEGACY_UID)
                new = self.run_sql(panel_id, fixtures=keyed)
                self.assertEqual(len(old), count)
                self.assertEqual({row['series']: row.get('value', row.get('metric_value')) for row in old},
                                 {row['series']: row.get('value', row.get('metric_value')) for row in new})
                self.assertTrue(all(' sda ' in row['series'] for row in old), old)

    def test_merge_stat_keeps_running_and_waiting_separate(self):
        fixture = {'merges': """SELECT * FROM values(
            'database String, table String, state Enum8(\\'Running\\'=0, \\'WaitingForPoolSlot\\'=1)',
            ('test', 'events', 'Running'), ('test', 'events', 'WaitingForPoolSlot'),
            ('test', 'events', 'WaitingForPoolSlot'), ('test', 'other', 'Running'))"""}
        self.assertEqual(self.run_sql(4, database='^test$', table='^events$', fixtures=fixture, uid=MERGE_STATES_UID),
                         [{'Выполняются': 1, 'Ждут поток': 2}])
        self.assertEqual(self.run_sql(4, fixtures=fixture, empty=True, uid=MERGE_STATES_UID),
                         [{'Выполняются': 0, 'Ждут поток': 0}])

    def test_select_throughput_counts_terminal_initial_queries(self):
        row, = self.run_sql(98, fixtures=SELECT_HISTORY)
        self.assertAlmostEqual(row['selects_per_second'], 6 / 60)
        self.assertAlmostEqual(row['error_percent'], 100 * 2 / 6)
        row, = self.run_sql(98, database='^test$', table='^events$', fixtures=SELECT_HISTORY)
        self.assertAlmostEqual(row['selects_per_second'], 3 / 60)
        self.assertAlmostEqual(row['error_percent'], 100 / 3)

    def test_select_latency_excludes_failed_queries(self):
        row, = self.run_sql(99, database='^test$', table='^events$', fixtures=SELECT_HISTORY)
        self.assertEqual([row[key] for key in ('p50_ms', 'p95_ms', 'p99_ms')], [100, 100, 100])

    def test_select_patterns_group_repeat_runs_only(self):
        row, = self.run_sql(100, fixtures=SELECT_HISTORY)
        self.assertEqual(row['query_hash'], '9223372036854775809')
        self.assertEqual(row['executions'], 2)
        self.assertEqual(row['total_duration_ms'], 200)
        self.assertEqual(row['total_read_bytes'], 3072)
        self.assertEqual(self.run_sql(100, database='^other$', fixtures=SELECT_HISTORY), [])

    def test_insert_errors_count_sync_and_async_without_duplicates(self):
        self.assertEqual(self.run_sql(76)[0]['value'], 2)
        self.assertEqual(self.run_sql(76, database='^other$')[0]['value'], 0)
        fixtures = dict(FIXTURES)
        fixtures['query_log'] = fixtures['query_log'].replace("map('async_insert', '0')", "map('async_insert', '1')")
        self.assertEqual(self.run_sql(76, fixtures=fixtures)[0]['value'], 1)

    def test_unresolved_insert_errors_require_unrestricted_filters(self):
        fixtures = dict(FIXTURES)
        fixtures['query_log'] = fixtures['query_log'].replace("['test.events'] AS tables", 'CAST([], \'Array(String)\') AS tables')
        self.assertEqual(self.run_sql(76, fixtures=fixtures)[0]['value'], 2)
        self.assertEqual(self.run_sql(76, database='^test$', fixtures=fixtures)[0]['value'], 1)


if __name__ == '__main__':
    unittest.main()
