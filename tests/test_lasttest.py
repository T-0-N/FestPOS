"""tools/lasttest.py: Der Vergleich am Schluss findet jeden Fehler; ein kurzer Lauf mit Ausfall eines Pi besteht."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import pytest

from tests.conftest import RQLITED
from tools import lasttest
from tools.lasttest import Drucker, Gescheitert, auswerten, main, quantil, stoerungen


def _fehler(**anders) -> set[str]:
    lauf = {"gesendet": {"a": 450, "b": 800},
            "bestellungen": [{"id": 1, "client_uuid": "a", "total_cents": 450},
                             {"id": 2, "client_uuid": "b", "total_cents": 800}],
            "jobs": [{"printer_id": 1, "order_id": 1, "status": "done"}, {"printer_id": 2, "order_id": 2, "status": "done"}],
            "papier": [(1, 1), (2, 2)], "soll": {(1, 1): 1, (2, 2): 1}, **anders}
    return {k for k, v in auswerten(**lauf).items() if v}


def _job(status: str) -> list[dict]:
    return [{"printer_id": 1, "order_id": 1, "status": "done"}, {"printer_id": 2, "order_id": 2, "status": status}]


@pytest.mark.parametrize("anders, erwartet", [
    ({}, set()),
    ({"gesendet": {"a": 450, "b": 800, "c": 100}}, {"Bestellung verloren"}),
    ({"gesendet": {"a": 450}}, {"Bestellung unbekannt"}),
    ({"gesendet": {"a": 450, "b": 900}}, {"Betrag falsch"}),
    ({"papier": [(1, 1), (2, 2), (2, 2)]}, {"Bon doppelt gedruckt"}),
    ({"papier": [(1, 1)]}, {"Bon «gedruckt», aber nicht auf Papier"}),
    ({"jobs": _job("uncertain"), "papier": [(1, 1)]}, set()),            # unklar: gedruckt oder nicht, beides möglich
    ({"jobs": _job("uncertain")}, set()),
    ({"jobs": _job("pending"), "papier": [(1, 1)]}, {"Bon hängt"}),
    ({"jobs": _job("done")[:1], "papier": [(1, 1)]}, {"Bon fehlt"}),
    ({"soll": {(1, 1): 1, (2, 1): 1, (2, 2): 1}}, {"Bon fehlt"}),        # Bier und Wurst: Küche fehlt, Bar ist da
    ({"soll": {(1, 1): 1, (2, 2): 3}}, {"Bon fehlt"}),                   # drei Einzelbons, nur einer angelegt
    ({"soll": {(1, 1): 1}}, {"Bon zu viel"}),
])
def test_comparison_finds_every_fault(anders, erwartet):
    assert _fehler(**anders) == erwartet


def test_comparison_finds_double_order():
    doppelt = [{"id": i, "client_uuid": "a", "total_cents": 450} for i in (1, 2)]
    assert "Bestellung doppelt" in _fehler(gesendet={"a": 450}, bestellungen=doppelt)


def test_overlapping_connections_count_a_receipt_once():
    """Statusabfrage offen, während ein Bon kommt: der Bon zählt trotzdem nur einmal."""
    async def run():
        d = await Drucker(0).start()
        try:
            _, status = await asyncio.open_connection("127.0.0.1", d.port)
            await asyncio.sleep(0.05)                                    # der Drucker liest schon auf dieser Verbindung
            _, bon = await asyncio.open_connection("127.0.0.1", d.port)
            bon.write(b"Tisch 4  #0007\n\x1dV\x00")
            for w in (bon, status):
                w.close()
                await w.wait_closed()
                await asyncio.sleep(0.05)
            return [nr for nr, _ in d.bestellungen]
        finally:
            await d.stop()
    assert asyncio.run(run()) == [7]


def test_no_takeover_ends_the_run(monkeypatch):
    """Übernimmt kein anderer Pi, endet der Lauf mit einem Fehler statt nie."""
    monkeypatch.setattr(lasttest, "UEBERNAHME_FRIST_S", 0.2)

    class Pi:
        def kill(self, i):
            pass

    class Vip:
        bei, tot = 0, {}
    a = argparse.Namespace(ohne_papier=True, ohne_ausfall=False)
    with pytest.raises(Gescheitert):
        asyncio.run(asyncio.wait_for(stoerungen(a, Pi(), Vip(), None, 0, lambda text: None), 10))


def test_quantile():
    assert quantil([], .5) == 0 and quantil([3, 1, 2], .5) == 2 and quantil([1, 2], .95) == 2


@pytest.mark.skipif(not Path(RQLITED).exists(), reason="rqlited fehlt")
def test_cluster_short_run_with_failure(capsys):
    assert main(["--handhelds", "6", "--minuten", "0.5", "--pause", "4", "--druckzeit", "0"]) == 0, capsys.readouterr().out
    out = capsys.readouterr().out
    assert "ausgefallen: Strom weg" in out and "ist zurück" in out and "BESTANDEN" in out
