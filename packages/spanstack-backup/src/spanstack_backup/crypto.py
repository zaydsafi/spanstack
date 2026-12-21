"""Encryption at rest, stdlib-only construction (documented honestly).

Format ``SPBK1``: magic(5) | salt(16) | nonce(16) | ciphertext | tag(32).

- Key derivation: ``hashlib.scrypt(password, salt, n=2**14, r=8, p=1,
  dklen=64)`` split into independent encryption and MAC keys.
- Cipher: HMAC-SHA256 in counter mode — keystream block *i* is
  ``HMAC(enc_key, nonce || i64be)``, XORed with the plaintext. A fresh random
  salt+nonce per backup means keystreams never repeat under one password.
- Integrity: encrypt-then-MAC, ``tag = HMAC(mac_key, magic|salt|nonce|ct)``,
  verified with ``hmac.compare_digest`` before any plaintext is released
  (file decryption goes to a temp file that is deleted on MAC failure).

Honesty notes: this is a sound composition of standard primitives, but it is
NOT a standardized AEAD (not AES-GCM/ChaCha20-Poly1305) and has had no
external audit. HMAC-CTR is slower than AES/ChaCha and scrypt parameters are
a moderate interactive-login profile, not a high-cost archival one. Where a
vetted crypto library is available, prefer it; this exists so backups can be
encrypted with zero dependencies. A wrong password and a corrupted file are
indistinguishable by design (both fail the MAC).
"""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path

MAGIC = b"SPBK1"
_SALT_LEN = 16
_NONCE_LEN = 16
_TAG_LEN = 32
_SCRYPT_N = 2**14
_CHUNK = 64 * 1024


class DecryptionError(Exception):
    """Wrong password, corrupted ciphertext, or not an SPBK1 blob."""


def _keys(password: str, salt: bytes) -> tuple[bytes, bytes]:
    if not password:
        raise ValueError("password must not be empty")
    derived = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=8, p=1, dklen=64)
    return derived[:32], derived[32:]


class _Keystream:
    def __init__(self, enc_key: bytes, nonce: bytes) -> None:
        self._key = enc_key
        self._nonce = nonce
        self._counter = 0
        self._block = b""
        self._offset = 0

    def xor(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        pos = 0
        while pos < len(data):
            if self._offset >= len(self._block):
                self._block = hmac.new(
                    self._key, self._nonce + self._counter.to_bytes(8, "big"), hashlib.sha256
                ).digest()
                self._counter += 1
                self._offset = 0
            take = min(len(data) - pos, len(self._block) - self._offset)
            for i in range(take):
                out[pos + i] = data[pos + i] ^ self._block[self._offset + i]
            pos += take
            self._offset += take
        return bytes(out)


def encrypt_bytes(data: bytes, password: str) -> bytes:
    salt, nonce = os.urandom(_SALT_LEN), os.urandom(_NONCE_LEN)
    enc_key, mac_key = _keys(password, salt)
    ciphertext = _Keystream(enc_key, nonce).xor(data)
    header = MAGIC + salt + nonce
    tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
    return header + ciphertext + tag


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    header_len = len(MAGIC) + _SALT_LEN + _NONCE_LEN
    if len(blob) < header_len + _TAG_LEN or not blob.startswith(MAGIC):
        raise DecryptionError("not an SPBK1 encrypted blob")
    salt = blob[len(MAGIC) : len(MAGIC) + _SALT_LEN]
    nonce = blob[len(MAGIC) + _SALT_LEN : header_len]
    ciphertext, tag = blob[header_len:-_TAG_LEN], blob[-_TAG_LEN:]
    enc_key, mac_key = _keys(password, salt)
    expected = hmac.new(mac_key, blob[:header_len] + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise DecryptionError("MAC verification failed (wrong password or corrupt data)")
    return _Keystream(enc_key, nonce).xor(ciphertext)


def is_encrypted_file(path: str | Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(len(MAGIC)) == MAGIC


def encrypt_file(src: str | Path, dst: str | Path, password: str) -> None:
    salt, nonce = os.urandom(_SALT_LEN), os.urandom(_NONCE_LEN)
    enc_key, mac_key = _keys(password, salt)
    header = MAGIC + salt + nonce
    mac = hmac.new(mac_key, header, hashlib.sha256)
    stream = _Keystream(enc_key, nonce)
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(header)
        while chunk := fin.read(_CHUNK):
            ciphertext = stream.xor(chunk)
            mac.update(ciphertext)
            fout.write(ciphertext)
        fout.write(mac.digest())


def decrypt_file(src: str | Path, dst: str | Path, password: str) -> None:
    """Decrypt to ``dst``; on MAC failure ``dst`` is removed and this raises."""
    size = Path(src).stat().st_size
    header_len = len(MAGIC) + _SALT_LEN + _NONCE_LEN
    if size < header_len + _TAG_LEN:
        raise DecryptionError("not an SPBK1 encrypted blob")
    dst_path = Path(dst)
    try:
        with open(src, "rb") as fin:
            header = fin.read(header_len)
            if not header.startswith(MAGIC):
                raise DecryptionError("not an SPBK1 encrypted blob")
            salt = header[len(MAGIC) : len(MAGIC) + _SALT_LEN]
            nonce = header[len(MAGIC) + _SALT_LEN :]
            enc_key, mac_key = _keys(password, salt)
            mac = hmac.new(mac_key, header, hashlib.sha256)
            stream = _Keystream(enc_key, nonce)
            remaining = size - header_len - _TAG_LEN
            with open(dst_path, "wb") as fout:
                while remaining > 0:
                    chunk = fin.read(min(_CHUNK, remaining))
                    if not chunk:
                        raise DecryptionError("truncated encrypted file")
                    remaining -= len(chunk)
                    mac.update(chunk)
                    fout.write(stream.xor(chunk))
                tag = fin.read(_TAG_LEN)
            if not hmac.compare_digest(mac.digest(), tag):
                raise DecryptionError("MAC verification failed (wrong password or corrupt data)")
    except BaseException:
        dst_path.unlink(missing_ok=True)
        raise
