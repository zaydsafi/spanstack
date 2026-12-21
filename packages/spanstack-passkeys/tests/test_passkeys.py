# spanstack-passkeys: CBOR, crypto, WebAuthn subset ceremonies.
import hashlib
import json

import pytest
from spanstack_passkeys import (
    ALG_ES256,
    ALG_RS256,
    ChallengeError,
    ChallengeStore,
    CloneDetectedError,
    CredentialNotFoundError,
    InMemoryCredentialStore,
    RelyingParty,
    SignatureError,
    SqliteCredentialStore,
    SyntheticAuthenticator,
    UnsupportedAlgorithmError,
    UnsupportedAttestationError,
    ValidationError,
    b64url_decode,
    b64url_encode,
    cbor,
    parse_authenticator_data,
    parse_client_data,
    parse_cose_key,
    validate_client_data,
    verify_assertion,
    verify_attestation,
)
from spanstack_passkeys.crypto import (
    CryptoError,
    der_decode_ecdsa_signature,
    der_encode_ecdsa_signature,
    ecdsa_p256_sign,
    ecdsa_p256_verify,
    p256_generate_keypair,
    p256_point_on_curve,
    p256_public_key,
    rsa_pkcs1v15_sha256_sign,
    rsa_pkcs1v15_sha256_verify,
)
from spanstack_passkeys.synthetic import rsa_generate_keypair

RP_ID = "example.com"
ORIGIN = "https://example.com"


def make_rp(**kwargs):
    return RelyingParty(RP_ID, "Example", {ORIGIN}, **kwargs)


def register(rp, auth, user_id="u1", fmt="none", **kwargs):
    options = rp.begin_registration(user_id, "ada@example.com")
    response = auth.create_credential(
        challenge=b64url_decode(options["challenge"]),
        rp_id=RP_ID,
        origin=ORIGIN,
        attestation_format=fmt,
        **kwargs,
    )
    return rp.finish_registration(user_id, response)


