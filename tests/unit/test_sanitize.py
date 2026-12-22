import pytest

from opspilot.ingestion.sanitize import filter_attributes, redact

# fictional values shaped like secrets
SECRETS = [
    "Authorization: Bearer abcDEF123.tok-en_x",
    "password=hunter2-not-real",
    "api_key: 'sk-test-000000000000000000'",
    "AKIA" + "ABCDEFGHIJKLMNOP",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
    "contact jane.doe@example.com now",
    "GET /orders?token=zzz&user=1",
    "postgres://admin:s3cr3t@db/orders",
]


@pytest.mark.parametrize("text", SECRETS)
def test_secret_shaped_text_is_redacted(text):
    out = redact(text)
    assert "[REDACTED" in out
    for leak in ("abcDEF123", "hunter2", "sk-test", "AKIAABC", "eyJ", "jane.doe", "zzz", "s3cr3t"):
        assert leak not in out


def test_operational_text_survives():
    text = (
        "HTTP_503 from payments after 1850 ms, pool_timeout trace 4bf92f3577b34da6a3ce929d0e0e4736"
    )
    assert redact(text) == text


def test_attributes_are_allowlisted():
    raw = {"route": "/orders", "authorization": "Bearer x", "status": 503, "body": "secret"}
    assert filter_attributes(raw) == {"route": "/orders", "status": "503"}


def test_long_numbers_keep_the_surrounding_text():
    assert redact("card 4111 1111 1111 1111 declined") == "card [REDACTED_NUMBER] declined"
    assert redact("card-4111111111111111 declined") == "card-[REDACTED_NUMBER] declined"
    block = "PacketResponder 0 for block blk_-6952295868487656571 terminating"
    assert redact(block) == block
