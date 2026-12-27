"""Drei «Pi» auf einem Rechner für Werkzeuge und Tests: 3 echte rqlited und 3 App-Instanzen über HTTPS (127.0.0.1–3, wie
die Pi mit CLUSTER_SECRET und eigener CA). Gebraucht von tools/schreibzugriffe.py und tools/lasttest.py."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx

from tests.conftest import RqliteNode, free_port, wait_for
from tests.tls_util import make_certs

ROOT = Path(__file__).resolve().parent.parent
NODES = ("a", "b", "c")
PASSWORD = "geheim"
AUTH = ("admin", PASSWORD)


class PiCluster:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        for k in ("NO_PROXY", "no_proxy"):              # die «Pi» nie über einen Proxy (auch nicht die Apps)
            os.environ[k] = ",".join(x for x in (os.environ.get(k), "127.0.0.1,127.0.0.2,127.0.0.3") if x)
        self.ca, self.cert, self.key = make_certs(tmp)
        ports = [(free_port(), free_port()) for _ in NODES]
        join = [f"127.0.0.1:{r}" for _, r in ports]
        self.rq = [RqliteNode(n, tmp / n, h, r, join) for n, (h, r) in zip(NODES, ports)]
        self.web = free_port()
        self.urls = [f"https://127.0.0.{i}:{self.web}" for i in (1, 2, 3)]
        self.apps: list[subprocess.Popen | None] = [None, None, None]
        self.clients = [httpx.Client(base_url=u, verify=str(self.ca), timeout=10, trust_env=False) for u in self.urls]

    def start(self) -> PiCluster:
        self.rq[0].start(found=True)
        wait_for(self.rq[0].store().is_leader, 15, "Gründer wird Leader")
        for nd in self.rq[1:]:
            nd.start()
        wait_for(lambda: all(x["reachable"] for x in self.rq[0].store().cluster_info()["nodes"].values()) and
                 len(self.rq[0].store().cluster_info()["nodes"]) == 3, 30, "Cluster komplett")
        for i in range(3):
            self.start_app(i)
        for i in range(3):
            self.wait_ready(i)
        return self

    def start_app(self, i: int) -> None:
        env = {**os.environ, "FESTPOS_DB": f"rqlite://127.0.0.1:{self.rq[i].http_port}", "FESTPOS_NODE": NODES[i],
               "NODE_IP": f"127.0.0.{i + 1}", "FESTPOS_PEERS": ",".join(self.urls), "FESTPOS_CA": str(self.ca),
               "FESTPOS_CLUSTER_SECRET": "messung-gemeinsam", "FESTPOS_ADMIN_PASSWORD": PASSWORD,
               "FESTPOS_STATIC": str(ROOT / "static"), "FESTPOS_DATA": str(self.tmp), "FESTPOS_TLS_KEY": str(self.key)}
        with open(self.tmp / f"app-{NODES[i]}.log", "ab") as log:
            self.apps[i] = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", f"127.0.0.{i + 1}", "--port", str(self.web),
                 "--ssl-certfile", str(self.cert), "--ssl-keyfile", str(self.key), "--log-level", "warning"],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)

    def wait_ready(self, i: int) -> None:
        wait_for(lambda: self.clients[i].get("/api/health").json().get("ready"), 60, "App bereit")

    def kill(self, i: int) -> None:
        """Wie Strom weg: App und Datenbank sofort beendet, nichts wird aufgeräumt."""
        app = self.apps[i]
        if app:
            app.kill()
        self.rq[i].stop(hard=True)
        if app:
            app.wait(10)

    def revive(self, i: int) -> None:
        """Strom wieder da: startet mit den Daten, die er vorher hatte."""
        self.rq[i].start()
        self.start_app(i)

    def stop(self) -> None:
        for p in self.apps:
            if p:
                p.terminate()
        for p in self.apps:
            if p:
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
        for nd in self.rq:
            nd.stop()
        for c in self.clients:
            c.close()
