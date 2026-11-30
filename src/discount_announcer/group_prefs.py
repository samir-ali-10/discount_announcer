from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from discount_announcer.categories import CATEGORY_ORDER
from discount_announcer.telegram_publisher import _post_telegram

logger = logging.getLogger(__name__)

LIKE = "like"
DISLIKE = "dislike"
DISLIKE_SHARE_TO_SKIP = 0.3
MAX_WISH_CHARS = 200
# Answers to the last few poll pairs still count, so friends can vote on an older one.
POLLS_KEPT = 6
# Daily scheduler slack so a 48h interval doesn't slip to 72h.
DUE_SLACK_HOURS = 2

_PREF_COMMAND_RE = re.compile(r"^/pref(?:@\w+)?(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state(path: Path) -> dict[str, Any]:
    state: dict[str, Any] = {"offset": 0, "polls": {}, "votes": {}, "wishes": {}, "wish_cache": {}}
    if not path.exists():
        return state
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return state
    if isinstance(raw, dict):
        for key in state:
            if key in raw and isinstance(raw[key], type(state[key])):
                state[key] = raw[key]
    return state


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def last_poll_time(state: dict[str, Any]) -> datetime | None:
    times = []
    for meta in (state.get("polls") or {}).values():
        try:
            times.append(datetime.fromisoformat(str(meta.get("sent_at"))))
        except (TypeError, ValueError):
            continue
    return max(times) if times else None


def is_poll_due(
    state: dict[str, Any],
    *,
    interval_hours: float,
    now: datetime | None = None,
) -> bool:
    last = last_poll_time(state)
    if last is None:
        return True
    now = now or datetime.now(timezone.utc)
    elapsed_hours = (now - last).total_seconds() / 3600
    return elapsed_hours >= interval_hours - DUE_SLACK_HOURS


def send_preference_polls(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    state_path: Path,
    reset_votes: bool = False,
) -> list[str]:
    """
    Send the two category polls (want / don't want). Returns new poll ids.

    By default friends' earlier answers are kept; a new answer simply replaces
    their old one. `reset_votes=True` starts a completely fresh vote.
    """
    state = load_state(state_path)
    questions = [
        (LIKE, "Which deal categories do you WANT to see? (pick any)"),
        (DISLIKE, "Which deal categories do you NOT want? (pick any)"),
    ]
    poll_ids: list[str] = []
    for kind, question in questions:
        body = _post_telegram(
            client,
            bot_token=bot_token,
            method="sendPoll",
            payload={
                "chat_id": chat_id,
                "question": question,
                "options": json.dumps([{"text": c} for c in CATEGORY_ORDER]),
                "is_anonymous": "false",
                "allows_multiple_answers": "true",
            },
        )
        poll = (body.get("result") or {}).get("poll") or {}
        poll_id = str(poll.get("id") or "")
        if not poll_id:
            raise RuntimeError(f"sendPoll returned no poll id: {body}")
        state["polls"][poll_id] = {
            "kind": kind,
            "options": list(CATEGORY_ORDER),
            "sent_at": _now(),
        }
        poll_ids.append(poll_id)
    if reset_votes:
        state["polls"] = {pid: meta for pid, meta in state["polls"].items() if pid in poll_ids}
        state["votes"] = {}
    else:
        state["polls"] = dict(list(state["polls"].items())[-POLLS_KEPT:])
    save_state(state_path, state)
    logger.info("Sent preference polls: %s", poll_ids)
    return poll_ids


def apply_update(state: dict[str, Any], update: dict[str, Any], *, chat_id: str) -> bool:
    """Apply one Telegram update to state. Returns True if something changed."""
    answer = update.get("poll_answer")
    if answer:
        poll = state["polls"].get(str(answer.get("poll_id") or ""))
        user = answer.get("user") or {}
        if not poll or not user.get("id"):
            return False
        options = poll.get("options") or []
        chosen = [
            options[i]
            for i in answer.get("option_ids") or []
            if isinstance(i, int) and 0 <= i < len(options)
        ]
        vote = state["votes"].setdefault(str(user["id"]), {LIKE: [], DISLIKE: []})
        vote[poll["kind"]] = chosen
        vote["updated_at"] = _now()
        return True

    message = update.get("message")
    if message:
        if str((message.get("chat") or {}).get("id")) != str(chat_id):
            return False
        match = _PREF_COMMAND_RE.match((message.get("text") or "").strip())
        user = message.get("from") or {}
        if not match or not user.get("id"):
            return False
        text = (match.group(1) or "").strip()[:MAX_WISH_CHARS]
        key = str(user["id"])
        if not text or text.lower() in {"clear", "reset", "none"}:
            return state["wishes"].pop(key, None) is not None
        state["wishes"][key] = {"text": text, "updated_at": _now()}
        return True
    return False


def collect_updates(
    client: httpx.Client,
    *,
    bot_token: str,
    chat_id: str,
    state_path: Path,
) -> dict[str, Any]:
    """Read pending poll answers and /pref messages (Telegram keeps them ~24h)."""
    state = load_state(state_path)
    try:
        body = _post_telegram(
            client,
            bot_token=bot_token,
            method="getUpdates",
            payload={
                "offset": int(state.get("offset") or 0),
                "timeout": 0,
                "allowed_updates": json.dumps(["poll_answer", "message"]),
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read Telegram updates: %s", exc)
        return state

    changed = 0
    offset = int(state.get("offset") or 0)
    for update in body.get("result") or []:
        offset = max(offset, int(update.get("update_id") or 0) + 1)
        if apply_update(state, update, chat_id=chat_id):
            changed += 1
    state["offset"] = offset
    save_state(state_path, state)
    logger.info("Preference updates applied: %s (voters=%s)", changed, len(state["votes"]))
    return state


@dataclass
class CategoryPlan:
    order: list[str]
    skipped: list[str] = field(default_factory=list)
    liked: list[str] = field(default_factory=list)
    voters: int = 0
    active: bool = False

    def summary_line(self) -> str:
        if not self.active:
            return ""
        parts = []
        if self.liked:
            parts.append("Friends prefer: " + ", ".join(self.liked))
        if self.skipped:
            parts.append("hidden: " + ", ".join(self.skipped))
        return " · ".join(parts)


def compute_category_plan(
    state: dict[str, Any],
    *,
    min_voters: int = 3,
    category_order: list[str] | None = None,
) -> CategoryPlan:
    """Majority rules over friends' poll votes -> posting order + hidden categories."""
    base = list(category_order or CATEGORY_ORDER)
    votes = [
        v for v in (state.get("votes") or {}).values() if v.get(LIKE) or v.get(DISLIKE)
    ]
    voters = len(votes)
    if voters < min_voters:
        return CategoryPlan(order=base, voters=voters)

    likes = {c: 0 for c in base}
    dislikes = {c: 0 for c in base}
    for vote in votes:
        for c in set(vote.get(LIKE) or []):
            if c in likes:
                likes[c] += 1
        for c in set(vote.get(DISLIKE) or []):
            if c in dislikes:
                dislikes[c] += 1

    skipped = [
        c
        for c in base
        if dislikes[c] > likes[c] and dislikes[c] >= DISLIKE_SHARE_TO_SKIP * voters
    ]
    kept = [c for c in base if c not in skipped]
    if not kept:
        return CategoryPlan(order=base, voters=voters)

    position = {c: i for i, c in enumerate(base)}
    kept.sort(key=lambda c: (-(likes[c] - dislikes[c]), position[c]))
    liked = [c for c in kept if likes[c] > dislikes[c]]
    return CategoryPlan(order=kept, skipped=skipped, liked=liked, voters=voters, active=True)
