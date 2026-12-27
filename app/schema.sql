-- FestPOS Datenmodell – läuft identisch auf SQLite (Einzelbetrieb/Tests) und rqlite (Cluster).
-- Regeln für rqlite-Tauglichkeit:
--   * keine nicht-deterministischen Defaults (now/random): Zeitstempel setzt die App
--   * Beträge als Integer in Rappen
-- Statements werden an ';' + Zeilenende getrennt ausgeführt.

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS printers (
    id              INTEGER PRIMARY KEY,
    name            TEXT    NOT NULL UNIQUE COLLATE NOCASE,  -- "Getränkeausgabe", "Küche"
    host            TEXT    NOT NULL,
    port            INTEGER NOT NULL DEFAULT 9100,
    chars_per_line  INTEGER NOT NULL DEFAULT 48,              -- 80 mm Font A = 48, 58 mm = 32
    show_prices     INTEGER NOT NULL DEFAULT 1,
    enabled         INTEGER NOT NULL DEFAULT 1,
    -- Wenn der Drucker länger als fail_after Sekunden nicht erreichbar ist:
    --   wait = weiter warten | reroute = Bons auf fail_target drucken | warn = Warnbon auf fail_target
    fail_mode       TEXT    NOT NULL DEFAULT 'wait',
    fail_target     INTEGER,
    fail_after      INTEGER NOT NULL DEFAULT 60,
    language        TEXT,                                     -- Sprache der Bons (NULL = Standardsprache)
    status_seen     INTEGER NOT NULL DEFAULT 0,               -- hat die Statusabfrage schon gültig beantwortet (T15)
    monitor_only    INTEGER NOT NULL DEFAULT 0                -- T65 E4: Station nur Monitor (host leer möglich), Papier nur als Ersatz
);

CREATE TABLE IF NOT EXISTS categories (
    id     INTEGER PRIMARY KEY,
    name   TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    color  TEXT    NOT NULL DEFAULT '#3a3a3a',
    sort   INTEGER NOT NULL DEFAULT 0,
    vat_code TEXT,                                            -- MWST: normal | reduced | lodging (NULL = normal)
    vat_code_takeaway TEXT                                    -- T52: Satz beim Mitnehmen (NULL = wie vor Ort)
);

-- Produktbilder liegen IN der Datenbank, damit sie auf allen Knoten repliziert sind.
-- id = SHA-256-Präfix des Inhalts -> URL ist unveränderlich und darf ewig gecacht werden.
CREATE TABLE IF NOT EXISTS images (
    id     TEXT PRIMARY KEY,
    mime   TEXT NOT NULL,
    data   TEXT NOT NULL                                      -- base64
);

CREATE TABLE IF NOT EXISTS products (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    price_cents   INTEGER NOT NULL CHECK (price_cents >= 0),
    category_id   INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    printer_id    INTEGER REFERENCES printers(id)   ON DELETE SET NULL,
    single_ticket INTEGER NOT NULL DEFAULT 0,                -- 1 = pro Stück eigener Bon
    image_id      TEXT    REFERENCES images(id)     ON DELETE SET NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    sort          INTEGER NOT NULL DEFAULT 0,
    options       TEXT,                                      -- JSON, siehe app/options.py
    color         TEXT,                                      -- eigene Kachelfarbe, NULL = von der Kategorie
    delivery      INTEGER NOT NULL DEFAULT 0,                -- 1 = Lieferzeit gilt für dieses Produkt
    delivery_allowed  TEXT,                                  -- erlaubte Zeitpunkte "Pause, Schluss" (NULL = alle);
                                                             -- nur einer erlaubt = erzwungen
    delivery_required INTEGER NOT NULL DEFAULT 0,            -- 1 = Bedienung muss aktiv wählen
    vat_code      TEXT,                                      -- MWST abweichend von der Kategorie (NULL = wie Kategorie)
    soldout       INTEGER NOT NULL DEFAULT 0,                -- 1 = von Hand als ausverkauft markiert
    stock         INTEGER CHECK (stock IS NULL OR stock >= 0),   -- Restmenge (NULL = ohne Bestand), zählt beim Bestellen
                                                             -- herunter; 0 = ausverkauft. Der CHECK verhindert
                                                             -- Überverkauf (Bestellung wird als Ganzes abgelehnt)
    stock_warn    INTEGER,                                   -- Statusanzeige warnt ab dieser Restmenge (NULL = nie)
    depot_id      INTEGER,                                   -- Depot-Art (app/depot.py, F2), NULL = ohne Depot
    menu          TEXT,                                      -- Menü aus Bestandteilen (app/menus.py), JSON; NULL = kein Menü
    allergens     TEXT,                                      -- T56: Codes mit Komma (app/produktinfo.py), NULL = keine Angabe
    min_age       INTEGER,                                   -- T57: Altersgrenze 16 | 18, NULL = keine
    vat_code_takeaway TEXT,                                  -- T52: Satz beim Mitnehmen (NULL = wie Kategorie bzw. vor Ort)
    by_weight     INTEGER NOT NULL DEFAULT 0,                -- T68: 1 = nach Gewicht, price_cents = Preis pro kg
    ean           TEXT,                                      -- T67: Strichcode (nur Ziffern, app/ean.py), eindeutig
    pool_id       INTEGER,                                   -- zählt aus diesem Vorrat (stock_pools) statt aus stock
    pool_use      INTEGER                                    -- Verbrauch pro Stück in Tausendsteln der Einheit
);

