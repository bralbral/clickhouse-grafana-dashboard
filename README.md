# ClickHouse Cluster Monitoring

Ready-to-import [Grafana dashboards by ClickHouse version](#compatibility)
for ClickHouse clusters. Monitor node health, disk space, insert throughput
and errors, parts and merges, running queries, background pools, and Distributed
queues. The dashboard reads ClickHouse system tables across replicas using
`clusterAllReplicas()`. The repository includes logging configuration and a
Docker Compose test stack. No external metrics collector or ClickHouse
performance tuning is required.

## Screenshots

All screenshots were taken on the test stack with synthetic data. Panel labels
in the current dashboard are mostly in Russian. Click an image to view it at
full size.

### 1. Cluster overview — what needs attention?

The top row shows responding and configured nodes, the lowest free disk space,
active merges, insert throughput over the last five minutes, and INSERT errors
for the selected time range. On the right are database sizes and their total.
Below are detected issues and free space by disk. In this example, a blocked
Distributed queue appears in the issue list.

[![Cluster overview with key metrics, database sizes, disk space, and a Distributed queue warning](docs/screenshots/overview.png)](docs/screenshots/overview.png)

### 2. Distributed queues and background pools — why is data not being sent?

The red **Blocked** status (`Заблокировано`) means that sends are currently
blocked for that queue. The table also shows pending files, their size, and
recent errors. The `SYSTEM STOP / START` audit log below shows who ran commands
in the selected time range; it does not replace the live queue status. The
bottom panels show active tasks, pool capacity, and scheduler task states.

[![Live Distributed queue status, STOP and START audit log, and background task tables](docs/screenshots/distributed.png)](docs/screenshots/distributed.png)

### 3. Ingestion — how much was written, and how are async inserts batched?

The cards show counts and volumes for successful synchronous and asynchronous
inserts separately. The charts show part creation and merge rates, bytes
written to parts, incoming async insert traffic, and batching. In the bottom-right
chart, read request and flush rates on the left axis and requests per flush on
the right. All of these panels use the selected time range.

[![Synchronous and asynchronous INSERT counters and charts for parts, incoming traffic, and batching](docs/screenshots/ingestion.png)](docs/screenshots/ingestion.png)

Expand **All parts** (`Все parts`) below the ingestion charts for one row per
part and host. It lists active and inactive parts, with each part's partition,
row count, on-disk size, disk name, merge level, and modification time. Grafana
sorts by part name by default; click a column header to change the sort or use
its filter to narrow the results, for example to one partition
or active parts only. The table is paginated, with no SQL row limit, and shows a
live snapshot independent of the dashboard time range. On large clusters, narrow
the database and table filters before expanding. Detached parts are shown
separately in **Detached parts**.

### 4. Storage — which databases and tables use the most space?

The top table ranks databases by the physical size of active parts across all
replicas and shows each database's share, row count, and part count. The bottom
table breaks storage down by table and includes partition counts. Where
available, `stored_from` and `stored_to` show the data range reported by current
part metadata. They are not a size history or the Grafana time range.

[![Database ranking by disk usage and a per-table breakdown of size and data ranges](docs/screenshots/storage.png)](docs/screenshots/storage.png)

## Compatibility

### Choose a dashboard by ClickHouse version

Choose the row that matches the release series on **all monitored nodes**. The
filenames and the Grafana titles both show the version range. The ranges below
include all patch versions of the listed release series; see the exact tested
builds below. Builds before 26.4 or from a later series than 26.12 are not covered.

| ClickHouse releases | Importable JSON (`GRAFANA_DASHBOARD_FILE` in Compose) | Grafana UID |
| --- | --- | --- |
| **26.4.x, 26.5.x, 26.6.x, 26.7.x** | [clickhouse-monitoring-26-4-to-26-7.json](grafana/dashboards/clickhouse-monitoring-26-4-to-26-7.json) | `clickhouse-monitoring-26-4-to-26-7` |
| **26.8.x, 26.9.x, 26.10.x, 26.11.x** | [clickhouse-monitoring-26-8-to-26-11.json](grafana/dashboards/clickhouse-monitoring-26-8-to-26-11.json) | `clickhouse-monitoring-26-8-to-26-11` |
| **26.12.x** | [clickhouse-monitoring-26-12.json](grafana/dashboards/clickhouse-monitoring-26-12.json) | `clickhouse-monitoring-26-12` |

- **26.4–26.7:** Block-device charts take the device name from `Block*_<device>` and do not reference `system.asynchronous_metric_log.key`.
- **26.8–26.11:** Block-device charts use `key` with a fallback for suffixed metric names in the same table.
- **26.12:** Uses keyed metrics and displays `Running` and `WaitingForPoolSlot` merges and mutations separately.

Compose defaults to ClickHouse **26.11.5.8**. The dashboards were tested on Grafana
**10.2.3** with the official [ClickHouse data source](https://grafana.com/grafana/plugins/grafana-clickhouse-datasource/)
(`grafana-clickhouse-datasource`) **4.14.0**.

### Tested server builds

| ClickHouse | Compared system tables | Grafana targets |
| --- | ---: | ---: |
| **26.4.5.143** | 30 | 74/74 |
| **26.8.61.11** | 30 | 74/74 |
| **26.11.5.8** | 30 | 74/74 |
| **26.12.4.14** | 30 | 74/74 |

Each build was checked on a separate single-node stack: 28 regression tests,
smoke checks with real SELECT and INSERT activity, and all Grafana targets,
including non-empty results from all four block-device charts. Schema snapshots
cover the system tables used in panel SQL plus `system.asynchronous_metrics`.
The range labels are not a claim that every patch release or a mixed-version
cluster was tested. During a rolling upgrade across a schema boundary, use
separate data sources and cluster definitions for each version group.

### System-table differences

- **26.8:** [`system.asynchronous_metric_log.key`](https://github.com/ClickHouse/ClickHouse/pull/115333)
  is `LowCardinality(String)` and identifies a device; the matching live table
  `system.asynchronous_metrics` gains `key_values`. Neither column exists in
  the tested 26.4 build.
- **26.12:** [`system.merges.state`](https://github.com/ClickHouse/ClickHouse/pull/140745)
  is `Enum8('Running' = 0, 'WaitingForPoolSlot' = 1)`. A plain row count now
  includes tasks waiting for a thread. `system.part_log.merge_reason` also adds
  `TTLGroupByMerge`; the dashboard groups by that value without hard-coding the enum.
- **26.12 log history:** The [asynchronous metric log codec change](https://github.com/ClickHouse/ClickHouse/pull/135375)
  rotated `system.asynchronous_metric_log` to `system.asynchronous_metric_log_0`
  in the test upgrade from 26.11.5.8 to 26.12.4.14. Old rows were preserved, but
  the dashboards read only the current table. The introduction of `key` can
  likewise rotate the log when upgrading from a pre-26.8 release.

The parts inventory, Distributed queue (`is_blocked`) and SELECT history use
columns that were available on all four tested builds; they use the same SQL
in all three dashboard files.

These variants cover **dashboards only**. The unchanged Block-device saturation
alert requires the `key` column (26.8+); disable that rule for a pre-26.8 data
source if you deploy the sample alerts there.

Install the plugin before importing the dashboard manually. With Grafana
10.2.3, use the **4.14** plugin series: plugin versions 4.15 and later require
Grafana 11.6 or later. The Compose setup bundles plugin 4.14.0 with a backend
binary for **Linux AMD64**; no plugin download is needed at startup.

## Start the test stack

```bash
cp grafana.env.example .env.grafana
docker compose --env-file .env.grafana up -d --wait
```

Open the [dashboard](http://127.0.0.1:3000/d/clickhouse-monitoring-26-8-to-26-11)
and sign in with `admin` / `admin`. The `ClickHouse` data source, all three
dashboards and the single-node `test-cluster` are provisioned automatically.
When testing another ClickHouse version, set `CLICKHOUSE_IMAGE` to the desired
version and `GRAFANA_DASHBOARD_FILE` to the matching full JSON filename from the
compatibility table. This selects the Grafana home dashboard. Test each version
with separate Compose project volumes; do not start an
older server against a newer server's data directory. Stop the previous test
project before starting the next one (the services use fixed container names).
If port 3000 is already in use, set `GRAFANA_PORT=3001` in `.env.grafana`.
Ports bind to `127.0.0.1` by default. Do not use the test passwords for public
or production access.

Monitoring runs as `grafana_monitor`. The `test_admin` user is only for test DDL
and `SYSTEM` commands inside the container. Data and logs remain in Docker
volumes after `docker compose --env-file .env.grafana down`. Adding `-v` removes
**all test-stack data**.

## Connect your own cluster

1. Configure logging and permissions on **every node** as described below.
2. In Grafana, create a **ClickHouse** data source with a read-only user. The
   node Grafana connects to must list the selected cluster in `system.clusters`
   and be able to reach its replicas. The accounts used for replica connections
   must also have read access to the required system tables.
3. Go to **Dashboards → New → Import**, upload the JSON for the server version
   from the [compatibility table](#compatibility), select the data source, and
   then select the appropriate `Cluster` on the dashboard.

For independent connections, import separate copies. Give each copy a unique
top-level `uid` and `title`, and leave `id: null`. For example:

| Dashboard UID | Data source UID | Cluster |
| --- | --- | --- |
| `clickhouse-monitoring-prod-eu` | `clickhouse-production-eu` | `production-eu` |
| `clickhouse-monitoring-prod-us` | `clickhouse-production-us` | `production-us` |

## Configure ClickHouse logging and permissions

On every node, put [`monitoring-logs.xml`](clickhouse/config.d/monitoring-logs.xml)
in `/etc/clickhouse-server/config.d/`. Profile settings and a sample read-only
user are in [`monitoring.xml`](clickhouse/users.d/monitoring.xml), for
`/etc/clickhouse-server/users.d/`. Adapt the allowed networks, password, and
permissions to your environment before installing it. `compose-cluster.xml`
and `test-admin.xml` are **for the test stack only**.

### Server log sections

Enable the following system logs in `config.d`:

| XML section / `system` table | Purpose |
| --- | --- |
| `query_log` | Synchronous INSERT errors, query history, and `SYSTEM STOP / START` audit. |
| `part_log` | Part creation, merges, and errors from part operations. |
| `metric_log` | Server metrics and ProfileEvents. The sample sets `collect_interval_milliseconds=1000`. |
| `asynchronous_metric_log` | OS and block-device metrics. The `key` column must contain the device name. |
| `asynchronous_insert_log` | Async INSERT and flush results. |
| `background_schedule_pool_log` | Background task runs and failures. |
| `error_log` | Error counter history. The sample collects it once a second. |
| `text_log` | Server messages. The sample uses `level=information`; the panel displays warnings and more severe messages. |
| `query_thread_log`, `query_views_log` | Optional diagnostics for query threads and materialized views. Dashboard panels do not depend on them. |

The included configuration sets `partition_by=toYYYYMMDD(event_date)`, a
**seven-day TTL**, and `flush_interval_milliseconds=7500`. Log rows can appear
with a delay and may contain SQL, addresses, or other sensitive information.
Restrict access and check storage usage. When the TTL or schema changes,
ClickHouse may retain older log tables with numeric suffixes; the new TTL does
not apply to those tables.

### User profile settings

Enable logging for the **users that run queries and SYSTEM commands**, not just
for the Grafana data source user. If you use separate profiles, check the
effective values in `system.settings` while connected as the relevant user.

| Setting | Value | Purpose |
| --- | --- | --- |
| `log_queries` | `1` | Record query history and errors. |
| `log_queries_probability` | `1` | Do not skip queries due to sampling. |
| `log_queries_min_query_duration_ms` | `0` | Keep short commands and errors. |
| `log_queries_min_type` | `QUERY_START` | Include `QueryFinish` and exception records. |
| `log_query_settings` | `1` | Log `Settings`, including those used to distinguish sync from async inserts. |
| `log_query_threads` | `1` for detailed logging | Populate `query_thread_log`. |
| `log_query_views` | `1` for detailed logging | Populate `query_views_log`. |

The sample grants Grafana `SELECT ON system.*`, `SHOW TABLES` (so tables are
visible in queues), and `READ ON REMOTE` (for cluster queries). It sets
`readonly=2` and disables logging for monitoring queries themselves. In
production, limit `SELECT` to the tables the dashboard uses, and do not grant
Grafana write or `SYSTEM STOP/START` privileges.

After installing the configuration, run `SYSTEM RELOAD CONFIG` and
`SYSTEM FLUSH LOGS` as an administrator. On each node, verify that the expected
tables exist, have the correct TTL (`system.tables.engine_full`), and receive
new rows when the corresponding events occur. If the server log sections are
not initialized after a reload, restart the node. The dashboard does not enable
`async_insert` or change how your data is ingested.

## Read the dashboard

- **Cluster overview:** responding and configured nodes, free disk space,
  parts, insert throughput over the last five minutes, errors in the selected
  period, and database sizes. Sizes are physical totals across replicas, not
  deduplicated logical sizes. Scroll inside the database panel for longer lists;
  the total is at the bottom.
- **Needs attention:** blocked Distributed queues, errors, and issues with
  replicas and queues. An empty result means **these checks found no issues**;
  it does not guarantee that all nodes and logs are available.
- **Distributed send queue:** a red **Blocked** status means
  `system.distribution_queue.is_blocked=1`. **Not blocked** does not guarantee
  delivery. Check pending files and bytes, and the latest error. A queue may
  have no row before the first buffered INSERT.
- **SYSTEM STOP / START audit:** who ran a command, when and where it ran, and
  whether it succeeded. This is an audit for the selected period, not a list
  of currently blocked merges, fetches, or replication tasks. An idle pool
  does not by itself mean that work was stopped.
- **Background pools:** active tasks, capacity, scheduler flags, and task
  history. CPU, I/O, merges, queries, and replicas have their own sections.
  Query and error history, node diagnostics, Kafka, and indexes are collapsed by default.
- **Query and error history:** SELECT completions per second and failure rate,
  p50/p95/p99 duration for successful SELECTs, and up to 50 recurring query
  patterns ranked by total elapsed time, with execution count and bytes read.
  The panels use `system.query_log` and count top-level SELECTs rather than
  distributed child queries. For unfiltered throughput, requests without
  resolved tables are included if the server recognized them as SELECTs; they
  cannot be attributed to a database or table when filters are applied. The
  error rate measures failures recorded by ClickHouse, not network or client errors.

Table-specific panels honor the **Database/Table regex** filters. Server-wide
metrics, active queries, and the SYSTEM audit do not use these filters. Live
panels show current state; historical panels depend on the selected time range
and log retention. INSERT errors include sync and async failures recorded by
the server, but do not replace client logs for network failures.

## Update the dashboard

**Manual import in Grafana:**

1. Export the current dashboard JSON as a backup. Note its **UID, folder,
   data source, and Cluster**. Leave the connection settings unchanged.
2. Take the new JSON from the repository, set the **same UID and title** as the
   dashboard you want to update, and leave `id: null`. Import it into the same
   folder, explicitly select the existing data source, and confirm overwrite.
3. Confirm the `Cluster` selection and save the intended variable values. Check
   that the overview and historical panels receive data. To roll back, import
   the backup with the same UID.

Overwriting the dashboard does not change the data source host, password, or
settings. It replaces the panels and their data source bindings, so local edits
and saved variable values may be lost. To **preview a new version side by side**,
import it with a **new UID and title** without overwriting the existing one.

**Provisioning / Compose:** replace the JSON in the mounted `grafana/dashboards/`
directory and keep the UID. Grafana rereads the file every 10 seconds in the test
stack. For the supplied dashboards, the UID matches the filename without `.json`.
To set the home dashboard in Compose, use `GRAFANA_DASHBOARD_FILE` with the full
filename.

For separate clusters, keep one JSON file per dashboard, with its own
`uid` and `title`, `DS_CLICKHOUSE.current` and `options` (data source UID in
`value`, display name in `text`), and `cluster.current` (cluster name in `value`
and `text`). Keep `${DS_CLICKHOUSE}` references in the panels. Reapply these
values to each new version, and do not provision multiple files with the same
UID. Deploy any logging XML or permission changes **before** updating the dashboard.

## Run the checks

```bash
# Validate the dashboard structure and configuration, and run SQL tests on fixtures:
CLICKHOUSE_TEST_CONTAINER=clickhouse-test \
  python3 -m unittest discover -s scripts -p 'test_*.py'

# Verify partition row counts, SELECT history, log collection, and the Distributed STOP/START audit.
# This also populates the on-disk logs in a fresh test stack.
python3 scripts/smoke_test_monitoring.py

# Run all dashboard queries through Grafana, including collapsed sections:
REQUIRE_BLOCK_DEVICE_DATA=1 python3 scripts/check_grafana_dashboard.py

# Capture table names, columns, types, sorting keys and codecs for comparison:
python3 scripts/snapshot_system_schema.py > system-schema.json

# After editing clickhouse-monitoring-26-8-to-26-11.json, regenerate the other files:
python3 scripts/generate_grafana_dashboards.py
python3 scripts/generate_grafana_dashboards.py --check
```

Without `CLICKHOUSE_TEST_CONTAINER`, only offline tests run. Set
`GRAFANA_DASHBOARD_UID` to the UID from the compatibility table in the shell
for both Grafana scripts when checking a non-default variant. For a non-default
Grafana port, set `GRAFANA_URL`, for
example `http://127.0.0.1:3001`.
`REQUIRE_BLOCK_DEVICE_DATA=1` makes the checker require actual rows from the
I/O panels, not just successful queries. The smoke test is **for the test stack
only**: it creates and removes its own `monitoring_smoke_*` database. It verifies
that STOP blocks the queue and START clears the block; it does not test delivery
through the read-only monitoring route.

Sample alert rules are in [Grafana provisioning](grafana/provisioning/alerting/).
For multiple data sources, use `scripts/generate_grafana_alerts.py` with
`--cluster CLUSTER=DATASOURCE_UID` and `--output`. Configure notification contact
points separately.
