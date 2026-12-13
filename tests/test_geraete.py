"""T59: kleine Anlage und andere Geräte – 58-mm-Drucker (32 Zeichen, Bilder höchstens 384 Punkte) und Drucker anderer
Hersteller ohne Echtzeit-Status (drucken trotzdem)."""
from __future__ import annotations

from app.print_service import PrintSpooler
from tests.fake_printer import FakePrinter
from tests.test_printing import drain, order, run, wait_leader


def test_58mm_bons_fit_32_chars(store):
    async def t():
        p58 = await FakePrinter().start()
        store.batch([
            ("INSERT INTO printers(id,name,host,port,chars_per_line) VALUES (1,'Kuchenstand','127.0.0.1',?,32)", (p58.port,)),
            ("INSERT INTO categories(id,name) VALUES (1,'Kuchen')", ()),
            ("INSERT INTO products(id,name,price_cents,category_id,printer_id,sort) VALUES "
             "(1,'Schwarzwälder Kirschtorte mit doppeltem Rahm',650,1,1,1),(2,'Kaffee',350,1,1,2)", ()),
        ])
        sp = PrintSpooler(store, leader_poll=0.1)
        await sp.start()
        await wait_leader(sp)
        order(store, sp, table="104", lines=[(1, 12), (2, 3)])
        await drain(store)
        await sp.stop()
        await p58.stop()
        return p58.bons
    bons = run(t())
    assert len(bons) == 1 and "Kaffee" in bons[0] and "Schwarzw" in bons[0]
    too_long = [x for x in bons[0].splitlines() if len(x) > 32]
    assert too_long == []


def test_images_fit_58mm():
    from PIL import Image

    from app import bon_design
    for frac in ("13", "12", "23"):
        img = bon_design.raster_logo(Image.new("RGB", (2000, 400), "black"), 32 * 12, frac)
        assert img.size[0] <= 384
    assert bon_design.raster_logo(Image.new("RGB", (2000, 2000), "black"), 32 * 12, "12", max_h=400).size[0] <= 384


def test_printer_without_status_still_prints(store):
    """Drucker anderer Hersteller, die DLE EOT nicht beantworten: der Bon kommt trotzdem (ohne Papier-Warnung)."""
    async def t():
        p = await FakePrinter().start()
        p.silent = True
        store.batch([("INSERT INTO printers(id,name,host,port,chars_per_line) VALUES (1,'Bar','127.0.0.1',?,42)", (p.port,)),
                     ("INSERT INTO products(id,name,price_cents,printer_id,sort) VALUES (1,'Most',400,1,1)", ())])
        sp = PrintSpooler(store, leader_poll=0.1)
        await sp.start()
        await wait_leader(sp)
        order(store, sp, lines=[(1, 2)])
        await drain(store)
        await sp.stop()
        await p.stop()
        return p.bons
    bons = run(t())
    assert len(bons) == 1 and "2x Most" in bons[0]
    assert all(len(x) <= 42 for x in bons[0].splitlines())
