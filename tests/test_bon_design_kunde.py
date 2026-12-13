"""Bon-Baukasten für Abholbon, Ticket und Gutschein (T89, app/bon_design.py): Standard druckt wie vorher, Gestaltung
wird gespeichert und beim Drucken verwendet, Pflicht-Bausteine, Vorschau, Bilder bleiben erhalten."""
from __future__ import annotations

import json

from app import bon_design, bon_preview, print_service as ps
from tests.test_api import AUTH
from tests.test_bon_design import _find, _png, _text, _types
from tests.test_ledger import shop  # noqa: F401 – Fixture
from tests.test_mitnehmen import _pickup_printers, _post

DEV = ps.PrinterCfg(1, "Theke", "", 9100, 42, True, True, "")
ITEMS = [{"qty": 2, "name": "Bratwurst"}, {"qty": 1, "name": "Cola", "cancelled": 1}]
SEAT = dict(event_name="Fest", show="Sa 14.11. 20:00", title="Der Besuch", seat="C7", kind="Erwachsene",
            price="CHF 25.00", code="Q7Z2KM4XWPHA9D3B")
VOUCHER = {"kind": "value", "value_cents": 2000, "code": "GS-7K2M-Q4XP", "note": "Für Anna", "valid_until": "2027-12-31"}


def _design(kind: str, **changes) -> dict:
    """Vorlage «Standard», einzelne Bausteine geändert: {typ: {eigenschaft: wert}}."""
    blocks = bon_design.template_blocks(kind, "standard")
    for typ, values in changes.items():
        _find(blocks, typ).update(values)
    return {"version": 2, "blocks": bon_design.clean(kind, blocks)}


def test_view_has_new_kinds_with_standard_template(client):
    d = client.get("/api/admin/bon-design", auth=AUTH).json()
    for kind in bon_design.NEW_KINDS:
        assert d[kind]["template"] == "standard" and set(d["templates"][kind]) == {"standard", "logo", "compact"}
    assert _types(d["pickup"]["blocks"])[0] == "top" and d["schema"]["pickup"]["number"]["req"]
    assert d["schema"]["seat"]["code"]["req"] and d["schema"]["seat"]["code"]["cond"] == "admin.bon.c.qr"
    assert d["schema"]["voucher"]["valid"]["req"] and "top" not in d["schema"]["voucher"]
    assert all(d["schema"][k]["text"]["add"] for k in bon_design.NEW_KINDS)


def test_standard_prints_like_before():
    """Ohne Gestaltung (None) = Vorlage «Standard» – das Bild auf dem Papier ist dasselbe."""
    def same(a: bytes, b: bytes) -> bool:
        return bon_preview.render_png(a, 42 * 12) == bon_preview.render_png(b, 42 * 12)
    for kw in ({}, {"counter": True}, {"reprint": True}):
        args = dict(event_name="Fest", number=17, created_at="2026-11-02T19:30:00", items=ITEMS, **kw)
        assert same(ps.render_pickup_bon(DEV, **args),
                    ps.render_pickup_bon(DEV, **args, design=_design("pickup")))
    bon = _text(ps.render_pickup_bon(DEV, event_name="Fest", number=17, created_at="2026-11-02T19:30:00", items=ITEMS))
    assert "ZUM MITNEHMEN" in bon and "Ihre Abholnummer" in bon and "17" in bon and "2 x Bratwurst" in bon
    assert "Cola" not in bon and "19:30" in bon
    for kw in ({}, {"void": True}, {"code": None}):
        assert same(ps.render_ticket_bon(DEV, **{**SEAT, **kw}),
                    ps.render_ticket_bon(DEV, **{**SEAT, **kw}, design=_design("seat")))
    assert same(ps.render_voucher_bon(DEV, VOUCHER, event_name="Fest", product=None),
                ps.render_voucher_bon(DEV, VOUCHER, event_name="Fest", product=None,
                                      design=_design("voucher")))


def test_pickup_blocks():
    d = _design("pickup", number={"label": False, "size": "3"}, time={"device": True}, hint={"on": False})
    raw = ps.render_pickup_bon(DEV, event_name="Fest", number=17, created_at="2026-11-02T19:30:00", items=ITEMS,
                               design=d, device_name="XCover 3")
    bon = _text(raw)
    assert "Ihre Abholnummer" not in bon and "Bitte bei der Ausgabe" not in bon and "XCover 3" in bon
    assert b"\x1d!\x22" in raw                                       # Nummer dreifach statt vierfach
    test = _text(ps.render_pickup_bon(DEV, event_name="Fest", number=1, created_at="2026-11-02T19:30:00",
                                      items=ITEMS, test=True, design=d))
    assert test.index("TEST") < test.index("Fest") and "TESTBESTELLUNG" in test   # TEST bleibt zuoberst


