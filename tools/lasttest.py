#!/usr/bin/env python3
"""Lasttest: ein Abend mit vielen Handhelds und einem Pi, der mitten im Betrieb ausfällt – am PC, ohne Geräte.

    python3 tools/lasttest.py                                   20 Handhelds, 5 Minuten, mit allen Störungen
    python3 tools/lasttest.py --handhelds 40 --pause 20         mehr Betrieb: 40 Handhelds, alle 20 s eine Bestellung
    python3 tools/lasttest.py --ohne-ausfall --ohne-papier      nur Last, keine Störung

Startet 3 echte rqlited und 3 App-Instanzen über HTTPS (tests/pi_cluster.py), zwei simulierte Drucker und die Handhelds.
Diese senden wie die Bestell-App (static/app/send.js, net.js): höchstens 2 s auf die Antwort warten, sonst in den
Ausgang und alle 2 s nochmals – mit derselben Nummer. Dazu fragen sie wie die App alle 10 s den Status und alle 20 s
die Preisliste ab. Die gemeinsame Adresse (VIP) wandert nach den Regeln von keepalived (deploy/festpos-node.sh).

Störungen: nach einem Viertel der Zeit ist an der Küche das Papier leer (höchstens 20 s), in der Mitte fällt der Pi mit
der Leitung aus (Strom weg), nach drei Vierteln kommt er zurück.

Am Schluss wird jede Bestellung mit Datenbank und Papier verglichen: nichts verloren, nichts doppelt, Beträge und
Restmenge richtig, alle drei Pi auf demselben Stand. Exit 0 = bestanden, 1 = Fehler, 2 = nicht lauffähig.

Nicht geprüft: Tempo der echten Pi und SD-Karten, WLAN, Kassieren, offene Tische. Die Zeiten gelten für diesen Rechner.
Braucht rqlited im PATH (tools/setup-dev.sh).
"""
from __future__ import annotations

import argparse
import asyncio
import random
import re
import shutil
import ssl
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.conftest import RQLITED, wait_for  # noqa: E402  (setzt auch die Testumgebung)
from tests.fake_printer import FakePrinter, to_text  # noqa: E402
from tests.pi_cluster import AUTH, NODES, PiCluster  # noqa: E402

import httpx2 as httpx  # noqa: E402

from app.store import RqliteStore, StoreError  # noqa: E402

STATIONEN = ("Getränkeausgabe", "Küche")
PRODUKTE = """name;preis;kategorie;drucker;einzelbon
Bier 3dl;4.50;Getränke;Getränkeausgabe;0
Bier 5dl;6.50;Getränke;Getränkeausgabe;0
Mineral;4.00;Getränke;Getränkeausgabe;0
Weisswein 1dl;5.00;Getränke;Getränkeausgabe;0
Kaffee;4.00;Getränke;Getränkeausgabe;0
Bratwurst;8.00;Essen;Küche;ja
Pommes frites;7.00;Essen;Küche;0
Schnitzelbrot;12.00;Essen;Küche;0
Salat;8.00;Essen;Küche;0
Kuchen;4.50;Essen;Küche;0
"""
MIT_BESTAND, BESTAND = "Bratwurst", 100_000
VIP_AUSFALL_S = 3.6          # keepalived: 3 ausgebliebene Meldungen zu 1 s und etwas mehr, dann übernimmt ein anderer


UEBERNAHME_FRIST_S = 60     # so lange darf es höchstens dauern, bis ein anderer Pi die Leitung hat


class Gescheitert(Exception):
    """Der Lauf kann nicht weitergehen: Ergebnis «nicht bestanden»."""


def auswerten(gesendet: dict[str, int], bestellungen: list[dict], jobs: list[dict],
              papier: list[tuple[int, int]], soll: dict[tuple[int, int], int]) -> dict:
    """Vergleich am Schluss. gesendet: {Kennung: Betrag} aller Bestellungen, die ein Handheld als angenommen kennt oder
    noch im Ausgang hat; papier: (Drucker, Bestellnummer) pro gedrucktem Bon; soll: so viele Bons braucht es pro
    (Drucker, Bestellnummer). -> {Fehlerart: [Einzelheiten]}"""
    db = Counter(o["client_uuid"] for o in bestellungen)
    betrag = {o["client_uuid"]: o["total_cents"] for o in bestellungen}
    alle, fertig = Counter(), Counter()
    for j in jobs:
        k = (j["printer_id"], j["order_id"])
        alle[k] += 1
        fertig[k] += j["status"] == "done"
    bons = Counter(papier)
    return {
        "Bestellung verloren": [u for u in gesendet if not db[u]],
        "Bestellung doppelt": [u for u, n in db.items() if n > 1],
        "Bestellung unbekannt": [u for u in db if u not in gesendet],
        "Betrag falsch": [u for u, c in gesendet.items() if u in betrag and betrag[u] != c],
        "Bon fehlt": [k for k, n in soll.items() if alle[k] < n],
        "Bon zu viel": [k for k, n in alle.items() if n > soll.get(k, 0)],
        "Bon doppelt gedruckt": [k for k, n in bons.items() if n > alle[k]],
        "Bon «gedruckt», aber nicht auf Papier": [k for k, n in fertig.items() if bons[k] < n],
        "Bon hängt": [(j["printer_id"], j["order_id"], j["status"]) for j in jobs if j["status"] not in ("done", "uncertain")],
    }


