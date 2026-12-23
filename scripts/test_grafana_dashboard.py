#!/usr/bin/env python3
"""Offline structural regression checks for the provisioned dashboard.

Run: python3 -m unittest discover -s scripts -p 'test_*.py'
SQL execution is checked separately by check_grafana_dashboard.py.
"""
import json
import unittest

from check_grafana_dashboard import DEFAULT_UID, panels
from generate_grafana_dashboards import BLOCK_DEVICE_PANELS, CANONICAL, DASHBOARDS, MERGE_STATES_UID, variants


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = json.loads(CANONICAL.read_text(encoding='utf-8'))
        cls.all_panels = list(panels(cls.dashboard['panels']))
        cls.by_id = {panel['id']: panel for panel in cls.all_panels}

    def sql(self, panel_id):
        return self.by_id[panel_id]['targets'][0]['rawSql']

    def test_unique_ids_and_fixed_datasource(self):
        self.assertEqual(len(self.all_panels), len(self.by_id))
        for panel in self.all_panels:
            for target in panel.get('targets', []):
                self.assertEqual(target['datasource']['uid'], '${DS_CLICKHOUSE}')
                self.assertIn('${cluster:sqlstring}', target['rawSql'])

    def test_grid_bounds_and_no_overlapping_siblings(self):
        def check(items):
            for i, panel in enumerate(items):
                a = panel['gridPos']
                self.assertGreater(a['w'], 0)
                self.assertGreater(a['h'], 0)
                self.assertGreaterEqual(a['x'], 0)
                self.assertGreaterEqual(a['y'], 0)
                self.assertLessEqual(a['x'] + a['w'], 24)
                for other in items[i + 1:]:
                    b = other['gridPos']
                    overlap = (a['x'] < b['x'] + b['w'] and b['x'] < a['x'] + a['w']
                               and a['y'] < b['y'] + b['h'] and b['y'] < a['y'] + a['h'])
                    self.assertFalse(overlap, (panel['id'], other['id']))
                check(panel.get('panels', []))
        check(self.dashboard['panels'])

    def test_overview_is_readable_and_database_list_is_bounded(self):
        overview_end = self.by_id[77]['gridPos']['y']
        overview = [p for p in self.dashboard['panels']
                    if p['type'] != 'row' and p['gridPos']['y'] < overview_end]
        self.assertEqual({p['id'] for p in overview}, {68, 70, 8, 3, 69, 75, 76, 4})
        for panel in overview:
            self.assertGreaterEqual(panel['gridPos']['w'], 4)
        sizes = self.by_id[69]
        self.assertEqual(sizes['type'], 'table')
        self.assertEqual(sizes['gridPos']['h'], 8)
        self.assertTrue(sizes['options']['footer']['show'])
        self.assertNotIn('LIMIT', self.sql(69))

    def test_secondary_rows_are_actually_collapsed(self):
        top_level_ids = {p['id'] for p in self.dashboard['panels']}
        for row_id, child_ids in {96: {97}, 85: {86}, 57: {98, 99, 100, 58, 52, 53, 54}, 63: {64, 65}, 66: {67}}.items():
            row = self.by_id[row_id]
            self.assertTrue(row['collapsed'])
            self.assertEqual({p['id'] for p in row['panels']}, child_ids)
            self.assertTrue(child_ids.isdisjoint(top_level_ids))

    def test_parts_detail_replaces_top_100_and_sorts_in_grafana(self):
        self.assertNotIn(15, self.by_id)
        self.assertNotIn('LIMIT', self.sql(97))
        self.assertNotIn('ORDER BY', self.sql(97))
        panel = self.by_id[97]
        self.assertTrue(panel['options']['enablePagination'])
        self.assertEqual(panel['options']['sortBy'], [{'desc': False, 'displayName': 'part_name'}])
        self.assertTrue(panel['fieldConfig']['defaults']['custom']['filterable'])

    def test_merge_diagnostics_are_not_duplicated(self):
        self.assertNotIn(55, self.by_id)
        self.assertNotIn(56, self.by_id)
        for column in ('merge_algorithm', 'progress', 'thread_id', 'source_part_names'):
            self.assertIn(column, self.sql(19))

    def test_process_panels_exclude_their_own_query(self):
        for panel_id in (80, 81, 82, 83, 84):
            sql = self.sql(panel_id)
            self.assertIn('system.processes', sql)
            self.assertIn('initial_query_id != initialQueryID()', sql)
            self.assertNotIn('${database_filter', sql)
            self.assertNotIn('$__timeFilter', sql)

    def test_insert_error_sources_do_not_double_count_async(self):
        for panel_id in (76, 78):
            sql = self.sql(panel_id)
            self.assertIn('system.asynchronous_insert_log', sql)
            self.assertIn('system.query_log', sql)
            self.assertIn("Settings['async_insert'] != '1'", sql)
            self.assertIn('is_initial_query', sql)
            self.assertIn("empty(tables)", sql)

    def test_block_device_panels_support_keyed_and_legacy_names(self):
        for panel_id in (38, 39, 40, 41):
            sql = self.sql(panel_id)
            self.assertIn("if(key != '', key,", sql)
            self.assertIn('OR match(metric,', sql)

    def test_version_variants_are_current_and_only_change_version_sensitive_panels(self):
        self.assertEqual(self.dashboard['uid'], DEFAULT_UID)
        files = {CANONICAL}
        uids = {self.dashboard['uid']}
        titles = {self.dashboard['title']}
        for expected in variants(self.dashboard):
            uid = expected['uid']
            with self.subTest(uid=uid):
                path = DASHBOARDS / (uid + '.json')
                files.add(path)
                exported = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(exported, expected, 'Run scripts/generate_grafana_dashboards.py')
                self.assertNotIn(uid, uids)
                self.assertNotIn(exported['title'], titles)
                uids.add(uid)
                titles.add(exported['title'])
                exported_panels = {p['id']: p for p in panels(exported['panels'])}
                self.assertEqual(exported_panels.keys(), self.by_id.keys())
                changed = {i for i in self.by_id if exported_panels[i] != self.by_id[i]}
                self.assertEqual(changed, {4, 19} if uid == MERGE_STATES_UID else set(BLOCK_DEVICE_PANELS))
                for i, p in exported_panels.items():
                    self.assertEqual(p['gridPos'], self.by_id[i]['gridPos'])
        self.assertEqual(set(DASHBOARDS.glob('*.json')), files)

    def test_pool_and_stop_observability_uses_real_states(self):
        self.assertIn('system.metrics', self.sql(88))
        self.assertIn('task_capacity', self.sql(88))
        self.assertIn('system.background_schedule_pool', self.sql(90))
        self.assertIn('system.background_schedule_pool_log', self.sql(93))
        self.assertIn('system.distribution_queue', self.sql(91))
        self.assertIn('is_blocked', self.sql(91))
        self.assertIn('distributed_queue', self.sql(78))
        self.assertIn('ExceptionWhileProcessing', self.sql(92))
        self.assertNotIn('argMax', self.sql(92))
        self.assertNotIn('${database_filter', self.sql(92))
        self.assertNotIn(25, self.by_id)

    def test_distributed_state_precedes_audit_and_pool_details(self):
        queue = self.by_id[91]
        self.assertLess(queue['gridPos']['y'], self.by_id[92]['gridPos']['y'])
        self.assertLess(self.by_id[92]['gridPos']['y'], self.by_id[88]['gridPos']['y'])
        state = next(p for p in queue['fieldConfig']['overrides'] if p['matcher']['options'] == 'is_blocked')
        mapping = next(p['value'] for p in state['properties'] if p['id'] == 'mappings')[0]['options']
        self.assertEqual(mapping['1']['color'], 'red')
        self.assertEqual(mapping['0']['text'], 'Блокировки нет')

    def test_connection_panels_removed(self):
        self.assertTrue({71, 72, 73, 74}.isdisjoint(self.by_id))
        self.assertFalse(any('system.connections' in t['rawSql']
                             for panel in self.all_panels for t in panel.get('targets', [])))

    def test_disk_values_stay_numeric(self):
        sql = self.sql(26)
        self.assertNotIn('formatReadableSize', sql)
        units = {override['matcher']['options']: override['properties'][0]['value']
                 for override in self.by_id[26]['fieldConfig']['overrides']}
        self.assertEqual(units['free_bytes'], 'bytes')
        self.assertEqual(units['unreserved_bytes'], 'bytes')
        self.assertEqual(units['free_percent'], 'percent')


if __name__ == '__main__':
    unittest.main()
