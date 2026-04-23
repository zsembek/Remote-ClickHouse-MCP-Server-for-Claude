import base64
import hashlib
import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any

import jwt
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from mcp.server import Server
from mcp.server.streamable_http import StreamableHTTPServerTransport
from mcp.types import TextContent, Tool
from pydantic_settings import BaseSettings

import clickhouse_connect

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

class Settings(BaseSettings):
    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "default"
    clickhouse_password: str = ""
    clickhouse_database: str = "default"
    server_url: str = "http://localhost:8000"
    jwt_secret: str = "changeme"
    admin_token: str = ""
    max_rows: int = 1000
    port: int = 8000

    class Config:
        env_file = ".env"


settings = Settings()

if not settings.admin_token:
    settings.admin_token = secrets.token_urlsafe(32)
    logger.info("=" * 60)
    logger.info(f"ADMIN TOKEN: {settings.admin_token}")
    logger.info("=" * 60)

# In-memory OAuth stores
auth_codes: dict[str, dict] = {}
refresh_tokens: dict[str, dict] = {}
registered_clients: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# ClickHouse helpers
# ---------------------------------------------------------------------------

BLOCKED = re.compile(
    r"^\s*(insert|update|delete|create|drop|alter|truncate|rename|"
    r"attach|detach|optimize|kill|system)\b",
    re.IGNORECASE,
)


async def get_ch_client():
    return await clickhouse_connect.get_async_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password,
        database=settings.clickhouse_database,
    )


def is_safe(query: str) -> bool:
    s = query.strip().lower()
    if BLOCKED.match(query.strip()):
        return False
    if "into outfile" in s or "into dumpfile" in s:
        return False
    return True


async def run_query(query: str, parameters: dict | None = None) -> list[dict]:
    if not is_safe(query):
        raise ValueError(
            "Only SELECT and WITH queries are allowed. "
            "INSERT, UPDATE, DELETE, DDL, and system commands are blocked."
        )
    client = await get_ch_client()
    try:
        result = await client.query(query, parameters=parameters or {})
        rows = result.named_results()
        return rows[: settings.max_rows]
    finally:
        await client.close()


def rows_to_markdown(rows: list[dict]) -> str:
    if not rows:
        return "Query returned no rows."
    headers = list(rows[0].keys())
    lines = [
        " | ".join(headers),
        " | ".join("---" for _ in headers),
    ]
    for row in rows:
        lines.append(
            " | ".join("NULL" if v is None else str(v) for v in row.values())
        )
    n = len(rows)
    suffix = f"\n\n_{n} row(s) returned"
    if n == settings.max_rows:
        suffix += f" (limited to {settings.max_rows})"
    return "\n".join(lines) + suffix + "_"


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

async def tool_execute_query(query: str, parameters: dict | None = None) -> str:
    rows = await run_query(query, parameters)
    return rows_to_markdown(rows)


async def tool_list_databases() -> str:
    rows = await run_query(
        "SELECT name, engine FROM system.databases "
        "WHERE name NOT IN ('system', 'information_schema', 'INFORMATION_SCHEMA') "
        "ORDER BY name"
    )
    return rows_to_markdown(rows) if rows else "No user-defined databases found."


async def tool_list_tables(database: str = "") -> str:
    db = database or settings.clickhouse_database
    rows = await run_query(
        "SELECT name, engine, total_rows, "
        "formatReadableSize(total_bytes) AS size "
        "FROM system.tables "
        "WHERE database = {db:String} AND name NOT LIKE '.inner%' "
        "ORDER BY name",
        {"db": db},
    )
    return rows_to_markdown(rows) if rows else f"No tables found in database '{db}'."


async def tool_describe_table(database: str, table: str) -> str:
    rows = await run_query(
        "SELECT name, type, default_kind, default_expression, comment "
        "FROM system.columns "
        "WHERE database = {db:String} AND table = {tbl:String} "
        "ORDER BY position",
        {"db": database, "tbl": table},
    )
    return rows_to_markdown(rows) if rows else f"Table '{database}.{table}' not found or has no columns."


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp_server = Server("clickhouse-mcp")


