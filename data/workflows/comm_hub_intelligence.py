"""
Communication Hub intelligence helpers for syncing, digesting, extracting action items
and reminders, and building a searchable Knowledge Base in PerfientOS.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ACTION_KEYWORDS = (
    "please",
    "action",
    "todo",
    "to-do",
    "review",
    "approve",
    "send",
    "reply",
    "asap",
    "urgent",
    "need",
    "follow up",
    "follow-up",
    "submit",
    "deliver",
    "confirm",
    "sign",
    "prepare",
    "update",
)

_ACTION_PHRASES_RE = re.compile(
    r"(?i)(?:"
    r"\baction\s+(?:advised|required|needed)\b"
    r"|\b(?:todo|to-do|urgent|asap)\b"
    r"|\bfollow[- ]?up\b"
    r"|\b(?:you|we|team)\s+(?:need|needs|must)\s+to\b"
    r"|\b(?:please\s+)?(?:review|approve|send|confirm|sign|submit|rotate|complete|prepare|upgrade|schedule|respond|reply\s+with)\b"
    r"|\bupdate\s+(?:your|the|privacy|billing|account|security)\b"
    r"|\bdeadline\b"
    r"|\bexpires?\b"
    r")"
)

_NOISE_BOILERPLATE_RE = re.compile(
    r"(?i)(?:"
    r"nothing\s+more\s+(?:you\s+)?need\s+to\s+do"
    r"|no\s+action\s+(?:is\s+)?(?:needed|required)"
    r"|if\s+you\s+have\s+(?:any\s+)?questions"
    r"|in\s+case\s+of\s+(?:any\s+)?queries"
    r"|would\s+rather\s+not\s+be\s+on\s+the\s+list"
    r"|reply\s+and\s+we\s+will\s+remove"
    r"|just\s+reply\s+to\s+this\s+email"
    r"|reply\s+to\s+this\s+message"
    r"|please\s+note\s+that"
    r"|please\s+log\s+in\s+to"
    r"|\bunsubscribe\b"
    r"|view\s+in\s+browser"
    r"|this\s+is\s+an\s+automated"
    r")"
)

_PROMO_BROADCAST_RE = re.compile(
    r"(?i)(?:"
    r"asset\s+highlights\s+of"
    r"|senior\s+secured\s+bond"
    r"|\bytm\b"
    r"|credit\s+score\s+is\s+ready"
    r"|equity\s+ipo\s+launches"
    r"|additional\s+returns\s+on\s+all\s+bonds"
    r"|offer\s+is\s+launching"
    r"|explore\s+.+\s+bonds\s+on"
    r"|limited[- ]time\s+offer"
    r")"
)

_PAST_ONLY_RE = re.compile(
    r"(?i)(?:\blast\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week|month)\b|\byesterday\b|\bclosed\s+on\b)"
)
_FUTURE_CUE_RE = re.compile(
    r"(?i)\b(?:tomorrow|today|deadline|due|upcoming|next|before|starting|expires?|on\s+20\d{2}-\d{2}-\d{2})\b"
)

_URL_ANGLE_RE = re.compile(r"<(?:https?://|mailto:)[^>\s]*>?", re.IGNORECASE)
_URL_BARE_RE = re.compile(r"(?:https?://|mailto:)\S+", re.IGNORECASE)


def _clean_text(text: Any) -> str:
    """Collapse newlines/URLs/raw markdown noise into clean single-line text."""
    s = str(text or "")
    s = _URL_ANGLE_RE.sub("", s)
    s = _URL_BARE_RE.sub("", s)
    s = s.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("\t", " ")
    s = re.sub(r"[*_~`]+", "", s)
    s = re.sub(r"^[\s•\-–—·:|]+", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _truncate_words(text: Any, max_len: int) -> str:
    """Clean text and truncate cleanly on a word boundary with ellipsis."""
    cleaned = _clean_text(text)
    if len(cleaned) <= max_len:
        return cleaned
    cutoff = cleaned[:max_len].rstrip()
    space_idx = cutoff.rfind(" ")
    if space_idx >= int(max_len * 0.6):
        cutoff = cutoff[:space_idx]
    cutoff = cutoff.rstrip(" .,-:;•([{").strip()
    return f"{cutoff}…" if cutoff else cleaned[: max_len - 1] + "…"


def _format_sender_name(raw_sender: Any) -> str:
    """Extract clean display name from RFC-style `'Name' <email>` sender strings."""
    raw = str(raw_sender or "").strip()
    if not raw:
        return "Unknown"
    angle_match = re.match(r'^"?([^"<]+?)"?\s*<([^>]+)>\s*$', raw)
    if angle_match:
        name = _clean_text(angle_match.group(1).strip(' "\''))
        if name:
            return name
        return _clean_text(angle_match.group(2))
    cleaned = _clean_text(raw.strip(' "\'<>'))
    return cleaned or "Unknown"


def _format_whatsapp_peer(peer_name: Any, peer_number: Any) -> str:
    """Format a WhatsApp peer/group identifier cleanly without exposing system JID '0' or huge raw LIDs."""
    name_clean = _clean_text(peer_name)
    num_clean = _clean_text(peer_number)
    if name_clean and re.search(r"[A-Za-z]", name_clean):
        return name_clean
    raw_id = name_clean or num_clean
    raw_id = re.sub(r"@.*$", "", raw_id).strip()
    digits = re.sub(r"\D", "", raw_id)
    if not digits or digits == "0":
        return ""
    if digits.startswith("120363") and len(digits) >= 15:
        return f"WhatsApp Group (…{digits[-4:]})"
    if len(digits) >= 14:
        return f"WhatsApp Contact (…{digits[-4:]})"
    if len(digits) >= 10:
        return f"+{digits}"
    return raw_id

_REMINDER_CUES_RE = re.compile(
    r"(?i)\b(?:"
    r"deadline|due(?:\s+by|\s+on)?|tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"meeting|call|reminder|remind|expires|expiration|renewal|renew|schedule|scheduled|appointment|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
    r")\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}:\d{2}(?:\s*(?:am|pm))?\b",
    re.IGNORECASE,
)

_PRIORITY_URGENT_RE = re.compile(r"(?i)\b(urgent|asap|immediately|critical|high priority|blocker)\b")
_DATE_EXTRACT_RE = re.compile(
    r"(?i)(\b\d{4}-\d{2}-\d{2}(?:\s+\d{1,2}:\d{2}(?:\s*(?:am|pm))?)?\b"
    r"|\b(?:tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b(?:\s+at\s+\d{1,2}:\d{2}(?:\s*(?:am|pm))?)?"
    r"|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b"
    r"|\b\d{1,2}:\d{2}\s*(?:am|pm)\b)"
)


def get_comm_hub_module() -> Any | None:
    """Load and return the Communication Hub backend module via AppManager."""
    try:
        from core.apps.manager import app_manager

        return app_manager.get_app_module("communication-hub")
    except Exception as exc:
        logger.warning("Could not load communication-hub module: %s", exc)
        return None


def _resolve_active_data_dir() -> Path:
    """Resolve the active DATA_DIR dynamically, respecting test overrides on server.DATA_DIR."""
    server_mod = sys.modules.get("server")
    if server_mod is not None and getattr(server_mod, "DATA_DIR", None):
        return Path(str(server_mod.DATA_DIR)).resolve()
    env_dir = os.environ.get("DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    try:
        import core.config as core_config

        return Path(core_config.DATA_DIR).resolve()
    except Exception:
        return Path("/data").resolve()


def resolve_kb_root(destination_path: str = "Documents/Communication_Hub_KB") -> tuple[Path, Path]:
    """Resolve (data_root, kb_dir) safely within DATA_DIR."""
    data_root = _resolve_active_data_dir()
    raw = (destination_path or "Documents/Communication_Hub_KB").strip().replace("\\", "/")
    raw = raw.lstrip("/")
    if raw.lower().startswith("data/"):
        raw = raw[5:]
    raw = raw.strip("/") or "Documents/Communication_Hub_KB"

    kb_dir = (data_root / raw).resolve()
    try:
        kb_dir.relative_to(data_root)
    except ValueError as exc:
        raise ValueError(f"Destination path '{destination_path}' is outside Perfient storage root.") from exc
    return data_root, kb_dir


def _format_ts(ts: Any) -> str:
    try:
        val = float(ts)
        if val > 0:
            return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OSError):
        pass
    return ""


def format_communications_for_prompt(step_results: dict[str, Any], max_chars: int = 24000) -> str:
    """Format Communication Hub sync results, emails, and WhatsApp messages for LLM analysis."""
    parts: list[str] = []

    sync_email = step_results.get("sync_email_accounts")
    sync_wa = step_results.get("sync_whatsapp_accounts")
    if sync_email or sync_wa:
        parts.append("## Sync Status")
        if sync_email is not None:
            parts.append(f"- Email Sync: {json.dumps(sync_email, ensure_ascii=False, default=str)}")
        if sync_wa is not None:
            parts.append(f"- WhatsApp Sync: {json.dumps(sync_wa, ensure_ascii=False, default=str)}")

    emails_out = step_results.get("read_emails")
    emails: list[dict[str, Any]] = []
    if isinstance(emails_out, dict):
        emails = list(emails_out.get("emails") or [])

    parts.append(f"\n## Emails ({len(emails)} message(s))")
    if not emails:
        parts.append("No emails available.")
    else:
        for idx, em in enumerate(emails, start=1):
            acct = em.get("account_label") or em.get("account_id") or "default"
            sender = em.get("sender") or "Unknown"
            subject = em.get("subject") or "(No Subject)"
            date_str = em.get("date_str") or _format_ts(em.get("received_at"))
            body = str(em.get("body_text") or em.get("preview") or "").strip()
            parts.append(
                f"### Email {idx} [id={em.get('id', '')}]\n"
                f"Account: {acct}\nFrom: {sender}\nDate: {date_str}\n"
                f"Subject: {subject}\nRead: {bool(em.get('is_read'))}\n"
                f"Body:\n{body[:2000]}"
            )

    wa_out = step_results.get("read_whatsapp_messages")
    wa_msgs: list[dict[str, Any]] = []
    if isinstance(wa_out, dict):
        wa_msgs = list(wa_out.get("messages") or [])

    parts.append(f"\n## WhatsApp Messages ({len(wa_msgs)} message(s))")
    if not wa_msgs:
        parts.append("No WhatsApp messages available.")
    else:
        for idx, msg in enumerate(wa_msgs, start=1):
            acct = msg.get("account_label") or msg.get("account_id") or "default"
            direction = msg.get("direction") or "inbound"
            peer_name = msg.get("peer_name") or ""
            peer_num = msg.get("peer_number") or ""
            peer_disp = f"{peer_name} ({peer_num})".strip() if peer_name else peer_num
            ts_str = _format_ts(msg.get("timestamp"))
            body = str(msg.get("body") or "").strip()
            parts.append(
                f"### WhatsApp {idx} [id={msg.get('id', '')}]\n"
                f"Account: {acct} | Direction: {direction} | Contact: {peer_disp} | Time: {ts_str}\n"
                f"Message: {body[:1500]}"
            )

    text = "\n".join(parts)
    if len(text) > max_chars:
        return text[:max_chars] + "\n...[truncated due to context budget]"
    return text


def _normalize_action_item(item: Any) -> dict[str, Any] | None:
    if isinstance(item, str):
        title = _truncate_words(item, 160)
        if not title:
            return None
        return {
            "title": title,
            "owner": "",
            "priority": "medium",
            "due_date": "",
            "source_channel": "communication-hub",
            "source_ref": "",
            "details": "",
            "status": "open",
        }
    if not isinstance(item, dict):
        return None
    title = _truncate_words(item.get("title") or item.get("task") or item.get("action") or "", 160)
    if not title:
        return None
    priority = str(item.get("priority") or "medium").strip().lower()
    if priority not in {"low", "medium", "high", "urgent"}:
        priority = "medium"
    return {
        "title": title,
        "owner": _clean_text(item.get("owner") or item.get("assignee") or ""),
        "priority": priority,
        "due_date": _clean_text(item.get("due_date") or item.get("due") or ""),
        "source_channel": str(item.get("source_channel") or item.get("channel") or "communication-hub").strip(),
        "source_ref": _clean_text(item.get("source_ref") or item.get("source") or ""),
        "details": _clean_text(item.get("details") or item.get("description") or ""),
        "status": str(item.get("status") or "open").strip() or "open",
    }


def _normalize_reminder(item: Any) -> dict[str, Any] | None:
    if isinstance(item, str):
        title = _truncate_words(item, 160)
        if not title:
            return None
        return {
            "title": title,
            "remind_at": "",
            "source_channel": "communication-hub",
            "source_ref": "",
            "notes": "",
            "status": "pending",
        }
    if not isinstance(item, dict):
        return None
    title = _truncate_words(item.get("title") or item.get("reminder") or item.get("event") or "", 160)
    if not title:
        return None
    return {
        "title": title,
        "remind_at": _clean_text(item.get("remind_at") or item.get("when") or item.get("due_date") or ""),
        "source_channel": str(item.get("source_channel") or item.get("channel") or "communication-hub").strip(),
        "source_ref": _clean_text(item.get("source_ref") or item.get("source") or ""),
        "notes": _clean_text(item.get("notes") or item.get("details") or ""),
        "status": str(item.get("status") or "pending").strip() or "pending",
    }


def _normalize_kb_entry(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    title = _truncate_words(item.get("title") or item.get("topic") or "", 140)
    if not title:
        return None
    raw_tags = item.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [_clean_text(t) for t in raw_tags.split(",") if _clean_text(t)]
    elif isinstance(raw_tags, list):
        tags = [_clean_text(t) for t in raw_tags if _clean_text(t)]
    else:
        tags = []

    raw_facts = item.get("facts") or item.get("key_points") or []
    if isinstance(raw_facts, str):
        cf = _truncate_words(raw_facts, 240)
        facts = [cf] if cf else []
    elif isinstance(raw_facts, list):
        facts = [_truncate_words(f, 240) for f in raw_facts if _truncate_words(f, 240)]
    else:
        facts = []

    return {
        "title": title,
        "category": _clean_text(item.get("category") or "Communications") or "Communications",
        "tags": tags,
        "summary": _truncate_words(item.get("summary") or item.get("content") or "", 220),
        "facts": facts,
        "source_channel": str(item.get("source_channel") or item.get("channel") or "communication-hub").strip(),
        "source_ref": _clean_text(item.get("source_ref") or item.get("source") or ""),
    }


def normalize_analysis_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize any parsed analysis mapping into the canonical digest schema."""
    summary = str(data.get("summary") or data.get("executive_summary") or "").strip()
    action_items = [
        norm for raw in (data.get("action_items") or []) if (norm := _normalize_action_item(raw)) is not None
    ]
    reminders = [
        norm for raw in (data.get("reminders") or []) if (norm := _normalize_reminder(raw)) is not None
    ]
    knowledge_base = [
        norm for raw in (data.get("knowledge_base") or []) if (norm := _normalize_kb_entry(raw)) is not None
    ]
    result = {
        "summary": summary,
        "action_items": action_items,
        "reminders": reminders,
        "knowledge_base": knowledge_base,
    }
    if data.get("analysis_mode"):
        result["analysis_mode"] = str(data["analysis_mode"])
    if data.get("llm_error"):
        result["llm_error"] = str(data["llm_error"])
    return result


