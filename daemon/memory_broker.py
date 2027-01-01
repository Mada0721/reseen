"""Evidence-first context for local agents and timely memory suggestions."""
import hashlib
import re
import time
from urllib.parse import unquote, urlsplit, urlunsplit
from typing import Optional

import find
from db import db
from recall import STOP, fold
from redaction import contains_secret, redact_text


def context_key(app_name: str, window_title: str) -> str:
    normalized = " ".join(f"{app_name} {window_title}".lower().split())[:500]
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _safe_excerpt(value: str, limit: int) -> str:
    """Mask credentials before the cut, so that a truncated one cannot slip through."""
    return redact_text(value or "")[:limit]


def passage(text: str, query: str, limit: int) -> str:
    """The part of a text that holds the most words of the question, with credentials masked before the cut."""
    text = re.sub(r"[ \t]+", " ", redact_text(text or ""))
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    folded = fold(text)
    words = {word for word in re.findall(r"\w{3,}", fold(query or "")) if word not in STOP}
    for word in [word for word in words if word not in folded]:
        # Misspelled or in another form: its longest beginning stands for it.
        words.remove(word)
        words.update([word[:size] for size in range(len(word) - 1, 3, -1) if word[:size] in folded][:1])
    found = sorted((match.start(), word) for word in words for match in re.finditer(re.escape(word), folded))
    start = most = 0
    for i, (at, _) in enumerate(found[:2000]):
        near = {word for place, word in found[i:i + 200] if place < at + limit * 2 // 3}
        if len(near) > most:
            start, most = max(0, min(at - limit // 3, len(text) - limit)), len(near)
    return ("…" if start else "") + text[start:start + limit] + ("…" if start + limit < len(text) else "")


def _safe_url(value: str) -> str:
    try:
        parsed = urlsplit(value or "")
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return ""
        path = "/" if contains_secret(unquote(parsed.path)) else parsed.path
        return urlunsplit((parsed.scheme, parsed.hostname, path, "", ""))[:500]
    except ValueError:
        return ""


def build_context_pack(query: str, app_name: str = "", window_title: str = "",
                       limit: int = 5, max_chars: int = 5000,
                       start_ts: Optional[int] = None,
                       allowed_source_types: list[str] | None = None,
                       allowed_source_ids: list[int] | None = None,
                       mode: str = "hybrid") -> dict:
    """Return compact evidence and a transparent reason for each selected memory."""
    query = " ".join((query or "").split())[:500]
    if not query:
        return {"query": query, "memories": [], "reason": "empty query"}
    if mode not in ("text", "semantic", "hybrid"):
        raise ValueError("Unsupported retrieval mode")
    limit = min(max(int(limit), 1), 12)
    max_chars = min(max(int(max_chars), 400), 20000)
    end_ts = int(time.time())
    # More than asked: the person may have set some aside in this context.
    ranked = find.answer(query, mode, 50, start_ts=start_ts, end_ts=end_ts, allowed_ids=allowed_source_ids,
                         allowed_source_types=allowed_source_types)
    key = context_key(app_name, window_title) if app_name or window_title else ""
    feedback = db.get_memory_feedback(key, [item["id"] for item in ranked]) if key else {}
    ranked = [item for item in ranked if feedback.get(item["id"]) != "dismiss"]
    for item in ranked:
        if feedback.get(item["id"]) == "useful":
            item["score"] += .4
            item["_why"].append("marked useful")
    ranked.sort(key=lambda item: -item["score"])

    remaining = max_chars
    memories = []
    for item in ranked[:limit]:
        if remaining < 120:
            break
        excerpt = passage(item.get("ocr_text"), query, min(900, remaining - 100))
        remaining -= len(excerpt) + 100
        memories.append({
            "id": item["id"],
            "timestamp": item.get("timestamp"),
            "source": item.get("source") or "screen",
            "app_name": item.get("app_name") or "",
            "title": _safe_excerpt(item.get("window_title") or "", 180),
            "url": _safe_url(item.get("url") or ""),
            "excerpt": excerpt,
            "reasons": item["_why"] + ([_safe_excerpt(item["reason"], 300)] if item.get("reason") else []),
            "score": round(item["score"], 3),
        })
    return {"query": query, "memories": memories,
            "reason": "ranked by retrieval method, recency and your feedback",
            "context_key": key, "generated_at": end_ts}
