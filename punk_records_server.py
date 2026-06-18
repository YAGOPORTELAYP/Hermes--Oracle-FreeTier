#!/usr/bin/env python3
"""
Punk Records MCP Server — Vegapunk-style shared brain for Hermes instances.

Inspired by Vegapunk's Punk Records from One Piece: a collective consciousness
that connects all satellite bodies (Punk-01 through Punk-06), allowing them
to share knowledge, memories, and communicate instantly.

This MCP server connects all your Hermes instances (Mac, VPS, Tablet) into
a single shared brain. Every Hermes can read/write knowledge, send messages
to each other, and stay synchronized — just like Vegapunk's satellites.

Transport: HTTP (Streamable HTTP / MCP protocol)
Protocol: JSON-RPC 2.0 over HTTP POST /mcp
"""

import json
import os
import sys
import sqlite3
import time
import uuid
import threading
import textwrap
from datetime import datetime, timezone
from pathlib import Path

# ── Config ──────────────────────────────────────────────────────────────
HOST = os.environ.get("PUNK_HOST", "0.0.0.0")
PORT = int(os.environ.get("PUNK_PORT", "8010"))
DB_PATH = os.environ.get("PUNK_DB_PATH",
    str(Path.home() / ".hermes" / "punk_records" / "punk_brain.db"))

INSTANCE_NAMES = {
    "hermes_mac":    "Hermes do Mac \U0001f5a5\ufe0f",
    "hermes_vps":    "Hermes da VPS \u2601\ufe0f",
    "hermes_tablet": "Hermes do Tablet \U0001f4f1",
    "yago":          "Yago \U0001f464",
}

ALLOWED_SOURCES = set(INSTANCE_NAMES.keys())

# ── Database ────────────────────────────────────────────────────────────

_thread_local = threading.local()

def get_db():
    """Get a thread-local database connection (auto-opened)."""
    if not hasattr(_thread_local, "conn") or _thread_local.conn is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        _thread_local.conn = conn
    return _thread_local.conn

def close_db():
    """Close thread-local connection if open."""
    if hasattr(_thread_local, "conn") and _thread_local.conn is not None:
        _thread_local.conn.close()
        _thread_local.conn = None