def quantil(werte: list[float], q: float) -> float:
    w = sorted(werte)
    return w[min(len(w) - 1, int(q * len(w)))] if w else 0.0


class Drucker(FakePrinter):
    """Merkt sich pro Bon die Bestellnummer und wann er bei der eingestellten Druckzeit aus dem Drucker käme."""

    def __init__(self, druckzeit: float):
        super().__init__()
        self.druckzeit, self.frei_ab, self.rueckstand = druckzeit, 0.0, 0.0
        self.bestellungen: list[tuple[int, float]] = []       # (Bestellnummer, fertig um)
        self.gelesen = 0                                      # so viele aus received sind schon ausgewertet

    async def _handle(self, reader, writer):
        await super()._handle(reader, writer)
        neu, self.gelesen = self.received[self.gelesen:], len(self.received)    # Verbindungen überschneiden sich
        for daten in neu:
            for bon in to_text(daten):
                self.frei_ab = max(self.frei_ab, time.time()) + self.druckzeit
                self.rueckstand = max(self.rueckstand, self.frei_ab - time.time())
                if m := re.search(r"#(\d{4,})", bon):
                    self.bestellungen.append((int(m.group(1)), self.frei_ab))


class Vip:
    """Die gemeinsame Adresse: jede Sekunde wie keepalived fragen, wer Leader ist und druckt; dorthin wandert sie."""

    def __init__(self, pi: PiCluster, ctx: ssl.SSLContext):
        self.pi, self.bei, self.wechsel = pi, 0, asyncio.Event()
        self.tot: dict[int, float] = {}                       # ausgefallener Pi -> seit
        self.clients = [httpx.AsyncClient(base_url=u, verify=ctx, timeout=1, trust_env=False) for u in pi.urls]

    async def _leader(self, i: int) -> bool:
        try:
            return (await self.clients[i].get("/api/health/leader")).status_code == 200
        except httpx.HTTPError:
            return False

    async def einmal(self) -> None:
        for i, ok in enumerate(await asyncio.gather(*(self._leader(i) for i in range(3)))):
            seit = self.tot.get(self.bei)
            if ok and i != self.bei and i not in self.tot and (seit is None or time.time() - seit >= VIP_AUSFALL_S):
                self.bei = i
                self.wechsel.set()
                self.wechsel = asyncio.Event()
                return

    async def laufen(self) -> None:
        while True:
            await self.einmal()
            await asyncio.sleep(1)


