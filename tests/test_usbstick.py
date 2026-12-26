"""USB-Stick kurz einbinden (app/usbstick.py): auch wenn sync hängt oder umount scheitert, wird ausgehängt (notfalls
«umount -l») – und der Fehler gemeldet (R33). Geprüft über first_stick selbst (nicht nur _release)."""
from __future__ import annotations

import subprocess

import pytest

from app import usbstick
from tests.test_review_rest import _helper


def test_release_after_sync_timeout_and_umount_error(tmp_path, monkeypatch):
    monkeypatch.setattr(usbstick, "MNT", tmp_path)
    monkeypatch.setattr(usbstick, "candidates", lambda: ["sda1"])
    mnt = tmp_path / "sda1"
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "blkid":
            return subprocess.CompletedProcess(cmd, 0, stdout="vfat\n")
        if cmd[0] == "mount":
            (mnt / "offen").write_text("x")             # «eingehängt»: rmdir scheitert, bis wirklich ausgehängt
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[0] == "sync":
            raise subprocess.TimeoutExpired(cmd, 60)
        if cmd[:1] == ["umount"] and "-l" not in cmd:
            raise OSError("umount kaputt")
        if "-l" in cmd:
            (mnt / "offen").unlink()
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(usbstick.subprocess, "run", fake_run)
    with pytest.raises(usbstick.StickError) as e:
        with usbstick.first_stick() as (dev, path):
            assert (dev, path) == ("sda1", mnt)
    assert e.value.step == "sync"
    assert ["umount", "-l", str(mnt)] in calls and not mnt.exists()


def _fake_stick(monkeypatch, bad: str):
    """blkid, mount, sync, umount nachgebildet; der Befehl «bad» endet mit Rückgabewert 1."""
    def fake_run(cmd, **kw):
        if cmd[0] == "blkid":
            return subprocess.CompletedProcess(cmd, 0, stdout="vfat\n")
        return subprocess.CompletedProcess(cmd, int(cmd[0] == bad and "-l" not in cmd))
    monkeypatch.setattr(usbstick.subprocess, "run", fake_run)


@pytest.mark.parametrize("bad", ["", "sync", "umount"])
def test_failed_sync_or_umount_is_reported(tmp_path, monkeypatch, bad):
    """R33: Auch ein Rückgabewert ungleich 0 (nicht nur eine Ausnahme) zählt; ein Fehler beim Schreiben geht vor."""
    monkeypatch.setattr(usbstick, "MNT", tmp_path)
    monkeypatch.setattr(usbstick, "candidates", lambda: ["sda1"])
    _fake_stick(monkeypatch, bad)
    if bad:
        with pytest.raises(usbstick.StickError) as e:
            with usbstick.first_stick():
                pass
        assert e.value.step == bad
    else:
        with usbstick.first_stick() as (dev, _):
            assert dev == "sda1"
    with pytest.raises(ValueError):
        with usbstick.first_stick():
            raise ValueError("Schreiben")
    assert not (tmp_path / "sda1").exists()


@pytest.mark.parametrize("bad,code", [("sync", "write"), ("umount", "mount")])
def test_automatic_backup_fails_when_stick_cannot_be_flushed(tmp_path, monkeypatch, bad, code):
    """R33: Die automatische Sicherung gilt dann als gescheitert; nur gelesen (APK holen) oder ohne Ordner: egal."""
    s = _helper("sicherung_stick", "festpos-sicherung")
    monkeypatch.setattr(s, "MNT", tmp_path)
    monkeypatch.setattr(s, "candidates", lambda: ["sda1"])
    _fake_stick(monkeypatch, bad)
    assert s.on_stick(lambda f: {"state": "ok"}) is None          # Stick ohne den Ordner
    (tmp_path / "sda1" / s.backup.STICK_DIR).mkdir(parents=True)
    with pytest.raises(s.Fehler) as e:
        s.on_stick(lambda f: {"state": "ok"})
    assert e.value.code == code
    assert s.on_stick(lambda f: {}, writes=False) == {"device": "sda1"}