CREATE TABLE IF NOT EXISTS stock_pools (                      -- gemeinsamer Vorrat, z.B. ein Fass (app/pools.py)
    id           INTEGER PRIMARY KEY AUTOINCREMENT,          -- nie wieder vergeben: order_items.stock_from zeigt darauf
    name         TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    unit         TEXT    NOT NULL DEFAULT 'l',                -- l | pcs | port
    left_milli   INTEGER NOT NULL DEFAULT 0,                  -- noch da, in Tausendsteln (4.2 l = 4200), nie unter 0
    warn_milli   INTEGER,                                     -- ab hier warnen (NULL = nie)
    refill_milli INTEGER,                                     -- Knopf «+ 50 l» (NULL = kein Knopf)
    created_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_fills (                      -- Auffüllen: doppelt gesendet zählt nur einmal
    pool_id      INTEGER NOT NULL,
    key          TEXT    NOT NULL,
    created_at   TEXT    NOT NULL,
    PRIMARY KEY (pool_id, key)
);

-- Tischplan (app/plan.py): area_id = Bereich, px/py/pw/ph = Lage und Grösse im Plan (Plan ist 1000 breit,
-- plan_areas.ratio hoch), rot = Drehung in Grad, shape = bench | rect | round. px NULL = nicht im Plan.
CREATE TABLE IF NOT EXISTS tables (
    id     INTEGER PRIMARY KEY,
    label  TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    sort   INTEGER NOT NULL DEFAULT 0,
    area_id INTEGER,
    px     INTEGER,
    py     INTEGER,
    pw     INTEGER,
    ph     INTEGER,
    rot    INTEGER NOT NULL DEFAULT 0,
    shape  TEXT
);

-- Tischplan: Bereiche (Saal, Terrasse …), jeder mit eigenem Plan und wahlweise einem Grundriss (Bild in images)
CREATE TABLE IF NOT EXISTS plan_areas (
    id       INTEGER PRIMARY KEY,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    sort     INTEGER NOT NULL DEFAULT 0,
    image_id TEXT,                                        -- Grundriss (images.id), NULL = ohne
    ratio    INTEGER NOT NULL DEFAULT 1400,               -- Höhe des Plans (Breite = 1000)
    opacity  INTEGER NOT NULL DEFAULT 50,                 -- Deckkraft des Grundrisses in Prozent
    labels   TEXT,                                        -- JSON: Beschriftungen [{t, x, y, w, h, r}] (Bühne, Bar …)
    kind     TEXT    NOT NULL DEFAULT 'table'             -- table = Tischplan | ticket = eigener Plan fürs Ticketing (T69)
);

CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY,
    client_uuid  TEXT    NOT NULL UNIQUE,                     -- Idempotenz
    table_label  TEXT    NOT NULL,
    device       TEXT,                                        -- Name, der in der App eingetragen ist (Bedienung)
    device_cert  TEXT,                                        -- Gerät laut Gerätezertifikat (z.B. XCover101)
    total_cents  INTEGER NOT NULL,
    created_at   TEXT    NOT NULL,
    test         INTEGER NOT NULL DEFAULT 0,                  -- 1 = Testmodus (Übung): zählt nirgends mit
    payment      TEXT,                                        -- cash | card | twint | other, NULL = nicht angegeben
    digest       TEXT,                                        -- Prüfsumme des Inhalts (HMAC, app/ledger.py)
    closing_id   INTEGER,                                     -- Tagesabschluss, NULL = noch offen
    tab_id       INTEGER,                                     -- offener Tisch (app/tabs.py), NULL = sofort kassiert
    no_print     INTEGER NOT NULL DEFAULT 0,                  -- 1 = nachgebucht ohne Bon (war schon geliefert)
    client_total INTEGER,                                     -- Total, das das Handy beim Kassieren zeigte (NULL = ältere App)
    client_at    TEXT,                                        -- Zeit am Handy beim Kassieren (nur zur Information)
    request_hash TEXT,                                        -- Prüfwert des Inhalts: gleiche client_uuid, anderer Inhalt = Fehler
    takeaway     INTEGER,                                     -- T52: 1 = zum Mitnehmen (MWST-Satz beim Mitnehmen), NULL/0 = vor Ort
    pickup_no    INTEGER,                                     -- T52: Abholnummer beim Mitnehmen (pro Festtag ab 1)
    pickup_day   TEXT,                                        -- T52: Festtag der Abholnummer (YYYY-MM-DD)
    counter      INTEGER,                                     -- T66: 1 = Theke, vor Ort (Abholnummer ohne Mitnehmen)
    invoice_to   TEXT,                                        -- T58: Rechnung an (Name, vom Handheld)
    tab_seq      REAL                                         -- Tische zusammengelegt: Reihenfolge am neuen Tisch (app/tabs.py)
);

-- Offene Tische (app/tabs.py, Einstellung «Tisch offen lassen»): Bestellungen sammeln sich am Tisch, abgerechnet
-- wird am Schluss. Ein offener Tisch pro Tisch (open_key, solange offen), Eigentümer = Gerät, das ihn eröffnet hat.
CREATE TABLE IF NOT EXISTS tabs (
    id           INTEGER PRIMARY KEY,
    table_label  TEXT    NOT NULL,
    owner        TEXT,                                        -- Geräte-ID (T1) bzw. «name:XCover 1»
    owner_name   TEXT,                                        -- zur Anzeige «XCover101 (Anna)»
    opened_at    TEXT    NOT NULL,
    closed_at    TEXT,
    closed_by    TEXT,
    close_reason TEXT,                                        -- paid | unpaid | merged (zu einem anderen Tisch gelegt)
    test         INTEGER NOT NULL DEFAULT 0,
    open_key     TEXT    UNIQUE,                              -- «0:12» solange offen, danach NULL
    uuid         TEXT,                                        -- bleibende Kennung (Quittungen über den Tisch: «tab:…»)
    merged_into  INTEGER                                      -- close_reason merged: zu diesem Tisch gelegt
);

-- Zahlungen an offenen Tischen (auf dem Server, damit Übergeben, Festleitung und Tagesabschluss stimmen)
CREATE TABLE IF NOT EXISTS tab_payments (
    id           INTEGER PRIMARY KEY,
    key          TEXT    NOT NULL UNIQUE,                     -- vom Handy: nochmals senden = dieselbe Zahlung
    tab_id       INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),   -- an die Rechnung (ohne Trinkgeld)
    payment      TEXT,                                        -- cash | card | twint | other, NULL = nicht angegeben
    tip_cents    INTEGER NOT NULL DEFAULT 0 CHECK (tip_cents >= 0),
    part         INTEGER,                                     -- Person bei «Einzeln»
    items        TEXT,                                        -- JSON {Position: Menge} bei «Einzeln»
    by_device    TEXT,
    by_user      TEXT,
    created_at   TEXT    NOT NULL,
    undone_at    TEXT                                         -- rückgängig gemacht (bleibt sichtbar)
);