class Handheld:
    def __init__(self, nr: int, vip: Vip, ctx: ssl.SSLContext, produkte: list[dict], pause: float, rnd: random.Random):
        self.name, self.vip, self.produkte, self.pause, self.rnd = f"Lasttest {nr:02d}", vip, produkte, pause, rnd
        self.clients = [httpx.AsyncClient(base_url=u, verify=ctx, trust_env=False, headers={"X-Festpos-Device": self.name})
                        for u in vip.pi.urls]
        self.ausgang: list[dict] = []
        self.gesendet: dict[str, int] = {}
        self.nummern: dict[str, tuple[int, float, float]] = {}   # Kennung -> (Bestellnummer, getippt, angenommen)
        self.direkt: list[float] = []                            # Antwortzeit, wenn sie innert 2 s kam
        self.abgelehnt: list[str] = []
        self.wach = asyncio.Event()

    async def api(self, method: str, path: str, timeout: float, body: dict | None = None) -> httpx.Response:
        """Wie api() in net.js. Ist der Pi mit der VIP weg, kommt keine Antwort: warten, bis die Zeit um ist oder die
        VIP gewandert ist (dann bricht die alte Verbindung ab)."""
        t0, wechsel, bei = time.time(), self.vip.wechsel, self.vip.bei
        try:
            async with asyncio.timeout(timeout):
                return await self.clients[bei].request(method, path, json=body, timeout=timeout)
        except (httpx.HTTPError, TimeoutError):
            rest = timeout - (time.time() - t0)
            if bei in self.vip.tot and rest > 0:
                try:
                    await asyncio.wait_for(wechsel.wait(), rest)
                except TimeoutError:
                    pass
            raise ConnectionError from None

    async def senden(self, o: dict, timeout: float) -> bool:
        """-> erledigt (angenommen oder abgelehnt). Sonst bleibt sie im Ausgang."""
        try:
            r = await self.api("POST", "/api/orders", timeout, {**o["body"], "client_sent": int(time.time() * 1000)})
        except ConnectionError:
            return False
        if r.status_code == 200:
            self.nummern[o["body"]["client_uuid"]] = (r.json()["order_id"], o["um"], time.time())
            return True
        if r.status_code >= 500 or r.status_code in (403, 408, 429):
            return False
        self.abgelehnt.append(f"{r.status_code} {r.text[:200]}")
        return True

    async def bestellen(self) -> None:
        pos = [(p, self.rnd.randint(1, 4)) for p in self.rnd.sample(self.produkte, self.rnd.randint(1, 4))]
        betrag = sum(p["price_cents"] * n for p, n in pos)
        o = {"um": time.time(), "body": {
            "client_uuid": str(uuid.uuid4()), "table": str(self.rnd.randint(1, 60)), "device": self.name,
            "client_total": betrag, "client_at": int(time.time() * 1000),
            "lines": [{"product_id": p["id"], "qty": n} for p, n in pos]}}
        self.gesendet[o["body"]["client_uuid"]] = betrag
        if not self.ausgang:                                    # solange etwas wartet, hinten anstellen (Reihenfolge)
            if await self.senden(o, 2):
                self.direkt.append(time.time() - o["um"])
                return
        self.ausgang.append(o)
        self.wach.set()

    async def bedienen(self, ende: float) -> None:
        await asyncio.sleep(self.rnd.uniform(0, self.pause))
        while time.time() < ende:
            await self.bestellen()
            await asyncio.sleep(self.rnd.uniform(0.5, 1.5) * self.pause)

    async def nachsenden(self) -> None:
        while True:
            self.wach.clear()
            while self.ausgang:
                if await self.senden(self.ausgang[0], 8):
                    self.ausgang.pop(0)
                else:
                    await asyncio.sleep(2)
            await self.wach.wait()

    async def abfragen(self, path: str, alle: float) -> None:
        await asyncio.sleep(self.rnd.uniform(0, alle))
        while True:
            try:
                await self.api("GET", path, 5)
            except ConnectionError:
                pass
            await asyncio.sleep(alle)


def einrichten(pi: PiCluster, drucker: list[Drucker]) -> list[dict]:
    c = pi.clients[0]
    for name, d in zip(STATIONEN, drucker):
        c.post("/api/admin/printers", auth=AUTH, json={"name": name, "host": "127.0.0.1", "port": d.port}).raise_for_status()
    c.post("/api/admin/import/products?commit=true", auth=AUTH,
           files={"file": ("p.csv", PRODUKTE.encode())}).raise_for_status()
    c.post("/api/admin/tables", auth=AUTH, json={"range_from": 1, "range_to": 60}).raise_for_status()
    pi.rq[0].store().execute("UPDATE products SET stock=? WHERE name=?", (BESTAND, MIT_BESTAND))
    return c.get("/api/bootstrap").json()["products"]


async def stoerungen(a, pi: PiCluster, vip: Vip, kueche: Drucker, dauer: float, melden) -> dict:
    """Papier leer (1/4), Pi mit der Leitung aus (1/2), wieder an (3/4). -> {ausfall: Zeitpunkt}"""
    t0, out = time.time(), {}
    if not a.ohne_papier:
        await asyncio.sleep(max(0, t0 + dauer / 4 - time.time()))
        melden("Küche: Papier leer")
        kueche.paper_out = True
        await asyncio.sleep(min(20, dauer / 10))
        kueche.paper_out = False
        melden("Küche: Papier eingelegt")
    if not a.ohne_ausfall:
        await asyncio.sleep(max(0, t0 + dauer / 2 - time.time()))
        i = vip.bei
        out["ausfall"] = vip.tot[i] = time.time()
        await asyncio.to_thread(pi.kill, i)
        melden(f"Pi {NODES[i].upper()} (Leitung) ausgefallen: Strom weg")
        while vip.bei == i:
            if time.time() - out["ausfall"] > UEBERNAHME_FRIST_S:
                raise Gescheitert(f"kein anderer Pi hat innert {UEBERNAHME_FRIST_S} s übernommen")
            await asyncio.sleep(0.1)
        melden(f"Pi {NODES[vip.bei].upper()} hat übernommen ({time.time() - out['ausfall']:.1f} s)")
        await asyncio.sleep(max(0, t0 + dauer * 3 / 4 - time.time()))
        await asyncio.to_thread(pi.revive, i)
        await asyncio.to_thread(pi.wait_ready, i)
        del vip.tot[i]
        melden(f"Pi {NODES[i].upper()} ist zurück")
    return out


