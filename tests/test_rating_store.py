from pathlib import Path

from discount_announcer.rating_store import RatingStore


def test_rating_store_upserts_per_user(tmp_path: Path):
    store = RatingStore(tmp_path / "ratings.json")
    ref = store.register_product(
        product_id="amazon:ABC",
        title="Test Phone",
        category="Mobiles",
        source="Amazon EG",
        product_url="https://www.amazon.eg/dp/ABC",
        image_url="https://example.com/a.jpg",
        chat_id="-1001",
        message_id=10,
    )
    assert store.resolve_ref(ref) == "amazon:ABC"

    first = store.add_rating(
        product_id="amazon:ABC",
        rating="up",
        user_id=1,
        username="samir",
        chat_id="-1001",
        message_id=10,
    )
    assert first["up"] == 1
    assert first["down"] == 0

    second = store.add_rating(
        product_id="amazon:ABC",
        rating="down",
        user_id=1,
        username="samir",
        chat_id="-1001",
        message_id=10,
    )
    assert second["up"] == 0
    assert second["down"] == 1

    other = store.add_rating(
        product_id="amazon:ABC",
        rating="up",
        user_id=2,
        username="friend",
        chat_id="-1001",
        message_id=10,
    )
    assert other["up"] == 1
    assert other["down"] == 1
