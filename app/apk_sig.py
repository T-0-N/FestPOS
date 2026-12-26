"""Signaturzertifikate einer APK aus dem APK-Signaturblock (v2, v3, v3.1) lesen – R34.

Android installiert eine APK nur, wenn ihre Signatur zum Zertifikat im Signaturblock passt; ab v2 gilt der Block, nicht
mehr die JAR-Signatur (v1). Wer also das Zertifikat kennt, weiss, wer die APK signiert hat – ohne die Signatur hier
selbst nachzurechnen. Weil Android je nach Version v3.1, v3 oder v2 nimmt, zählen die Zertifikate ALLER dieser Blöcke:
Eine APK gilt nur, wenn jedes davon bekannt ist. Ohne v2/v3-Block (nur v1) gilt sie nie.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

MAGIC = b"APK Sig Block 42"
BLOCK_IDS = (0x7109871A, 0xF05368C0, 0x1B93AD61)        # v2, v3, v3.1
BLOCK_MAX = 16 * 1024 * 1024
# Zertifikat (SHA-256), mit dem der Herausgeber von Fully Kiosk seine APKs signiert (gültig bis 2041). Ein neues kommt mit
# einem FestPOS-Update; eine anders signierte «Fully-APK» nimmt kein Pi an (Upload, andere Pi, Stick).
FULLY_CERTS = frozenset({"bf9a9e13ed7140af7258dcacded0379776050b0b8d4305b34a825f1de5d0e362"})


class ApkSigError(ValueError):
    """Kein lesbarer APK-Signaturblock (v2/v3)."""


def _lp(buf: bytes, off: int) -> tuple[bytes, int]:
    """Wert mit vorangestellter Länge (uint32 LE) -> (Wert, nächster Offset)."""
    if off + 4 > len(buf):
        raise ApkSigError("kurz")
    (n,) = struct.unpack_from("<I", buf, off)
    off += 4
    if off + n > len(buf):
        raise ApkSigError("kurz")
    return buf[off:off + n], off + n


def _seq(buf: bytes) -> list[bytes]:
    out, off = [], 0
    while off < len(buf):
        item, off = _lp(buf, off)
        out.append(item)
    return out


def _eocd(f, size: int) -> tuple[int, int]:
    """Offset des Zentralverzeichnisses und des End-Eintrags (wie Android: kürzester passender ZIP-Kommentar)."""
    tail_len = min(size, 22 + 0xFFFF)
    f.seek(size - tail_len)
    tail = f.read(tail_len)
    for comment in range(0, tail_len - 21):
        pos = tail_len - 22 - comment
        if tail[pos:pos + 4] == b"PK\x05\x06" and struct.unpack_from("<H", tail, pos + 20)[0] == comment:
            cd_off = struct.unpack_from("<I", tail, pos + 16)[0]
            return cd_off, size - tail_len + pos
    raise ApkSigError("kein ZIP-Ende")


def _blocks(path: Path) -> dict[int, bytes]:
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        cd_off, eocd = _eocd(f, size)
        if cd_off < 32 or cd_off > eocd:
            raise ApkSigError("Zentralverzeichnis")
        f.seek(cd_off - 24)
        footer = f.read(24)
        if footer[8:] != MAGIC:
            raise ApkSigError("kein Signaturblock")
        (n,) = struct.unpack_from("<Q", footer, 0)
        if n < 24 or n > BLOCK_MAX or n + 8 > cd_off:
            raise ApkSigError("Grösse")
        f.seek(cd_off - n - 8)
        block = f.read(n + 8)
    if struct.unpack_from("<Q", block, 0)[0] != n:
        raise ApkSigError("Grösse")
    pairs, off, end = {}, 8, len(block) - 24
    while off < end:
        if off + 12 > end:
            raise ApkSigError("Paar")
        ln, pid = struct.unpack_from("<QI", block, off)
        if ln < 4 or off + 8 + ln > end:
            raise ApkSigError("Paar")
        if pid in BLOCK_IDS:
            pairs[pid] = block[off + 12:off + 8 + ln]
        off += 8 + ln
    return pairs


def signer_certs(path: Path) -> list[str]:
    """SHA-256 (hex, klein) des Signaturzertifikats jedes Unterzeichners in allen v2/v3/v3.1-Blöcken, ohne Doppel."""
    pairs = _blocks(path)
    if not pairs:
        raise ApkSigError("weder v2 noch v3")
    out: list[str] = []
    for value in pairs.values():
        (signers_buf, _) = _lp(value, 0)
        signers = _seq(signers_buf)
        if not signers:
            raise ApkSigError("kein Unterzeichner")
        for signer in signers:
            signed, _ = _lp(signer, 0)
            _digests, off = _lp(signed, 0)
            certs_buf, _ = _lp(signed, off)
            certs = _seq(certs_buf)
            if not certs:
                raise ApkSigError("kein Zertifikat")
            fp = hashlib.sha256(certs[0]).hexdigest()
            if fp not in out:
                out.append(fp)
    return out


def signed_by(path: Path, allowed: frozenset[str] | set[str]) -> bool:
    """True, wenn die APK lesbar signiert ist und jedes Zertifikat darin erlaubt ist."""
    try:
        certs = signer_certs(path)
    except (OSError, ApkSigError, struct.error):
        return False
    return bool(certs) and all(c in allowed for c in certs)