def lesen(pi: PiCluster, sql: str) -> list[dict]:
    for nd in pi.rq:
        try:
            return nd.store().query(sql)
        except StoreError:
            continue
    raise StoreError("keine Datenbank antwortet")


async def lauf(a, pi: PiCluster) -> int:
    t0 = time.time()

    def melden(text: str) -> None:
        print(f"  {time.time() - t0:6.1f} s  {text}", flush=True)

    drucker = [await Drucker(a.druckzeit).start() for _ in STATIONEN]
    produkte = await asyncio.to_thread(einrichten, pi, drucker)
    nummer = {r["name"]: r["id"] for r in lesen(pi, "SELECT id, name FROM printers")}
    ctx = ssl.create_default_context(cafile=str(pi.ca))
    vip = Vip(pi, ctx)
    for _ in range(300):
        await vip.einmal()
        if await vip._leader(vip.bei):
            break
        await asyncio.sleep(0.1)
    dauer = a.minuten * 60
    print(f"{a.handhelds} Handhelds, je etwa alle {a.pause:g} s eine Bestellung, {a.minuten:g} Minuten (Zufall {a.zufall})", flush=True)
    t0 = time.time()
    hh = [Handheld(n + 1, vip, ctx, produkte, a.pause, random.Random(f"{a.zufall}-{n}")) for n in range(a.handhelds)]
    neben = [asyncio.create_task(vip.laufen())]
    for h in hh:
        neben += [asyncio.create_task(h.nachsenden()), asyncio.create_task(h.abfragen("/api/phone/status", 10)),
                  asyncio.create_task(h.abfragen("/api/bootstrap", 20))]
    try:
        ereignis, *_ = await asyncio.gather(stoerungen(a, pi, vip, drucker[1], dauer, melden),
                                            *(h.bedienen(t0 + dauer) for h in hh))
        melden("keine neuen Bestellungen mehr, Rest wird gesendet und gedruckt")
        frist = time.time() + 120
        while time.time() < frist:
            offen = await asyncio.to_thread(lesen, pi, "SELECT COUNT(*) AS n FROM print_jobs WHERE status IN ('pending','printing')")
            if not offen[0]["n"] and not any(h.ausgang for h in hh):
                break
            await asyncio.sleep(0.5)
        if any(t.done() for t in neben):
            await asyncio.gather(*(t for t in neben if t.done()))   # Programmfehler nicht verschlucken
    finally:
        for t in neben:
            t.cancel()
        await asyncio.gather(*neben, return_exceptions=True)
        for d in drucker:
            await d.stop()
    return await asyncio.to_thread(bericht, a, pi, hh, drucker, nummer, ereignis)


