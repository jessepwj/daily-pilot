"""The Hub's own TLS certificate, made with nothing but Python: Windows has no openssl.

A P-256 key and a self-signed certificate, once per computer. The phone does not ask who signed it; it keeps the
fingerprint it was given when the two were paired and takes no other.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time

_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296, 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
_CURVE = b"\x06\x08\x2a\x86\x48\xce\x3d\x03\x01\x07"  # prime256v1, by name: Android refuses a curve spelled out in numbers
_EC_KEY = b"\x06\x07\x2a\x86\x48\xce\x3d\x02\x01"
_ECDSA_SHA256 = b"\x06\x08\x2a\x86\x48\xce\x3d\x04\x03\x02"
_COMMON_NAME = b"\x06\x03\x55\x04\x03"


def _add(a: tuple[int, int] | None, b: tuple[int, int] | None) -> tuple[int, int] | None:
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % _P == 0:
            return None
        k = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, _P)
    else:
        k = (b[1] - a[1]) * pow(b[0] - a[0], -1, _P)
    x = (k * k - a[0] - b[0]) % _P
    return x, (k * (a[0] - x) - a[1]) % _P


def _times(k: int) -> tuple[int, int]:
    out, at = None, _G
    while k:
        if k & 1:
            out = _add(out, at)
        at = _add(at, at)
        k >>= 1
    assert out is not None
    return out


def _der(tag: int, body: bytes) -> bytes:
    n = len(body)
    size = bytes([n]) if n < 128 else bytes([0x80 | (n.bit_length() + 7) // 8]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + size + body


def _int(n: int) -> bytes:
    return _der(0x02, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def _seq(*parts: bytes) -> bytes:
    return _der(0x30, b"".join(parts))


def _pem(what: str, der: bytes) -> str:
    text = base64.b64encode(der).decode("ascii")
    return "\n".join([f"-----BEGIN {what}-----", *(text[i : i + 64] for i in range(0, len(text), 64)), f"-----END {what}-----", ""])


def make(name: str, days: int = 3650) -> tuple[str, str]:
    """Certificate and private key, both as PEM text."""
    d = secrets.randbelow(_N - 1) + 1
    x, y = _times(d)
    point = _der(0x03, b"\x00\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big"))
    key = _seq(_int(1), _der(0x04, d.to_bytes(32, "big")), _der(0xA0, _CURVE), _der(0xA1, point))

    who = _seq(_der(0x31, _seq(_COMMON_NAME, _der(0x0C, name.encode("utf-8")))))
    now = int(time.time())
    since, until = (_der(0x18, time.strftime("%Y%m%d%H%M%SZ", time.gmtime(t)).encode()) if time.gmtime(t).tm_year >= 2050 else _der(0x17, time.strftime("%y%m%d%H%M%SZ", time.gmtime(t)).encode())
                    for t in (now - 86400, now + days * 86400))
    body = _seq(
        _der(0xA0, _int(2)), _int(secrets.randbits(120) | 1 << 119), _seq(_ECDSA_SHA256), who, _seq(since, until), who,
        _seq(_seq(_EC_KEY, _CURVE), point),
    )
    digest = int.from_bytes(hashlib.sha256(body).digest(), "big")
    r = s = 0
    while not r or not s:
        k = secrets.randbelow(_N - 1) + 1
        r = _times(k)[0] % _N
        s = pow(k, -1, _N) * (digest + r * d) % _N
    signed = _seq(body, _seq(_ECDSA_SHA256), _der(0x03, b"\x00" + _seq(_int(r), _int(s))))
    return _pem("CERTIFICATE", signed), _pem("EC PRIVATE KEY", key)


def names_its_curve(der: bytes) -> bool:
    """Certificates made by an old openssl spell the curve out, and Android does not take those."""
    return _CURVE in der
