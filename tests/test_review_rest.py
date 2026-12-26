"""Review 2026-12, letzte MITTEL-Gruppe: R33 (Stick vom Gerät zurücklesen), R65 (Übergabe)."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path

DEPLOY = Path(__file__).parent.parent / "deploy"


def _helper(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(DEPLOY / file))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


def test_read_back_drops_cache_and_write_all_handles_short_writes(tmp_path, monkeypatch):
    """R33: Zurücklesen verwirft zuerst den Zwischenspeicher (sonst prüft man den Speicher des Pi statt den Stick);
    os.write darf weniger nehmen, als es bekommt."""
    from app import usbstick
    advice = []
    monkeypatch.setattr(os, "posix_fadvise", lambda fd, off, n, how: advice.append(how))
    real, calls = os.write, []

    def short(fd, data):
        calls.append(len(data))
        return real(fd, bytes(data[:5]))
    monkeypatch.setattr(os, "write", short)
    f = tmp_path / "a.bin"
    fd = os.open(f, os.O_WRONLY | os.O_CREAT)
    try:
        usbstick.write_all(fd, bytes(range(256)))
    finally:
        os.close(fd)
    monkeypatch.setattr(os, "write", real)
    assert usbstick.read_back(f) == bytes(range(256)) and len(calls) > 50
    assert advice == [os.POSIX_FADV_DONTNEED]


def test_season_archive_on_stick_is_checked_from_the_device(tmp_path, monkeypatch):
    """R33: Die Prüfsumme des Saison-Archivs auf dem Stick kommt aus read_back (vom Gerät), der Ordner wird
    geschrieben – stimmt das Zurückgelesene nicht, stimmt auch die Prüfsumme nicht."""
    import hashlib
    from app import usbstick
    w = _helper("wiederherstellen_r33", "festpos-wiederherstellen")
    synced = []
    monkeypatch.setattr(usbstick, "sync_dir", lambda d: synced.append(Path(d).name))
    monkeypatch.setattr(usbstick, "read_back", lambda p: b"anders")
    path, sha = w.archiv_auf_ordner(tmp_path, "festpos-saison-2026.festpos", b"FESTPOS-ARCHIV")
    assert sha == hashlib.sha256(b"anders").hexdigest() and synced == [w.ARCHIV_STICK]
    assert (tmp_path / path).read_bytes() == b"FESTPOS-ARCHIV"


def test_automatic_backup_verifies_what_the_stick_returns(tmp_path, monkeypatch):
    """R33: Die automatische Sicherung prüft, was vom Stick zurückkommt – nicht die Daten im Speicher."""
    import pytest
    from app import backup, usbstick
    s = _helper("sicherung_r33", "festpos-sicherung")
    data = backup.pack({"festpos.sqlite": b"x"}, "pw-123456789")
    monkeypatch.setattr(usbstick, "read_back", lambda p: data[:-1])
    with pytest.raises(s.Fehler) as e:
        s.write_into(tmp_path, data, 1_800_000_000, "pw-123456789")
    assert e.value.code == "verify" and not list(tmp_path.iterdir())
    monkeypatch.setattr(usbstick, "read_back", lambda p: Path(p).read_bytes())
    assert s.write_into(tmp_path, data, 1_800_000_000, "pw-123456789").endswith(".festpos")
