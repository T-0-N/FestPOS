"""Review 2026-12, Gruppe Cluster: VIP nur mit sichtbarem Raft-Leader (R4)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_keepalived_gives_up_vip_without_leader():
    """R4: Ein Pi, der die anderen nicht mehr hört, übernähme die VIP sonst zusätzlich (VRRP ohne Adverts)."""
    node = (ROOT / "deploy" / "festpos-node.sh").read_text()
    conf = node[node.index("cat > /etc/keepalived/keepalived.conf"):node.index("# --- chrony")]
    quorum = conf[conf.index("vrrp_script chk_quorum"):conf.index("vrrp_instance")]
    assert "https://127.0.0.1:8443/api/health/quorum" in quorum and "weight 0" in quorum
    track = conf[conf.index("track_script"):]
    assert "chk_leader" in track and "chk_quorum" in track


def test_health_quorum(client, monkeypatch):
    main = sys.modules["app.main"]
    assert client.get("/api/health/quorum").status_code == 200                  # SQLite: immer
    monkeypatch.setattr(main.store, "kind", "rqlite")
    status = {"store": {"raft": {"state": "Follower"}, "leader": {"node_id": "b"},
                        "nodes": [{"id": k} for k in "abc"]}}
    monkeypatch.setattr(main.store, "status", lambda: status, raising=False)        # SQLite hat kein /status
    r = client.get("/api/health/quorum")
    assert r.status_code == 200 and r.json() == {"leader": "b"}
    status["store"]["leader"] = {"node_id": ""}                                  # abgeschnitten: kein Leader
    assert client.get("/api/health/quorum").status_code == 503

    def broken():
        raise main.StoreError("weg")
    monkeypatch.setattr(main.store, "status", broken, raising=False)
    assert client.get("/api/health/quorum").status_code == 503
