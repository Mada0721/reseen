"""
Reseen — Agentic Search
Transforms keyword retrieval into reasoned answers using local LLM.

Flow:
  1. The question is searched as everywhere else in Reseen (find.py)
  2. When it finds too little, other wordings by the LLM and parts of long pages complete it
  3. LLM synthesizes a final answer with cited sources
"""
import time, logging
from typing import List

import find
from db import page_of
from embeddings import embed_text
from i18n import date_time, tr
from memory_broker import passage

log = logging.getLogger("reseen.search_agent")


def agentic_search(
    query: str,
    db,
    limit: int = 6,
    time_range_hours: int = 0,
) -> dict:
    """
    Returns:
    {
      "answer":    "synthesized natural language answer",
      "sources":   [...capture dicts with id, app_name, window_title, snippet],
      "sub_queries": [...],
      "llm_used":  bool,
    }
    """
    now      = int(time.time())
    start_ts = now - time_range_hours * 3600 if time_range_hours > 0 else None
    pages    = {}

    def add(rows):
        for row in rows:
            if len(pages) < limit:
                pages.setdefault(page_of(row) or row["id"], row)

    # ── Step 1: The question itself ─────────────────────────────────────────
    add(find.answer(query, limit=limit, start_ts=start_ts, end_ts=now))

    # ── Step 2: Too little: other wordings, then parts of long pages ────────
    sub_queries = [query]
    if len(pages) < limit:
        sub_queries = _decompose_query(query)
        for other in sub_queries[1:]:
            add(find.answer(other, limit=limit, start_ts=start_ts, end_ts=now))
    vector = embed_text(query) if len(pages) < limit else None
    for part in db.search_chunks(vector, limit=limit) if vector else []:
        capture = db.get_capture(part["capture_id"]) if part["score"] >= find.MEANING else None
        if capture and not capture["is_private"] and capture["timestamp"] >= (start_ts or 0):
            add([{**capture, "score": part["score"] * find.MEANT[1], "part": part["chunk_text"]}])

    ranked = list(pages.values())
    for row in ranked:
        row["snippet"] = passage(row.get("part") or row.get("ocr_text"), query, 400)

    if not ranked:
        return {
            "answer":      tr("Nothing in your memory matches this question."),
            "sources":     [],
            "sub_queries": sub_queries,
            "llm_used":    False,
        }

    # ── Step 3: Synthesize answer ─────────────────────────────────────────────
    answer, llm_used = _synthesize(query, ranked)

    sources = []
    for r in ranked:
        sources.append({
            "id":             r.get("id"),
            "app_name":       r.get("app_name", ""),
            "window_title":   r.get("window_title", ""),
            "url":            r.get("url", ""),
            "source":         r.get("source", "screen"),
            "timestamp":      r.get("timestamp", 0),
            "snippet":        r["snippet"],
            "image_path":     r.get("image_path", ""),
            "thumbnail_path": r.get("thumbnail_path", ""),
            "score":          round(r["score"], 3),
        })

    return {
        "answer":      answer,
        "sources":     sources,
        "sub_queries": sub_queries,
        "llm_used":    llm_used,
    }


def _decompose_query(query: str) -> List[str]:
    """Use LLM to generate N reformulations, fallback to original query."""
    try:
        from llm import generate, is_available
        if not is_available():
            return [query]

        prompt = (
            f"Generate 3 different search queries to find information about: \"{query}\"\n"
            f"Output only the queries, one per line. No numbering, no explanation."
        )
        result = generate(prompt, max_tokens=120, temperature=0.3)
        if result:
            lines = [l.strip() for l in result.strip().split("\n") if l.strip()]
            if lines:
                # Always include original + up to 2 reformulations
                queries = [query] + lines[:2]
                return list(dict.fromkeys(queries))  # deduplicate
    except Exception as e:
        log.debug(f"decompose error: {e}")
    return [query]


def _synthesize(query: str, captures: List[dict]) -> tuple:
    """Generate a natural language answer from the top captures."""
    try:
        from llm import generate, is_available
        if not is_available():
            return _fallback_answer(query, captures), False

        # Build context from captures
        context_parts = []
        for i, c in enumerate(captures[:5], 1):
            ts    = date_time(c.get("timestamp", 0))
            app   = c.get("app_name", "")
            title = c.get("window_title", "")
            text  = c["snippet"]
            src   = c.get("source", "screen")
            context_parts.append(
                f"[Source {i} — {src} — {app} — {ts}]\n{title}\n{text}"
            )
        context = "\n\n---\n\n".join(context_parts)

        prompt = (
            f"Based on the following captures from the user's screen memory, "
            f"answer their question concisely and precisely.\n\n"
            f"Question: {query}\n\n"
            f"Memory captures:\n{context}\n\n"
            f"Answer in the same language as the question. "
            f"Be specific, cite timestamps and apps when relevant. "
            f"If the captures don't directly answer the question, say so clearly."
        )
        answer = generate(
            prompt,
            system=(
                "You are Reseen, a personal memory assistant. "
                "You synthesize information from the user's screen history to answer their questions. "
                "Be concise, factual, and cite your sources."
            ),
            max_tokens=400,
            temperature=0.2,
        )
        if answer:
            return answer, True
    except Exception as e:
        log.debug(f"synthesize error: {e}")

    return _fallback_answer(query, captures), False


def _fallback_answer(query: str, captures: List[dict]) -> str:
    if not captures:
        return tr("Nothing in your memory matches this question.")
    lines = [tr("Found {count} for “{query}”:", count=len(captures), query=query) + "\n"]
    for c in captures[:3]:
        ts  = date_time(c.get("timestamp", 0))
        app = c.get("app_name", "")
        txt = c["snippet"][:150]
        lines.append(f"- [{ts}] {app}: {txt}...")
    return "\n".join(lines)
