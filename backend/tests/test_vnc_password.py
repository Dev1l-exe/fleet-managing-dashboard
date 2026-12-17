import pytest

from app.services.vnc_password import (
    challenge_response,
    des_encrypt_block,
    ini_password_value,
    password_hex,
    password_hash,
)


@pytest.mark.parametrize(
    ("key", "block", "expected"),
    [
        # FIPS / textbook DES vectors, used to prove the DES core is standard.
        ("133457799BBCDFF1", "0123456789ABCDEF", "85E813540F0AB405"),
        ("0123456789ABCDEF", "4E6F772069732074", "3FA40E8A984D4815"),
        ("0E329232EA6D0D73", "8787878787878787", "0000000000000000"),
    ],
)
def test_des_core_matches_known_vectors(key: str, block: str, expected: str) -> None:
    assert des_encrypt_block(bytes.fromhex(key), bytes.fromhex(block)).hex().upper() == expected


def test_password_hash_matches_well_known_value() -> None:
    # The obfuscated form of "password" every VNC tool agrees on.
    assert password_hex("password") == "DBD83CFD727A1458"


def test_password_hash_is_sixteen_hex_characters() -> None:
    for password in ("abcd", "SamplePw", "12345678"):
        value = password_hex(password)
        assert len(value) == 16
        assert int(value, 16) >= 0


def test_password_only_uses_first_eight_characters() -> None:
    # VNC authentication silently ignores anything past the eighth byte.
    assert password_hash("12345678ignored") == password_hash("12345678")


def test_ini_password_value_appends_checksum_byte() -> None:
    # Synthetic values: hash of the first eight bytes followed by the checksum.
    assert ini_password_value("SamplePw") == "5B1309DC7554370D60"
    assert ini_password_value("TestPass") == "3F7F5884EE3D11BB91"


def test_ini_password_value_is_nine_bytes() -> None:
    for password in ("abcd", "SamplePw", "12345678"):
        value = ini_password_value(password)
        assert len(value) == 18
        raw = bytes.fromhex(value[:16])
        assert int(value[16:], 16) == sum(raw) & 0xFF



def test_challenge_response_is_two_des_blocks() -> None:
    challenge = bytes(range(16))
    response = challenge_response("SamplePw", challenge)
    assert len(response) == 16
    assert response != challenge_response("Different", challenge)


def test_challenge_response_requires_sixteen_byte_challenge() -> None:
    with pytest.raises(ValueError):
        challenge_response("SamplePw", b"short")
