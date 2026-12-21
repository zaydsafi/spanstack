# Passkeys / WebAuthn (`spanstack-passkeys`, 0.16.0-alpha)

WebAuthn relying-party helpers. Stdlib-only (CBOR, P-256 ECDSA and RSA
verification are implemented in pure Python). **This is a documented
subset, not a complete WebAuthn implementation** — see the matrix below.

```python
from spanstack_passkeys import RelyingParty, SqliteCredentialStore, b64url_decode

rp = RelyingParty(
    "example.com",
    "Example",
    {"https://example.com"},
    store=SqliteCredentialStore("passkeys.sqlite3"),
    min_rsa_bits=2048,  # recommended for production
)

options = rp.begin_registration("user-1", "ada@example.com")  # JSON-ready dict
credential = rp.finish_registration("user-1", response_dict)  # verifies + stores

options = rp.begin_authentication("user-1")  # or () for usernameless flow
user_id, credential = rp.finish_authentication(response_dict)  # verifies + counter
```

Responses are the usual WebAuthn JSON shape (`id`/`rawId`, `type`,
`response.clientDataJSON`, `attestationObject` / `authenticatorData` +
`signature`, base64url-encoded). Challenges are 32 random bytes,
single-use, purpose-scoped and expiring (`ChallengeStore`, 5 min default);
a challenge is burned even if later verification fails.

For tests, `SyntheticAuthenticator` generates real ES256/RS256
credentials and signed responses in-process:

```python
from spanstack_passkeys import SyntheticAuthenticator

auth = SyntheticAuthenticator()  # or algorithm=-257 for RS256
response = auth.create_credential(
    challenge=b64url_decode(options["challenge"]),
    rp_id="example.com",
    origin="https://example.com",
    attestation_format="packed",
)
```

## Supported subset

| Area | Supported | Not supported |
| --- | --- | --- |
| Algorithms | ES256 (-7, P-256), RS256 (-257) | EdDSA, ES384/512, PS256, RS1 |
| Attestation | `none`, packed **self**-attestation | packed x5c, fido-u2f, tpm, android-key, android-safetynet, apple |
| clientDataJSON | type/challenge/origin validation, crossOrigin rejected | tokenBinding |
| authenticatorData | rpIdHash, UP/UV/BE/BS/AT/ED flags, signCount, attested credential data | extension *validation* (ED is parsed, then ignored) |
| COSE_Key | EC2 P-256 (point-on-curve checked), RSA | OKP, other curves |
| Stores | in-memory, SQLite | — |
| Clone detection | signature-counter regression rejected; zero-counter authenticators allowed | — |

Unsupported formats/algorithms raise `UnsupportedAttestationError` /
`UnsupportedAlgorithmError` — they are never silently accepted.

## Limits and security notes

- No attestation certificate-chain, FIDO MDS, or AAGUID trust validation:
  with `none`/packed-self you learn that the credential key signed, not
  what kind of authenticator holds it. That matches typical passkey
  deployments but is a policy decision for the relying party.
- Pure-Python ECDSA is **not constant-time**. Verification operates on
  public data; the signing code exists only for `SyntheticAuthenticator`
  (RFC 6979 nonces) and must not protect real private keys.
- `min_rsa_bits` defaults to 1024 so test authenticators work; pass
  `2048` in production.
- The relying party must still handle sessions, user accounts, CSRF,
  rate limiting, and recovery flows; this package covers the WebAuthn
  ceremony verification only.