def parse_analysis_payload(raw_output: Any) -> dict[str, Any] | None:
    """Parse structured JSON (including fenced markdown JSON) from an LLM response."""
    if isinstance(raw_output, dict):
        if any(k in raw_output for k in ("summary", "action_items", "reminders", "knowledge_base")):
            return normalize_analysis_dict(raw_output)
        if "content" in raw_output:
            raw_output = raw_output["content"]
        else:
            return None

    if not isinstance(raw_output, str):
        return None

    text = raw_output.strip()
    if not text:
        return None

    # Strip markdown code fences if present
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    parsed = None
    try:
        parsed = json.loads(text)
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
            except Exception:
                parsed = None

    if not isinstance(parsed, dict):
        return None
    if not any(k in parsed for k in ("summary", "action_items", "reminders", "knowledge_base")):
        return None
    return normalize_analysis_dict(parsed)


def _split_sentences(text: str) -> list[str]:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", clean) if s.strip()]


def _extract_due_cue(text: str) -> str:
    match = _DATE_EXTRACT_RE.search(text or "")
    return match.group(1).strip() if match else ""


def _infer_priority(text: str) -> str:
    if _PRIORITY_URGENT_RE.search(text or ""):
        return "high"
    return "medium"


def build_deterministic_digest(
    emails: list[dict[str, Any]],
    whatsapp_messages: list[dict[str, Any]],
    sync_info: dict[str, Any] | None = None,
    llm_error: str | None = None,
) -> dict[str, Any]:
    """Deterministic local fallback extractor producing clean, noise-filtered digests."""
    email_accounts = {str(e.get("account_label") or e.get("account_id") or "default") for e in emails}
    wa_accounts = {str(m.get("account_label") or m.get("account_id") or "default") for m in whatsapp_messages}
    unread_emails = sum(1 for e in emails if not e.get("is_read"))
    inbound_wa = sum(1 for m in whatsapp_messages if (m.get("direction") or "inbound") == "inbound")

    action_items: list[dict[str, Any]] = []
    reminders: list[dict[str, Any]] = []
    knowledge_base: list[dict[str, Any]] = []

    seen_actions: set[str] = set()
    seen_reminders: set[str] = set()
    seen_reminder_slots: set[tuple[str, str]] = set()
    promo_filtered_count = 0

    # Process Emails grouped by cleaned subject
    emails_by_subject: dict[str, list[dict[str, Any]]] = {}
    unique_topics: list[str] = []
    seen_topic_keys: set[str] = set()

    for em in emails:
        subject = _clean_text(em.get("subject") or "Email Thread") or "Email Thread"
        sender_raw = str(em.get("sender") or "Unknown").strip()
        sender_name = _format_sender_name(sender_raw)
        body_raw = str(em.get("body_text") or em.get("preview") or "").strip()
        source_ref = f"{sender_name} — {subject}"
        emails_by_subject.setdefault(subject, []).append(em)

        topic_key = subject.lower()
        if topic_key not in seen_topic_keys and len(unique_topics) < 5:
            seen_topic_keys.add(topic_key)
            unique_topics.append(f"{_truncate_words(subject, 75)} (*{sender_name}*)")

        thread_actions: list[dict[str, Any]] = []
        thread_reminders: list[dict[str, Any]] = []
        for raw_sentence in _split_sentences(f"{subject}. {body_raw}"):
            sentence = _clean_text(raw_sentence)
            if len(sentence) < 12 or _NOISE_BOILERPLATE_RE.search(sentence):
                continue
            if _PROMO_BROADCAST_RE.search(sentence):
                promo_filtered_count += 1
                continue

            if _ACTION_PHRASES_RE.search(sentence):
                key = sentence[:100].lower()
                if key not in seen_actions:
                    seen_actions.add(key)
                    thread_actions.append(
                        {
                            "title": _truncate_words(sentence, 130),
                            "owner": sender_name,
                            "priority": _infer_priority(sentence),
                            "due_date": _extract_due_cue(sentence),
                            "source_channel": "email",
                            "source_ref": source_ref,
                            "details": _truncate_words(body_raw, 220),
                            "status": "open",
                        }
                    )

            if _REMINDER_CUES_RE.search(sentence):
                if _PAST_ONLY_RE.search(sentence) and not _FUTURE_CUE_RE.search(sentence):
                    continue
                due_cue = _extract_due_cue(sentence)
                key = sentence[:100].lower()
                slot_key = (source_ref.lower(), due_cue.lower())
                if key not in seen_reminders and (not due_cue or slot_key not in seen_reminder_slots):
                    seen_reminders.add(key)
                    if due_cue:
                        seen_reminder_slots.add(slot_key)
                    thread_reminders.append(
                        {
                            "title": _truncate_words(sentence, 130),
                            "remind_at": due_cue,
                            "source_channel": "email",
                            "source_ref": source_ref,
                            "notes": f"From {sender_name}",
                            "status": "pending",
                        }
                    )

        thread_actions.sort(key=lambda it: (0 if it["priority"] == "high" else 1, 0 if it["due_date"] else 1))
        action_items.extend(thread_actions[:2])
        thread_reminders.sort(key=lambda it: 0 if it["remind_at"] else 1)
        reminders.extend(thread_reminders[:2])

    for subject, thread in emails_by_subject.items():
        facts: list[str] = []
        senders: list[str] = []
        for em in thread:
            sender_name = _format_sender_name(em.get("sender") or "Unknown")
            if sender_name not in senders:
                senders.append(sender_name)
            for raw_s in _split_sentences(str(em.get("body_text") or em.get("preview") or "")):
                clean_s = _clean_text(raw_s)
                if not clean_s or len(clean_s) < 12 or _NOISE_BOILERPLATE_RE.search(clean_s):
                    continue
                if clean_s not in facts and len(facts) < 5:
                    facts.append(_truncate_words(clean_s, 180))
        lead_summary = facts[0] if facts else _truncate_words(thread[0].get("preview") or subject, 180)
        if senders and senders[0] not in lead_summary:
            kb_summary = _truncate_words(f"{senders[0]}: {lead_summary}", 190)
        else:
            kb_summary = lead_summary
        knowledge_base.append(
            {
                "title": _truncate_words(subject, 110),
                "category": "Email",
                "tags": ["email", "communication-hub"],
                "summary": kb_summary,
                "facts": facts or [_truncate_words(subject, 160)],
                "source_channel": "email",
                "source_ref": f"{', '.join(senders[:2]) or 'Unknown'} — {subject}",
            }
        )

    # Process WhatsApp messages grouped by cleaned peer
    wa_by_peer: dict[str, list[dict[str, Any]]] = {}
    wa_peer_is_promo: dict[str, bool] = {}

    for msg in whatsapp_messages:
        peer = _format_whatsapp_peer(msg.get("peer_name") or "", msg.get("peer_number") or "")
        if not peer:
            continue
        body_raw = str(msg.get("body") or "").strip()
        wa_by_peer.setdefault(peer, []).append(msg)

        if _PROMO_BROADCAST_RE.search(body_raw):
            promo_filtered_count += 1
            wa_peer_is_promo.setdefault(peer, True)
            continue
        wa_peer_is_promo[peer] = False

        peer_actions = 0
        peer_reminders = 0
        for raw_sentence in _split_sentences(body_raw):
            sentence = _clean_text(raw_sentence)
            if len(sentence) < 12 or _NOISE_BOILERPLATE_RE.search(sentence):
                continue
            if _PROMO_BROADCAST_RE.search(sentence):
                promo_filtered_count += 1
                continue

            if peer_actions < 2 and _ACTION_PHRASES_RE.search(sentence):
                key = sentence[:100].lower()
                if key not in seen_actions:
                    seen_actions.add(key)
                    action_items.append(
                        {
                            "title": _truncate_words(sentence, 130),
                            "owner": peer,
                            "priority": _infer_priority(sentence),
                            "due_date": _extract_due_cue(sentence),
                            "source_channel": "whatsapp",
                            "source_ref": peer,
                            "details": _truncate_words(body_raw, 220),
                            "status": "open",
                        }
                    )
                    peer_actions += 1

            if peer_reminders < 2 and _REMINDER_CUES_RE.search(sentence):
                if _PAST_ONLY_RE.search(sentence) and not _FUTURE_CUE_RE.search(sentence):
                    continue
                due_cue = _extract_due_cue(sentence)
                key = sentence[:100].lower()
                slot_key = (peer.lower(), due_cue.lower())
                if key not in seen_reminders and (not due_cue or slot_key not in seen_reminder_slots):
                    seen_reminders.add(key)
                    if due_cue:
                        seen_reminder_slots.add(slot_key)
                    reminders.append(
                        {
                            "title": _truncate_words(sentence, 130),
                            "remind_at": due_cue,
                            "source_channel": "whatsapp",
                            "source_ref": peer,
                            "notes": f"WhatsApp: {peer}",
                            "status": "pending",
                        }
                    )
                    peer_reminders += 1

    for peer, msgs in wa_by_peer.items():
        clean_bodies: list[str] = []
        for m in msgs:
            b = _clean_text(m.get("body") or "")
            if b and b not in clean_bodies:
                clean_bodies.append(b)
        if not clean_bodies:
            continue
        is_promo_only = wa_peer_is_promo.get(peer, False)
        if is_promo_only:
            kb_summary = f"{len(msgs)} automated promotional broadcast(s) filtered (latest: {_truncate_words(clean_bodies[-1], 110)})"
        else:
            meaningful = [b for b in clean_bodies if not _NOISE_BOILERPLATE_RE.search(b)] or clean_bodies
            kb_summary = _truncate_words(" · ".join(meaningful[-2:]), 180)
        knowledge_base.append(
            {
                "title": peer,
                "category": "WhatsApp Promo Feed" if is_promo_only else "WhatsApp",
                "tags": ["whatsapp", "communication-hub"],
                "summary": kb_summary,
                "facts": [_truncate_words(b, 180) for b in clean_bodies[-5:]],
                "source_channel": "whatsapp",
                "source_ref": peer,
            }
        )

    # Cap total extracted items & prioritize dated/high-priority entries
    action_items.sort(key=lambda it: (0 if it["priority"] == "high" else 1, 0 if it["due_date"] else 1))
    action_items = action_items[:10]
    reminders.sort(key=lambda it: 0 if it["remind_at"] else 1)
    reminders = reminders[:10]

    summary_bullets = [
        f"- **Overview:** {len(emails)} email(s) ({unread_emails} unread) across {len(email_accounts) or 0} account(s) · "
        f"{len(whatsapp_messages)} WhatsApp message(s) ({inbound_wa} inbound) across {len(wa_accounts) or 0} account(s)"
    ]
    if unique_topics:
        summary_bullets.append(f"- **Key Emails:** {'; '.join(unique_topics)}")
    meaningful_wa_peers = [p for p in wa_by_peer if not wa_peer_is_promo.get(p, False)]
    if meaningful_wa_peers:
        summary_bullets.append(f"- **Active WhatsApp Chats:** {', '.join(meaningful_wa_peers[:5])}")
    elif wa_by_peer:
        summary_bullets.append(f"- **Active WhatsApp Chats:** {', '.join(list(wa_by_peer.keys())[:5])}")
    if promo_filtered_count > 0:
        summary_bullets.append(
            f"- **Noise Filtered:** Excluded {promo_filtered_count} automated/promotional message(s) from action items and reminders"
        )
    if sync_info and sync_info.get("warnings"):
        summary_bullets.append(f"- **Channel Sync Notices:** {'; '.join(_clean_text(w) for w in sync_info['warnings'])}")

    result: dict[str, Any] = {
        "summary": "\n".join(summary_bullets),
        "action_items": action_items,
        "reminders": reminders,
        "knowledge_base": knowledge_base,
        "analysis_mode": "deterministic_fallback",
    }
    if llm_error:
        result["llm_error"] = llm_error
    return result


