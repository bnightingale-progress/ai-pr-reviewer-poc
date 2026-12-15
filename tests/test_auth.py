from app.auth import verify_api_key


def test_verify_api_key_matches_and_rejects_empty():
    assert verify_api_key("secret-123", "secret-123") is True
    assert verify_api_key("secret-123", "wrong") is False
    assert verify_api_key("", "secret-123") is False
