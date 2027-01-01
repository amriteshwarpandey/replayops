import pytest

from app.engine.redact import MASK, redact, redact_text


def test_keys_and_nesting():
    data = {
        "user": {"password": "x", "name": "Asha"},
        "Authorization": "y",
        "items": [{"api_key": "z", "token_count": 3}],
        "pin": 1,
    }
    clean = redact(data)
    assert clean["user"] == {"password": MASK, "name": "Asha"}
    assert clean["Authorization"] == clean["items"][0]["api_key"] == clean["pin"] == MASK


@pytest.mark.parametrize(
    "text",
    [
        "card 4242 4242 4242 4242 refused", "mail to asha.k@example.co.in failed", "Bearer abcdefgh12345678",
        "jwt eyJhbGciOiJI.eyJzdWIiOiIx.c2ln", "postgres://admin:hunter22@db/x", "key sk_live_abcdefghijklmnop",
    ],
)  # fmt: skip
def test_values(text):
    clean = redact_text(text)
    assert MASK in clean
    for secret in ("4242", "asha.k", "abcdefgh12345678", "eyJ", "hunter22", "sk_live"):
        assert secret not in clean


@pytest.mark.parametrize(
    "text", ["order 1234567890123456 failed", "took 1700000000000 ms", "GET /users/42", "redis:6379 refused"]
)
def test_ordinary_text_stays(text):
    assert redact_text(text) == text


def test_size_limits():
    deep = {}
    node = deep
    for _ in range(50):
        node["a"] = {}
        node = node["a"]
    assert "[too deep]" in str(redact(deep))
    assert len(redact({"t": "x" * 9999})["t"]) == 2000
