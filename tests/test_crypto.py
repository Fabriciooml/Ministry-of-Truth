import pytest
from cryptography.fernet import Fernet, InvalidToken

from ministry_of_truth.crypto import Crypto


def test_round_trip_and_not_plaintext():
    c = Crypto(Fernet.generate_key().decode())
    token = c.encrypt("https://calendar.google.com/secret")
    assert "calendar" not in token
    assert c.decrypt(token) == "https://calendar.google.com/secret"


def test_wrong_key_fails():
    token = Crypto(Fernet.generate_key().decode()).encrypt("x")
    with pytest.raises(InvalidToken):
        Crypto(Fernet.generate_key().decode()).decrypt(token)