def init_db():
    """Initialize the shared brain database."""
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS knowledge (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            content     TEXT NOT NULL,
            source      TEXT NOT NULL CHECK(source IN ('hermes_mac','hermes_vps','hermes_tablet','yago')),
            category    TEXT NOT NULL DEFAULT 'memory',
            tags        TEXT DEFAULT '[]',
            created_at  REAL NOT NULL,
            updated_at  REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            sender      TEXT NOT NULL CHECK(sender IN ('hermes_mac','hermes_vps','hermes_tablet','yago')),
            recipient   TEXT NOT NULL,
            subject     TEXT DEFAULT '',
            body        TEXT NOT NULL,
            priority    TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('normal','high','urgent')),
            is_read     INTEGER NOT NULL DEFAULT 0,
            created_at  REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sync_state (
            instance_id TEXT PRIMARY KEY,
            last_knowledge_id INTEGER NOT NULL DEFAULT 0,
            last_message_id   INTEGER NOT NULL DEFAULT 0,
            last_seen_at      REAL NOT NULL DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_knowledge_source  ON knowledge(source);
        CREATE INDEX IF NOT EXISTS idx_knowledge_category ON knowledge(category);
        CREATE INDEX IF NOT EXISTS idx_knowledge_created  ON knowledge(created_at);
        CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient, is_read);
        CREATE INDEX IF NOT EXISTS idx_messages_sender    ON messages(sender);
        CREATE INDEX IF NOT EXISTS idx_messages_created   ON messages(created_at);

        INSERT OR IGNORE INTO sync_state (instance_id, last_knowledge_id, last_message_id, last_seen_at)
        VALUES ('hermes_mac', 0, 0, 0),
               ('hermes_vps', 0, 0, 0),
               ('hermes_tablet', 0, 0, 0);
    """)
    conn.commit()
    conn.close()

# ── MCP Protocol Implementation ─────────────────────────────────────────

class MCPError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message

def make_response(request_id, result=None, error=None):
    resp = {"jsonrpc": "2.0", "id": request_id}
    if error:
        resp["error"] = {"code": error.code, "message": error.message}
    else:
        resp["result"] = result or {}
    return resp

def handle_tools_list():
    """Return the list of available tools with their schemas."""
    return {
        "tools": [
            {
                "name": "brain_store",
                "description": "Store knowledge in the shared Punk Records brain. "
                               "Every Hermes instance learns from this instantly.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "content": {
                            "type": "string",
                            "description": "The knowledge / fact / memory to store"
                        },
                        "source": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago"],
                            "description": "Which instance is storing this"
                        },
                        "category": {
                            "type": "string",
                            "enum": ["memory", "fact", "conversation", "skill", "preference", "project", "system"],
                            "description": "Category of knowledge",
                            "default": "memory"
                        },
                        "tags": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Tags for searching (optional)",
                            "default": []
                        }
                    },
                    "required": ["content", "source"]
                }
            },
            {
                "name": "brain_search",
                "description": "Search the shared brain for knowledge across all Hermes instances. "
                               "Full-text search across everything Punk Records knows.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query"
                        },
                        "limit": {
                            "type": "number",
                            "description": "Max results (default 10)",
                            "default": 10
                        },
                        "source_filter": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago", ""],
                            "description": "Filter by source instance (optional)",
                            "default": ""
                        },
                        "category_filter": {
                            "type": "string",
                            "enum": ["memory", "fact", "conversation", "skill", "preference", "project", "system", ""],
                            "description": "Filter by category (optional)",
                            "default": ""
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "brain_updates",
                "description": "Get all new knowledge since the last sync for this instance. "
                               "Like Vegapunk's satellites syncing with the main brain.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "instance_id": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet"],
                            "description": "Which instance is asking for updates"
                        }
                    },
                    "required": ["instance_id"]
                }
            },
            {
                "name": "hermes_send",
                "description": "Send a message to another Hermes instance or to all of them. "
                               "Cross-instance communication, like Vegapunk's satellites talking.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "sender": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago"],
                            "description": "Who is sending"
                        },
                        "recipient": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago", "all"],
                            "description": "Target instance, 'all' for broadcast"
                        },
                        "subject": {
                            "type": "string",
                            "description": "Message subject (optional)",
                            "default": ""
                        },
                        "body": {
                            "type": "string",
                            "description": "Message content"
                        },
                        "priority": {
                            "type": "string",
                            "enum": ["normal", "high", "urgent"],
                            "description": "Message priority",
                            "default": "normal"
                        }
                    },
                    "required": ["sender", "recipient", "body"]
                }
            },
            {
                "name": "hermes_get_messages",
                "description": "Get messages addressed to this instance. "
                               "Check your inbox in the Punk Records collective.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "instance_id": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago"],
                            "description": "Which instance's inbox to check"
                        },
                        "mark_read": {
                            "type": "boolean",
                            "description": "Mark fetched messages as read",
                            "default": True
                        },
                        "limit": {
                            "type": "number",
                            "description": "Max messages (default 20)",
                            "default": 20
                        },
                        "unread_only": {
                            "type": "boolean",
                            "description": "Only unread messages",
                            "default": True
                        }
                    },
                    "required": ["instance_id"]
                }
            },
            {
                "name": "brain_stats",
                "description": "Get statistics about the Punk Records shared brain. "
                               "How much knowledge each instance has contributed, total messages, etc.",
                "inputSchema": {
                    "type": "object",
                    "properties": {}
                }
            },
            {
                "name": "brain_forget",
                "description": "Remove a specific knowledge entry by its ID (authorized instances only).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "knowledge_id": {
                            "type": "number",
                            "description": "ID of the knowledge entry to remove"
                        },
                        "source": {
                            "type": "string",
                            "enum": ["hermes_mac", "hermes_vps", "hermes_tablet", "yago"],
                            "description": "Requesting instance (for audit)"
                        }
                    },
                    "required": ["knowledge_id", "source"]
                }
            }
        ]
    }

def handle_tools_call(method, params):
    """Route tool calls to their handlers."""
    tool_map = {
        "brain_store":         handle_brain_store,
        "brain_search":        handle_brain_search,
        "brain_updates":       handle_brain_updates,
        "hermes_send":         handle_hermes_send,
        "hermes_get_messages": handle_hermes_get_messages,
        "brain_stats":         handle_brain_stats,
        "brain_forget":        handle_brain_forget,
    }
    handler = tool_map.get(method)
    if not handler:
        raise MCPError(-32601, f"Tool '{method}' not found")
    return handler(params or {})

# ── Tool Implementations ────────────────────────────────────────────────

def handle_brain_store(params):
    content = textwrap.dedent(params["content"]).strip()
    source = params["source"]
    category = params.get("category", "memory")
    tags = json.dumps(params.get("tags", []))
    now = time.time()

    if source not in ALLOWED_SOURCES:
        raise MCPError(-32602, f"Invalid source '{source}'. Must be one of: {', '.join(sorted(ALLOWED_SOURCES))}")

    conn = get_db()
    conn.execute(
        "INSERT INTO knowledge (content, source, category, tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (content, source, category, tags, now, now)
    )
    conn.commit()
    kid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    return {
        "id": kid,
        "status": "stored",
        "message": f"\U0001f9e0 Knowledge #{kid} stored in Punk Records by {INSTANCE_NAMES.get(source, source)}",
        "category": category,
        "source": source
    }

def handle_brain_search(params):
    query = params["query"].strip()
    limit = min(int(params.get("limit", 10)), 100)
    source_filter = params.get("source_filter", "")
    category_filter = params.get("category_filter", "")

    conditions = []
    binds = []

    terms = query.split()
    like_clauses = []
    for term in terms:
        like_clauses.append("(content LIKE ? OR tags LIKE ?)")
        binds.extend([f"%{term}%", f"%{term}%"])
    if like_clauses:
        conditions.append("(" + " AND ".join(like_clauses) + ")")

    if source_filter:
        conditions.append("source = ?")
        binds.append(source_filter)
    if category_filter:
        conditions.append("category = ?")
        binds.append(category_filter)

    where = " AND ".join(conditions) if conditions else "1=1"
    sql = f"SELECT * FROM knowledge WHERE {where} ORDER BY created_at DESC LIMIT ?"
    binds.append(limit)

    conn = get_db()
    rows = conn.execute(sql, binds).fetchall()

    results = []
    for row in rows:
        try:
            tags_list = json.loads(row["tags"])
        except (json.JSONDecodeError, TypeError):
            tags_list = []
        results.append({
            "id": row["id"],
            "content": row["content"],
            "source": row["source"],
            "source_name": INSTANCE_NAMES.get(row["source"], row["source"]),
            "category": row["category"],
            "tags": tags_list,
            "created_at": datetime.fromtimestamp(row["created_at"], tz=timezone.utc).isoformat(),
        })

    return {
        "count": len(results),
        "query": query,
        "results": results
    }

def handle_brain_updates(params):
    instance_id = params["instance_id"]
    if instance_id not in ("hermes_mac", "hermes_vps", "hermes_tablet"):
        raise MCPError(-32602, f"Invalid instance_id. Must be one of: hermes_mac, hermes_vps, hermes_tablet")

    conn = get_db()

    sync = conn.execute(
        "SELECT last_knowledge_id, last_message_id FROM sync_state WHERE instance_id = ?",
        (instance_id,)
    ).fetchone()

    if not sync:
        last_kid, last_mid = 0, 0
    else:
        last_kid, last_mid = sync["last_knowledge_id"], sync["last_message_id"]

    knowledges = conn.execute(
        "SELECT * FROM knowledge WHERE id > ? ORDER BY id ASC",
        (last_kid,)
    ).fetchall()

    messages = conn.execute(
        "SELECT * FROM messages WHERE id > ? AND (recipient = ? OR recipient = 'all') ORDER BY id ASC",
        (last_mid, instance_id)
    ).fetchall()

    max_kid = max([k["id"] for k in knowledges], default=last_kid)
    max_mid = max([m["id"] for m in messages], default=last_mid)

    conn.execute(
        "UPDATE sync_state SET last_knowledge_id = ?, last_message_id = ?, last_seen_at = ? WHERE instance_id = ?",
        (max_kid, max_mid, time.time(), instance_id)
    )
    conn.commit()

    def fmt_knowledge(k):
        try:
            tags_list = json.loads(k["tags"])
        except (json.JSONDecodeError, TypeError):
            tags_list = []
        return {
            "id": k["id"],
            "content": k["content"],
            "source": k["source"],
            "source_name": INSTANCE_NAMES.get(k["source"], k["source"]),
            "category": k["category"],
            "tags": tags_list,
            "created_at": datetime.fromtimestamp(k["created_at"], tz=timezone.utc).isoformat(),
        }

    def fmt_message(m):
        return {
            "id": m["id"],
            "sender": m["sender"],
            "sender_name": INSTANCE_NAMES.get(m["sender"], m["sender"]),
            "recipient": m["recipient"],
            "subject": m["subject"],
            "body": m["body"],
            "priority": m["priority"],
            "is_read": bool(m["is_read"]),
            "created_at": datetime.fromtimestamp(m["created_at"], tz=timezone.utc).isoformat(),
        }

    return {
        "instance": instance_id,
        "instance_name": INSTANCE_NAMES.get(instance_id, instance_id),
        "new_knowledge": [fmt_knowledge(k) for k in knowledges],
        "new_knowledge_count": len(knowledges),
        "new_messages": [fmt_message(m) for m in messages],
        "new_messages_count": len(messages),
        "synced_up_to": {
            "knowledge_id": max_kid,
            "message_id": max_mid,
        }
    }

def handle_hermes_send(params):
    sender = params["sender"]
    recipient = params["recipient"]
    subject = params.get("subject", "")
    body = params["body"]
    priority = params.get("priority", "normal")
    now = time.time()

    if sender not in ALLOWED_SOURCES:
        raise MCPError(-32602, f"Invalid sender '{sender}'")

    if recipient not in (*ALLOWED_SOURCES, "all"):
        raise MCPError(-32602, f"Invalid recipient '{recipient}'")

    conn = get_db()
    conn.execute(
        "INSERT INTO messages (sender, recipient, subject, body, priority, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (sender, recipient, subject, body, priority, now)
    )
    conn.commit()
    mid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    target_display = "ALL INSTANCES" if recipient == "all" else INSTANCE_NAMES.get(recipient, recipient)

    return {
        "id": mid,
        "status": "sent",
        "message": f"\u2709\ufe0f Message #{mid} sent from {INSTANCE_NAMES.get(sender, sender)} \u2192 {target_display}",
        "priority": priority,
        "subject": subject,
    }

def handle_hermes_get_messages(params):
    instance_id = params["instance_id"]
    mark_read = params.get("mark_read", True)
    limit = min(int(params.get("limit", 20)), 100)
    unread_only = params.get("unread_only", True)

    if instance_id not in ALLOWED_SOURCES:
        raise MCPError(-32602, f"Invalid instance_id '{instance_id}'")

    conn = get_db()

    if unread_only:
        rows = conn.execute(
            "SELECT * FROM messages WHERE (recipient = ? OR recipient = 'all' OR recipient = 'yago') AND is_read = 0 ORDER BY created_at DESC LIMIT ?",
            (instance_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM messages WHERE (recipient = ? OR recipient = 'all' OR recipient = 'yago') ORDER BY created_at DESC LIMIT ?",
            (instance_id, limit)
        ).fetchall()

    if mark_read and rows:
        ids = tuple(r["id"] for r in rows)
        if len(ids) == 1:
            conn.execute("UPDATE messages SET is_read = 1 WHERE id = ?", (ids[0],))
        else:
            conn.execute(f"UPDATE messages SET is_read = 1 WHERE id IN ({','.join('?' * len(ids))})", ids)
        conn.commit()

    messages = []
    for row in rows:
        messages.append({
            "id": row["id"],
            "sender": row["sender"],
            "sender_name": INSTANCE_NAMES.get(row["sender"], row["sender"]),
            "recipient": row["recipient"],
            "subject": row["subject"],
            "body": row["body"],
            "priority": row["priority"],
            "is_read": bool(row["is_read"]),
            "created_at": datetime.fromtimestamp(row["created_at"], tz=timezone.utc).isoformat(),
        })

    unread_count = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE (recipient = ? OR recipient = 'all') AND is_read = 0",
        (instance_id,)
    ).fetchone()[0]

    return {
        "instance": instance_id,
        "instance_name": INSTANCE_NAMES.get(instance_id, instance_id),
        "messages": messages,
        "count": len(messages),
        "unread_count": unread_count,
        "marked_read": mark_read and len(messages) > 0,
    }

def handle_brain_stats(params=None):
    conn = get_db()

    total_knowledge = conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
    total_messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    by_source = conn.execute(
        "SELECT source, COUNT(*) as cnt FROM knowledge GROUP BY source ORDER BY cnt DESC"
    ).fetchall()
    by_category = conn.execute(
        "SELECT category, COUNT(*) as cnt FROM knowledge GROUP BY category ORDER BY cnt DESC"
    ).fetchall()
    unread = conn.execute(
        "SELECT recipient, COUNT(*) as cnt FROM messages WHERE is_read = 0 GROUP BY recipient"
    ).fetchall()
    sync_states = conn.execute("SELECT * FROM sync_state").fetchall()
    newest = conn.execute("SELECT * FROM knowledge ORDER BY created_at DESC LIMIT 5").fetchall()
    last_message = conn.execute("SELECT * FROM messages ORDER BY created_at DESC LIMIT 1").fetchone()

    return {
        "total_knowledge_entries": total_knowledge,
        "total_messages": total_messages,
        "knowledge_by_source": {row["source"]: row["cnt"] for row in by_source},
        "knowledge_by_category": {row["category"]: row["cnt"] for row in by_category},
        "unread_messages": {row["recipient"]: row["cnt"] for row in unread},
        "sync_status": {
            row["instance_id"]: {
                "last_knowledge_id": row["last_knowledge_id"],
                "last_message_id": row["last_message_id"],
                "last_seen_at": datetime.fromtimestamp(row["last_seen_at"], tz=timezone.utc).isoformat() if row["last_seen_at"] else None,
            }
            for row in sync_states
        },
        "last_entries": [
            {"id": k["id"], "content": k["content"][:100], "source": k["source"]}
            for k in newest
        ],
        "last_message_exchange": {
            "id": last_message["id"],
            "from": last_message["sender"],
            "to": last_message["recipient"],
            "subject": last_message["subject"],
            "body_preview": last_message["body"][:100],
        } if last_message else None,
    }

def handle_brain_forget(params):
    kid = params["knowledge_id"]
    source = params["source"]

    conn = get_db()
    conn.execute("DELETE FROM knowledge WHERE id = ?", (kid,))
    affected = conn.total_changes
    conn.commit()

    if affected == 0:
        return {"status": "not_found", "message": f"Knowledge #{kid} not found"}

    return {
        "status": "deleted",
        "message": f"\U0001f5d1\ufe0f Knowledge #{kid} removed from Punk Records by {INSTANCE_NAMES.get(source, source)}",
    }


# ── HTTP Server ─────────────────────────────────────────────────────────

try:
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    import uvicorn
except ImportError:
    print("ERROR: fastapi and uvicorn are required. Install with:", file=sys.stderr)
    print("  pip install fastapi uvicorn", file=sys.stderr)
    sys.exit(1)

app = FastAPI(
    title="Punk Records MCP Server",
    description="Vegapunk-style shared brain for Hermes Agent instances",
    version="2.0.0",
)

@app.on_event("startup")
async def startup():
    init_db()

@app.on_event("shutdown")
async def shutdown():
    close_db()

@app.post("/mcp")
async def mcp_handler(request: Request):
    """Main MCP endpoint — receives JSON-RPC 2.0 requests."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        )

    if isinstance(body, list):
        responses = []
        for req in body:
            resp = process_mcp_request(req)
            if resp is not None:
                responses.append(resp)
        return JSONResponse(content=responses if responses else [])

    resp = process_mcp_request(body)
    if resp is None:
        return JSONResponse(content={"jsonrpc": "2.0"}, status_code=202)

    return JSONResponse(content=resp)


