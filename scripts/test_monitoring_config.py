#!/usr/bin/env python3
"""Offline checks for the monitoring-only ClickHouse configuration."""
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


class MonitoringConfigTests(unittest.TestCase):
    def test_detailed_logs_have_bounded_retention(self):
        config = ET.parse(ROOT / 'clickhouse/config.d/monitoring-logs.xml').getroot()
        expected = {'query_log', 'query_thread_log', 'query_views_log', 'part_log', 'metric_log',
                    'asynchronous_metric_log', 'asynchronous_insert_log', 'background_schedule_pool_log',
                    'error_log', 'text_log'}
        self.assertEqual({element.tag for element in config}, expected)
        for name in expected:
            log = config.find(name)
            self.assertEqual(log.findtext('database'), 'system')
            self.assertEqual(log.findtext('table'), name)
            self.assertEqual(log.findtext('ttl'), 'event_time + INTERVAL 7 DAY DELETE')
        self.assertEqual(config.findtext('text_log/level'), 'information')

    def test_readonly_datasource_and_query_logging(self):
        config = ET.parse(ROOT / 'clickhouse/users.d/monitoring.xml').getroot()
        self.assertEqual(config.findtext('profiles/monitoring/readonly'), '2')
        self.assertEqual(config.findtext('profiles/default/log_queries'), '1')
        self.assertEqual(config.findtext('profiles/default/log_query_threads'), '1')
        self.assertEqual(config.findtext('profiles/default/log_query_views'), '1')
        user = config.find('users/grafana_monitor')
        grants = [entry.text for entry in user.findall('grants/query')]
        self.assertIn('GRANT SELECT ON system.*', grants)
        self.assertFalse(any('SHOW CONNECTIONS' in entry for entry in grants))
        self.assertIn('GRANT READ ON REMOTE', grants)
        self.assertFalse(any('SYSTEM ' in entry or 'INSERT ' in entry for entry in grants))
        self.assertIsNone(user.find('access_management'))

    def test_test_admin_is_loopback_only(self):
        config = ET.parse(ROOT / 'clickhouse/users.d/test-admin.xml').getroot()
        for user in ('default', 'test_admin'):
            self.assertEqual({ip.text for ip in config.findall(f'users/{user}/networks/ip')}, {'127.0.0.1', '::1'})

    def test_compose_has_no_tuning_mounts(self):
        compose = (ROOT / 'compose.yaml').read_text()
        for path in re.findall(r'- \./([^:\n]+):', compose):
            self.assertTrue((ROOT / path).exists(), path)
        self.assertNotIn('merge-performance', compose)
        self.assertNotIn('storage.xml', compose)
        self.assertNotIn('loader.xml', compose)
        self.assertIn('26.11.5.8', compose)
        self.assertIn('BIND_ADDRESS:-127.0.0.1', compose)


if __name__ == '__main__':
    unittest.main()