def authenticate(rp, auth, user_id="u1"):
    options = rp.begin_authentication(user_id)
    response = auth.get_assertion(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    return rp.finish_authentication(response)


# --- CBOR (RFC 8949 appendix A vectors) ---


def test_cbor_rfc8949_vectors():
    assert cbor.loads(bytes.fromhex("00")) == 0
    assert cbor.loads(bytes.fromhex("20")) == -1
    assert cbor.loads(bytes.fromhex("3863")) == -100
    assert cbor.loads(bytes.fromhex("83010203")) == [1, 2, 3]
    assert cbor.loads(bytes.fromhex("a201020304")) == {1: 2, 3: 4}
    assert cbor.loads(bytes.fromhex("6449455446")) == "IETF"
    assert cbor.loads(bytes.fromhex("f5")) is True
    assert cbor.loads(bytes.fromhex("f6")) is None
    assert cbor.loads(bytes.fromhex("fb400921fb54442d18")) == pytest.approx(3.141592653589793)
    assert cbor.loads(bytes.fromhex("9fff")) == []
    assert cbor.loads(bytes.fromhex("5f42010243030405ff")) == b"\x01\x02\x03\x04\x05"
    assert cbor.loads(bytes.fromhex("bf61610161629f0203ffff")) == {"a": 1, "b": [2, 3]}


def test_cbor_round_trip_and_errors():
    value = {"fmt": "none", "attStmt": {}, "authData": b"\x00\xff", "n": -257, "l": [1, "x"]}
    assert cbor.loads(cbor.dumps(value)) == value
    assert cbor.loads(cbor.dumps({1: 2, 3: -7, -1: 1, -2: b"ab"})) == {
        1: 2,
        3: -7,
        -1: 1,
        -2: b"ab",
    }
    with pytest.raises(cbor.CborError):
        cbor.loads(b"\x01\x02")  # trailing bytes
    with pytest.raises(cbor.CborError):
        cbor.loads(b"\x83\x01\x02")  # truncated array
    with pytest.raises(cbor.CborError):
        cbor.loads(bytes.fromhex("a201020103"))  # duplicate key
    with pytest.raises(cbor.CborError):
        cbor.loads(bytes.fromhex("c000"))  # tag unsupported


# --- crypto ---


def test_p256_generator_and_rfc6979_vector():
    (gx, gy) = p256_public_key(1)
    assert gx == 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
    assert gy == 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
    # RFC 6979 appendix A.2.5 (P-256, SHA-256, message "sample").
    private = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721
    public = p256_public_key(private)
    assert public[0] == 0x60FED4BA255A9D31C961EB74C6356D68C049B8923B61FA6CE669622E60F29FB6
    assert public[1] == 0x7903FE1008B8BC99A41AE9E95628BC64F2F1B20C2D7E9F5177A3C294D4462299
    (r, s) = ecdsa_p256_sign(private, b"sample")
    assert r == 0xEFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716
    assert ecdsa_p256_verify(public, b"sample", r, s)
    assert not ecdsa_p256_verify(public, b"Sample", r, s)


def test_ecdsa_sign_verify_and_der():
    (private, public) = p256_generate_keypair()
    assert p256_point_on_curve(*public)
    assert not p256_point_on_curve(public[0], (public[1] + 1) % (2**256))
    (r, s) = ecdsa_p256_sign(private, b"message")
    assert ecdsa_p256_verify(public, b"message", r, s)
    assert not ecdsa_p256_verify(public, b"message", r, s ^ 1)
    assert der_decode_ecdsa_signature(der_encode_ecdsa_signature(r, s)) == (r, s)
    with pytest.raises(CryptoError):
        der_decode_ecdsa_signature(b"\x30\x03\x02\x01\x05")  # missing s
    with pytest.raises(CryptoError):
        der_decode_ecdsa_signature(der_encode_ecdsa_signature(r, s) + b"\x00")


def test_rsa_sign_verify():
    (modulus, exponent, private) = rsa_generate_keypair(1024)
    signature = rsa_pkcs1v15_sha256_sign(modulus, private, b"hello")
    assert rsa_pkcs1v15_sha256_verify(modulus, exponent, b"hello", signature)
    assert not rsa_pkcs1v15_sha256_verify(modulus, exponent, b"hellp", signature)
    assert not rsa_pkcs1v15_sha256_verify(modulus, exponent, b"hello", signature[:-1])
    tampered = bytes([signature[0] ^ 1]) + signature[1:]
    assert not rsa_pkcs1v15_sha256_verify(modulus, exponent, b"hello", tampered)


# --- challenges and client data ---


def test_challenge_store_single_use_expiry_and_purpose():
    now = [1000.0]
    store = ChallengeStore(ttl_seconds=60, clock=lambda: now[0])
    challenge = store.issue("registration")
    assert len(challenge) == 32
    with pytest.raises(ChallengeError):
        store.consume(challenge, "authentication")
    store.consume(challenge, "registration")
    with pytest.raises(ChallengeError):
        store.consume(challenge, "registration")  # replay
    stale = store.issue("registration")
    now[0] += 61
    with pytest.raises(ChallengeError):
        store.consume(stale, "registration")
    assert len(store) == 0


def test_client_data_validation():
    challenge = b"\x01" * 32
    raw = json.dumps(
        {
            "type": "webauthn.get",
            "challenge": b64url_encode(challenge),
            "origin": ORIGIN,
            "crossOrigin": False,
        }
    ).encode()
    parsed = validate_client_data(
        raw,
        expected_type="webauthn.get",
        expected_challenge=challenge,
        allowed_origins={ORIGIN},
    )
    assert parsed.origin == ORIGIN and parsed.challenge == challenge
    with pytest.raises(ValidationError):
        validate_client_data(
            raw,
            expected_type="webauthn.create",
            expected_challenge=challenge,
            allowed_origins={ORIGIN},
        )
    with pytest.raises(ChallengeError):
        validate_client_data(
            raw,
            expected_type="webauthn.get",
            expected_challenge=b"\x02" * 32,
            allowed_origins={ORIGIN},
        )
    with pytest.raises(ValidationError):
        validate_client_data(
            raw,
            expected_type="webauthn.get",
            expected_challenge=challenge,
            allowed_origins={"https://evil.example"},
        )
    assert parse_client_data(raw).type == "webauthn.get"
    with pytest.raises(ValidationError):
        parse_client_data(b"not json")


def test_b64url_strictness():
    assert b64url_decode(b64url_encode(b"\xfb\xff\xfe")) == b"\xfb\xff\xfe"
    assert "=" not in b64url_encode(b"\x01")
    with pytest.raises(ValidationError):
        b64url_decode("not valid!")


# --- options generation ---


def test_registration_and_authentication_options():
    rp = make_rp()
    options = rp.begin_registration("u1", "ada@example.com", display_name="Ada")
    assert options["rp"] == {"id": RP_ID, "name": "Example"}
    assert options["user"]["name"] == "ada@example.com"
    assert options["user"]["displayName"] == "Ada"
    assert {p["alg"] for p in options["pubKeyCredParams"]} == {ALG_ES256, ALG_RS256}
    assert len(b64url_decode(options["challenge"])) == 32
    assert options["excludeCredentials"] == []
    json.dumps(options)  # JSON-ready

    auth = SyntheticAuthenticator()
    credential = register(rp, auth)
    options2 = rp.begin_registration("u1", "ada@example.com")
    assert options2["excludeCredentials"][0]["id"] == credential.credential_id_b64
    auth_options = rp.begin_authentication("u1")
    assert auth_options["rpId"] == RP_ID
    assert auth_options["allowCredentials"][0]["id"] == credential.credential_id_b64
    assert rp.begin_authentication()["allowCredentials"] == []  # usernameless


# --- full ceremonies ---


@pytest.mark.parametrize("fmt", ["none", "packed"])
def test_es256_ceremony_round_trip(fmt):
    rp = make_rp()
    auth = SyntheticAuthenticator()
    credential = register(rp, auth, fmt=fmt)
    assert credential.attestation_format == fmt
    assert credential.public_key.algorithm == ALG_ES256
    assert credential.sign_count == 0
    (user_id, updated) = authenticate(rp, auth)
    assert user_id == "u1"
    assert updated.sign_count == 1
    assert rp.store.get(credential.credential_id).sign_count == 1
    (_, updated2) = authenticate(rp, auth)
    assert updated2.sign_count == 2


def test_rs256_ceremony_round_trip():
    rp = make_rp()
    auth = SyntheticAuthenticator(algorithm=ALG_RS256)
    credential = register(rp, auth, fmt="packed")
    assert credential.public_key.algorithm == ALG_RS256
    assert credential.public_key.modulus.bit_length() == 1024
    (user_id, updated) = authenticate(rp, auth)
    assert (user_id, updated.sign_count) == ("u1", 1)


def test_sqlite_store_round_trip(tmp_path):
    store = SqliteCredentialStore(str(tmp_path / "creds.sqlite3"))
    rp = make_rp(store=store)
    auth = SyntheticAuthenticator()
    credential = register(rp, auth, fmt="packed")
    store.close()
    reopened = SqliteCredentialStore(str(tmp_path / "creds.sqlite3"))
    loaded = reopened.get(credential.credential_id)
    assert loaded.public_key.x == credential.public_key.x
    assert loaded.transports == ("internal",)
    assert reopened.user_id_for(credential.credential_id) == "u1"
    assert [c.credential_id for c in reopened.list_for_user("u1")] == [credential.credential_id]
    reopened.update_sign_count(credential.credential_id, 7)
    assert reopened.get(credential.credential_id).sign_count == 7
    assert reopened.delete(credential.credential_id)
    with pytest.raises(CredentialNotFoundError):
        reopened.get(credential.credential_id)
    reopened.close()


def test_in_memory_store():
    store = InMemoryCredentialStore()
    rp = make_rp(store=store)
    credential = register(rp, SyntheticAuthenticator())
    assert store.list_for_user("nobody") == []
    assert store.user_id_for(credential.credential_id) == "u1"
    assert store.delete(credential.credential_id)
    assert not store.delete(credential.credential_id)


# --- negative ceremony cases ---


def test_wrong_origin_and_rp_id_rejected():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    options = rp.begin_registration("u1", "ada")
    response = auth.create_credential(
        challenge=b64url_decode(options["challenge"]),
        rp_id=RP_ID,
        origin="https://evil.example",
    )
    with pytest.raises(ValidationError, match="origin"):
        rp.finish_registration("u1", response)

    options = rp.begin_registration("u1", "ada")
    response = auth.create_credential(
        challenge=b64url_decode(options["challenge"]),
        rp_id="other.example",
        origin=ORIGIN,
    )
    with pytest.raises(ValidationError, match="rpIdHash"):
        rp.finish_registration("u1", response)


def test_challenge_replay_rejected():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    options = rp.begin_registration("u1", "ada")
    response = auth.create_credential(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    rp.finish_registration("u1", response)
    with pytest.raises(ChallengeError):
        rp.finish_registration("u1", response)


def test_tampered_assertion_signature_rejected():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    register(rp, auth)
    options = rp.begin_authentication("u1")
    response = auth.get_assertion(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    signature = bytearray(b64url_decode(response["response"]["signature"]))
    signature[-1] ^= 1
    response["response"]["signature"] = b64url_encode(bytes(signature))
    with pytest.raises(SignatureError):
        rp.finish_authentication(response)


def test_clone_detection_counter_regression():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    credential = register(rp, auth)
    authenticate(rp, auth)  # counter now 1 in store
    # Simulate a cloned authenticator replaying counter 1 with a fresh challenge.
    options = rp.begin_authentication("u1")
    response = auth.get_assertion(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    # Rewind the stored counter expectation by bumping the store ahead.
    rp.store.update_sign_count(credential.credential_id, 99)
    with pytest.raises(CloneDetectedError):
        rp.finish_authentication(response)


def test_zero_counter_authenticator_allowed():
    # Authenticators without counters always report 0; that must not clone-flag.
    rp = make_rp()
    auth = SyntheticAuthenticator()
    credential = register(rp, auth)
    auth._keys[credential.credential_id].sign_count = -1  # next assertion -> 0
    (user_id, updated) = authenticate(rp, auth)
    assert (user_id, updated.sign_count) == ("u1", 0)


def test_user_verification_required():
    rp = make_rp()
    auth = SyntheticAuthenticator(user_verified=False)
    options = rp.begin_registration("u1", "ada")
    response = auth.create_credential(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    with pytest.raises(ValidationError, match="user-verification"):
        rp.finish_registration("u1", response, require_user_verification=True)


def test_unsupported_attestation_formats():
    # fmt=tpm and packed-with-x5c must both be refused clearly.
    rp = make_rp()
    auth = SyntheticAuthenticator()
    for mutate in (
        lambda obj: obj.update(fmt="tpm"),
        lambda obj: obj["attStmt"].update(x5c=[b"\x30\x00"]),
    ):
        options = rp.begin_registration("u1", "ada")
        response = auth.create_credential(
            challenge=b64url_decode(options["challenge"]),
            rp_id=RP_ID,
            origin=ORIGIN,
            attestation_format="packed",
        )
        obj = cbor.loads(b64url_decode(response["response"]["attestationObject"]))
        mutate(obj)
        response["response"]["attestationObject"] = b64url_encode(cbor.dumps(obj))
        with pytest.raises(UnsupportedAttestationError):
            rp.finish_registration("u1", response)


def test_packed_attestation_bad_signature():
    challenge = b"\x03" * 32
    auth = SyntheticAuthenticator()
    response = auth.create_credential(
        challenge=challenge, rp_id=RP_ID, origin=ORIGIN, attestation_format="packed"
    )
    obj = cbor.loads(b64url_decode(response["response"]["attestationObject"]))
    obj["attStmt"]["sig"] = obj["attStmt"]["sig"][:-1] + bytes([obj["attStmt"]["sig"][-1] ^ 1])
    with pytest.raises(SignatureError):
        verify_attestation(
            cbor.dumps(obj),
            b64url_decode(response["response"]["clientDataJSON"]),
            rp_id=RP_ID,
            expected_challenge=challenge,
            allowed_origins={ORIGIN},
        )


# --- parsing units ---


def test_parse_authenticator_data_flags():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    credential = register(rp, auth)
    options = rp.begin_authentication("u1")
    response = auth.get_assertion(
        challenge=b64url_decode(options["challenge"]), rp_id=RP_ID, origin=ORIGIN
    )
    auth_data = parse_authenticator_data(b64url_decode(response["response"]["authenticatorData"]))
    assert auth_data.user_present and auth_data.user_verified
    assert not auth_data.has_attested_credential_data
    assert auth_data.sign_count == 1
    assert auth_data.rp_id_hash == hashlib.sha256(RP_ID.encode()).digest()
    assert credential.credential_id
    with pytest.raises(ValidationError):
        parse_authenticator_data(b"\x00" * 36)
    with pytest.raises(ValidationError):
        parse_authenticator_data(b64url_decode(response["response"]["authenticatorData"]) + b"\x00")


def test_cose_key_parsing_and_rejections():
    (private, (x, y)) = p256_generate_keypair()
    key = parse_cose_key(
        cbor.dumps({1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"), -3: y.to_bytes(32, "big")})
    )
    assert (key.algorithm, key.x, key.y) == (ALG_ES256, x, y)
    with pytest.raises(UnsupportedAlgorithmError):
        parse_cose_key(cbor.dumps({1: 1, 3: -8, -1: 6, -2: b"\x00" * 32}))  # EdDSA
    with pytest.raises(ValidationError):
        # Point not on curve.
        parse_cose_key(
            cbor.dumps(
                {1: 2, 3: -7, -1: 1, -2: (1).to_bytes(32, "big"), -3: (1).to_bytes(32, "big")}
            )
        )
    with pytest.raises(ValidationError):
        # RSA modulus below the 1024-bit floor.
        parse_cose_key(
            cbor.dumps({1: 3, 3: -257, -1: (2**511 + 1).to_bytes(64, "big"), -2: b"\x01\x00\x01"})
        )


def test_verify_assertion_standalone():
    rp = make_rp()
    auth = SyntheticAuthenticator()
    credential = register(rp, auth)
    challenge = b"\x04" * 32
    response = auth.get_assertion(challenge=challenge, rp_id=RP_ID, origin=ORIGIN)
    auth_data = verify_assertion(
        credential,
        b64url_decode(response["response"]["authenticatorData"]),
        b64url_decode(response["response"]["clientDataJSON"]),
        b64url_decode(response["response"]["signature"]),
        rp_id=RP_ID,
        expected_challenge=challenge,
        allowed_origins={ORIGIN},
    )
    assert auth_data.sign_count == 1