@mcp_server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="execute_query",
            description=(
                "Execute a read-only SELECT or WITH query against ClickHouse. "
                "Use named ClickHouse parameters — {name:Type} in the SQL, "
                "matching keys in the 'parameters' dict. "
                "Example: WHERE id = {id:UInt64} with parameters={\"id\": 42}."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "SQL SELECT or WITH query with optional {name:Type} placeholders",
                    },
                    "parameters": {
                        "type": "object",
                        "description": "Values for named placeholders",
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="list_databases",
            description="List all user-defined ClickHouse databases.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="list_tables",
            description=(
                "List tables in a ClickHouse database, including engine, "
                "total row count, and disk size."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "database": {
                        "type": "string",
                        "description": "Database name (defaults to the configured default database)",
                    }
                },
            },
        ),
        Tool(
            name="describe_table",
            description="Show columns, types, default expressions, and comments for a ClickHouse table.",
            inputSchema={
                "type": "object",
                "properties": {
                    "database": {"type": "string", "description": "Database name"},
                    "table": {"type": "string", "description": "Table name"},
                },
                "required": ["database", "table"],
            },
        ),
    ]


@mcp_server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    try:
        match name:
            case "execute_query":
                text = await tool_execute_query(
                    arguments["query"], arguments.get("parameters")
                )
            case "list_databases":
                text = await tool_list_databases()
            case "list_tables":
                text = await tool_list_tables(arguments.get("database", ""))
            case "describe_table":
                text = await tool_describe_table(
                    arguments["database"], arguments["table"]
                )
            case _:
                raise ValueError(f"Unknown tool: {name}")
    except Exception as exc:
        text = f"Error: {exc}"
    return [TextContent(type="text", text=text)]


# ---------------------------------------------------------------------------
# OAuth 2.1 + PKCE helpers
# ---------------------------------------------------------------------------

def make_access_token(client_id: str) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": client_id, "scope": "mcp", "iat": now, "exp": now + 3600},
        settings.jwt_secret,
        algorithm="HS256",
    )


def make_refresh_token(client_id: str) -> str:
    token = secrets.token_urlsafe(32)
    refresh_tokens[token] = {"client_id": client_id}
    return token


def verify_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])


def pkce_verify(verifier: str, challenge: str, method: str) -> bool:
    if method == "S256":
        digest = hashlib.sha256(verifier.encode()).digest()
        computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return computed == challenge
    return verifier == challenge


# ---------------------------------------------------------------------------
# FastAPI (OAuth + health)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info(f"ClickHouse MCP ready — {settings.clickhouse_host}:{settings.clickhouse_port}")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/.well-known/oauth-authorization-server")
@app.get("/.well-known/openid-configuration")
async def oauth_metadata():
    base = settings.server_url.rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/auth/authorize",
        "token_endpoint": f"{base}/auth/token",
        "registration_endpoint": f"{base}/auth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }


@app.get("/.well-known/oauth-protected-resource")
async def protected_resource():
    base = settings.server_url.rstrip("/")
    return {
        "resource": base,
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["mcp"],
    }


@app.post("/auth/register")
async def register(request: Request):
    body = await request.json()
    cid = secrets.token_urlsafe(16)
    registered_clients[cid] = {
        "client_id": cid,
        "redirect_uris": body.get("redirect_uris", []),
    }
    return {
        "client_id": cid,
        "client_id_issued_at": int(time.time()),
        "redirect_uris": registered_clients[cid]["redirect_uris"],
    }