-- Teilzahlungen einer Bestellung, die sofort kassiert wird (Teilen pro Person, Einzeln, Rückgeld mit Teilzahlung):
-- Zahlart pro Person für den Tagesabschluss. Das Handy schickt jeweils alle Zahlungen der Bestellung
-- (POST /api/orders/payments); was fehlt, ist zurückgenommen (bleibt mit undone_at sichtbar).
CREATE TABLE IF NOT EXISTS order_payments (
    id           INTEGER PRIMARY KEY,
    key          TEXT    NOT NULL UNIQUE,                     -- vom Handy: nochmals senden = dieselbe Zahlung
    order_id     INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),   -- an die Rechnung (ohne Trinkgeld)
    payment      TEXT,                                        -- cash | card | twint | other | payrexx, NULL = wie die Bestellung
    tip_cents    INTEGER NOT NULL DEFAULT 0 CHECK (tip_cents >= 0),   -- zur Anzeige; gezählt wird die Tabelle tips
    person       INTEGER,                                     -- Person bei «Teilen» / «Einzeln»
    items        TEXT,                                        -- JSON {Position: Menge} bei «Einzeln»
    by_device    TEXT,
    created_at   TEXT    NOT NULL,
    undone_at    TEXT                                         -- rückgängig gemacht (bleibt sichtbar)
);
CREATE INDEX IF NOT EXISTS idx_orderpay_order ON order_payments(order_id);

-- Snapshot zum Bestellzeitpunkt. printer_id = Station, an die das Produkt geroutet wurde.
CREATE TABLE IF NOT EXISTS order_items (
    id            INTEGER PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id    INTEGER REFERENCES products(id) ON DELETE SET NULL,
    name          TEXT    NOT NULL,
    price_cents   INTEGER NOT NULL,
    qty           INTEGER NOT NULL CHECK (qty > 0),
    printer_id    INTEGER REFERENCES printers(id) ON DELETE SET NULL,
    single_ticket INTEGER NOT NULL DEFAULT 0,
    sort          INTEGER NOT NULL DEFAULT 0,
    line_no       INTEGER,                                   -- Position innerhalb der Bestellung
    options       TEXT,                                      -- gewählte Optionen, "2 Zucker, Hafermilch"
    note          TEXT,                                      -- Freitext
    category      TEXT,                                      -- Kategorie-Name (Bon gruppiert danach)
    cat_sort      INTEGER NOT NULL DEFAULT 0,
    delivery      TEXT,                                      -- Lieferzeitpunkt, NULL = sofort
    vat_code      TEXT,                                      -- MWST zum Bestellzeitpunkt (NULL = nicht MWST-pflichtig)
    vat_bp        INTEGER,                                   -- Satz in Hundertstel-Prozent, 810 = 8,1 %
    depot_id      INTEGER,                                   -- Depot-Zeile (app/depot.py, F2): ohne Produkt, Bon, MWST
    menu_line     INTEGER,                                   -- Bestandteil des Menüs in dieser Zeile (app/menus.py), Preis 0
    grams         INTEGER,                                   -- T68: Gewicht (Produkt nach Gewicht), price_cents = dafür
    ticket_id     TEXT,                                      -- T69: Ticket (ticket_seats.id), ein Platz pro Position
    stock_from    INTEGER,                                   -- woraus gezählt: NULL = nichts, 0 = Restmenge, sonst Vorrat
    stock_use     INTEGER                                    -- Verbrauch pro Stück beim Verkauf (Vorrat, Tausendstel)
);

-- Druck-Warteschlange. Der Bon wird erst beim Drucken aus order/order_items gerendert,
-- dadurch funktioniert auch Umleiten auf einen anderen Drucker (andere Papierbreite).
--   station_id : fachliche Station (Küche) – bestimmt Inhalt & Kopfzeile
--   printer_id : physischer Zieldrucker – normalerweise = station_id, nach Umleitung anders
-- status: pending -> printing -> done | failed | uncertain | cancelled
-- 'printing' wird per Compare-and-Set gesetzt (WHERE status='pending'); erst nach erfolgreichem
-- Raft-Commit wird gesendet -> kein Knoten ohne Mehrheit kann drucken.
CREATE TABLE IF NOT EXISTS print_jobs (
    id          INTEGER PRIMARY KEY,
    order_id    INTEGER REFERENCES orders(id) ON DELETE CASCADE,
    station_id  INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
    printer_id  INTEGER NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL,                             -- 'table' | 'single' | 'test' | 'qr' | 'storno' | 'pickup' | 'ticket' | 'move'
    item_id     INTEGER REFERENCES order_items(id) ON DELETE CASCADE,
    n           INTEGER NOT NULL DEFAULT 1,
    of_n        INTEGER NOT NULL DEFAULT 1,
    status      TEXT    NOT NULL DEFAULT 'pending',
    attempts    INTEGER NOT NULL DEFAULT 0,
    claimed_by  TEXT,                                         -- Knoten, der gerade druckt
    claimed_at  TEXT,                                         -- seit wann (hängende Aufträge erkennen)
    reprint     INTEGER NOT NULL DEFAULT 0,                   -- 1 = Nachdruck (steht so auf dem Bon)
    note        TEXT,                                         -- bei 'qr': Tischbezeichnung
    delivery    TEXT,                                         -- Lieferzeitpunkt der Bons (NULL = sofort)
    last_error  TEXT,                                         -- Text in der Standardsprache (Anzeige)
    error_code  TEXT,                                         -- unreachable | paper_out | rerouted | … (Programm)
    created_at  TEXT    NOT NULL,
    printed_at  TEXT
);

-- Ausgestellte Gerätezertifikate (nur Übersicht; den privaten Schlüssel kennt nur das Handy)
CREATE TABLE IF NOT EXISTS device_certs (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    serial      TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    expires_at  TEXT,
    revoked_at  TEXT,                                  -- gesperrt: Bestellen/Erneuern abgewiesen
    replaces    TEXT,                                  -- Erneuerung: Seriennummer des Vorgängers
    removed_at  TEXT,                                  -- endgültig gelöscht (bleibt gesperrt, nur nicht mehr gezeigt)
    device_id   TEXT                                   -- Gerät (T1): Seriennummer des ersten Zertifikats der Kette
);