def test_seat_blocks_storno_and_qr():
    d = _design("seat", code={"short": False, "qsize": 5}, seat={"label": False})
    raw = ps.render_ticket_bon(DEV, **SEAT, design=d)
    bon = _text(raw)
    assert b"festpos-ticket:Q7Z2KM4XWPHA9D3B" in raw and b"1C\x05" in raw          # QR klein
    assert "Q7Z2KM" not in bon.replace("festpos-ticket:Q7Z2KM4XWPHA9D3B", "") and "Platz" not in bon
    void = ps.render_ticket_bon(DEV, **SEAT, void=True, design=d)
    vt = _text(void)
    assert b"festpos-ticket" not in void and vt.index("TICKET") < vt.index("STORNO")   # nie ein QR, STORNO unter dem Titel
    # langer Platz: kleiner statt umbrochen
    long = _text(ps.render_ticket_bon(DEV, **{**SEAT, "seat": "Parkett links Reihe 12 Platz 7"}, design=d))
    assert "Parkett links Reihe 12 Platz 7" in long


def test_voucher_blocks_and_required():
    d = _design("voucher", note={"on": False}, value={"size": "3"})
    raw = ps.render_voucher_bon(DEV, VOUCHER, event_name="Fest", product=None, design=d)
    bon = _text(raw)
    assert "Für Anna" not in bon and "CHF 20.00" in bon and "31.12.2027" in bon and b"\x1d!\x22" in raw
    prod = _text(ps.render_voucher_bon(DEV, {**VOUCHER, "kind": "product", "valid_until": None}, event_name="Fest",
                                       product="Bier", design=d))
    assert "1x Bier" in prod and "Gültig" not in prod and "einmal" in prod


def test_save_print_preview_and_images(client, shop):  # noqa: F811
    from app import main
    st = main.store
    v = client.get("/api/admin/bon-design", auth=AUTH).json()
    # Pflicht-Bausteine lassen sich nicht ausblenden, Abholbon ohne Bausteine wird abgelehnt
    bad = json.loads(json.dumps(v["seat"]["blocks"]))
    _find(bad, "code")["on"] = False
    assert client.put("/api/admin/bon-design", auth=AUTH, json={"receipt": v["receipt"], "ticket": v["ticket"],
                                                                 "seat": {"blocks": bad}}).status_code == 422
    assert client.put("/api/admin/bon-design", auth=AUTH, json={"receipt": v["receipt"], "ticket": v["ticket"],
                                                                 "pickup": {}}).status_code == 422
    # eigenes Bild im Abholbon: wird gespeichert, bleibt beim Aufräumen und kommt auf den Bon
    img = client.post("/api/admin/bon-design/image", auth=AUTH, files={"file": ("i.png", _png("gray"), "image/png")}).json()
    pick = v["pickup"]["blocks"]
    _find(pick, "time")["device"] = True
    pick.insert(1, {"type": "image", "on": True, "image": img["id"], "width": "13", "align": "center"})
    pick.insert(2, {"type": "text", "on": True, "text": "Danke und e Guete!", "size": "1"})
    r = client.put("/api/admin/bon-design", auth=AUTH, json={"receipt": v["receipt"], "ticket": v["ticket"],
                                                              "pickup": {"blocks": pick, "template": ""}})
    assert r.status_code == 200, r.text
    assert _types(r.json()["pickup"]["blocks"])[1:3] == ["image", "text"] and r.json()["pickup"]["template"] == ""
    # nur Quittung gesendet (ältere Verwaltung): Abholbon bleibt, das Bild auch
    r = client.put("/api/admin/bon-design", auth=AUTH, json={"receipt": v["receipt"], "ticket": v["ticket"]})
    assert "image" in _types(r.json()["pickup"]["blocks"]) and client.get(img["url"]).status_code == 200
    # gedruckt über die Warteschlange: mit Freitext, Bild und Handheld
    prn = _pickup_printers(client)
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0]})
    j = _post(client, [{"product_id": shop["Bratwurst"], "qty": 2}], takeaway=True)[0].json()
    job = st.query_one("SELECT * FROM print_jobs WHERE order_id=? AND kind='pickup'", (j["order_id"],))
    raw = ps.render_job(st, job, ps.load_printers(st))
    assert "Danke und e Guete!" in _text(raw) and "XCover 1" in _text(raw) and b"\x1dv0" in raw
    # Vorschau jeder neuen Art: Bild und wo die Bausteine stehen
    for kind in bon_design.NEW_KINDS:
        r = client.post("/api/admin/bon-design/preview", auth=AUTH, json={"kind": kind, "width": 32})
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG", kind
        where = json.loads(r.headers["x-blocks"])
        assert len(where) >= 5 and all(b > a for _, a, b in where), kind
    r = client.post("/api/admin/bon-design/preview", auth=AUTH, json={"kind": "pickup", "design": {"blocks": pick}})
    assert {1, 2} <= {i for i, _, _ in json.loads(r.headers["x-blocks"])}
    # Bild wieder weg -> beim nächsten Speichern aufgeräumt
    pick = [b for b in pick if b["type"] != "image"]
    client.put("/api/admin/bon-design", auth=AUTH, json={"receipt": v["receipt"], "ticket": v["ticket"],
                                                         "pickup": {"blocks": pick}})
    assert client.get(img["url"]).status_code == 404