@app.get("/auth/authorize")
async def authorize(request: Request):
    p = dict(request.query_params)
    for field in ("client_id", "redirect_uri", "response_type", "code_challenge"):
        if field not in p:
            raise HTTPException(400, f"Missing parameter: {field}")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>ClickHouse MCP — Authorize</title>
  <style>
    *{{box-sizing:border-box}} body{{font-family:system-ui,sans-serif;max-width:400px;margin:80px auto;padding:0 24px;color:#111}}
    h2{{margin:0 0 6px}} p{{color:#555;margin:0 0 20px;font-size:14px}}
    input{{width:100%;padding:10px;border:1px solid #ccc;border-radius:6px;font-size:15px;margin-bottom:12px}}
    button{{width:100%;padding:11px;background:#f5a623;border:none;border-radius:6px;font-size:15px;font-weight:600;cursor:pointer}}
    button:hover{{background:#e09410}} .err{{color:#c0392b;font-size:13px;display:none;margin-top:8px}}
  </style>
</head>
<body>
  <h2>ClickHouse MCP</h2>
  <p>Enter the admin token shown in the server logs to grant access.</p>
  <input id="tok" type="password" placeholder="Admin token" autofocus>
  <button onclick="go()">Authorize</button>
  <div class="err" id="err">Invalid token — check server logs.</div>
  <script>
    async function go() {{
      const r = await fetch('/auth/authorize/confirm', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{
          token: document.getElementById('tok').value.trim(),
          client_id: {json.dumps(p.get('client_id', ''))},
          redirect_uri: {json.dumps(p.get('redirect_uri', ''))},
          state: {json.dumps(p.get('state', ''))},
          code_challenge: {json.dumps(p.get('code_challenge', ''))},
          code_challenge_method: {json.dumps(p.get('code_challenge_method', 'S256'))}
        }})
      }});
      if (r.ok) window.location.href = (await r.json()).redirect;
      else document.getElementById('err').style.display = 'block';
    }}
    document.getElementById('tok').addEventListener('keydown', e => e.key === 'Enter' && go());
  </script>
</body>
</html>"""
    return Response(content=html, media_type="text/html")


@app.post("/auth/authorize/confirm")
async def authorize_confirm(request: Request):
    body = await request.json()
    if body.get("token") != settings.admin_token:
        raise HTTPException(401, "Invalid admin token")

    code = secrets.token_urlsafe(32)
    auth_codes[code] = {
        "client_id": body["client_id"],
        "redirect_uri": body["redirect_uri"],
        "code_challenge": body["code_challenge"],
        "code_challenge_method": body.get("code_challenge_method", "S256"),
        "expires_at": time.time() + 300,
    }

    sep = "&" if "?" in body["redirect_uri"] else "?"
    redirect = body["redirect_uri"] + f"{sep}code={code}"
    if body.get("state"):
        redirect += f"&state={body['state']}"
    return {"redirect": redirect}


@app.post("/auth/token")
async def token(request: Request):
    form = await request.form()
    grant = form.get("grant_type")

    if grant == "authorization_code":
        code = str(form.get("code", ""))
        verifier = str(form.get("code_verifier", ""))
        info = auth_codes.pop(code, None)
        if not info or info["expires_at"] < time.time():
            raise HTTPException(400, "Invalid or expired authorization code")
        if not pkce_verify(verifier, info["code_challenge"], info["code_challenge_method"]):
            raise HTTPException(400, "PKCE verification failed")
        client_id = info["client_id"]

    elif grant == "refresh_token":
        rt = str(form.get("refresh_token", ""))
        info = refresh_tokens.pop(rt, None)
        if not info:
            raise HTTPException(400, "Invalid refresh token")
        client_id = info["client_id"]

    else:
        raise HTTPException(400, f"Unsupported grant_type: {grant}")

    return {
        "access_token": make_access_token(client_id),
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": make_refresh_token(client_id),
        "scope": "mcp",
    }


@app.get("/health")
async def health():
    try:
        client = await get_ch_client()
        result = await client.query("SELECT version() AS ver")
        ver = result.named_results()[0]["ver"]
        await client.close()
        return {"status": "ok", "clickhouse_version": ver}
    except Exception as exc:
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)


# ---------------------------------------------------------------------------
# Root ASGI app — routes /mcp to MCP transport, everything else to FastAPI
# ---------------------------------------------------------------------------

class RootApp:
    """Top-level ASGI app: MCP on /mcp, FastAPI everywhere else."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/mcp":
            await self._handle_mcp(scope, receive, send)
        else:
            await app(scope, receive, send)

    @staticmethod
    async def _bearer_from_scope(scope: dict) -> str | None:
        for name, value in scope.get("headers", []):
            if name.lower() == b"authorization":
                v = value.decode()
                if v.startswith("Bearer "):
                    return v.removeprefix("Bearer ").strip()
        return None

    async def _handle_mcp(self, scope, receive, send):
        token = await self._bearer_from_scope(scope)
        if not token:
            await self._reject(send, 401, b"Missing Bearer token")
            return
        try:
            verify_token(token)
        except jwt.PyJWTError as exc:
            await self._reject(send, 401, f"Invalid token: {exc}".encode())
            return

        transport = StreamableHTTPServerTransport(mcp_path="/mcp", is_proxy=False)
        async with transport.connect_sse(scope, receive, send) as (read, write):
            await mcp_server.run(
                read, write, mcp_server.create_initialization_options()
            )

    @staticmethod
    async def _reject(send, status: int, body: bytes):
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": body, "more_body": False})


if __name__ == "__main__":
    uvicorn.run(RootApp(), host="0.0.0.0", port=settings.port)
