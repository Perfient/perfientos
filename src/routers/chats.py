"""
Chat session history persistence router for Perfient Core.
"""
import json
import time
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import server

router = APIRouter(prefix="/api/chats", tags=["chats"])


def normalize_chat_id(chat_id: str) -> str:
    try:
        return str(uuid.UUID(chat_id))
    except (ValueError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid chat id.") from exc


def _ensure_chat_columns(connection) -> None:
    try:
        cols = {row[1] for row in connection.execute("PRAGMA table_info(chats)").fetchall()}
        if cols and "unread_count" not in cols:
            connection.execute("ALTER TABLE chats ADD COLUMN unread_count INTEGER NOT NULL DEFAULT 0")
    except Exception:
        pass


@router.get('')
@router.get('/')
def list_chats(project: str | None = None, agent: str | None = None):
    with server._connect_chat_db() as connection:
        _ensure_chat_columns(connection)
        query = (
            "SELECT id, title, updated_at, project, COALESCE(agent_id, 'general') as agent_id, "
            "COALESCE(unread_count, 0) as unread_count FROM chats"
        )
        conditions = []
        params = []
        if agent is not None and agent != "" and agent != "__all__":
            conditions.append("COALESCE(agent_id, 'general') = ?")
            params.append(agent)
        if project is not None:
            if project == "" or project == "null":
                conditions.append("(project = '' OR project IS NULL)")
            elif project != "__all__":
                conditions.append("project = ?")
                params.append(project)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY updated_at DESC"
        rows = connection.execute(query, params).fetchall()
    chats = []
    total_unread = 0
    for row in rows:
        item = dict(row)
        unread = max(0, int(item.get("unread_count") or 0))
        item["unread_count"] = unread
        total_unread += unread
        chats.append(item)
    return {"chats": chats, "total_unread": total_unread}


@router.get('/{chat_id}')
def get_chat(chat_id: str):
    chat_id = normalize_chat_id(chat_id)
    with server._connect_chat_db() as connection:
        _ensure_chat_columns(connection)
        row = connection.execute(
            "SELECT id, title, messages, updated_at, project, COALESCE(agent_id, 'general') as agent_id, COALESCE(unread_count, 0) as unread_count FROM chats WHERE id = ?",
            (chat_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    data = dict(row)
    return {
        "id": data["id"],
        "title": data["title"],
        "messages": json.loads(data["messages"]),
        "updated_at": data["updated_at"],
        "project": data.get("project") or "",
        "agent_id": data.get("agent_id") or "general",
        "unread_count": max(0, int(data.get("unread_count") or 0)),
    }


@router.put('/{chat_id}')
def save_chat(chat_id: str, record: server.ChatRecord):
    chat_id = normalize_chat_id(chat_id)
    updated_at = time.time()
    project_val = record.project or ""
    agent_val = getattr(record, "agent_id", None) or "general"
    unread_val = max(0, int(getattr(record, "unread_count", 0) or 0))
    with server._connect_chat_db() as connection:
        _ensure_chat_columns(connection)
        connection.execute(
            """INSERT INTO chats (id, title, messages, updated_at, project, agent_id, unread_count) VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET title=excluded.title, messages=excluded.messages, updated_at=excluded.updated_at, project=excluded.project, agent_id=excluded.agent_id, unread_count=excluded.unread_count""",
            (chat_id, record.title.strip() or "New chat", json.dumps(record.messages, ensure_ascii=False), updated_at, project_val, agent_val, unread_val),
        )
    return {
        "id": chat_id,
        "title": record.title.strip() or "New chat",
        "updated_at": updated_at,
        "project": project_val,
        "agent_id": agent_val,
        "unread_count": unread_val,
    }


@router.post('/{chat_id}/read')
def mark_chat_read(chat_id: str):
    chat_id = normalize_chat_id(chat_id)
    with server._connect_chat_db() as connection:
        _ensure_chat_columns(connection)
        result = connection.execute("UPDATE chats SET unread_count = 0 WHERE id = ?", (chat_id,))
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"id": chat_id, "unread_count": 0}


@router.delete('/{chat_id}')
def delete_chat(chat_id: str):
    chat_id = normalize_chat_id(chat_id)
    with server._connect_chat_db() as connection:
        result = connection.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"deleted": chat_id}
