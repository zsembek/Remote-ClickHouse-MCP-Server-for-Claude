# ClickHouse Query Reference

## Named parameters

ClickHouse uses `{name:Type}` placeholders. Types must be exact ClickHouse types.

```sql
-- Scalar types
WHERE id        = {id:UInt64}
WHERE name      = {name:String}
WHERE dt        >= {start:Date}
WHERE ts        >= {start:DateTime}
WHERE ratio     > {ratio:Float64}
WHERE flag      = {flag:UInt8}          -- boolean: 0 or 1

-- Arrays (pass as Python list)
WHERE status IN {statuses:Array(String)}
```

## Schema introspection

```sql
-- All user databases
SELECT name, engine FROM system.databases
WHERE name NOT IN ('system','information_schema','INFORMATION_SCHEMA');

-- Tables in a database
SELECT name, engine, total_rows, formatReadableSize(total_bytes) AS size
FROM system.tables
WHERE database = {db:String} AND name NOT LIKE '.inner%'
ORDER BY name;

-- Columns of a table
SELECT name, type, default_kind, default_expression, comment
FROM system.columns
WHERE database = {db:String} AND table = {tbl:String}
ORDER BY position;

-- Indexes / primary key
SELECT name, type, expr, granularity
FROM system.data_skipping_indices
WHERE database = {db:String} AND table = {tbl:String};
```

## Aggregation patterns

```sql
-- Top N by count
SELECT status, count() AS cnt
FROM analytics.orders
GROUP BY status
ORDER BY cnt DESC
LIMIT 10;

-- Time bucketing
SELECT toStartOfHour(created_at) AS hour, count() AS cnt
FROM analytics.events
WHERE created_at BETWEEN {start:DateTime} AND {end:DateTime}
GROUP BY hour
ORDER BY hour;

-- Running totals with window functions
SELECT
    date,
    revenue,
    sum(revenue) OVER (ORDER BY date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative
FROM analytics.daily_revenue;
```

## ClickHouse-specific functions

```sql
-- Fast approximate distinct count
SELECT uniq(user_id) FROM events;

-- Quantiles
SELECT quantile(0.95)(response_ms) AS p95 FROM requests;

-- Array handling
SELECT arrayJoin(tags) AS tag, count() FROM articles GROUP BY tag;

-- JSON extraction
SELECT JSONExtractString(payload, 'event_type') FROM raw_events LIMIT 5;

-- Date arithmetic
SELECT today(), yesterday(), toDate('2024-01-01');
SELECT toStartOfMonth(now()), toStartOfWeek(now());
SELECT dateDiff('day', {start:Date}, today()) AS days_since;
```

## Performance tips

- Prefer `count()` over `count(*)` — same in ClickHouse but slightly clearer intent.
- Use `PREWHERE` instead of `WHERE` for heavy column filtering on MergeTree tables.
- Use `FINAL` modifier only when necessary (ReplacingMergeTree deduplication).
- Avoid `SELECT *` on wide tables — name the columns you need.
- `LIMIT n BY key` for per-group top-N without a subquery.
- `system.query_log` shows past query performance:

```sql
SELECT query, query_duration_ms, read_rows, read_bytes
FROM system.query_log
WHERE type = 'QueryFinish' AND user = currentUser()
ORDER BY event_time DESC
LIMIT 20;
```
