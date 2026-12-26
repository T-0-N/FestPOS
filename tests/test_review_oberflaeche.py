"""Review 2026-12, Oberfläche: Texte in der gewählten Sprache statt fest auf Deutsch (R31, R69, R78)."""
from __future__ import annotations

from app import i18n


def test_bon_preview_sample_in_language(monkeypatch):
    """R31: Beispieldaten der Bon-Vorschau kommen aus den Sprachdateien."""
    from app import bon_design, print_service as ps
    seen = {}

    def fake(*a, **kw):
        seen.update(kw)
        return b""
    monkeypatch.setattr(ps, "render_table_bon", fake)
    monkeypatch.setattr(bon_design, "_preview_blocks", lambda store, p: ([], {}))
    monkeypatch.setattr(bon_design, "resolve", lambda blocks, logo: blocks)
    monkeypatch.setattr(bon_design, "logo_id", lambda store: None)
    monkeypatch.setattr(bon_design, "load_images", lambda store, ids: {})

    class Store:
        def setting(self, key, default=None):
            return default
    import app.orders as orders
    monkeypatch.setattr(orders, "delivery_times", lambda store: ["now"])
    p = bon_design.PreviewIn.model_construct(kind="table", delivery=None, width=42)
    bon_design.sample(Store(), p, None, "fr")
    names = [x["name"] for x in seen["items"]]
    assert names == ["Bière 5dl", "Eau minérale", "Saucisse grillée"]
    assert seen["event_name"] == "Fête de la société" and seen["items"][1]["note"] == "sans glace"


def test_device_role_and_simple_status_language():
    """R69: Geräterolle «Statusanzeige» als Text, lang der einfachen Statusanzeige aus der Sprache."""
    from app import verfahren
    assert verfahren._device_role("status") == i18n.t("admin.devices.role_status") != "status"
    tok = i18n.current.set("fr")
    try:
        assert i18n.locale().startswith("fr")
    finally:
        i18n.current.reset(tok)
    assert i18n.locale("de") == "de-CH"


def test_time_service_messages_translated(monkeypatch, tmp_path):
    """R78: Meldungen des Zeit-Diensts in der Sprache der Anfrage."""
    from app import timesync
    monkeypatch.setattr(timesync, "ZEIT_DIR", str(tmp_path / "fehlt"))
    tok = i18n.current.set("en")
    try:
        ok, msg = timesync.set_local(0)
        res = timesync.broadcast(["https://192.0.2.9:8443"], 0, "", None, "", source="ok")
    finally:
        i18n.current.reset(tok)
    assert not ok and msg.startswith("Time service missing")
    assert res["https://192.0.2.9:8443"].startswith("skipped:") and res["lokal"].startswith("Time service missing")
