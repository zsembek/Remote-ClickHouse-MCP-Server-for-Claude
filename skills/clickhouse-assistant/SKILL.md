# ClickHouse Assistant

## Trigger

Use this skill when the user asks to:
- query the database, run SQL, fetch data
- show databases, list tables, describe a table
- analyse data stored in ClickHouse
- debug or optimise a ClickHouse query

## Available tools

| Tool | Purpose |
|------|---------|
| `ch-mcp:execute_query` | Run a read-only SELECT or WITH query |
| `ch-mcp:list_databases` | List all user-defined databases |
| `ch-mcp:list_tables` | List tables in a database with engine, rows, size |
| `ch-mcp:describe_table` | Show columns, types, defaults, comments |

## Workflow

1. **Explore**: call `list_databases` → `list_tables` (with the relevant database) → `describe_table` for any tables you need to understand.
2. **Query**: call `execute_query` with a parameterised SELECT.
3. **Present**: format results as a Markdown table (≤ 20 rows visible; summarise the rest).

## Query rules

- Only SELECT or WITH queries. Never INSERT / UPDATE / DELETE / DDL.
- Always use **named parameters** with ClickHouse type syntax:
  ```sql
  SELECT * FROM events WHERE user_id = {user_id:UInt64} AND date >= {start:Date}
  ```
  Pass values in the `parameters` dict: `{"user_id": 42, "start": "2024-01-01"}`.
- Qualify table names with the database: `SELECT … FROM analytics.events`.
- Add `LIMIT {n:UInt32}` when the result size is unknown.
- For large aggregations prefer `GROUP BY … ORDER BY … LIMIT`.

## Result formatting

- ≤ 20 rows: full Markdown table.
- \> 20 rows: show first 20 rows, then summarise totals / trends.
- Always mention the row count returned.
- If an error occurs, explain what went wrong and suggest a corrected query.
