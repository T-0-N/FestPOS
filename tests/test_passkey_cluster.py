"""Passkeys im Cluster: dieselbe Passkey-Antwort gleichzeitig an alle drei Pi – genau eine Anmeldung gelingt.

Gilt auch für Passkeys, die nicht zählen (Zähler 0): die Challenge ist über alle Knoten nur einmal gültig
(Tabelle passkey_used, im selben Schreibbefehl wie der Zähler).
"""
from __future__ import annotations

import os
import threading

import pytest
from fastapi import HTTPException

from app import passkey
from tests.test_passkey import ORIGIN, Authenticator

RP = "festpos.local"


class _PerThread:
    """Ersatz für rt: jeder Thread spricht mit «seinem» Pi."""
    def __init__(self, default):
        self._local, self._default = threading.local(), default

    @property
    def store(self):
        return getattr(self._local, "store", self._default)

    def use(self, store):
        self._local.store = store


def _opts(uid: int, purpose: str) -> tuple[dict, bytes]:
    challenge = os.urandom(32)
    return {"publicKey": {"challenge": passkey.b64u(challenge)},
            "token": passkey.challenge_token(uid, purpose, challenge)}, challenge


@pytest.mark.parametrize("bump", [0, 1])
def test_same_answer_to_all_nodes_logs_in_once(cluster, monkeypatch, bump):
    stores = [n.store() for n in cluster]
    stores[0].init_schema()
    rt = _PerThread(stores[0])
    monkeypatch.setattr(passkey, "rt", rt)
    monkeypatch.setattr(passkey, "_key", lambda: b"k" * 32)

    a = Authenticator("es256")
    o, ch = _opts(1, "register")
    passkey.register(1, "Laptop", RP, ORIGIN, ch, **a.create(o))

    for _ in range(15):                                    # mehrere Runden: der Wettlauf soll wirklich stattfinden
        o, ch = _opts(1, "login")
        ans = a.get(o, bump=bump)
        start, results = threading.Barrier(len(stores)), []

        def go(store, ans=ans, ch=ch, start=start, results=results):
            rt.use(store)
            start.wait()
            try:
                passkey.verify_assertion(1, RP, ORIGIN, ch, ans["cred_id"], ans["client_data"], ans["auth_data"],
                                         ans["signature"], ans["token"])
                results.append("ok")
            except HTTPException as e:
                results.append(e.status_code)

        threads = [threading.Thread(target=go, args=(s,)) for s in stores]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert sorted(results, key=str) == [422, 422, "ok"], results
    used = stores[0].scalar("SELECT COUNT(*) FROM passkey_used")
    assert used == 15
    assert stores[0].scalar("SELECT sign_count FROM passkeys") == a.count
