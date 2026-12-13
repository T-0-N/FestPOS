"""Saison-Archiv von FestPOS am PC öffnen und prüfen (T-0-N/FestPOS#12).

  python3 tools/archiv.py festpos-saison-….festpos            Passwort wird abgefragt, Inhalt nach ./<name>/
  python3 tools/archiv.py festpos-saison-….festpos --ziel D   Inhalt nach D

Entschlüsselt das Archiv (AES-256-GCM, scrypt – wie eine Sicherung; braucht das Python-Paket «cryptography»), prüft
die SHA-256 jeder Datei gegen archiv.json und legt alles ab: abschluesse.json, quittungen.json, kopien.json,
pdf/abschluss-*.pdf. Die Prüfsummen der Buchungen (HMAC) lassen sich nur auf einem Pi derselben Installation
nachrechnen: Verwaltung › Tagesabschluss › Saison abschliessen › Archiv hochladen.

  python3 tools/archiv.py festpos-pruefung-….zip              Paket für die Steuerprüfung (T48) prüfen
  … --schluessel festpos-pruefschluessel.pem                  Signaturen mit diesem öffentlichen Schlüssel prüfen (T50)
  … --schluessel … --signiert-ab 12                           Abschlüsse 1–11 dürfen ohne Signatur sein (ältere Version)
  … --schluessel … --abschluesse 12-40                        diese Abschlüsse müssen alle im Paket sein

Das Paket ist ein gewöhnliches ZIP ohne Passwort; geprüft werden SHA-256 und Vollständigkeit gegen inhalt.json.

Signaturen (T50): Jeder Tagesabschluss ab dieser Version ist mit Ed25519 signiert. Ohne --schluessel nimmt das
Werkzeug den Schlüssel aus der Datei selbst – dann den Fingerabdruck mit dem auf Papier vergleichen (Verwaltung ›
Tagesabschluss › Prüfschlüssel, Verfahrensdokumentation). Mit --schluessel zählt nur der mitgegebene Schlüssel, und
jeder Abschluss ab --signiert-ab (Vorgabe 1; «Signiert ab Abschluss» in der Verfahrensdokumentation) muss signiert
sein – die Angabe in der Datei zählt dann nicht. Ein Paket ganz ohne Abschlüsse gilt mit --schluessel als Fehler.
Fehlende Abschlüsse am Anfang oder Ende verrät keine Signatur: die Nummern des Zeitraums (Liste der Tagesabschlüsse
in der Verwaltung oder die Papiere) mit --abschluesse VON-BIS angeben.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import backup, ledger_base, saison_inhalt  # noqa: E402


def _load_key(path: str | None) -> bytes | None:
    if not path:
        return None
    import base64
    raw = Path(path).read_bytes()
    if b"BEGIN PUBLIC KEY" in raw:
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key
        return load_pem_public_key(raw).public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64decode(raw.strip())


def _range(s: str | None) -> tuple[int, int] | None:
    if not s:
        return None
    a, _, b = s.partition("-")
    lo, hi = int(a), int(b or a)
    if lo < 1 or hi < lo:
        raise ValueError(s)
    return lo, hi


def expected(closings: list, want: tuple[int, int] | None) -> int:
    """--abschluesse VON-BIS: jede Nummer muss im Paket sein -> 0 in Ordnung, 1 fehlt etwas."""
    if not want:
        return 0
    have = {int(c["id"]) for c in closings}
    miss = [str(n) for n in range(want[0], want[1] + 1) if n not in have]
    if miss:
        print(f"FEHLER: Tagesabschluss fehlt im Paket: {', '.join(miss)}", file=sys.stderr)
        return 1
    print(f"Tagesabschlüsse {want[0]}–{want[1]} alle vorhanden.")
    return 0


def signatures(info: dict, closings: list, csv_of, key: bytes | None, signed_from: int | None = None) -> int:
    """Signaturen der Abschlüsse prüfen und melden -> 0 in Ordnung, 1 falsch. Mit eigenem Schlüssel (--schluessel)
    muss jeder Abschluss ab --signiert-ab (Vorgabe: Nummer 1) signiert sein – die Angabe in der Datei zählt dann
    nicht, sonst liessen sich Signaturen entfernen und als «noch nicht signiert» ausgeben."""
    import base64
    sign = info.get("sign") or {}
    pub = key or (base64.b64decode(sign["public_key"]) if sign.get("public_key") else None)
    if not closings:
        if key:                                            # mit Schlüssel: nichts zu prüfen ist kein «in Ordnung»
            print("FEHLER: keine Tagesabschlüsse im Paket – mit --schluessel nicht prüfbar (Zeitraum ohne Abschluss: "
                  "ohne --schluessel prüfen).", file=sys.stderr)
            return 1
        return 0
    if not pub:
        if any(c.get("sig") for c in closings):            # signiert, aber kein Schlüssel: nicht prüfbar
            print("FEHLER: Abschlüsse sind signiert, aber kein Prüfschlüssel vorhanden (--schluessel angeben).",
                  file=sys.stderr)
            return 1
        print("Signaturen: keine (Datei aus einer älteren Version).")
        return 0
    if key:
        sfrom: int | None = signed_from or 1
    else:
        sfrom = sign.get("from") if isinstance(sign.get("from"), int) else None
    res = ledger_base.check_sigs(pub, closings, csv_of, sign.get("before"), sfrom)
    bad = [str(i) for i, v in res.items() if v == "bad"]
    none = sum(1 for v in res.values() if v == "none")
    src = "mitgegebener Schlüssel" if key else "Schlüssel aus der Datei – mit dem Papier vergleichen"
    print(f"Signaturen: {len(res) - none - len(bad)} gültig, {none} ohne (vor der Signatur), Fingerabdruck "
          f"{ledger_base.fingerprint(pub)} ({src})")
    if not key and none:
        print("Hinweis: welche Abschlüsse ohne Signatur sein dürfen, sagt hier die Datei selbst – mit --schluessel und "
              "--signiert-ab (Verfahrensdokumentation) prüfen.")
    if bad:
        print(f"FEHLER: Signatur stimmt nicht: Abschluss {', '.join(bad)}", file=sys.stderr)
        return 1
    return 0


def pruefung(path: str, key: bytes | None = None, signed_from: int | None = None,
             want: tuple[int, int] | None = None) -> int:
    """Paket für die Steuerprüfung: jede Datei aus inhalt.json vorhanden, SHA-256 stimmt, keine fremden Dateien."""
    with zipfile.ZipFile(path) as z:
        members = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    try:
        info = json.loads(members["inhalt.json"])
        files = dict(info["files"])
    except (KeyError, TypeError, ValueError):
        print("Das ist kein Paket für die Steuerprüfung von FestPOS (inhalt.json fehlt).", file=sys.stderr)
        return 2
    bad = sorted(n for n, h in files.items() if hashlib.sha256(members.get(n, b"\0missing")).hexdigest() != h)
    extra = sorted(set(members) - set(files) - {"inhalt.json"})
    p = info.get("period", {})
    print(f"Paket: {info.get('event') or 'FestPOS'}, {p.get('from')} bis {p.get('to')}, erstellt {info.get('created_at')} "
          f"auf Pi {str(info.get('node')).upper()}, Tagesabschlüsse {len(info.get('closings') or [])}")
    if bad or extra:
        print(f"FEHLER: Prüfsumme stimmt nicht oder Datei fehlt: {', '.join(bad) or '–'}; "
              f"nicht in inhalt.json: {', '.join(extra) or '–'}", file=sys.stderr)
        return 1
    print(f"Alle {len(files)} Dateien vollständig (SHA-256 stimmt).")
    try:
        closings = json.loads(members.get("abschluesse.json", b"[]"))
        if not isinstance(closings, list) or not all(isinstance(c, dict) and "id" in c for c in closings):
            raise ValueError
    except ValueError:
        print("FEHLER: abschluesse.json ist beschädigt.", file=sys.stderr)
        return 1
    return expected(closings, want) or signatures(
        info, closings, lambda c: members[f"abschluesse/abschluss-{int(c['id']):05d}.csv"], key, signed_from)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Saison-Archiv von FestPOS öffnen und prüfen")
    ap.add_argument("datei")
    ap.add_argument("--ziel")
    ap.add_argument("--passwort-datei", help="Passwort aus dieser Datei (statt Abfrage)")
    ap.add_argument("--schluessel", help="öffentlicher Prüfschlüssel (PEM oder base64) für die Signaturen")
    ap.add_argument("--signiert-ab", type=int, metavar="NR",
                    help="erster signierter Tagesabschluss (Verfahrensdokumentation); Vorgabe mit --schluessel: 1")
    ap.add_argument("--abschluesse", metavar="VON-BIS",
                    help="diese Tagesabschlüsse müssen alle im Paket oder Archiv sein (z. B. 12-40)")
    a = ap.parse_args(argv)
    try:
        want = _range(a.abschluesse)
    except ValueError:
        ap.error("--abschluesse: VON-BIS, z. B. 12-40")
    key = _load_key(a.schluessel)
    if zipfile.is_zipfile(a.datei):
        return pruefung(a.datei, key, a.signiert_ab, want)
    data = Path(a.datei).read_bytes()
    pw = Path(a.passwort_datei).read_text().strip() if a.passwort_datei else getpass.getpass("Passwort des Archivs: ")
    try:
        members = backup.unpack(data, pw)
    except backup.BadPassword:
        print("Passwort falsch oder Datei verändert.", file=sys.stderr)
        return 2
    except ValueError:
        print("Das ist kein Archiv von FestPOS.", file=sys.stderr)
        return 2
    got = saison_inhalt.records(members)                 # dieselben Regeln wie die Prüfung auf dem Pi
    if not got or not saison_inhalt.complete(members, *got):
        print("FEHLER: Archiv unvollständig – Inhaltsangabe archiv.json, Abschlüsse, Quittungen, Kopien oder PDF "
              "fehlen oder passen nicht zusammen.", file=sys.stderr)
        return 1
    info = got[0]
    bad = saison_inhalt.bad_digests(members, info)
    ziel = Path(a.ziel or Path(a.datei).name.removesuffix(".festpos"))
    root = ziel.resolve()
    for name, content in members.items():
        out = (root / name).resolve()
        if out == root or not out.is_relative_to(root):
            continue                                       # kein Pfad ausserhalb des Ziels (auch nicht «ziel-x/…»)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(content)
    c, r = info.get("closings", {}), info.get("receipts", {})
    print(f"Archiv: {info.get('event') or 'FestPOS'}, erstellt {info.get('created_at')} auf Pi {str(info.get('node')).upper()}")
    print(f"Tagesabschlüsse {c.get('from')}–{c.get('to')} ({c.get('count')}), Quittungen {r.get('count')} "
          f"(Nr. {r.get('first_no')}–{r.get('last_no')}), Kopien {r.get('copies')}")
    print(f"Inhalt in {ziel}/")
    if bad:
        print(f"FEHLER: Prüfsumme stimmt nicht: {', '.join(bad)}", file=sys.stderr)
        return 1
    print("Alle Dateien vollständig (SHA-256 stimmt).")
    return expected(got[1], want) or signatures(info, got[1], lambda c: ledger_base.unpack_csv(c["orders_csv"]), key,
                                                a.signiert_ab)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