-- Storno als Gegenbuchung: die Bestellung bleibt, die Stornierung kommt dazu (wer, wann, warum, was)
CREATE TABLE IF NOT EXISTS cancellations (
    id           INTEGER PRIMARY KEY,
    client_uuid  TEXT    NOT NULL UNIQUE,                     -- Idempotenz (Handy sendet nochmals)
    order_id     INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    reason       TEXT    NOT NULL,
    by_user      TEXT,                                        -- Benutzer der Verwaltung …
    by_device    TEXT,                                        -- … oder Handy (Name aus dem Gerätezertifikat)
    amount_cents INTEGER NOT NULL,
    created_at   TEXT    NOT NULL,
    digest       TEXT,
    closing_id   INTEGER,
    seq          INTEGER                                      -- laufende Nummer pro Bestellung (gleichzeitige Stornos)
);

CREATE TABLE IF NOT EXISTS corrections (                      -- T45: Korrektur früherer Tage (Bestellung schon abgeschlossen)
    id           INTEGER PRIMARY KEY,
    key          TEXT    NOT NULL UNIQUE,                     -- wie der Rückerstattungsauftrag (gast_refunds.key)
    kind         TEXT    NOT NULL,                            -- refund: Rückerstattung einer Online-Bestellung über Payrexx
    order_id     INTEGER NOT NULL,                            -- abgeschlossene Bestellung (Abschluss bleibt unverändert)
    gast_id      INTEGER,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),   -- zurück an den Gast, inkl. Trinkgeld
    goods_cents  INTEGER NOT NULL,                            -- davon Umsatz (mindert den Umsatz dieses Zeitraums)
    tip_cents    INTEGER NOT NULL DEFAULT 0,                  -- davon Trinkgeld
    vat          TEXT,                                        -- JSON [[code, Satz, Rappen]] – MWST-Aufteilung des Umsatzes
    why          TEXT,
    by_user      TEXT,
    created_at   TEXT    NOT NULL,
    digest       TEXT,
    closing_id   INTEGER                                      -- Abschluss, in dem die Korrektur gebucht ist
);
CREATE INDEX IF NOT EXISTS idx_corrections_open ON corrections(closing_id);

CREATE TABLE IF NOT EXISTS cancellation_items (
    id              INTEGER PRIMARY KEY,
    cancellation_id INTEGER NOT NULL REFERENCES cancellations(id) ON DELETE CASCADE,
    item_id         INTEGER NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
    qty             INTEGER NOT NULL CHECK (qty > 0),
    amount_cents    INTEGER NOT NULL,
    stock_back      INTEGER NOT NULL DEFAULT 0                -- «Ware noch da»: so viele zählen wieder in den Bestand
);

-- Tagesabschluss: fortlaufende Nummer, Summen, Kassensturz, Prüfsumme (verkettet mit dem vorherigen).
-- Bleibt auch nach «Alle Bestellungen löschen» – mit allen Bestellungen als CSV (komprimiert).
-- Rechnungen (app/rechnung.py, T58): Nummer = id, fortlaufend; Positionen als JSON (Stand beim Erstellen), damit die
-- Rechnung lesbar bleibt, wenn Bestellungen gelöscht werden (order_id wird dann NULL, order_no bleibt).
CREATE TABLE IF NOT EXISTS invoices (
    id            INTEGER PRIMARY KEY,
    order_id      INTEGER,
    order_no      INTEGER,
    order_at      TEXT,
    created_at    TEXT    NOT NULL,
    by_user       TEXT,
    to_name       TEXT    NOT NULL,
    to_street     TEXT,
    to_house_no   TEXT,
    to_zip        TEXT    NOT NULL,
    to_town       TEXT    NOT NULL,
    to_country    TEXT    NOT NULL DEFAULT 'CH',
    amount_cents  INTEGER NOT NULL CHECK (amount_cents > 0),
    currency      TEXT    NOT NULL DEFAULT 'CHF',
    ref_type      TEXT    NOT NULL,                           -- QRR (QR-IBAN) | SCOR (RF-Referenz)
    reference     TEXT    UNIQUE,
    due_date      TEXT    NOT NULL,
    message       TEXT,
    lines         TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'open',            -- open | paid | cancelled
    paid_at       TEXT,
    paid_cents    INTEGER,
    paid_note     TEXT,
    cancelled_at  TEXT,
    tab_id        INTEGER,                                    -- Sammelrechnung: offener Tisch (order_id leer)
    tab_label     TEXT,                                       -- und seine Bezeichnung («7»)
    reminders     INTEGER NOT NULL DEFAULT 0,                 -- Zahlungserinnerungen bisher
    reminded_at   TEXT,
    creditor      TEXT                                        -- Einstellungen beim Erstellen (Konto, Adresse) als JSON
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_invoice_order ON invoices(order_id) WHERE status <> 'cancelled';
-- idx_invoice_tab (Sammelrechnung, ein Tisch nur einmal) legt MIGRATIONS in app/store.py an
CREATE INDEX IF NOT EXISTS idx_invoice_status ON invoices(status);

CREATE TABLE IF NOT EXISTS closings (
    id            INTEGER PRIMARY KEY,
    created_at    TEXT    NOT NULL,
    by_user       TEXT,
    period_from   TEXT,
    period_to     TEXT,
    first_order   INTEGER,
    last_order    INTEGER,
    orders        INTEGER NOT NULL,
    gross_cents   INTEGER NOT NULL,
    storno_cents  INTEGER NOT NULL,
    net_cents     INTEGER NOT NULL,
    float_cents   INTEGER,                                    -- Wechselgeld zu Beginn
    counted_cents INTEGER,                                    -- gezähltes Bargeld
    card_cents    INTEGER,
    twint_cents   INTEGER,
    other_cents   INTEGER,
    expected_cents   INTEGER,                                 -- Bargeld laut Kasse
    difference_cents INTEGER,                                 -- gezählt minus erwartet
    note          TEXT,
    summary       TEXT    NOT NULL,                           -- JSON: pro Zahlart, Handy, Produkt, MWST, Prüfung
    orders_csv    TEXT    NOT NULL,                           -- base64(gzip(CSV))
    prev_hash     TEXT,
    chain_hash    TEXT    NOT NULL UNIQUE,
    sig           TEXT                                        -- T50: Ed25519-Signatur (base64), NULL = vor T50
);

-- Protokoll: wer hat wann Preise, Einstellungen, Benutzer … geändert, storniert, abgeschlossen, gelöscht
CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY,
    at      TEXT NOT NULL,
    actor   TEXT,
    action  TEXT NOT NULL,
    details TEXT                                              -- JSON
);