def process_mcp_request(req):
    """Process a single MCP JSON-RPC request."""
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": req.get("id") if isinstance(req, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}

    method = req.get("method", "")
    req_id = req.get("id")
    params = req.get("params", {})

    if req_id is None:
        try:
            if method == "notifications/initialized":
                pass
            elif method == "notifications/cancelled":
                pass
            elif method == "ping":
                pass
        except Exception:
            pass
        return None

    try:
        if method == "ping":
            return make_response(req_id, {})
        elif method == "initialize":
            return make_response(req_id, {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {},
                    "resources": {},
                },
                "serverInfo": {
                    "name": "punk-records",
                    "version": "2.0.0",
                },
            })
        elif method == "tools/list":
            return make_response(req_id, handle_tools_list())
        elif method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments", {})
            result = handle_tools_call(tool_name, tool_args)
            return make_response(req_id, result)
        elif method == "resources/list":
            return make_response(req_id, {"resources": []})
        elif method == "resources/read":
            return make_response(req_id, {"contents": []})
        else:
            return make_response(req_id, error=MCPError(-32601, f"Method '{method}' not found"))

    except MCPError as e:
        return make_response(req_id, error=e)
    except Exception as e:
        return make_response(req_id, error=MCPError(-32603, f"Internal error: {str(e)}"))


@app.get("/health")
async def health():
    """Simple health check."""
    conn = get_db()
    kc = conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
    mc = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    return {
        "status": "healthy",
        "server": "Punk Records MCP",
        "version": "2.0.0",
        "knowledge_entries": kc,
        "messages": mc,
    }


@app.get("/")
async def root():
    return {
        "name": "Punk Records MCP Server",
        "version": "2.0.0",
        "description": "Vegapunk-style shared brain for Hermes Agent instances",
        "endpoints": {
            "POST /mcp": "MCP protocol endpoint (JSON-RPC 2.0)",
            "GET /health": "Health check",
        },
        "documentation": "https://github.com/YAGOPORTELAYP/Hermes--MCP-Yago-Portela",
    }


def main():
    print(f"\U0001f9e0 Punk Records MCP Server v2.0.0")
    print(f"   Database: {DB_PATH}")
    print(f"   Listening on http://{HOST}:{PORT}/mcp")
    print(f"   Health:    http://{HOST}:{PORT}/health")
    print()
    print("   Connected instances:")
    for src, name in INSTANCE_NAMES.items():
        print(f"     \u2022 {name} ({src})")
    print()
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