def bericht(a, pi: PiCluster, hh: list[Handheld], drucker: list[Drucker], nummer: dict, ereignis: dict) -> int:
    bestellungen = lesen(pi, "SELECT id, client_uuid, total_cents FROM orders")
    jobs = lesen(pi, "SELECT printer_id, order_id, status FROM print_jobs")
    papier = [(nummer[s], nr) for s, d in zip(STATIONEN, drucker) for nr, _ in d.bestellungen]
    gesendet = {u: c for h in hh for u, c in h.gesendet.items()}
    # wie plan_jobs: pro Station ein Sammelbon, dazu ein Bon pro Stück mit «Einzelbon» (Lieferzeiten gibt es hier keine)
    soll = {(r["printer_id"], r["order_id"]): r["n"] for r in lesen(
        pi, "SELECT printer_id, order_id, MAX(1 - single_ticket) + SUM(single_ticket * qty) AS n FROM order_items "
            "GROUP BY printer_id, order_id")}
    fehler = auswerten(gesendet, bestellungen, jobs, papier, soll)
    fehler["Vom Server abgelehnt"] = [x for h in hh for x in h.abgelehnt]
    fehler["Noch im Ausgang"] = [o["body"]["client_uuid"] for h in hh for o in h.ausgang]
    verkauft = lesen(pi, f"SELECT COALESCE(SUM(qty), 0) AS n FROM order_items WHERE name='{MIT_BESTAND}'")[0]["n"]
    rest = lesen(pi, f"SELECT stock FROM products WHERE name='{MIT_BESTAND}'")[0]["stock"]
    fehler["Restmenge falsch"] = [] if rest == BESTAND - verkauft else [f"{rest} statt {BESTAND - verkauft}"]
    fehler["Pi nicht auf demselben Stand"] = []
    for n, nd in zip(NODES, pi.rq):                             # nur lokal lesen: was hat dieser Pi selbst?
        lokal = RqliteStore("127.0.0.1", nd.http_port, read_level="none")
        try:
            wait_for(lambda s=lokal: s.scalar("SELECT COUNT(*) FROM orders") == len(bestellungen), 30, n)
        except RuntimeError:
            fehler["Pi nicht auf demselben Stand"].append(f"Pi {n.upper()}")

    direkt = [x for h in hh for x in h.direkt]
    nr = {k: v for h in hh for k, v in h.nummern.items()}
    getippt = {n: um for n, um, _ in nr.values()}
    warten = [an - um for _, um, an in nr.values()]
    bon = {s: [fertig - getippt[n] for n, fertig in d.bestellungen if n in getippt] for s, d in zip(STATIONEN, drucker)}
    unklar = sum(j["status"] == "uncertain" for j in jobs)
    print(f"\nBestellungen             {len(gesendet)}, Bons {len(papier)}")
    print(f"Antwort beim Senden      Mitte {quantil(direkt, .5) * 1000:.0f} ms, 95 % unter {quantil(direkt, .95) * 1000:.0f} ms, "
          f"längste {max(direkt, default=0) * 1000:.0f} ms")
    print(f"Über den Ausgang         {len(gesendet) - len(direkt)} Bestellungen, längste Wartezeit {max(warten, default=0):.1f} s")
    if "ausfall" in ereignis:
        danach = [an for _, _, an in nr.values() if an > ereignis["ausfall"]]
        if danach:
            print(f"Ausfall des Pi           nach {min(danach) - ereignis['ausfall']:.1f} s wurde wieder eine Bestellung angenommen")
    for s, d in zip(STATIONEN, drucker):
        print(f"{s:<24} {len(d.bestellungen)} Bons, vom Tippen bis zum Bon: Mitte {quantil(bon[s], .5):.1f} s, 95 % unter "
              f"{quantil(bon[s], .95):.1f} s; grösster Rückstand {d.rueckstand:.0f} s")
    print(f"Bons «unklar»            {unklar} (Papierende oder Ausfall beim Drucken – am Fest beim Drucker nachschauen)")
    schlecht = {k: v for k, v in fehler.items() if v}
    print()
    for k, v in schlecht.items():
        print(f"FEHLER {k}: {len(v)} – {', '.join(map(str, v[:5]))}")
    print("NICHT BESTANDEN" if schlecht else "BESTANDEN: nichts verloren, nichts doppelt, Beträge und Restmenge stimmen, alle Pi auf demselben Stand")
    return 1 if schlecht else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lasttest: viele Handhelds, ein Pi fällt aus (am PC, ohne Geräte)")
    p.add_argument("--handhelds", type=int, default=20)
    p.add_argument("--minuten", type=float, default=5)
    p.add_argument("--pause", type=float, default=30, help="Sekunden zwischen zwei Bestellungen pro Handheld (Mittel)")
    p.add_argument("--druckzeit", type=float, default=1.5, help="Sekunden pro Bon (Annahme, nur für die Zeiten)")
    p.add_argument("--zufall", type=int, default=1, help="andere Zahl = andere Bestellungen")
    p.add_argument("--ohne-ausfall", action="store_true")
    p.add_argument("--ohne-papier", action="store_true")
    a = p.parse_args(argv)
    if a.handhelds < 1 or a.minuten <= 0 or a.pause <= 0 or a.druckzeit < 0:
        p.error("Zahlen müssen grösser als 0 sein")
    if not Path(RQLITED).exists():
        print("rqlited fehlt (tools/setup-dev.sh)")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="festpos-last-"))
    pi, ergebnis = PiCluster(tmp), 1
    try:
        pi.start()
        ergebnis = asyncio.run(lauf(a, pi))
        return ergebnis
    except Gescheitert as e:
        print(f"\nFEHLER {e}\nNICHT BESTANDEN")
        return 1
    finally:
        pi.stop()
        if ergebnis:
            print(f"Logs der Pi: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