-- MWST-Sätze mit Gültigkeit ab Datum (ändert der Bund die Sätze, kommt eine neue Zeile dazu)
CREATE TABLE IF NOT EXISTS vat_rates (
    id         INTEGER PRIMARY KEY,
    code       TEXT    NOT NULL,                              -- normal | reduced | lodging
    rate_bp    INTEGER NOT NULL CHECK (rate_bp >= 0 AND rate_bp < 10000),
    valid_from TEXT    NOT NULL,                              -- YYYY-MM-DD
    UNIQUE (code, valid_from)
);

-- Rolle eines Handys (nach dem Namen im Gerätezertifikat): service = Bedienung, storno = Bedienung + Storno
CREATE TABLE IF NOT EXISTS device_roles (
    name  TEXT PRIMARY KEY COLLATE NOCASE,
    role  TEXT NOT NULL DEFAULT 'service'
);

-- Rolle eines Geräts nach seiner ID (T1, app/device_ids.py) – gilt vor device_roles; device_roles wird für ältere
-- Versionen mitgeschrieben und nur noch für Zertifikate gelesen, die dieses System nicht kennt
CREATE TABLE IF NOT EXISTS device_role_ids (
    device_id  TEXT PRIMARY KEY,
    role       TEXT NOT NULL DEFAULT 'service'
);

-- Quittungen für Gäste (app/receipts.py): fortlaufende Nummer (NULL = Übung aus dem Testmodus), Inhalt beim
-- Ausstellen festgehalten (lines, data: Kopf, Fuss, MWST, Zahlart …) und mit Prüfsumme gesichert. Bleibt auch nach
-- «Alle Bestellungen löschen» (keine Fremdschlüssel: die Quittung trägt alles selbst).
CREATE TABLE IF NOT EXISTS receipts (
    id          INTEGER PRIMARY KEY,
    no          INTEGER UNIQUE,                               -- Quittungsnummer (fortlaufend, nur echte Bestellungen)
    request_id  TEXT    NOT NULL UNIQUE,                      -- Idempotenz (Doppeltipp, Wiederholung)
    order_id    INTEGER NOT NULL,                             -- Bestellung (orders.id, zum Anzeigen)
    order_uuid  TEXT    NOT NULL,                             -- Bestellung (eindeutig, auch nach «Alle löschen»)
    part        INTEGER,                                      -- Person bei «Einzeln» (NULL = ganze Bestellung / Rest)
    lines       TEXT    NOT NULL,                             -- JSON: Positionen (line_no, Name, Menge, Preis, MWST)
    total_cents INTEGER NOT NULL,
    data        TEXT    NOT NULL,                             -- JSON: Kopf, Fuss, MWST-Nummer, Tisch, Zahlart …
    by_user     TEXT,
    by_device   TEXT,
    printer_id  INTEGER,
    test        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    digest      TEXT,
    closing_id  INTEGER,
    seq         INTEGER,                                      -- laufende Nummer pro Bestellung (gleichzeitige Quittungen)
    digest_v    INTEGER                                       -- T41: Version der Prüfsumme (leer = 1, 2 = mit data)
);

-- Jede Kopie einer Quittung (Druck nochmals): wann, von wem
CREATE TABLE IF NOT EXISTS receipt_copies (
    id          INTEGER PRIMARY KEY,
    request_id  TEXT    NOT NULL UNIQUE,
    receipt_id  INTEGER NOT NULL,
    by_user     TEXT,
    by_device   TEXT,
    created_at  TEXT    NOT NULL,
    closing_id  INTEGER
);

CREATE INDEX IF NOT EXISTS idx_jobs_queue  ON print_jobs(printer_id, status, id);
CREATE INDEX IF NOT EXISTS idx_receipts_order ON receipts(order_uuid);
CREATE INDEX IF NOT EXISTS idx_items_order ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_orders_time ON orders(created_at);