def _slugify_filename(text: str, fallback: str = "entry") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60]
    return slug or fallback


def _merge_dedup_records(
    existing_path: Path,
    new_items: list[dict[str, Any]],
    key_fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    existing: list[dict[str, Any]] = []
    if existing_path.is_file():
        try:
            loaded = json.loads(existing_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = [item for item in loaded if isinstance(item, dict)]
        except Exception:
            existing = []

    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for item in new_items + existing:
        k = tuple(str(item.get(f) or "").strip().lower() for f in key_fields)
        if k in seen:
            continue
        seen.add(k)
        merged.append(item)
    return merged


def _index_markdown_file(file_path: Path, content: str, data_root: Path) -> bool:
    """Index a markdown artifact into PerfientOS doc_db when server is available."""
    try:
        import server

        server_root = Path(str(server.DATA_DIR)).resolve()
        if file_path.resolve().is_relative_to(server_root) and hasattr(server, "_write_document_index"):
            server._write_document_index(file_path, content, "workflow-comm-hub-kb")
            return True
    except Exception as exc:
        logger.debug("Could not index KB file %s into doc_db: %s", file_path, exc)
    return False


def persist_and_index_knowledge_base(
    analysis: dict[str, Any],
    *,
    emails: list[dict[str, Any]],
    whatsapp_messages: list[dict[str, Any]],
    execution_id: str,
    destination_path: str = "Documents/Communication_Hub_KB",
    sync_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write summary, action items, reminders, and KB articles to storage and index into doc_db."""
    norm = normalize_analysis_dict(analysis)
    if not norm["summary"] and (emails or whatsapp_messages):
        fallback = build_deterministic_digest(emails, whatsapp_messages, sync_info=sync_info)
        norm["summary"] = fallback["summary"]

    data_root, kb_dir = resolve_kb_root(destination_path)
    digests_dir = kb_dir / "digests"
    knowledge_dir = kb_dir / "knowledge"
    kb_dir.mkdir(parents=True, exist_ok=True)
    digests_dir.mkdir(parents=True, exist_ok=True)
    knowledge_dir.mkdir(parents=True, exist_ok=True)

    now_dt = datetime.now(tz=timezone.utc)
    ts_label = now_dt.strftime("%Y-%m-%d %H:%M UTC")
    ts_slug = now_dt.strftime("%Y%m%d-%H%M%S")

    # Add metadata timestamp to new items
    action_items_new = [
        {**item, "created_at": item.get("created_at") or ts_label, "execution_id": execution_id}
        for item in norm["action_items"]
    ]
    reminders_new = [
        {**item, "created_at": item.get("created_at") or ts_label, "execution_id": execution_id}
        for item in norm["reminders"]
    ]

    action_json_path = kb_dir / "action_items.json"
    reminders_json_path = kb_dir / "reminders.json"
    all_actions = _merge_dedup_records(action_json_path, action_items_new, ("title", "source_channel", "source_ref"))
    all_reminders = _merge_dedup_records(reminders_json_path, reminders_new, ("title", "source_channel", "source_ref"))

    action_json_path.write_text(json.dumps(all_actions, indent=2, ensure_ascii=False), encoding="utf-8")
    reminders_json_path.write_text(json.dumps(all_reminders, indent=2, ensure_ascii=False), encoding="utf-8")

    # Build clean, structured digest markdown
    digest_lines = [
        "# Communication Hub Digest",
        "",
        f"- **Generated:** {ts_label} · **Mode:** `{norm.get('analysis_mode', 'llm')}` · **Run:** `{execution_id}`",
        f"- **Processed:** {len(emails)} email(s) · {len(whatsapp_messages)} WhatsApp message(s) · "
        f"{len(norm['action_items'])} action item(s) · {len(norm['reminders'])} reminder(s) · "
        f"{len(norm['knowledge_base'])} KB topic(s)",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        norm["summary"] or "- No messages found to summarize.",
        "",
        "---",
        "",
        f"## Action Items ({len(norm['action_items'])})",
        "",
    ]
    if norm["action_items"]:
        email_actions = [it for it in norm["action_items"] if it.get("source_channel") == "email"]
        wa_actions = [it for it in norm["action_items"] if it.get("source_channel") == "whatsapp"]
        other_actions = [it for it in norm["action_items"] if it.get("source_channel") not in {"email", "whatsapp"}]
        action_groups = [
            ("Email", email_actions),
            ("WhatsApp", wa_actions),
            ("Other", other_actions),
        ]
        non_empty_action_groups = [(g, lst) for g, lst in action_groups if lst]
        show_subheaders = len(non_empty_action_groups) > 1
        for group_name, group_items in non_empty_action_groups:
            if show_subheaders:
                digest_lines.extend([f"### {group_name}", ""])
            for item in group_items:
                prio = str(item.get("priority") or "medium").capitalize()
                meta_parts = [f"Priority: **{prio}**"]
                if item.get("due_date"):
                    meta_parts.append(f"Due: **{item['due_date']}**")
                attribution = item.get("owner") or item.get("source_ref") or ""
                if attribution:
                    meta_parts.append(f"*{attribution}*")
                digest_lines.append(f"- **{item['title']}** — {' · '.join(meta_parts)}")
            digest_lines.append("")
    else:
        digest_lines.extend(["- No action items extracted.", ""])

    digest_lines.extend(["---", "", f"## Reminders ({len(norm['reminders'])})", ""])
    if norm["reminders"]:
        email_rems = [it for it in norm["reminders"] if it.get("source_channel") == "email"]
        wa_rems = [it for it in norm["reminders"] if it.get("source_channel") == "whatsapp"]
        other_rems = [it for it in norm["reminders"] if it.get("source_channel") not in {"email", "whatsapp"}]
        rem_groups = [
            ("Email", email_rems),
            ("WhatsApp", wa_rems),
            ("Other", other_rems),
        ]
        non_empty_rem_groups = [(g, lst) for g, lst in rem_groups if lst]
        show_rem_subheaders = len(non_empty_rem_groups) > 1
        for group_name, group_items in non_empty_rem_groups:
            if show_rem_subheaders:
                digest_lines.extend([f"### {group_name}", ""])
            for rem in group_items:
                meta_parts = []
                if rem.get("remind_at"):
                    meta_parts.append(f"**When:** {rem['remind_at']}")
                if rem.get("source_ref"):
                    meta_parts.append(f"*{rem['source_ref']}*")
                suffix = f" — {' · '.join(meta_parts)}" if meta_parts else ""
                digest_lines.append(f"- **{rem['title']}**{suffix}")
            digest_lines.append("")
    else:
        digest_lines.extend(["- No reminders extracted.", ""])

    digest_lines.extend(["---", "", f"## Knowledge Base ({len(norm['knowledge_base'])})", ""])
    if norm["knowledge_base"]:
        email_kbs = [kb for kb in norm["knowledge_base"] if kb.get("source_channel") == "email"]
        wa_kbs = [kb for kb in norm["knowledge_base"] if kb.get("source_channel") == "whatsapp"]
        other_kbs = [kb for kb in norm["knowledge_base"] if kb.get("source_channel") not in {"email", "whatsapp"}]
        kb_groups = [
            ("Email", email_kbs),
            ("WhatsApp", wa_kbs),
            ("Other", other_kbs),
        ]
        non_empty_kb_groups = [(g, lst) for g, lst in kb_groups if lst]
        show_kb_subheaders = len(non_empty_kb_groups) > 1
        for group_name, group_items in non_empty_kb_groups:
            if show_kb_subheaders:
                digest_lines.extend([f"### {group_name}", ""])
            for kb in group_items:
                cat_label = f" (*{kb['category']}*)" if kb.get("category") else ""
                summary_text = kb.get("summary") or ""
                digest_lines.append(f"- **{kb['title']}**{cat_label}: {summary_text}".rstrip(": "))
            digest_lines.append("")
    else:
        digest_lines.extend(["- No new knowledge base entries generated.", ""])

    digest_md = "\n".join(digest_lines).rstrip() + "\n"

    digest_file = digests_dir / f"digest-{ts_slug}-{execution_id}.md"
    latest_digest_file = kb_dir / "LATEST_DIGEST.md"
    digest_file.write_text(digest_md, encoding="utf-8")
    latest_digest_file.write_text(digest_md, encoding="utf-8")

    # Write ACTION_ITEMS.md
    action_md_lines = [f"# Communication Hub Action Items (Updated {ts_label})", ""]
    if all_actions:
        for idx, item in enumerate(all_actions, start=1):
            status_box = "[x]" if item.get("status") == "done" else "[ ]"
            due = f" | Due: {item['due_date']}" if item.get("due_date") else ""
            owner = item.get("owner") or "Unassigned"
            action_md_lines.append(
                f"- {status_box} **{idx}. {item['title']}** (Priority: `{item.get('priority', 'medium')}` | Owner: {owner}{due} | Source: {item.get('source_channel', '')} {item.get('source_ref', '')})"
            )
    else:
        action_md_lines.append("No action items recorded yet.")
    action_md = "\n".join(action_md_lines) + "\n"
    action_md_file = kb_dir / "ACTION_ITEMS.md"
    action_md_file.write_text(action_md, encoding="utf-8")

    # Write REMINDERS.md
    rem_md_lines = [f"# Communication Hub Reminders (Updated {ts_label})", ""]
    if all_reminders:
        for idx, rem in enumerate(all_reminders, start=1):
            when = f" (`{rem['remind_at']}`)" if rem.get("remind_at") else ""
            notes = f" — {rem['notes']}" if rem.get("notes") else ""
            rem_md_lines.append(
                f"- [ ] **{idx}. {rem['title']}**{when}{notes} [Source: {rem.get('source_channel', '')} {rem.get('source_ref', '')}]"
            )
    else:
        rem_md_lines.append("No reminders recorded yet.")
    rem_md = "\n".join(rem_md_lines) + "\n"
    rem_md_file = kb_dir / "REMINDERS.md"
    rem_md_file.write_text(rem_md, encoding="utf-8")

    files_written: list[Path] = [
        digest_file,
        latest_digest_file,
        action_md_file,
        rem_md_file,
        action_json_path,
        reminders_json_path,
    ]
    md_files_to_index: list[tuple[Path, str]] = [
        (digest_file, digest_md),
        (latest_digest_file, digest_md),
        (action_md_file, action_md),
        (rem_md_file, rem_md),
    ]

    # Write individual knowledge base articles
    for idx, kb in enumerate(norm["knowledge_base"], start=1):
        slug = _slugify_filename(kb["title"], fallback=f"kb-entry-{idx}")
        kb_file = knowledge_dir / f"{slug}.md"
        tags_str = ", ".join(kb.get("tags") or [])
        facts_md = "\n".join(f"- {fact}" for fact in (kb.get("facts") or [])) or "- No additional facts extracted."
        kb_content = (
            f"# {kb['title']}\n\n"
            f"- **Category:** {kb.get('category', 'Communications')}\n"
            f"- **Source Channel:** {kb.get('source_channel', 'communication-hub')}\n"
            f"- **Source Reference:** {kb.get('source_ref', '')}\n"
            f"- **Tags:** {tags_str}\n"
            f"- **Updated:** {ts_label}\n\n"
            f"## Summary\n\n{kb.get('summary') or kb['title']}\n\n"
            f"## Key Facts & Context\n\n{facts_md}\n"
        )
        kb_file.write_text(kb_content, encoding="utf-8")
        files_written.append(kb_file)
        md_files_to_index.append((kb_file, kb_content))

    # Write KNOWLEDGE_BASE_INDEX.md cataloging all articles in knowledge/
    kb_index_lines = [f"# Communication Hub Knowledge Base Index (Updated {ts_label})", ""]
    existing_articles = sorted(knowledge_dir.glob("*.md"))
    if existing_articles:
        for art in existing_articles:
            first_line = art.read_text(encoding="utf-8").splitlines()[0] if art.stat().st_size > 0 else art.stem
            heading = first_line.lstrip("# ").strip() or art.stem
            kb_index_lines.append(f"- [{heading}](knowledge/{art.name})")
    else:
        kb_index_lines.append("No knowledge base articles created yet.")
    kb_index_md = "\n".join(kb_index_lines) + "\n"
    kb_index_file = kb_dir / "KNOWLEDGE_BASE_INDEX.md"
    kb_index_file.write_text(kb_index_md, encoding="utf-8")
    files_written.append(kb_index_file)
    md_files_to_index.append((kb_index_file, kb_index_md))

    indexed_files: list[str] = []
    for path_obj, content in md_files_to_index:
        if _index_markdown_file(path_obj, content, data_root):
            try:
                indexed_files.append(path_obj.resolve().relative_to(data_root).as_posix())
            except Exception:
                indexed_files.append(path_obj.name)

    rel_written: list[str] = []
    for p in files_written:
        try:
            rel_written.append(p.resolve().relative_to(data_root).as_posix())
        except Exception:
            rel_written.append(str(p))

    try:
        kb_rel_dir = kb_dir.resolve().relative_to(data_root).as_posix()
    except Exception:
        kb_rel_dir = str(kb_dir)

    return {
        "status": "completed",
        "analysis_mode": norm.get("analysis_mode", "llm"),
        "summary": norm["summary"],
        "action_items": norm["action_items"],
        "reminders": norm["reminders"],
        "knowledge_base": norm["knowledge_base"],
        "digest_markdown": digest_md,
        "kb_directory": kb_rel_dir,
        "files_written": rel_written,
        "indexed_files": indexed_files,
        "counts": {
            "emails_read": len(emails),
            "whatsapp_messages_read": len(whatsapp_messages),
            "action_items": len(norm["action_items"]),
            "total_action_items": len(all_actions),
            "reminders": len(norm["reminders"]),
            "total_reminders": len(all_reminders),
            "knowledge_base_entries": len(norm["knowledge_base"]),
            "total_kb_articles": len(existing_articles),
            "indexed_documents": len(indexed_files),
        },
    }


def read_knowledge_base_snapshot(destination_path: str = "Documents/Communication_Hub_KB") -> dict[str, Any]:
    """Read the persisted Communication Hub Knowledge Base, action items, reminders, and latest digest."""
    data_root, kb_dir = resolve_kb_root(destination_path)
    latest_digest_file = kb_dir / "LATEST_DIGEST.md"
    action_json_path = kb_dir / "action_items.json"
    reminders_json_path = kb_dir / "reminders.json"
    knowledge_dir = kb_dir / "knowledge"
    digests_dir = kb_dir / "digests"

    latest_digest = latest_digest_file.read_text(encoding="utf-8") if latest_digest_file.is_file() else ""
    action_items: list[dict[str, Any]] = []
    if action_json_path.is_file():
        try:
            loaded = json.loads(action_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                action_items = loaded
        except Exception:
            action_items = []

    reminders: list[dict[str, Any]] = []
    if reminders_json_path.is_file():
        try:
            loaded = json.loads(reminders_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                reminders = loaded
        except Exception:
            reminders = []

    knowledge_base_files: list[dict[str, Any]] = []
    if knowledge_dir.is_dir():
        for p in sorted(knowledge_dir.glob("*.md")):
            content = p.read_text(encoding="utf-8")
            title = content.splitlines()[0].lstrip("# ").strip() if content.strip() else p.stem
            knowledge_base_files.append(
                {
                    "filename": p.name,
                    "path": p.resolve().relative_to(data_root).as_posix(),
                    "title": title,
                    "content": content,
                }
            )

    digests: list[dict[str, Any]] = []
    if digests_dir.is_dir():
        for p in sorted(digests_dir.glob("*.md"), reverse=True)[:20]:
            digests.append(
                {
                    "filename": p.name,
                    "path": p.resolve().relative_to(data_root).as_posix(),
                }
            )

    return {
        "kb_directory": kb_dir.resolve().relative_to(data_root).as_posix(),
        "exists": kb_dir.is_dir(),
        "latest_digest": latest_digest,
        "action_items": action_items,
        "reminders": reminders,
        "knowledge_base_files": knowledge_base_files,
        "digests": digests,
    }
