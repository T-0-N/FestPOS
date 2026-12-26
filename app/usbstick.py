"""USB-Stick finden und kurz einbinden (für die root-Helfer, z.B. ca.key bei der Ersteinrichtung auf den Stick).

Nur Partitionen (oder ganze Sticks ohne Partitionstabelle) an USB, die nicht eingebunden sind und von denen der Pi
nicht startet. Eingebunden wird nur für die Dauer des Schreibens, mit rw,nosuid,nodev,noexec; danach wird alles auf
den Stick geschrieben (sync -f) und er wieder ausgehängt – er kann gleich abgezogen werden. Scheitert eines davon, gilt
das Geschriebene nicht als gesichert (StickError, R33).
Wie festpos-sicherung (dort mit eigenem Ordner «festpos-sicherung» als Bedingung)."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
from pathlib import Path

SYS_BLOCK = Path(os.environ.get("FESTPOS_SYS_BLOCK", "/sys/block"))
PROC_MOUNTS = Path(os.environ.get("FESTPOS_PROC_MOUNTS", "/proc/self/mounts"))
MNT = Path(os.environ.get("FESTPOS_STICK_MOUNT", "/run/festpos-stick"))
DEV_RE = re.compile(r"^sd[a-z]{1,3}[0-9]{0,3}$")          # USB-Speicher (sda, sdb1 …)
FS_TYPES = {"vfat": "vfat", "exfat": "exfat", "ntfs": "ntfs3", "ext4": "ext4", "ext3": "ext3", "ext2": "ext2"}


class StickError(OSError):
    """Der Stick liess sich nach dem Schreiben nicht leeren (step «sync») oder nicht aushängen (step «umount»)."""

    def __init__(self, step: str):
        super().__init__(f"{step} gescheitert")
        self.step = step


def mounts() -> list[tuple[str, str]]:
    try:
        with open(PROC_MOUNTS, encoding="utf-8") as f:
            return [(ln.split()[0], ln.split()[1]) for ln in f if len(ln.split()) > 1]
    except OSError:
        return []


def candidates() -> list[str]:
    """Partitionen an USB, die nicht vom System benutzt werden (Reihenfolge: sda1, sda2, sdb …)."""
    try:
        disks = sorted(e.name for e in os.scandir(SYS_BLOCK) if DEV_RE.match(e.name))
    except OSError:
        return []
    mounted = mounts()
    out = []
    for disk in disks:
        if "/usb" not in os.path.realpath(SYS_BLOCK / disk):
            continue
        if any(src.startswith(f"/dev/{disk}") and (target == "/" or target.startswith("/boot")) for src, target in mounted):
            continue                                       # Pi startet von dieser USB-SSD
        parts = sorted(e.name for e in os.scandir(SYS_BLOCK / disk) if e.name.startswith(disk) and DEV_RE.match(e.name))
        out += [p for p in (parts or [disk]) if not any(src == f"/dev/{p}" for src, _ in mounted)]
    return out


@contextlib.contextmanager
def first_stick():
    """Ersten beschreibbaren Stick einbinden -> (Gerät, Ordner) oder (None, None), wenn keiner da ist.
    Lässt er sich danach nicht sauber leeren und aushängen: StickError."""
    for dev in candidates():
        try:
            fs = subprocess.run(["blkid", "-o", "value", "-s", "TYPE", f"/dev/{dev}"], capture_output=True, text=True,
                                timeout=20).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            continue
        if fs not in FS_TYPES:
            continue
        mnt = MNT / dev
        mnt.mkdir(mode=0o700, parents=True, exist_ok=True)
        r = subprocess.run(["mount", "-t", FS_TYPES[fs], "-o", "rw,nosuid,nodev,noexec,noatime", f"/dev/{dev}", str(mnt)],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            mnt.rmdir()
            continue
        done = False
        try:
            yield dev, mnt
            done = True
        finally:
            detach(mnt, report=done)                      # ein Fehler beim Schreiben selbst geht vor
        return
    yield None, None


def _ok(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detach(mnt: Path, report: bool = True) -> None:
    """Stick leeren und aushängen, immer beides. report: Fehler als StickError melden. «sync -f» (nur dieses
    Dateisystem) meldet Schreibfehler des Sticks; ein blosses «sync» verschweigt sie."""
    synced = _ok(["sync", "-f", str(mnt)])
    released = _release(mnt)
    if report and not (synced and released):
        raise StickError("umount" if synced else "sync")


def _release(mnt: Path) -> bool:
    """Stick aushängen – scheitert umount (auch mit einer Ausnahme), dann «umount -l»; nie eine eigene Ausnahme.
    -> True, wenn schon das gewöhnliche umount ging."""
    clean = _ok(["umount", str(mnt)])
    try:
        mnt.rmdir()
        return clean
    except OSError:
        pass
    try:
        subprocess.run(["umount", "-l", str(mnt)], capture_output=True, timeout=20)
        mnt.rmdir()
    except (OSError, subprocess.SubprocessError):
        pass
    return clean


def write_all(fd: int, data: bytes) -> None:
    """Alles schreiben: os.write darf weniger nehmen, als es bekommt."""
    rest = memoryview(data)
    while rest:
        n = os.write(fd, rest)
        if n <= 0:
            raise OSError("write: 0 Bytes")
        rest = rest[n:]


def sync_dir(folder) -> None:
    """Den Ordner auf das Gerät schreiben (neuer Name nach os.replace) – ein Fehler kommt als OSError."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_back(path) -> bytes:
    """R33: Datei vom Gerät zurücklesen, nicht aus dem Zwischenspeicher des Pi: erst auf das Gerät schreiben (fsync,
    ein Fehler kommt als OSError), dann die Seiten im Speicher verwerfen (POSIX_FADV_DONTNEED) und neu lesen."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        chunks = []
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                return b"".join(chunks)
            chunks.append(b)
    finally:
        os.close(fd)
