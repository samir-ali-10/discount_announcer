from datetime import datetime, timedelta, timezone

from discount_announcer.categories import CATEGORY_ORDER
from discount_announcer.group_prefs import (
    DISLIKE,
    LIKE,
    apply_update,
    compute_category_plan,
    is_poll_due,
)

CHAT = "-100123"


def _state():
    return {
        "offset": 0,
        "polls": {
            "pl": {"kind": LIKE, "options": list(CATEGORY_ORDER)},
            "pd": {"kind": DISLIKE, "options": list(CATEGORY_ORDER)},
        },
        "votes": {},
        "wishes": {},
        "wish_cache": {},
    }


def _answer(poll_id, user_id, categories):
    return {
        "poll_answer": {
            "poll_id": poll_id,
            "user": {"id": user_id},
            "option_ids": [CATEGORY_ORDER.index(c) for c in categories],
        }
    }


def test_poll_answers_and_retraction():
    state = _state()
    assert apply_update(state, _answer("pl", 1, ["Mobiles", "Sports"]), chat_id=CHAT)
    assert state["votes"]["1"][LIKE] == ["Mobiles", "Sports"]
    apply_update(state, _answer("pl", 1, []), chat_id=CHAT)
    assert state["votes"]["1"][LIKE] == []
    assert not apply_update(state, _answer("unknown", 2, ["Mobiles"]), chat_id=CHAT)


def test_pref_messages_only_from_group():
    state = _state()
    msg = {"message": {"chat": {"id": CHAT}, "from": {"id": 5}, "text": "/pref@MyBot phones under 15k"}}
    assert apply_update(state, msg, chat_id=CHAT)
    assert state["wishes"]["5"]["text"] == "phones under 15k"
    other = {"message": {"chat": {"id": "-999"}, "from": {"id": 6}, "text": "/pref tv"}}
    assert not apply_update(state, other, chat_id=CHAT)
    clear = {"message": {"chat": {"id": CHAT}, "from": {"id": 5}, "text": "/pref clear"}}
    assert apply_update(state, clear, chat_id=CHAT)
    assert "5" not in state["wishes"]


def test_plan_inactive_below_min_voters():
    state = _state()
    apply_update(state, _answer("pd", 1, ["Grocery & Baby"]), chat_id=CHAT)
    plan = compute_category_plan(state, min_voters=3)
    assert plan.active is False
    assert plan.order == CATEGORY_ORDER


def test_plan_hides_disliked_and_orders_liked_first():
    state = _state()
    for user in range(1, 11):
        apply_update(state, _answer("pl", user, ["Electronics"]), chat_id=CHAT)
    for user in range(1, 5):
        apply_update(state, _answer("pd", user, ["Grocery & Baby", "Fashion"]), chat_id=CHAT)
    apply_update(state, _answer("pl", 9, ["Electronics", "Fashion"]), chat_id=CHAT)
    plan = compute_category_plan(state, min_voters=3)
    assert plan.active
    assert plan.order[0] == "Electronics"
    assert "Grocery & Baby" in plan.skipped
    assert "Fashion" in plan.skipped  # 4 dislikes > 1 like and 4 >= 30% of 10
    assert "Electronics" in plan.summary_line()


def test_poll_due_every_48_hours():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    assert is_poll_due({"polls": {}}, interval_hours=48, now=now)

    def state_sent(hours_ago):
        sent = (now - timedelta(hours=hours_ago)).isoformat()
        return {"polls": {"p": {"kind": LIKE, "sent_at": sent}}}

    assert not is_poll_due(state_sent(24), interval_hours=48, now=now)
    # Daily cron drifts by minutes; 47h59m must still count as due.
    assert is_poll_due(state_sent(47.98), interval_hours=48, now=now)
    assert is_poll_due(state_sent(72), interval_hours=48, now=now)


def test_new_poll_answer_replaces_answer_from_older_poll():
    state = _state()
    state["polls"]["pl2"] = {"kind": LIKE, "options": list(CATEGORY_ORDER)}
    apply_update(state, _answer("pl", 1, ["Mobiles"]), chat_id=CHAT)
    apply_update(state, _answer("pl2", 1, ["Sports"]), chat_id=CHAT)
    assert state["votes"]["1"][LIKE] == ["Sports"]


def test_plan_falls_back_when_everything_hidden():
    state = _state()
    for user in range(1, 5):
        apply_update(state, _answer("pd", user, list(CATEGORY_ORDER)), chat_id=CHAT)
    plan = compute_category_plan(state, min_voters=3)
    assert plan.active is False
    assert plan.order == CATEGORY_ORDER
