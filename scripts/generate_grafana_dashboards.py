#!/usr/bin/env python3
"""Generate importable version variants from the canonical dashboard (stdlib only)."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re

from check_grafana_dashboard import DEFAULT_UID, panels


DASHBOARDS = Path(__file__).resolve().parents[1] / 'grafana/dashboards'
CANONICAL = DASHBOARDS / f'{DEFAULT_UID}.json'
LEGACY_UID = 'clickhouse-monitoring-26-4-to-26-7'
MERGE_STATES_UID = 'clickhouse-monitoring-26-12'
BLOCK_DEVICE_PANELS = (38, 39, 40, 41)


def replace_once(sql, old, new):
    if sql.count(old) != 1:
        raise ValueError(f'Expected exactly one occurrence of {old!r}')
    return sql.replace(old, new)


def legacy_block_device_sql(sql):
    # Before 26.8 there is no key column, even to pass into if(). The
    # device name is the suffix of metric, and metric alone identifies it.
    sql, devices = re.subn(r"if\(key != '', key, (replaceRegexpOne\(metric, '[^']+', ''\))\)", r'\1', sql)
    sql, filters = re.subn(r"\(metric IN \([^\n]+?\) OR (match\(metric, '[^']+'\))\)", r'\1', sql)
    sql = sql.replace('GROUP BY time, hostName(), metric, key', 'GROUP BY time, hostName(), metric')
    if devices != 1 or filters != 1 or re.search(r'\bkey\b', sql):
        raise ValueError('Canonical block-device SQL no longer matches the legacy conversion')
    return sql


def variant(source, uid, version, description):
    dashboard = deepcopy(source)
    dashboard.update(uid=uid, title=f'ClickHouse cluster monitoring ({version})', description=description)
    return dashboard, {p['id']: p for p in panels(dashboard['panels'])}


def variants(source):
    legacy, by_id = variant(source, LEGACY_UID, '26.4–26.7',
                            'ClickHouse 26.4–26.7 on all monitored nodes. Reads block-device names from legacy metric suffixes.')
    for panel_id in BLOCK_DEVICE_PANELS:
        target = by_id[panel_id]['targets'][0]
        target['rawSql'] = legacy_block_device_sql(target['rawSql'])
    yield legacy

    modern, by_id = variant(source, MERGE_STATES_UID, '26.12',
                            'ClickHouse 26.12 on all monitored nodes. Separates running merges and mutations from those waiting for a pool slot.')
    stat = by_id[4]
    stat.update(title='Merges и mutations',
                description='Задачи, которые выполняются сейчас (Running) или ждут поток пула (WaitingForPoolSlot), по фильтрам базы и таблицы.')
    stat['options']['textMode'] = 'value_and_name'
    stat['options']['orientation'] = 'vertical'
    stat['targets'][0]['rawSql'] = replace_once(
        stat['targets'][0]['rawSql'], 'count() AS value',
        "countIf(state = 'Running') AS `Выполняются`,\n    countIf(state = 'WaitingForPoolSlot') AS `Ждут поток`",
    )
    details = by_id[19]
    details.update(title='Текущие merges и mutations: состояние и ресурсы',
                   description='Running — выполняется; WaitingForPoolSlot — ждёт поток пула. elapsed для ожидающих задач, которые ещё не стартовали, отсчитывается с назначения. Снимок по фильтрам базы и таблицы.')
    details['targets'][0]['rawSql'] = replace_once(
        details['targets'][0]['rawSql'], '    table,\n', '    table,\n    toString(state) AS state,\n    is_mutation,\n',
    )
    yield modern


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='fail if a checked-in variant is out of date')
    args = parser.parse_args()
    source = json.loads(CANONICAL.read_text(encoding='utf-8'))
    stale = False
    for dashboard in variants(source):
        path = DASHBOARDS / f"{dashboard['uid']}.json"
        text = json.dumps(dashboard, ensure_ascii=False, indent=2) + '\n'
        if args.check:
            if not path.exists() or path.read_text(encoding='utf-8') != text:
                print(f'Stale or missing: {path}')
                stale = True
        else:
            path.write_text(text, encoding='utf-8')
    return int(stale)


if __name__ == '__main__':
    raise SystemExit(main())