INSERT OR IGNORE INTO settings(key, value) VALUES ('event_name', 'Vereinsfest');
INSERT OR IGNORE INTO settings(key, value) VALUES ('currency', 'CHF');
INSERT OR IGNORE INTO settings(key, value) VALUES ('show_history', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('show_recent_tables', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('last_round', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('tab_move_bon', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('table_word', 'Tisch');
INSERT OR IGNORE INTO settings(key, value) VALUES ('tables_mode', 'free');
INSERT OR IGNORE INTO settings(key, value) VALUES ('delivery_times', 'Sofort, Pause, Schluss');
INSERT OR IGNORE INTO settings(key, value) VALUES ('monitor_hosts', 'Switch=192.168.55.30; Access Point=192.168.55.40');
INSERT OR IGNORE INTO settings(key, value) VALUES ('pin_enabled', '0');
INSERT OR IGNORE INTO settings(key, value) VALUES ('cert_days', '3650');
INSERT OR IGNORE INTO settings(key, value) VALUES ('cert_warn_days', '730');
-- Gerätezertifikate automatisch erneuern so viele Tage vor Ablauf (T3, 0 = aus)
INSERT OR IGNORE INTO settings(key, value) VALUES ('cert_renew_days', '730');
-- MAC-Wechsel: feste IP nach so vielen Minuten auf die neue MAC umschreiben (T4, 0 = nur von Hand)
INSERT OR IGNORE INTO settings(key, value) VALUES ('mac_change_minutes', '10');
INSERT OR IGNORE INTO settings(key, value) VALUES ('pin_idle_minutes', '15');
INSERT OR IGNORE INTO settings(key, value) VALUES ('pin_on_screen_off', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('default_printer_id', '0');
INSERT OR IGNORE INTO settings(key, value) VALUES ('language', 'de');
INSERT OR IGNORE INTO settings(key, value) VALUES ('product_images', 'small');
INSERT OR IGNORE INTO settings(key, value) VALUES ('swipe_categories', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('tutorial_auto', '1');
INSERT OR IGNORE INTO settings(key, value) VALUES ('test_enabled', '0');
INSERT OR IGNORE INTO settings(key, value) VALUES ('test_print', '0');

-- Benutzer der Verwaltung (Rollen: view = Anzeige, lead = Festleitung, admin). Der Notfall-Login «admin» mit dem
-- Passwort aus festpos.conf steht nicht hier. gen zählt hoch bei neuem Passwort / Sperren: alte Sitzungen enden.
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    role        TEXT NOT NULL DEFAULT 'view',
    pw_hash     TEXT NOT NULL,
    gen         INTEGER NOT NULL DEFAULT 1,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT,
    last_login  TEXT,
    totp        TEXT                -- zweiter Faktor (JSON, app/twofa.py)
);
INSERT OR IGNORE INTO vat_rates(code, rate_bp, valid_from) VALUES ('normal', 810, '2024-01-01');
INSERT OR IGNORE INTO vat_rates(code, rate_bp, valid_from) VALUES ('reduced', 260, '2024-01-01');
INSERT OR IGNORE INTO vat_rates(code, rate_bp, valid_from) VALUES ('lodging', 380, '2024-01-01');

CREATE TABLE IF NOT EXISTS payrexx_payments (                 -- Kartenzahlung über Payrexx (T13)
    id             INTEGER PRIMARY KEY,
    key            TEXT    NOT NULL UNIQUE,                  -- Schlüssel vom Handy: nochmals senden = gleiche Zahlung
    order_id       INTEGER NOT NULL,
    part           TEXT    NOT NULL DEFAULT 'all',           -- all | p<n> (Einzeln, Person n) | s<n> (Teilen)
    amount_cents   INTEGER NOT NULL,
    gateway_id     INTEGER,
    link           TEXT,
    status         TEXT    NOT NULL,                         -- new | waiting | confirmed | failed | cancelled | error
    transaction_id TEXT,
    test           INTEGER NOT NULL DEFAULT 0,               -- Übung: simuliert, nie bei Payrexx
    device         TEXT,
    error          TEXT,
    created_at     TEXT    NOT NULL,
    checked_at     TEXT,
    paid_at        TEXT,
    refunded_cents INTEGER NOT NULL DEFAULT 0,             -- T22: zurückerstattet (Online-Bestellung)
    tip_cents      INTEGER NOT NULL DEFAULT 0,             -- davon Trinkgeld (app/tips.py)
    tab_id         INTEGER,                                -- offener Tisch (app/tabs.py): Zahlung an den Tisch
    device_id      TEXT,                                   -- T39: Gerät, das die Zahlung gestartet hat (Rechte)
    extra_tx       TEXT,                                   -- T43: weitere erfolgreiche Transaktion = Doppelbelastung
    double_at      TEXT,                                   -- T44: wann die letzte davon gemeldet wurde
    closing_id     INTEGER,                                -- T45: Abschluss, in dem die Zahlung gezählt wurde
    late           TEXT                                    -- T46: nach dem Abschluss bestätigt, Bestellung bar: open |
                                                           -- refund (Gast hat bar bezahlt) | booked (nachgebucht)
);
CREATE INDEX IF NOT EXISTS idx_payrexx_order ON payrexx_payments(order_id);

CREATE TABLE IF NOT EXISTS gast_orders (                      -- QR-Bestellung am Tisch (T22)
    id             INTEGER PRIMARY KEY,
    token          TEXT    NOT NULL UNIQUE,                  -- Beleg-Adresse des Gastes (/?b=…)
    key            TEXT    NOT NULL UNIQUE,                  -- Schlüssel vom Handy: nochmals tippen = gleiche Bestellung
    table_label    TEXT    NOT NULL,
    lines          TEXT    NOT NULL,                         -- JSON: [{product_id, qty, options, name, price}]
    amount_cents   INTEGER NOT NULL,
    lang           TEXT,
    status         TEXT    NOT NULL,                         -- new | waiting | paid | ordered | rejected | refunded | cancelled | error
    reason         TEXT,                                     -- soldout | printer | order | guest | expired | …
    gateway_id     INTEGER,
    link           TEXT,
    transaction_id TEXT,
    method         TEXT,
    order_id       INTEGER,                                  -- Bestellung in FestPOS (erst nach der Zahlung)
    refunded_cents INTEGER NOT NULL DEFAULT 0,
    tip_cents      INTEGER NOT NULL DEFAULT 0,               -- davon Trinkgeld (in amount_cents enthalten)
    refund_open    INTEGER NOT NULL DEFAULT 0,               -- Rückerstattung gescheitert: von Hand nötig
    ip             TEXT,                                     -- nur Prüfsumme (Bremse), keine Adresse
    error          TEXT,
    created_at     TEXT    NOT NULL,
    checked_at     TEXT,
    paid_at        TEXT,
    cancelled_at   TEXT                                      -- T43: Abbruch durch FestPOS (Nachkontrolle ab dann)
);
CREATE INDEX IF NOT EXISTS idx_gast_order ON gast_orders(order_id);
CREATE INDEX IF NOT EXISTS idx_gast_status ON gast_orders(status);

CREATE TABLE IF NOT EXISTS gast_refunds (                     -- T37: Rückerstattung einer Online-Bestellung als Auftrag
    id             INTEGER PRIMARY KEY,
    key            TEXT    NOT NULL UNIQUE,                  -- storno:<client_uuid> | reject:<id> | admin:<uuid>: nie doppelt
    gast_id        INTEGER NOT NULL,                         -- gast_orders.id
    amount_cents   INTEGER NOT NULL CHECK (amount_cents > 0),
    why            TEXT,                                     -- storno:… | auto:soldout | admin:… (Protokoll)
    status         TEXT    NOT NULL,                         -- open | sending | done | unclear | failed
    attempts       INTEGER NOT NULL DEFAULT 0,
    error          TEXT,
    created_at     TEXT    NOT NULL,
    sent_at        TEXT,
    done_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_gast_refunds_gast ON gast_refunds(gast_id);
CREATE INDEX IF NOT EXISTS idx_gast_refunds_status ON gast_refunds(status);

CREATE TABLE IF NOT EXISTS tips (                             -- Trinkgeld an der Kasse, ohne Payrexx (app/tips.py)
    id           INTEGER PRIMARY KEY,                         -- neu bei jeder Änderung (Tagesabschluss merkt es)
    order_id     INTEGER NOT NULL UNIQUE,
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    device       TEXT,
    updated_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS passkeys (                         -- Passkeys der Verwaltung (app/passkey.py, S5)
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    cred_id     TEXT    NOT NULL UNIQUE,                  -- Kennung (base64url)
    public_key  TEXT    NOT NULL,                         -- öffentlicher Schlüssel, DER (base64)
    alg         INTEGER NOT NULL,                         -- -7 ES256 | -8 EdDSA | -257 RS256
    sign_count  INTEGER NOT NULL DEFAULT 0,
    name        TEXT,
    created_at  TEXT    NOT NULL,
    last_used   TEXT
);
CREATE INDEX IF NOT EXISTS idx_passkeys_user ON passkeys(user_id);
CREATE TABLE IF NOT EXISTS passkey_used (                     -- benutzte Challenges (einmalig, app/passkey.py)
    token       TEXT    PRIMARY KEY,                      -- SHA-256 des Challenge-Tokens
    expires     REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (                         -- Mitteilungen an die Handhelds (app/messages.py, F6)
    id          INTEGER PRIMARY KEY,
    text        TEXT    NOT NULL,
    target      TEXT,                                     -- NULL = alle Handhelds, sonst Geräte-ID
    by_user     TEXT,
    created_at  TEXT    NOT NULL,
    expires_at  TEXT    NOT NULL,
    ended_at    TEXT                                      -- zurückgezogen
);

CREATE TABLE IF NOT EXISTS message_seen (                     -- wer eine Mitteilung gelesen hat («OK»)
    message_id  INTEGER NOT NULL,
    device_id   TEXT    NOT NULL,
    device      TEXT,
    at          TEXT    NOT NULL,
    PRIMARY KEY (message_id, device_id)
);

CREATE TABLE IF NOT EXISTS customer_display (                -- T70: letzter Stand der Bezahlseite pro Handheld (app/kunde.py)
    device_id   TEXT    PRIMARY KEY,
    data        TEXT    NOT NULL,
    at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_shows (                     -- T69: Vorstellungen (app/tickets.py)
    id          TEXT    PRIMARY KEY,                          -- feste ID (auch für FestTICKET)
    day         TEXT    NOT NULL,                             -- YYYY-MM-DD (Pflicht)
    time        TEXT,                                         -- HH:MM, NULL = ohne Zeit
    title       TEXT,
    area_id     INTEGER,                                      -- Saalplan: Bereich des Tischplans oder eigener Plan
    closed      INTEGER NOT NULL DEFAULT 0,                   -- 1 = von Hand als vergangen markiert
    origin      TEXT    NOT NULL DEFAULT 'kasse',             -- kasse | import | online
    updated_at  TEXT    NOT NULL,
    tpl         INTEGER NOT NULL DEFAULT 0                    -- T84: 1 = Kategorien wie die Vorlage (ticket_types_tpl)
);

CREATE TABLE IF NOT EXISTS ticket_types (                     -- T69: Ticketarten und Preise pro Vorstellung
    id          TEXT    PRIMARY KEY,
    show_id     TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    sort        INTEGER NOT NULL DEFAULT 0                    -- die erste Art ist der Standard (Erwachsene)
);

CREATE TABLE IF NOT EXISTS ticket_reservations (              -- T69: Reservationen (Import oder Kasse)
    id          TEXT    PRIMARY KEY,
    show_id     TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    first_name  TEXT,
    phone       TEXT,
    email       TEXT,
    address     TEXT,
    note        TEXT,
    origin      TEXT    NOT NULL DEFAULT 'kasse',             -- kasse | import | online
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_seats (                     -- T69: Platz einer Vorstellung, reserviert oder verkauft
    id          TEXT    PRIMARY KEY,                          -- (frei = keine Zeile; verkauft = order_id gesetzt)
    show_id     TEXT    NOT NULL,
    seat        TEXT    NOT NULL COLLATE NOCASE,              -- Beschriftung wie im Plan («C4»)
    res_id      TEXT,                                         -- Reservation (bleibt nach dem Verkauf: abgeholt)
    order_id    INTEGER,                                      -- verkauft mit dieser Bestellung
    type_id     TEXT,                                         -- Ticketart beim Verkauf
    code        TEXT    UNIQUE,                               -- Code im QR (Einlass)
    used_at     TEXT,                                         -- beim Einlass geprüft
    origin      TEXT    NOT NULL DEFAULT 'kasse',
    updated_at  TEXT    NOT NULL,
    free_id     TEXT,                                         -- T88 vorbereitet: Platz für ein Freibillett
    UNIQUE (show_id, seat)
);

CREATE TABLE IF NOT EXISTS ticket_plan_seats (                -- T69: Plätze eigener Pläne (nur fürs Ticketing)
    area_id     INTEGER NOT NULL,
    label       TEXT    NOT NULL COLLATE NOCASE,
    px INTEGER NOT NULL, py INTEGER NOT NULL, pw INTEGER NOT NULL, ph INTEGER NOT NULL,
    rot         INTEGER NOT NULL DEFAULT 0,
    shape       TEXT    NOT NULL DEFAULT 'rect',
    PRIMARY KEY (area_id, label)
);
CREATE INDEX IF NOT EXISTS idx_ticket_res_show ON ticket_reservations(show_id);
CREATE INDEX IF NOT EXISTS idx_ticket_seats_res ON ticket_seats(res_id);
CREATE TABLE IF NOT EXISTS ticket_void_codes (                -- T69: Code eines stornierten Tickets (Einlass: «storniert»)
    code        TEXT    PRIMARY KEY,
    show_id     TEXT    NOT NULL,
    seat        TEXT    NOT NULL,
    voided_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_free (                     -- T88: Freibillette (app/freibillette.py)
    id          TEXT    PRIMARY KEY,
    nr          INTEGER NOT NULL UNIQUE,                      -- gedruckte Nummer (nur zum Wiederfinden)
    code        TEXT    NOT NULL UNIQUE,                      -- Code im QR («festpos-free:<Code>», 96 Bit)
    entries     INTEGER NOT NULL CHECK (entries BETWEEN 1 AND 20),   -- Eintritte (ein Scan für alle)
    show_id     TEXT,                                         -- NULL = alle Vorstellungen
    name        TEXT,                                         -- selten: für wen
    blocked     INTEGER NOT NULL DEFAULT 0,                   -- 1 = gesperrt (z.B. verloren)
    used_at     TEXT,                                         -- eingelöst (alle Eintritte zusammen)
    used_by     TEXT,                                         -- Handheld am Eingang
    used_show   TEXT,                                         -- an welcher Vorstellung (Zähler am Einlass)
    created_at  TEXT    NOT NULL,
    created_by  TEXT,
    updated_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ticket_free_used ON ticket_free(used_show);   -- Zähler am Einlass

CREATE TABLE IF NOT EXISTS kds_seen (                         -- T65 E4: Monitor der Station zuletzt offen (app/kds.py)
    station_id  INTEGER PRIMARY KEY,
    seen_at     TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS kds_done (                         -- Küchen-/Bar-Monitor: Bestellung an Station fertig (app/kds.py, F5)
    order_id    INTEGER NOT NULL,
    station_id  INTEGER NOT NULL,
    done_at     TEXT    NOT NULL,
    by_who      TEXT,
    PRIMARY KEY (order_id, station_id),
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kds_item_done (                    -- Küchen-Monitor: einzelne Position abgehakt (app/kds.py, T65)
    item_id     INTEGER PRIMARY KEY,
    station_id  INTEGER NOT NULL,
    done_at     TEXT    NOT NULL,
    by_who      TEXT,
    FOREIGN KEY (item_id) REFERENCES order_items(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS price_rules (                      -- Zeitpreise/Happy Hour (app/pricing.py, F7)
    id          INTEGER PRIMARY KEY,
    name        TEXT,
    product_id  INTEGER,                                  -- Produkt ODER Kategorie
    category_id INTEGER,
    days        TEXT    NOT NULL DEFAULT '1234567',       -- 1=Mo … 7=So
    start       TEXT    NOT NULL,                         -- HH:MM
    end         TEXT    NOT NULL,                         -- HH:MM (kleiner als start = über Mitternacht)
    kind        TEXT    NOT NULL,                         -- price (Rappen) | percent (Rabatt)
    value       INTEGER NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS helpers (                          -- Helfer für den Eigenverbrauch (app/selfuse.py, F1)
    id      INTEGER PRIMARY KEY,
    name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    grp     TEXT,
    quota   TEXT,                                         -- JSON {Kategorie-ID: Stück pro Festtag}, leer = ohne
    active  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS selfuse_uses (                     -- Bestellung als Eigenverbrauch gebucht (F1)
    order_id   INTEGER PRIMARY KEY,
    helper_id  INTEGER,
    name       TEXT,
    created_at TEXT    NOT NULL,
    by_who     TEXT
);

CREATE TABLE IF NOT EXISTS vouchers (                         -- Gutscheine (app/vouchers.py, F1)
    id          INTEGER PRIMARY KEY,
    code        TEXT    NOT NULL UNIQUE,                  -- GS-XXXX-XXXX (auch im QR)
    kind        TEXT    NOT NULL,                         -- value (Wert, Rest bleibt) | product (ein Stück, einmal)
    value_cents INTEGER NOT NULL DEFAULT 0,
    left_cents  INTEGER NOT NULL DEFAULT 0 CHECK (left_cents >= 0),
    product_id  INTEGER,
    used        INTEGER NOT NULL DEFAULT 0,
    note        TEXT,
    valid_until TEXT,                                     -- JJJJ-MM-TT, leer = unbegrenzt
    created_at  TEXT    NOT NULL,
    voided_at   TEXT
);

CREATE TABLE IF NOT EXISTS voucher_uses (                     -- eingelöste Gutscheine (F1)
    id          INTEGER PRIMARY KEY,
    voucher_id  INTEGER NOT NULL,
    order_id    INTEGER NOT NULL,
    item_id     INTEGER,                                  -- Produktgutschein: diese Position
    cents       INTEGER NOT NULL,
    pay_key     TEXT    NOT NULL,                         -- Teilzahlung (order_payments.key)
    created_at  TEXT    NOT NULL,
    by_who      TEXT,
    undone_at   TEXT                                      -- ganze Bestellung storniert: Gutschein wieder gültig
);

-- F2: Depot (app/depot.py)
CREATE TABLE IF NOT EXISTS depot_kinds (                      -- Depot-Arten (app/depot.py, F2): Becher, Teller …
    id      INTEGER PRIMARY KEY,
    name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    cents   INTEGER NOT NULL CHECK (cents > 0),
    sort    INTEGER NOT NULL DEFAULT 0,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS depot_returns (                    -- Depot zurück, bar ausbezahlt (F2)
    id          INTEGER PRIMARY KEY,
    key         TEXT    NOT NULL UNIQUE,                  -- vom Handy «<Schlüssel>:<Art>»: nochmals senden = gleich
    depot_id    INTEGER,
    name        TEXT    NOT NULL,                         -- Art zum Zeitpunkt
    qty         INTEGER NOT NULL CHECK (qty > 0),
    cents       INTEGER NOT NULL,                         -- negativ: aus der Kasse
    test        INTEGER NOT NULL DEFAULT 0,
    by_device   TEXT,
    created_at  TEXT    NOT NULL,
    closing_id  INTEGER
);

-- Persönliche Anmeldung am Handheld (app/staff.py): Name, Kürzel, Rolle, PIN (nur Hash). Wer bestellt bzw. kassiert
-- hat, steht in orders.staff_id und tab_payments.staff_id/staff (Spalten aus store.MIGRATIONS).
CREATE TABLE IF NOT EXISTS staff (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,                             -- Vorname (steht auf dem Bon)
    short       TEXT    NOT NULL UNIQUE COLLATE NOCASE,       -- Kürzel, 2–6 Zeichen, eindeutig
    role        TEXT    NOT NULL DEFAULT 'service',           -- service | storno | lead
    pin_hash    TEXT,                                         -- NULL = PIN bei der nächsten Anmeldung neu setzen
    pin_len     INTEGER,                                      -- Länge dieser PIN (die Einstellung gilt für neue PINs)
    state       TEXT    NOT NULL DEFAULT 'active',            -- active | pending («Neu hier?») | blocked
    gen         INTEGER NOT NULL DEFAULT 1,                   -- erhöht = Anmeldungen dieser Person ungültig
    fails       INTEGER NOT NULL DEFAULT 0,                   -- Fehlversuche seit der letzten Anmeldung
    wait_until  REAL    NOT NULL DEFAULT 0,                   -- nach 5 Fehlversuchen kurz warten
    created_at  TEXT    NOT NULL,
    created_by  TEXT,
    last_login  TEXT,
    last_device TEXT,
    start_hash  TEXT,                                         -- Start-Code für die erste PIN (gesalzen, R56)
    start_until REAL                                          -- bis wann der Start-Code gilt
);
