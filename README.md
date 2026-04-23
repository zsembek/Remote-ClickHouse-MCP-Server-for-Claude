# ClickHouse MCP

A self-hosted **Model Context Protocol (MCP) server** that gives Claude read-only access to your ClickHouse databases, secured with OAuth 2.1 + PKCE authentication.

Built to the same architecture as [claude-postgres-mcp](https://github.com/zsembek/claude-postgres-mcp), using `mcp-remote` as the transport bridge.

---

## Features

- **4 MCP tools**: `execute_query`, `list_databases`, `list_tables`, `describe_table`
- **Read-only enforcement** — SELECT / WITH only; INSERT, DDL, system commands are blocked
- **Named parameters** — ClickHouse `{name:Type}` syntax, no SQL injection possible
- **OAuth 2.1 + PKCE** — no external identity provider required; admin token from logs
- **Docker-native** — nginx + Let's Encrypt TLS included out of the box
- **mcp-remote** compatible — works with Claude Desktop, Claude Code CLI, and IDE extensions

---

## Quick start

### 1. Clone and configure

```bash
git clone https://github.com/zsembek/clickhouse-mcp.git
cd clickhouse-mcp/server
cp .env.example .env
```

Edit `.env`:

```env
CLICKHOUSE_HOST=your-clickhouse-host
CLICKHOUSE_PORT=8123
CLICKHOUSE_USER=default
CLICKHOUSE_PASSWORD=your_password
CLICKHOUSE_DATABASE=default

SERVER_URL=https://ch-mcp.yourdomain.com
JWT_SECRET=<base64 random string>   # python -c "import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"
ADMIN_TOKEN=                         # leave blank to auto-generate
MAX_ROWS=1000
```

### 2. Obtain TLS certificate (first time)

```bash
chmod +x init-cert.sh
./init-cert.sh ch-mcp.yourdomain.com admin@yourdomain.com
```

This requests a Let's Encrypt certificate, wires it into nginx, and starts all services.

### 3. Start (subsequent runs)

```bash
docker compose up -d
```

Check logs for the admin token:

```bash
docker compose logs ch-mcp | grep "ADMIN TOKEN"
```

---

## Connect Claude

### Claude Code CLI / VS Code / JetBrains

Add to `.mcp.json` in your project root:

```json
{
  "mcpServers": {
    "ch-mcp": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://ch-mcp.yourdomain.com:19001/mcp"]
    }
  }
}
```

### Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ch-mcp": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://ch-mcp.yourdomain.com:19001/mcp"]
    }
  }
}
```

On first connection, a browser window opens asking for the admin token. Paste the token from the server logs.

---

## Available tools

| Tool | Description |
|------|-------------|
| `execute_query` | Run a SELECT or WITH query; supports `{name:Type}` parameters |
| `list_databases` | List all user-defined databases |
| `list_tables` | List tables in a database with engine, row count, and size |
| `describe_table` | Show column names, types, defaults, and comments |

### Parameter syntax

ClickHouse named parameters use `{name:Type}` placeholders in SQL:

```sql
SELECT * FROM analytics.events
WHERE user_id = {user_id:UInt64}
  AND date >= {start:Date}
LIMIT {n:UInt32}
```

Pass values in the `parameters` dict: `{"user_id": 42, "start": "2024-01-01", "n": 100}`.

---

## Architecture

```
Claude (claude.ai / CLI / IDE)
        │
        │  mcp-remote (npx)
        │
        ▼
nginx :19001 (TLS)
        │
        ▼
FastAPI / Uvicorn :8000
  ├── /mcp              ← StreamableHTTP MCP transport (Bearer JWT)
  ├── /.well-known/*    ← OAuth 2.1 metadata discovery
  ├── /auth/register    ← Dynamic client registration
  ├── /auth/authorize   ← HTML token entry form
  ├── /auth/token       ← Code → JWT exchange
  └── /health           ← ClickHouse connectivity check
        │
        ▼
ClickHouse (HTTP port 8123)
```

### OAuth flow

1. `mcp-remote` discovers OAuth endpoints via `/.well-known/oauth-authorization-server`.
2. Registers a client via `/auth/register`.
3. Opens `/auth/authorize` in browser — you enter the admin token from logs.
4. Server issues an auth code; `mcp-remote` exchanges it for a JWT at `/auth/token`.
5. All subsequent `/mcp` requests are authenticated with `Authorization: Bearer <jwt>`.
6. JWTs expire after 1 hour; refresh tokens rotate automatically.

---

## Security

- **Blocklist**: `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `ALTER`, `TRUNCATE`, `RENAME`, `ATTACH`, `DETACH`, `OPTIMIZE`, `KILL`, `SYSTEM` are rejected before hitting ClickHouse.
- **Row limit**: configurable via `MAX_ROWS` (default 1000).
- **Token revocation**: rotate `JWT_SECRET` in `.env` and restart to instantly invalidate all tokens.
- **Single admin**: no user management — one admin token controls all access.

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `Connection refused` on `/health` | Check `CLICKHOUSE_HOST` and that ClickHouse HTTP port 8123 is reachable from Docker |
| `Invalid token` in browser | Copy the token exactly from `docker compose logs ch-mcp` |
| `mcp-remote` can't connect | Verify `SERVER_URL` matches the actual public URL including port |
| Certificate errors | Re-run `init-cert.sh` or check `docker compose logs nginx` |
| Claude Desktop OAuth broken | Use `mcp-remote` bridge — Claude Desktop's built-in OAuth has known issues |
