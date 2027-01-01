"""
Reseen — Importance Scoring
Assigns a 0–100 importance score to each capture.

Signals (additive, capped at 100):
  • Text richness        — up to 25 pts
  • Has image            — 5 pts
  • Has semantic embed   — 5 pts
  • Content-type tags    — up to 30 pts
  • User views           — up to 15 pts
  • Clipboard copies     — up to 10 pts
  • Recency decay        — multiplier 0.4–1.0 (decays over 6 months)
"""
import json
import time
from typing import Dict, List


# How much each tag type contributes
_TAG_SCORE: Dict[str, float] = {
    "code":      28,
    "document":  22,
    "meeting":   18,
    "design":    16,
    "web":       12,
    "commerce":  10,
    "link":       8,
    "date":       6,
}


def compute_importance(
    capture: Dict,
    view_count: int = 0,
    clipboard_links: int = 0,
) -> float:
    score = 0.0

    # ── Text richness ──────────────────────────────────────
    text = (capture.get("ocr_text") or "")
    wc = len(text.split())
    if wc > 300:   score += 25
    elif wc > 80:  score += 18
    elif wc > 20:  score += 10
    elif wc > 5:   score += 4

    # ── Image / embedding ──────────────────────────────────
    if capture.get("image_path"):   score += 5
    if capture.get("embedding"):    score += 5

    # ── Content-type tags ──────────────────────────────────
    tags: List[str] = capture.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    tag_boost = sum(_TAG_SCORE.get(t, 4) for t in tags)
    score += min(30, tag_boost)

    # ── User interactions ──────────────────────────────────
    score += min(15, view_count * 5)
    score += min(10, clipboard_links * 10)


    # ── Recency decay ──────────────────────────────────────
    # Fresh captures retain full score; decay to 40% over 6 months.
    # Viewed captures (view_count > 0) skip decay — user found them valuable.
    if view_count == 0:
        ts = capture.get("timestamp") or capture.get("created_at")
        if ts:
            age_days = (time.time() - float(ts)) / 86400
            decay = max(0.4, 1.0 - age_days / 180)
            score *= decay

    return round(min(100.0, score), 1)
