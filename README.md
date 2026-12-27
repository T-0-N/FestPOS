# FestPOS – Bestellaufnahme & Bondruck

Internes Bestellsystem für Bar, Vereinsfest, Gastrobereich: Bestellaufnahme, Bondruck auf Epson-Thermodrucker
(TM-T20III), Rechen-/Split-Hilfe beim Kassieren und ein **einfaches Kassenbuch** (Zahlart, Storno als Gegenbuchung,
Tagesabschluss mit Kassensturz, Prüfsummen, Protokoll, MWST optional). **Keine zertifizierte Registrierkasse.** Karte
und TWINT laufen über die eigenen Geräte (z.B. SumUp) – oder optional mit **NFC am XCover über Payrexx**: der Gast
hält Karte oder Handheld an das Handheld der Bedienung, die Payrexx-App «Tap to Pay» wickelt ab, die Begleit-App «FestPOS Tap»
meldet das Ergebnis an den Pi (Internet braucht nur das Handheld, nicht der Pi). Optional bestellen und zahlen Gäste
auch selbst per **QR-Code am Tisch** (Payrexx, über einen Cloudflare Tunnel; Bons erst nach der Zahlung; Optionen
eindeutig pro Gruppe, gleichnamige Auswahl in zwei Gruppen mit Gruppennamen wie am Handheld) – mit
Startseite, Impressum, AGB und Datenschutz aus der Verwaltung (auch als ZIP für Cloudflare Pages).

- **Start mit einem Raspberry Pi**, später ohne Neuinstallation auf 3 Pis erweiterbar (ausfallsicher).
- **Bestell-App** fürs Handheld (Samsung XCover 7): `https://192.168.55.10`
- **Verwaltung** am PC: `https://192.168.55.10:8443/admin.html`

- **Fertiges Image**: `festpos-<VERSION>.img.xz` aus den Releases mit dem Raspberry Pi Imager auf die Karte –
  kein Internet am Pi nötig.
- **Ersteinrichtung im Browser**: Karte mit `setup.sh` (oder dem Image) ohne `festpos.conf` → der Pi startet
  in die Einrichtung (`https://festpos.local/` bzw. `https://192.168.55.10/`, vorläufiges Zertifikat, Einrichtungscode auf dem Bildschirm und auf
  der Boot-Partition): neu, aus einer Sicherung oder als Pi B/C mit dem Kartenpaket.

Aufbau Schritt für Schritt: **[deploy/ANLEITUNG.md](deploy/ANLEITUNG.md)** (Kapitel «Schnellstart»). Fertige
Versionen mit Image, Update-Paket und App: **Releases** dieses Repos. Änderungen: [CHANGELOG.md](CHANGELOG.md) ·
Sicherheitslücken melden: [SECURITY.md](SECURITY.md) · Lizenz: GPLv3 ([LICENSE](LICENSE)), fremde Software:
[THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md).

## Bekannte Einschränkungen

- **Payrexx ist ungetestet.** Karte/TWINT mit NFC (inkl. der Begleit-App «FestPOS Tap»), die QR-Bestellung am Tisch
  und die Rückerstattungen über Payrexx sind umgesetzt und automatisch getestet, liefen aber noch nie gegen ein
  echtes Payrexx-Konto. Vor dem Einsatz: [docs/testplan-payrexx.md](docs/testplan-payrexx.md). Im Code markiert mit
  `PAYREXX-UNGETESTET` (`PAYREXX_GEPRUEFT` in `app/payrexx_api.py`); die Verwaltung zeigt einen Hinweis.
- **Keine zertifizierte Registrierkasse** (siehe oben und «Verantwortung des Betreibers»).

## Verantwortung des Betreibers

FestPOS wird **ohne jede Gewähr** zur Verfügung gestellt (GPLv3, Abschnitte 15 und 16 der [LICENSE](LICENSE)).
FestPOS macht **keine Zusage**, dass ein Einsatz dem geltenden Recht entspricht – weder bei Buchführung und Aufbewahrung
(OR, GeBüV) noch bei Mehrwertsteuer (MWSTG, MWSTV), Datenschutz (DSG), Lebensmittel- und Jugendschutzrecht oder den
Bewilligungen für einen Anlass. FestPOS ist von keiner Behörde, Revisions- oder Prüfstelle geprüft, zugelassen oder
bestätigt.

Funktionen wie Prüfsummen, Tagesabschluss, Quittungen mit MWST, Protokoll, Buchhaltungs-Export und Saison-Archiv
sollen den Betreiber **unterstützen**. Sie ersetzen weder die eigene Prüfung noch die Beratung durch Treuhand,
Revisionsstelle oder Steuerbehörde. Hinweise auf Gesetze in Anleitung, Verwaltung und Code dienen der Orientierung,
sind keine Rechtsberatung und können veraltet sein.

**Der Betreiber** – wer FestPOS an einem Anlass einsetzt, z.B. der durchführende Verein – **ist selbst und allein dafür
verantwortlich**, dass geltendes Recht eingehalten wird: richtige Einrichtung (z.B. MWST-Pflicht, -Nummer und -Sätze,
Angaben auf der Quittung), Abläufe an der Kasse, Tagesabschlüsse, Aufbewahrung der Abschlüsse und Archive während der
gesetzlichen Frist samt Passwörtern, Umgang mit Personendaten sowie die Prüfung von Vorlagen (z.B. Impressum, AGB,
Datenschutz der QR-Bestellung) vor dem Einsatz.

Die Verwaltung zeigt diesen Hinweis in der **Übersicht**, bis ein Admin «Gelesen und verstanden» antippt (mit Zeit und
Namen im Protokoll; bei einer neuen Fassung des Hinweises einmal wieder). Kurz steht er auch bei MWST, Quittung,
Tagesabschluss, Saison-Archiv, den Vorlagen der QR-Bestellung, am Ende der Ersteinrichtung, im Abschluss-PDF und im
Saison-Archiv (`LIESMICH.txt`).

## Bestell-App (static/)

- Tisch per Ziffernblock (✕ löscht alles), zuletzt bediente Tische, Liste benannter Tische oder **QR-Scan**
  (wahlweise, Kasse & App › Bestell-App; liest Tischkarten und die QR-Codes der Gäste-Bestellung; native
  BarcodeDetector-API, Fallback jsQR lokal und im Offline-Cache, Taschenlampe für Abendanlässe)
- **Letzte Runde nochmals** (Standard ein, Verwaltung › Kasse & App › Bestell-App): bei leerem Warenkorb steht über den
  Produkten die letzte Bestellung dieses Handhelds am gleichen Tisch (höchstens 4 Stunden alt). «Nochmals» füllt nur den
  Warenkorb – mit Optionen und Bemerkungen, zu heutigen Preisen, ohne Ausverkauftes; geht auch offline
- **Tischplan** (wahlweise, Verwaltung › Tische › Tischplan): oben Umschalter **Plan | Nummer** (das Handheld merkt sich
  die Wahl, womit es beginnt, stellt die Verwaltung ein), Bereiche (Saal, Terrasse …) als Chips, Plan mit
  hochgeladenem Grundriss (im Dunkeln umgekehrt) oder nur gezeichnet; Tischnummern immer als Kreis von 40 px;
  zoomen und zugleich verschieben mit zwei Fingern, Doppeltipp oder + / − / ⤢, verschieben mit einem Finger (gezoomt
  auch über den Rand hinaus, damit Tische unter den Zoom-Knöpfen erreichbar sind); liegen Nummern übereinander,
  fragt die App «Welcher Tisch?». Ohne Plan oder mit «Kein Plan» bleibt es bei der Tischwahl
- **Tickets** (wahlweise: einschalten unter Verwaltung › Kasse & App › Kasse › Zusatzfunktionen, dann eigener
  Menüpunkt **Ticketing** mit den Reitern Einstellungen, Vorstellungen, Kategorien, Freibillette und Import – Recht «Ticketing», ab
  Festleitung; welches Handheld Tickets verkauft oder beim Einlass kontrolliert, steht bei den Gerätefunktionen): Vorstellung wählen (bleibt bis zum nächsten Tag), Saalplan aus dem Tischplan oder einem
  eigenen Plan, Suche nach Platz, Name, Telefon, E-Mail oder Adresse; freie Plätze wählen und reservieren oder
  kassieren – nur die Anzahl Kinder, AHV/IV, Freikarten usw. angeben, der Rest ist die erste Ticketart. Reservationen
  ändern, Plätze dazu oder weg, freigeben (von Hand; ab X Minuten vor Beginn als «nicht abgeholt» markiert). Pro Platz
  ein Ticket-Bon, wahlweise mit QR-Code; «Prüfen» scannt ihn beim Einlass (einmal gültig). Nur mit Verbindung.
  Ein Handheld nur für den Einlass (nicht bestellen, nur Ticketkontrolle) oder eine Person mit der Rolle «Einlass»
  startet in der Ansicht «Einlass» (laufende Vorstellung, eingelassen, Eintritte mit Freibillett, letzte Scans).
  **Freibillette**: meist ohne Namen, mit Anzahl Eintritte, frei gestaltet wie die Bons (A6 quer/hoch, Etikette
  105 × 48 mm), PDF einzeln, 4 × A6 auf A4 oder 12 Etiketten; zufälliger QR-Code, ein Scan entwertet alle Eintritte.
  Tablet quer: Plan links, Auswahl, Kategorien und «Bezahlen» in einer festen Spalte rechts.
  Ticketkategorien als Vorlage für neue Vorstellungen (pro Vorstellung «wie Vorlage» oder «eigene»), Excel-Vorlage für
  den Import; «Wechseln» der Vorstellung frei, mit Ticketing-PIN (prüft das Handheld) oder mit der PIN der Festleitung.
- **Mitteilung vom Handheld**: ☰ › «Mitteilung senden» – an alle oder an ein Handheld, 15 Minuten, 1 Stunde
  oder bis Schluss; erscheint wie eine Mitteilung aus der Verwaltung, mit Person und Gerät. Wer darf: mit persönlicher
  Anmeldung die gewählten Rollen (Kasse & App › Bestell-App, Standard Festleitung), sonst die Gerätefunktion
  «Mitteilungen senden».
- Produktkacheln nach Kategorie, Antippen = +1, Minus-Feld = −1, Warenkorb zum Prüfen; Kategorie wechseln
  auch per **Wischen** (abschaltbar); Produktbilder keine / klein / **gross** (Einstellung)
- **Senden** → sofort die Kasse: Rückgeld (deckt «Gegeben» den Betrag: grün **«Bezahlt · Nächste Bestellung»**, die
  Zahlung ist festgehalten), **Teilen pro Person** wie Einzeln in zwei Schritten: *Aufteilen* – Personen
  − / +, jede Person mit ihrem Betrag (auf 5 Rappen, der höhere zuerst, zusammen genau das Total), Person antippen =
  kassieren (wie der grüne Knopf), lange drücken = eigener Betrag (Rest neu verteilt), unten «Weiter: Person 1 · CHF …»; *Person kassieren* – Betrag,
  **Zahlart pro Person**, Gegeben/Rückgeld, Scheine, Trinkgeld, Karte/TWINT (NFC), «Person 1 hat bezahlt»; am Schluss
  «Alles bezahlt ✓» mit **Quittung pro Person** (über den Anteil, MWST anteilig nach den Sätzen der Bestellung; eine
  Bestellung wird entweder über Positionen oder über Anteile quittiert),
  Einzeln zahlen in zwei Schritten pro Person (Positionen wählen → «Weiter: CHF … kassieren», kassieren → «Person 1
  hat bezahlt»; «Alle abwählen» | «Alle wählen», ganz Bezahltes am Ende der Liste; «Nächste Bestellung» erst, wenn
  alles bezahlt ist; Rest auch unter Rückgeld/Teilen; Zahlart pro Person); **eigene Beträge**: in Rückgeld «… als
  Teilzahlung · Rest … offen», in Teilen pro Person – Teilzahlungen gelten in allen Arten; **jede bezahlte Person**
  (nicht nur die letzte) lässt sich antippen und zurücknehmen, ausser mit Quittung oder Karte/TWINT über Payrexx;
  **alle Teilzahlungen gehen an den Server** (`order_payments`, auch nachgereicht), der Tagesabschluss zählt bar/Karte/
  TWINT pro Teilzahlung,
  in Einzeln kostet eine Person nie mehr als noch offen ist (ist die Auswahl mehr, zeigt eine orange Box «Gewählt −
  schon bezahlt = Rest»; deckt die Auswahl den Rest genau oder mehr, sind die übrigen Positionen «schon gedeckt» und
  nicht mehr wählbar); Positionen in Einzeln gleich hoch (Produkt, darunter «1 von 2 offen», Anzahl − Preis);
  Gegeben eintippen oder Schein antippen, Gegeben und Rückgeld in einer festen Zeile, die Tastatur springt beim
  Tippen nicht; «Gegeben» antippen scrollt zur Tastatur; zu wenig: «Fehlt noch» rot, sonst Rückgeld grün
- **Offene Tische** (wahlweise, Verwaltung › Kasse & App › Kasse › Abrechnen: *Sofort* oder *Tisch
  offen lassen*): nach «Senden» bleibt der Tisch offen («Nächste Bestellung», daneben «Jetzt abrechnen»); wer einen
  offenen Tisch wählt, sieht seit wann, bei wem und was offen ist (grün «Weiter bestellen», «Abrechnen»). Abgerechnet
  wird mit der Kasse (Rückgeld, Teilen, Einzeln) über alle Bestellungen; jede Zahlung liegt sofort auf dem Server
  (Abrechnen nur mit Verbindung), «Bezahlt · Tisch schliessen». Wer abrechnen darf: nur das eigene Handheld / dazu die
  Festleitung / jedes Handheld. Im Tischplan: grün bei mir offen, gestrichelt anderes Handheld, orange lange nichts bestellt.
  **Tisch wechseln** (im Fenster des offenen Tisches): alles Offene kommt an einen freien Tisch; ist dort schon einer
  offen, werden beide nach Rückfrage zusammengelegt. Darf, wer abrechnen darf (beim Zusammenlegen beide Tische); Küche und
  Bar bekommen wahlweise einen kurzen Bon «Bisher Tisch 12, neu Tisch 18».
  Quittung über den ganzen Tisch oder pro Person (jede Position nur einmal im Original, auch über mehrere
  Bestellungen); Karte/TWINT mit Payrexx bucht der Server direkt an den Tisch
- **Trinkgeld** (wahlweise, Verwaltung › Kasse & App › Kasse): unter dem Ziffernblock «+ Trinkgeld» in Rückgeld,
  Teilen (pro Person) und Einzeln – «Aufrunden auf …», «Stimmt so», +1/+2/+5 oder eintippen, danach Rückgeld mit
  Trinkgeld und «inkl. Trinkgeld … ✓»; mit Karte/TWINT über Payrexx im Betrag, bei der QR-Bestellung wählt der Gast.
  Kein Umsatz, keine MWST, nicht auf der Quittung; im Tagesabschluss eigene Zeilen (pro Zahlart, pro Handheld,
  ausbezahlt bar)
- **Bons & Quittung** (Verwaltung › Kasse & App › Bons & Quittung): Bon-Baukasten für Quittung, Küchen-/
  Getränkebon und Abholbon, Ticket und Gutschein – Bausteine in Druckreihenfolge ziehen (Maus, Finger, Alt+↑/↓, ▲ ▼), ein/aus, Eigenschaften pro Baustein
  (Grösse, Ausrichtung, fett, weiss auf schwarz …), eigene Bausteine (Freitext, Linie, Leerraum, Bild, QR-Code, beim
  Küchenbon Datum und Zeit), Vorlagen, Probe drucken («MUSTER»). Lieferzeitpunkt: jeder Zeitpunkt einzeln wählbar (Standard alle ausser «Sofort»); «Preise drucken» einmal für alle
  Küchen-/Getränkebons (Baustein Positionen, nicht mehr pro Drucker).
  Pflicht-Bausteine der Quittung lassen sich nicht ausblenden, KOPIE/TEST zuoberst, Prüfnummer zuletzt; die
  Gestaltung wird in jeder Quittung festgehalten. Vorschau aus denselben Druckerdaten als Bild, antippen wählt den
  Baustein. Hier auch Drucker, Kopf und Fusszeile der Quittung
- **Quittung für den Gast** (wahlweise): ganze Bestellung oder pro Person (Einzeln), fortlaufende Nummer, Inhalt
  festgehalten und mit Prüfsumme gesichert, Kopien als KOPIE gekennzeichnet und protokolliert, im Tagesabschluss;
  MWST nur wenn eingeschaltet (MWST-Nummer, Satz pro Position, MWST pro Satz), über CHF 400 mit Name und Ort des Gastes
- **Kopf** auf allen Seiten: rechts Status-Punkt für Server und Drucker mit Logo (bei Problemen der Hinweis statt
  des Logos, orange/rot; Festleitung auch gelb «Papier fast leer») und Verlauf; Platzwahl links ☰ und Name (Einstellungen); offline mit wartender Bestellung
  alle 2 s neu senden und (Fully) WLAN neu verbinden
- **Offline-fest:** App startet ohne Server (Service Worker), Bestellungen gehen in einen lokalen
  Ausgang und werden gesendet, bis der Server bestätigt – ohne doppelte Bons. Verstösst eine Bestellung gegen eine
  Regel (Rolle «Einlass» oder «Nur Statusanzeige», Produkt weg, ausverkauft …), antwortet der Server 422: sie steht
  unter «abgelehnt» (mit Gewicht und verrechnetem Depot wiederherstellbar) und hält den Ausgang nicht auf; 403 bleibt
  für Zertifikat und Sperre (bleibt im Ausgang)
- Verlauf der eigenen Bestellungen, Kasse jederzeit wieder öffnen (global abschaltbar); der Verlauf fragt den Pi nach
  dem Stand (storniert, Tisch abgerechnet, abgeschlossen, gelöscht) – Abgeschlossenes und Gelöschtes nur noch ansehen,
  gelöschte Übungsbestellungen verschwinden gleich, echte nach einem Tag; offline bleibt alles
- **Nur Bestell-Handhelds mit Gerätezertifikat** kommen auf die App (mTLS auf Port 443), kein Passwort im Browser.
  Fehlt auf einem Pi die Geräte-CA (`device-ca.crt`), sperrt er das Bestellen (die App zeigt oben rechts
  «Gesperrt» statt «Offline», Bestellungen warten im Ausgang) und zeigt den Grund rot in der Übersicht – Zertifikate neu einspielen.
  Ist «Verwaltung nur mit Gerätezertifikat» ein, ist dann auch die Verwaltung gesperrt (ohne CA lässt sich kein
  Zertifikat prüfen); die Anmeldeseite nennt Grund und Notweg (SSH-Tunnel, `localhost:8443`). Ohne Gerätezertifikate
  geht es nur bewusst mit `PHONE_CERTS=0` in `festpos.conf` (dann kann jedes Gerät im WLAN bestellen).
  Ein **gesperrtes** Zertifikat weist der Server an einer Stelle für alle Routen der App ab, sofort auf allen Pi.
  **Erneuern:** Handhelds mit Fully erneuert der Pi vor Ablauf selbst (siehe unten); ohne Fully zeigt die App den Hinweis
  mit «Jetzt erneuern», mit Fully nur, wenn die Automatik nicht geht (dann über die Festleitung)
- **PIN-Sperre** (optional, orange mit Schloss – nicht mit der Tischwahl zu verwechseln; ● getippt, ○ fehlt noch): nach Inaktivität und/oder wenn
  der Bildschirm aus war, funktioniert offline; pro Gerät
  eine eigene PIN möglich (Verwaltung › Handhelds), sonst gilt die gemeinsame
- **Persönliche Anmeldung** (optional, statt PIN fürs Gerät): jede Person meldet sich mit Namen (Kachel oder Kürzel)
  und eigener PIN an, der Server prüft die PIN; «Neu hier?» am Handheld mit Freigabe durch die Festleitung (am selben
  Gerät, an ihrem Handheld oder in der Verwaltung); die Festleitung erfasst Personen auch direkt am Handheld. Rechte
  (Storno, Ausverkauft …), offene Tische und Warenkorb gehören der Person; beim Abmelden offene Tische behalten oder
  übergeben; auf dem Bon steht der Vorname (bei gleichen Vornamen mit Kürzel); der Tagesabschluss rechnet pro Person ab.
  Die Seite Verwaltung › Personal steht nur im Menü, solange die persönliche Anmeldung eingeschaltet ist. Die erste
  PIN (nach «PIN zurücksetzen» oder ohne PIN erfasst) nur mit Start-Code; Aktionen, die es nur mit Verbindung gibt,
  verlangen einen gültigen Ausweis (401 `staff_login`), Bestellung, Zahlung und Trinkgeld aus dem Ausgang nicht
- **Testmodus** zum Üben (Test-PIN wählbar): überall gelb-schwarz gekennzeichnet, Übungsbestellungen zählen nirgends,
  Druck wählbar und dann gross als TEST markiert; beim Start der App immer aus, beenden auch aus der Statusanzeige
  und der Verwaltung, Beginn und Ende im Protokoll
- **Einführung** (Tutorial) mit Beispieldaten, startet auf Wunsch nach dem Eingeben des Gerätenamens; erklärt nur, was
  eingeschaltet ist (Ausverkauft, Lieferzeit, Quittung, PIN-Sperre …) und fragt am Ende «Testmodus einschalten?»
- Hell/Dunkel, Bildschirm-anlassen, Android-Zurück-Taste, keine Downloads aus dem Internet; in Fully regeln die
  **Lautstärketasten die Helligkeit**; Knopf **Neu laden (App und Preisliste)** unter Einstellungen › Erweiterte Einstellungen;
  dort in Fully auch **Fully Kiosk**: Helligkeit − / +, Bildschirm aus, Cache leeren und neu laden, Fully neu starten,
  **Handheld neu starten** (Rückfrage; ist noch etwas offen – Ausgang, Zahlungen, abgelehnt, Warenkorb – Warnung mit
  Liste und ein zweites Mal bestätigen; tut Fully nichts, sagt es die App; ausschalten nur über die Verwaltung) –
  mit der Rolle „Festleitung“ dazu Kiosk-Modus aus/ein und Android-Einstellungen (entsperrt den Kiosk; danach wieder «ein»)
- Tischwahl zeigt unten einen **noch offenen Tisch** (ungesendete Artikel) – antippen macht dort weiter
- **Zahlart** Bar / Karte / TWINT in der Kasse – nur wenn eingeschaltet (aus / freiwillig / Pflicht), auch offline
  (geht mit der Bestellung mit oder wird nachgereicht)
- **Rolle „Nur Statusanzeige“**: das Gerät zeigt statt der Bestell-App die Statusanzeige und darf nicht bestellen.
- **Storno am Handheld** nur mit der Rolle „Bedienung + Storno“ oder „Festleitung“ (pro Gerätezertifikat): Menge, Grund,
  Storno-Bon (Positionen durchgestrichen, als Rasterbild gedruckt); der Bon in der Kasse zeigt danach pro Position, was
  storniert ist, und «Einzeln» nur noch, was gilt. Auch beim Abrechnen eines offenen Tisches (über alle Bestellungen;
  eine Bestellung eines Tisches nur dort, nach dem Abrechnen nur in der Verwaltung)
- **Nachbuchen ohne Bon** für schon Geliefertes: Link im Warenkorb (jeder Tisch) und beim Abrechnen eines offenen
  Tisches; oranger Modus nur für diesen Vorgang, keine Bons, sonst wie jede Bestellung (Umsatz, MWST, Restmenge).
  Wer darf: Kasse (alle / nur mit Storno-Recht / aus); in den Bestellungen als «ohne Bon» markiert
- **Ausverkauft und Restmenge** pro Produkt: ausverkaufte Kacheln werden auf allen Handhelds grau (innert 10 Sekunden) und
  lassen sich nicht mehr antippen; mit Restmenge zählt der Server bei jeder Bestellung herunter, ab der Warnschwelle
  steht „noch 8“ auf der Kachel und die Statusanzeige warnt. Der Server lehnt Bestellungen für Ausverkauftes ab
  (keine Bons); zwei Handhelds können die letzten Stück nicht doppelt verkaufen (CHECK in der Datenbank, ein Batch).
  Ausverkauft melden auch am Handheld mit der Rolle „Festleitung“ (Einstellungen › Ausverkauft melden): antippen =
  sofort ausverkauft bzw. wieder frei; **lange drücken oder «Stück»** = Restmenge eingeben (− / + / Zahl / 5 10 20 50,
  grün «Noch N verfügbar», 0 = ausverkauft, «Ohne Restmenge» = frei verkaufen).
  **Vor dem Kassieren auf den Server warten** (Kasse: immer / nur bei Restmenge / aus, höchstens 2 oder
  5 Sekunden): abgelehnt bleibt die Bedienung im Warenkorb, alle betroffenen Positionen markiert, „Automatisch
  anpassen“; ohne Antwort geht es trotzdem zur Kasse (Ausgang, gleiche Nummer). Später abgelehnt: die Kasse zeigt
  „Nicht angenommen“ statt Total und Tastatur. CSV-Import/-Export mit `bestand`, `warnen_ab`, `ausverkauft`
- **Gemeinsamer Vorrat** (Produkte › Vorräte): mehrere Produkte zählen vom selben Fass oder Karton (Liter, Stück,
  Portionen; Verbrauch pro Stück am Produkt). Die Kachel zeigt ab der Warnschwelle, wie viele es noch gibt. Ein Vorrat
  warnt nur und sperrt nie. Auffüllen («+ 50 l») in der Verwaltung und am Handheld der Festleitung.
- **Vorschau «reicht bis ca. 20:40»** für Vorräte und Restmengen aus dem Verkauf der letzten 60 Minuten: Verwaltung,
  Statusanzeige und Festleitung am Handheld; ist «Warnen ab» ausgefüllt, wird auch
  gewarnt, wenn es voraussichtlich höchstens 30 Minuten reicht.
- **«Ware noch da» beim Storno** (pro Position): zählt wieder in Restmenge bzw. Vorrat, sonst bleibt der Bestand.
- Auf Bestellungen steht das **ausgerollte Gerät und die Bedienung**: „XCover101 (Anna)“ (Name im Gerätezertifikat,
  in Klammern der in der App eingetragene Name)
- Links zu **Verwaltung** und **Statusanzeige** (gleicher Server und Port, auch in Fully Kiosk ohne Adressfeld)
- Tippen neben die **Optionsauswahl**: warnen / nichts tun / schliessen (Einstellung in der Verwaltung)
- Meldet den **Akkustand** an die Statusanzeige (Chrome-Schnittstelle oder Fully); in **Fully Kiosk** (PLUS)
  holt der Server zusätzlich Details ab – nur per HTTPS mit eigenem Zertifikat pro Handheld, sonst nie mit Passwort;
  auf demselben Weg richtet die Verwaltung CA und Gerätezertifikat ein und erneuert sie (ohne Handarbeit am Handheld).
  **Automatisch erneuern** (Geräte & Netz › Einstellungen › Gültigkeit, Standard 2 Jahre vor Ablauf, höchstens die halbe
  Laufzeit): der Pi, mit dem die Handhelds reden, spielt nach jeder Fully-Runde einem fälligen Handheld ein neues Zertifikat
  ein – eines nach dem anderen und nur, wenn keine Bestellung wartet, es 10 Minuten nichts bestellt hat und (Bildschirm
  aus oder 10 Minuten keine Bestellung im ganzen Fest). Das alte gilt, bis das Handheld das neue benutzt; meldet es sich
  nicht innert 10 Minuten damit, kommt gleich ein zweites. Nach zwei Fehlschlägen an einem Tag: «Erneuern gescheitert»
  in der Verwaltung, die Übersicht zählt es zu «Zertifikate laufen ab», am nächsten Tag versucht es der Pi wieder

## Verwaltung (static/admin.html)

Menü in drei Gruppen, grosse Seiten mit Reitern. Die Seitenleiste bleibt beim Scrollen stehen,
die Gruppen sind klappbar (bei wenig Höhe automatisch bis auf die aktive); am Handheld eine Kopfzeile mit Menü-Knopf.
Oben der Knopf **Statusanzeige** mit Ampel (live alle 5 s, dieselben Störungen und Hinweise zu Druckern und Pi
wie die Statusanzeige, `GET /api/admin/lamp`), unten die **Bestell-App** (am Handheld-Port oder in Fully) und der eigene
Name – ein Klick darauf öffnet Sprache, Passwort ändern, Überall abmelden, Abmelden und die Version:

| Gruppe | Seiten |
|---|---|
| – | **Übersicht**: Zahlen, Drucker, Pi erreichbar/Dienste, Hinweise (Zertifikate) |
| Betrieb | **Offene Tische** (ab Festleitung: übergeben, abrechnen, «nicht bezahlt» ausbuchen) · **Bestellungen** (suchen, Positionen, Zahlart ändern, stornieren, alle als CSV) · **Druckaufträge** (nachdrucken / erledigt; ab Festleitung «Offene Bons umleiten» von einem Drucker auf einen anderen) · **Tagesabschluss** (Auswertung, Kassensturz, PDF/CSV, Prüfung der Kette) · **Protokoll** (wer hat wann was geändert – Geräte, Einstellungen, Uhrzeit, Sicherung, Kasse; ab Festleitung) |
| Vorbereiten | **Produkte** (Reiter Produkte · Kategorien · Lieferzeiten · Import & Export, Reihenfolge per Drag & Drop oder einmal «A–Z sortieren», Sofort-Speichern, Bilder, Optionen, Lieferzeit, MWST) · **Tische** (Tischplan mit Bereichen und Grundriss: Tische ziehen, grösser, drehen, Festbank/eckig/rund, Reihe einfügen, Beschriftungen, Rückgängig, Prüfung «am Handheld übereinander»; inkl. Tischkarten als PDF oder Bon – ist «Tisch per QR-Code scannen» aus, fragt die Verwaltung vorher, ob es jetzt eingeschaltet werden soll) · **Kasse & App** (Reiter **Veranstalter**: Name, Währung, Sprache, Tisch/Platz, Logo · **Kasse**: aufklappbare Karten mit Zustand im Titel – Abrechnen, Zahlarten & Trinkgeld, MWST, Karte/TWINT, QR-Bestellung – und ein Speichern-Balken «Geändert – Verwerfen · Speichern» · **Bestell-App**: Verhalten, PIN-Sperre, Testmodus (Festleitung sieht nur den Testmodus) · **Bons & Quittung**: Bon-Baukasten) |
| System | **Geräte & Netz** (ein Menüpunkt mit Reitern) – Reiter **Pi**: Pi mit Uhrzeit als Liste, Pi antippen → Unterseite mit Zustand, Bildschirm, neu starten/herunterfahren nur dieses Pi; jeder Pi mit Diensten, neu starten/herunterfahren auf Wunsch mit den Handhelds – vorher 30 s Meldung mit Countdown auf allen Handys, der Statusanzeige und in der Verwaltung, dort abbrechbar; nur ein Pi von mehreren: Meldung «Pi B …» nur auf Statusanzeige und Verwaltung, Bildschirm am Pi, Uhrzeit, Zertifikate, **Auf 3 Pi erweitern** / **Ersatzkarte vorbereiten** (Kartenpaket) / **SD-Karte schreiben** (USB-Kartenleser, ohne PC) · Reiter **Handhelds & PC** (ab Festleitung: jedes Gerät einmal mit fester IP, Zertifikat, Rolle und «Im Einsatz» (in Liste und Geräteansicht direkt änderbar); «Bearbeiten» öffnet die Geräteansicht mit Zertifikat samt Verlauf, Sperren, Fully-Zustand und -Aktionen, «Jetzt erneuern» bzw. wie erneuert wird, Löschen nur Admin (ein Dialog, «Zertifikat sperren» vorgewählt); gesperrte Geräte zugeklappt unter «Gesperrt», auch mit fester IP (bleibt fürs Entsperren, fehlt aber auf der Statusanzeige und im DHCP); Spalte **Funktionen** (ändern nur Admin): Bestellen am Tisch, an der Theke oder nicht, Ticketkasse, Ticketkontrolle, Gästeanzeige, Mitteilungen senden – Kasse › Theke, Gästeanzeige und Ticketing zeigen nur noch, wer die Funktion hat; neue WLAN-Adresse (MAC) bei bekanntem Zertifikat: feste IP geht nach 10 Minuten Ruhe der alten von selbst mit, zwei Geräte mit demselben Zertifikat geben einen Alarm mit «Neue MAC übernehmen» / «Alte MAC behalten» / «Sperren»; Fully-Version pro Handheld, Hinweis bei abweichender Version mit «Erneut verteilen»; **Gerät hinzufügen** in drei Arten: Werksreset per Einrichtungs-QR, Fully auf vorhandenem Handheld mit Einmal-Passwort, Nur Zugang – die beiden letzten mit WLAN-QR) · Reiter **Einstellungen** (nur Admin; eine Kachel **Handhelds einrichten** in 4 Schritten mit ✓: 1 WLAN · 2 Fully-App (Fully-APK, auf alle Pi kopiert und auf die Handhelds verteilt, App «FestPOS Tap») · 3 Einstellungen & Passwort (Fully-Passwort, Vorlage) · 4 QR-Code zum Einrichten; darunter Gültigkeit der Zertifikate, Feste IP bei neuer MAC) · Reiter **Drucker** (Testdruck, Papierstatus, Umleiten, Standard-Drucker, Drucker-Netz im eigenen VLAN mit Stand pro Pi) · Reiter **Netz & Internet** (oben **Gateway, DNS & Zeitserver**: automatisch, fester Router z.B. im Firmennetz oder ohne Internet, Zeitserver in jeder Art – die Karten darunter richten sich danach; Schalter Internet für Updates, für die Handys beim Einrichten und **dauerhaft verbunden** für Payrexx/QR-Bestellung – über Router, WLAN oder USB-A-Netzwerkadapter, ohne Handy-Tethering, Weitergabe an die anderen Pi und nur an die eingetragenen Handhelds, Gateway der Handhelds automatisch; Verbindung des Pi, Mobilfunk-Router mit «Im Einsatz», Netzwerkgeräte auf der Statusanzeige mit «Im Einsatz») · **Benutzer** (feste Rollen Anzeige, Festleitung, Admin und **eigene Rollen aus einzelnen Rechten** – Bestellungen ansehen/ändern, Druckaufträge, offene Tische, Tagesabschluss, Protokoll, Produkte, Ausverkauft/Restmenge, Tische, Ticketing, Drucker, Handhelds & Fully, Pi & Uhrzeit, Testmodus; Einstellungen, Benutzer, Sicherung und Update nur Admin. Die Rolle Admin lässt sich weder ändern noch löschen, der letzte aktive Admin nicht sperren, herabstufen oder löschen. Karte **Zugriff**: «Nur mit Gerätezertifikat», siehe unten; Notfall-Login `admin`) · **Wartung** (Reiter Update · Sicherung: Sicherungs-Passwort drucken, verschlüsselt herunterladen/einspielen, Prüfliste nach dem Einspielen, automatisch auf USB-Stick, Bestellungen löschen) |

«Im Einsatz» aus: das Gerät bleibt eingetragen (beim Router mit Zugang und Zertifikat), wird aber weder geprüft
noch auf der Statusanzeige gezeigt – z.B. kein Mobilfunk an diesem Anlass. Ausgeschaltete Drucker erscheinen dort
ebenfalls nicht. Die Adressen in der Verwaltung sind `#<Seite>/<Reiter>`, z.B. `#devices/printers` oder `#pos/app`;
eine unbekannte Adresse führt auf die Übersicht.

## Updates

Versionen: `MAJOR.MINOR.PATCH` (`1.0.0`), Testversionen `X.Y.Z-rc.N` (Pre-release, älter als `X.Y.Z`); was neu ist,
steht in `CHANGELOG.md`. Eine Version kommt als `festpos.zip` mit Signatur `festpos.zip.sig` (`ssh-keygen -Y sign`).
Die offiziellen Releases (github.com/T-0-N/FestPOS › Releases) sind mit dem **Projekt-Schlüssel** signiert; dessen
öffentlicher Teil `deploy/festpos-update-projekt.pub` liegt im Image (und kommt mit `setup.sh`). Sein Fingerabdruck:
`SHA256:WzsQW7BNNsWihuJ4Nk9pj9MSYCDjf/UZ0ago7+zHdUs` – zeigt `ssh-keygen -lf deploy/festpos-update-projekt.pub` oder `tools/image_pruefen.py`
etwas anderes, nicht verwenden. Eigene Versionen
signiert man mit einem **eigenen Schlüssel** (`festpos-update.pub`, bei der Ersteinrichtung oder von Hand). Die Pi
spielen nur gültig signierte, **neuere** Versionen ein. Ein Schlüssel kommt nur mit dem Image, von Hand, bei der
Ersteinrichtung oder mit einer vom Pi geschriebenen Karte auf die Boot-Partition – nie über die Verwaltung (auch nicht
mit «Schlüssel aus der Sicherung übernehmen»): ein gestohlenes Admin-Passwort genügt nicht für eigenen Code auf den Pi.
- **Verwaltung › Update:** beide Dateien hochladen → Prüfung → „Auf alle Pi verteilen“. Jeder Pi kommt einzeln
  dran, der druckende zuletzt, nur wenn alle anderen erreichbar sind; jeder holt das Paket beim anderen Pi
  (mit `CLUSTER_SECRET`). Fehler: dieser Pi schaltet selbst zurück (`update.sh`), der Rest wartet.
  „Alle Pi zurück“ wechselt zur Sicherung `/opt/festpos.alt`.
- **Nachziehen:** Ein Pi, der fehlte (aus, neue SD-Karte), holt die Version selbst, sobald er wieder da ist.
- **USB-Stick:** `festpos.zip` + `festpos.zip.sig` auf einen Stick, an einen Pi stecken – wird nur lesend
  eingebunden, geprüft und wie oben verteilt. Alternativ `sudo festpos-update --ordner ~` nach `scp`.
- **Aus dem Internet (GitHub):** Verwaltung › Update › „Aus dem Internet“ (Verbindung und Schalter unter Verwaltung ›
  Internet) holt `festpos.zip` + `festpos.zip.sig`
  aus dem neusten Release (ohne Testversionen) von `T-0-N/FestPOS` (vorbelegt) oder einem eigenen Repo (privat:
  Token mit Leserecht). Der Pi der
  Verwaltung ist nur dafür kurz online – über einen Router im FestPOS-Netz (Gateway + DNS), sein WLAN oder einen
  USB-Netzwerkadapter (DHCP) – und danach wieder offline (spätestens nach 30 Minuten per Zeitgeber). Geprüft und
  verteilt wird wie beim Hochladen; ohne gültige Signatur geschieht nichts. Der Funk des WLAN ist aus (bei jedem
  Start) und nur während des Updates an.
- Die App installiert nichts selbst: Sie gibt einen Auftrag an den root-Helfer `festpos-update`, der das Paket
  in seinen eigenen Ordner kopiert, die Signatur selbst prüft und das `update.sh` aus dem Paket ausführt.

## Statusanzeige (static/status.html)

Am Pi-Bildschirm ohne Anmeldung, sonst aus der Verwaltung. Ansichten für 3,5"-Display, Pi-Bildschirm/TV, Tablet
(hoch/quer) und PC – automatisch erkannt, übersteuerbar mit `?ansicht=klein|pi|tablet|pc|auto`. Drucker,
Bestellungen mit Druckstatus (eine Bestellung antippen: gleich ihre Details, «‹ Alle Bestellungen» bzw. die Überschrift:
alle seit dem Tagesabschluss; einzeilig, wo Platz ist, und so viele, wie ganz hineinpassen – breit quer stehen die
Drucker als Reihe über den Bestellungen), Handhelds (Akku, Name aus der App, orange bei Kiosk-Modus aus), Netzwerk (nur Geräte im
Einsatz), **Server** (eine Zeile pro Pi: druckt, Sicherung; Temperatur und Speicher nur, wenn warm bzw. knapp; ein Dienst, der
nicht läuft, steht beim Pi), **Internet** (mit «Dauerhaft verbunden»: Weg, erreichbar, Tunnel; rot nur, wenn Karte/TWINT
oder QR-Bestellung es brauchen, nie doppelt mit dem Router), Gesamtlampe,
**Empfang des Mobilfunk-Routers** in Balken (antippen: RSRP, SINR, Anbieter, Band, SIM, Datenmenge, Verlauf der letzten
30 Minuten – zum Ausrichten der Antenne; gelb bei schwachem Empfang, rot ohne Verbindung).
Handheld oder Pi antippen: Details (Temperatur, Android-/OS-Version, Speicher …); ab Festleitung mit Knöpfen für
Seite neu laden, Neustart, Ausschalten und Kiosk-Modus aus/ein. Handhelds im Testmodus tragen die Marke TEST; **Testmodus beenden** (pro
Handheld, ab zwei Handhelds auch «Alle aus dem Testmodus») geht ab Festleitung und am Bildschirm des Pi ohne Anmeldung. Bestell-Handhelds mit Gerätezertifikat sehen sie ohne Anmeldung; unten
Links zur Bestell-App und Verwaltung (nie am Bildschirm des Pi).

**Einfache Statusanzeige** (`/status-einfach`, `app/status_simple.py`) für alte Browser wie Safari 9 (iPad mini,
iOS 9.3.5): der Server baut die Seite fertig als HTML aus denselben Daten wie `/api/status` (Gesamtlampe, Drucker,
Bestellungen, Handhelds, Netzwerk, Server), schlichtes CSS (`static/status-einfach.css`: kein Grid, `gap`, `min()`,
`color-mix()`). Ein kleines Skript in ES5 (`static/status-einfach.js`: XMLHttpRequest, kein `fetch`, keine Promises)
holt alle 10 s nur den Inhalt (`/status-einfach?teil=1`, Version in `X-FestPOS-Version`) und tauscht ihn aus – ohne
Neuladen, also ohne weisses Aufblitzen. Nach zwei Fehlschlägen erscheint «Keine Verbindung zum Server» und der Inhalt
wird abgedunkelt; versucht wird immer weiter. Bei neuer Version (Update) oder abgelaufener Anmeldung (401) lädt die
Seite ganz neu. Ohne JavaScript lädt sie wie bisher alle 10 s neu (`<noscript><meta http-equiv="refresh">`).
Gleicher Zugang wie `/api/status` (Anmeldung mit Basic Auth genügt, Rolle Anzeige). Nur anschauen.

## Übersetzung (i18n)

Alle Texte für Menschen stehen in **`app/i18n/<sprache>.json`** – derselbe Katalog für Server (Fehlermeldungen,
Bons, PDF) und Browser (`static/i18n.js`). Mitgeliefert: Deutsch (`de`, Ausgangssprache), Englisch (`en`),
Französisch (`fr`), Italienisch (`it`), Rumantsch Vallader (`rm-vallader`, BCP-47-Variante; `rm` und `rm-CH`
finden sie auch). Die Übersetzungen sind maschinell – vor dem Einsatz von Muttersprachigen gegenlesen lassen.
- Schlüssel flach, mindestens drei Teile: `bereich.thema.text` (Bereiche `app`, `admin`, `status`, `bon`, `err`,
  `srv`, `common`, `ledger`). Platzhalter `{name}`, Mehrzahl über CLDR-Kategorien `{"one": …, "other": …}` und `count`.
- Im Code: Python `t("err.order.empty")`, JavaScript `t("app.order.send")` bzw. `th(…)` in HTML (escaped die
  Platzhalter), feste HTML-Texte mit `data-i18n="…"`. Programmlogik hängt nie an Texten: Druckerfehler und
  Zustände haben Codes (`error_code`, `reason_code`), übersetzt wird erst bei der Anzeige.
- Sprache: pro Handheld/Browser wählbar, Vorgabe in der Verwaltung (`language`), Bons pro Drucker (`printers.language`);
  Anfragen schicken `X-Festpos-Lang`. Fehlende Texte einer Sprache: Deutsch. Datum/Zeit über `Intl`;
  Beträge bleiben in Schweizer Schreibweise (CHF).
- Prüfen: `tools/i18n_check.py` (fehlende, unbenutzte Schlüssel, Platzhalter, HTML-Tags, Mehrzahl, Bon-Texte im
  Zeichensatz PC858). Die Tests prüfen mit einer **Pseudo-Sprache** (`⟦Táxt⟧`) auf allen Seiten, Bons und
  Meldungen, dass kein Text fest im Code steht, und jede mitgelieferte Sprache im Browser (360 px breit: nichts
  abgeschnitten, Umschalter einzeilig) sowie auf Bons mit 32, 42 und 48 Zeichen.
- In Sätzen stehen Tisch/Platz klein (`app.word.table.one` = «table»: «Choisir d’abord la table»); Überschriften
  machen den ersten Buchstaben gross. Artikel gehören in den Satz, nicht in den Platzhalter.

## Architektur

```
 XCover 7 (Chrome/PWA) ── WLAN ── EAP225 ── TL-SG108PE ──┬── Pi A ─┐
   https://192.168.55.10 (VIP)                            ├── Pi B ─┼─ Raft (rqlite): jede Bestellung
                                                          ├── Pi C ─┘   liegt auf ≥2 Pis, bevor OK kommt
                                                          ├── TM-T20III Getränkeausgabe (:9100)
                                                          └── TM-T20III Küche (:9100)

 Jeder Pi:  festpos-node (Rolle aus node.conf) → rqlited → FastAPI (:443, TLS) + PrintSpooler
            keepalived hängt die VIP an den Raft-Leader; nur dort druckt der Spooler. Wer keinen Leader
            sieht (abgeschnitten), gibt die VIP ab.
```

**Bedienbar bleiben (`app/leitung.py`, `deploy/festpos-leitwache.py`):** keepalived prüft nur, ob ein Pi Leader ist –
nicht, ob er die Handhelds annehmen kann. Darum melden sich die Pi gegenseitig alle 10 s ihren Zustand (in
`/api/internal/node`, nur im Arbeitsspeicher, nie in die Datenbank): Gerätezertifikate an, Geräte-CA vorhanden,
Abdrücke von Geräte-CA und Server-Zertifikat.
- **Leader ohne Geräte-CA oder mit anderen Zertifikaten** als die beiden übrigen Pi: Er gibt die Leitung (und damit
  Drucken und VIP) nach zwei Durchläufen (etwa 20 s) selbst an einen Pi ab, der sich bedienbar gemeldet hat – höchstens
  einmal in 2 Minuten, nie, wenn alle Pi betroffen sind. Sind nur zwei Pi erreichbar und unterschiedlich, gibt es nur
  einen Hinweis. Ein Pi ohne Zustandsbericht (ältere Version) wird weder beschuldigt noch als Ziel gewählt; Ziel ist nur
  ein Pi, den auch rqlite als erreichbar meldet. Die Abgabe wartet auf die Bestätigung von rqlite (`POST
  /leader?wait&redirect`); scheitert sie, steht «Leitung abgeben gescheitert» im Protokoll, und beim nächsten Versuch
  kommt ein anderer Pi dran.
- **App auf dem Leader antwortet nicht** (hängt, stürzt immer wieder ab): rqlite bliebe Leader, gedruckt würde nichts.
  `festpos-leitwache` (eigener Dienst, nur im Cluster) gibt dann nach 60 s die Leitung über das lokale rqlite ab – nur
  an einen Pi, dessen App antwortet (`https://<Pi>:8443/api/health`), sonst bleibt sie – und hinterlässt eine Notiz,
  die die App ins Protokoll schreibt. Ein anderer Pi kann das nicht: rqlite hört nur auf
  127.0.0.1, und `POST /leader` wirkt nur am Leader. `festpos.service` gibt das Neustarten nie auf
  (`StartLimitIntervalSec=0`).
- **Drucker nur von einem anderen Pi erreichbar:** nur ein Hinweis (Übersicht, Statusanzeige: «Pi A erreicht ihn
  nicht, Pi B schon»), kein automatischer Wechsel – meist liegt es am Drucker selbst, und Abfragen anderer Pi an Port
  9100 stören das Drucken (die anderen Pi pingen nur). Von Hand: Geräte & Netz › Pi › Pi mit der Leitung ›
  **Leitung an anderen Pi abgeben** (mit Bestätigung, im Protokoll; nur, wenn die Verwaltung über diesen Pi bzw. die
  VIP läuft).

**Drucker-Netz (optional):** Die Drucker hängen in einem eigenen VLAN (z.B. 56, Netz 192.168.56.x), das nur die Pi
erreichen – aus dem WLAN kommt niemand an Port 9100. Eingestellt unter Verwaltung › Geräte & Netz › Drucker (nur Admin), gespeichert in
der Datenbank; jeder Pi schreibt es nach `/var/lib/festpos/druckernetz/` (`app/printer_net.py`), und
`festpos-druckernetz` (root) legt die VLAN-Schnittstelle über NetworkManager an (`eth0.56`, Adresse
`<Netz>.<letzte Stelle der Pi-IP>`). Weitergeleitet wird zwischen den Netzen nichts; die Firewall lässt aus dem
Drucker-Netz nur Antworten herein. Am Switch: Pi-Ports im VLAN mit Tag, Drucker-Ports ohne Tag (PVID).

**Garantien**
- **Keine verlorene Bestellung:** Bestellung + Druckjobs werden in einem atomaren Raft-Commit
  gespeichert (Mehrheit 2 von 3), bevor das Handheld „OK“ bekommt.
- **Kein doppelter Bon:** Ein Job wird per Compare-and-Set reserviert (`pending → printing`),
  ebenfalls als Raft-Commit. Ein Knoten ohne Mehrheit kann gar nicht drucken. Jobs, die bei
  einem Ausfall genau „im Druck“ waren, werden `uncertain` statt blind wiederholt – ebenso Bons, deren
  Verbindung mitten im Senden abriss (vorher abgewiesene Verbindungen werden weiter automatisch wiederholt).
- **Kein doppelter Bon bei Funkloch:** Das Handheld sendet eine `client_uuid`; Wiederholungen
  werden erkannt. Kommt dieselbe `client_uuid` mit anderem Inhalt, wird sie abgelehnt (Prüfwert `request_hash`).
- **Geprüft wird beim Schreiben:** Restmenge, Überzahlung (Tisch und Teilzahlungen), Storno und Abschluss stehen als
  Bedingung im Schreibbefehl selbst – zwei Handhelds zugleich oder ein Abschluss dazwischen lassen nichts Falsches
  zurück.
- **Kein doppelter Schreibzugriff:** Geht die Antwort von rqlite auf einen Schreibbefehl verloren, wiederholt
  FestPOS ihn nicht selbst (er kann schon ausgeführt sein), sondern meldet «unklar»; nochmals gesendet wird nur mit
  demselben Schlüssel. Ebenso, wenn rqlite auf einen Schreibbefehl mit 5xx oder einem Cluster-Fehler antwortet
  (z.B. Leader beim Bestätigen verloren): HTTP 503 mit `unclear: true` und eigenem Text («unklar, ob gespeichert»).
  Nach kurzer Ruhe bekommt ein Schreibbefehl eine neue Verbindung.
- **SD-Karten schonen:** Jeder Schreibzugriff geht über Raft auf die Karten **aller** Pi. Im Leerlauf schreibt
  FestPOS darum nichts regelmässig: Pi-Infos nur bei einer Änderung (Version, Dienste, Sicherung), Druckerstand und
  Temperatur holen sich die Pi direkt beim anderen (`/api/internal/node`); die Aufräumrunde des Spoolers liest
  zuerst. Messen ohne Pi: `python3 tools/schreibzugriffe.py` (zählt die Raft-Einträge in einem echten 3er-Cluster).

**Gemessen im Test (3 echte rqlite-Knoten, Leader hart beendet mitten im Drucken, 5 Läufe):**
Failover 0,8–1,5 s · 0 doppelte Bons · Bestellen läuft nach dem Ausfall weiter ·
Knoten mit **leerer** Karte ist nach < 1 s wieder synchron.

## Betriebsarten

| | Einzelbetrieb (`CLUSTER_SIZE=1`) | Cluster (`CLUSTER_SIZE=3`) |
|---|---|---|
| Hardware | 1 Pi | 3 Pis |
| Adresse .10 | fest auf Pi A | wandert per keepalived zum Leader |
| SD-Karte defekt | Ersatzkarte (Geräte & Netz › Pi › SD-Karte schreiben, oder Raspberry Pi OS + `setup.sh`) + Sicherung einspielen (bringt Schlüssel mit) | Ersatzkarte von einem anderen Pi schreiben lassen (oder Kartenpaket), synchronisiert sich selbst |
| Wechsel | Geräte & Netz › Pi › Auf 3 Pi erweitern: Karten B und C am Pi schreiben (oder Kartenpaket), Pi A umstellen, B und C einstecken – Daten bleiben | – |

## Störfälle

| Ausfall | Verhalten |
|---|---|
| 1 Pi / 1 SD-Karte | Betrieb läuft weiter. Karte tauschen, Pi holt sich die Daten selbst. |
| Alles aus | Weiter auf Papier, danach nachbuchen: `docs/notfallblatt.html` drucken und aufhängen (eine Seite A4). |
| 2 Pis | Schreiben gesperrt (Schutz vor Split-Brain). Notfall: `festpos-notfall einzelbetrieb`. |
| Handheld ohne WLAN | Bestellen und Kassieren geht weiter, Versand automatisch bei Wiederverbindung. |
| Drucker aus / Papier | Bons warten, Reihenfolge bleibt; andere Drucker laufen weiter. |
| Drucker defekt | Schlange auf anderen Drucker umleiten (Bon wird für dessen Papierbreite neu gerendert). |
| SD-Karte defekt (1 Pi) | Ersatzkarte + neuste Sicherung vom USB-Stick (alle 15 min automatisch, verschlüsselt, Ordner `festpos-sicherung`) mit dem ausgedruckten Sicherungs-Passwort; danach Prüfliste. Siehe `docs/backup-restore.md`. |
| Uhrzeit falsch | Nach der Anmeldung fragt die Verwaltung (Festleitung, Admin) nach: «Zeit stimmt» oder «Uhrzeit dieses Geräts übernehmen» stellt alle Pi (und ihr RTC). Die Handhelds stellen den Pi nicht. Details: `deploy/ANLEITUNG.md`, «Uhrzeit». |

## Projektstruktur

```
app/
  schema.sql        Datenmodell (SQLite = rqlite, keine nicht-deterministischen Defaults)
  store.py          Datenbank-Layer: SQLiteStore (Einzelbetrieb/Tests) | RqliteStore (Cluster)
  escpos.py         ESC/POS-Builder, Raw-TCP-Versand, Statusabfrage (DLE EOT); schweigt ein Drucker, der früher
                    geantwortet hat (printers.status_seen), wird nicht blind gesendet
  print_service.py  Bon-Layouts (Zeilenabstand, Luft nach jeder Position, Optionen fett), Einzelbon-Logik,
                    cluster-sicherer Spooler, Nachdruck/Umleiten
  orders.py         Bestellung anlegen (ein atomarer Batch, idempotent, mit Prüfsumme und MWST-Satz)
  ledger_base.py    Kassenbuch-Grundlagen: Prüfsummen (HMAC), MWST-Sätze und -Rechnung, Protokoll, Rollen der Handhelds
                    (die Prüfsummen schützen vor Änderungen an der Datenbank, nicht vor dem Admin: er kann
                    CLUSTER_SECRET über eine Sicherung oder das Kartenpaket erhalten)
  stock.py          Ausverkauft und Restmenge: Prüfung beim Bestellen, Stand für Handhelds und Statusanzeige
  pools.py          Gemeinsamer Vorrat (Fass), Vorschau «reicht bis», «Ware noch da» beim Storno
  ledger.py         Kassenbuch: Zahlart, Teilzahlungen, Storno (Gegenbuchung, Storno-Bon), Tagesabschluss
                    (Kassensturz, Kette), Protokoll, MWST-Verwaltung
  ledger_calc.py    Kassenbuch ohne Datenbank: Auswertung eines Zeitraums (summarize), Kassensturz, CSV
  ledger_pdf.py     PDF eines Tagesabschlusses
  tips.py           Trinkgeld: pro Bestellung (bar/Karte/TWINT, Zahlart der Bestellung) und im Payrexx-Betrag;
                    Auswertung für den Tagesabschluss (pro Zahlart, pro Handheld), kein Umsatz
  csv_import.py     Preisliste CSV Import (Vorschau → Übernehmen) / Export, Bestell-Export
  backup.py         Sicherung (.festpos): verschlüsselt mit allem drin, Sicherungs-Passwort, automatische Sicherung
                    auf USB-Stick (Status, Hinweise); auch von den root-Helfern benutzt
  restore_check.py  Prüfliste nach dem Einspielen einer Sicherung (Zertifikate, Drucker, Handhelds, Zeit, Zugangsdaten …)
  cards.py          Kartenpaket für weitere Pi, Pi A auf 3 Pi umstellen, SD-Karte schreiben, Aufträge an
                    festpos-wiederherstellen
  kartenboot.py     Boot-Dateien einer Karte für Pi x (festpos.conf, node.conf, festpos-tls) – Kartenpaket und Karte
  timesync.py       Uhrzeit: Zeitstand pro Pi (RTC, chrony, gestellt), Bestätigung und Fristen, auf alle Knoten verteilen
  time_admin.py     Uhrzeit in der Verwaltung und zwischen den Pi; Zeitserver per USB (Ergebnisse von festpos-handy-usb)
  core.py           Konfiguration, Laufzeit-Objekte, Admin-Anmeldung (Sitzungs-Token), Sperre gegen Raten,
                    Schranke vor dem Lesen von Anfragen (Anmeldung, Grösse)
  auth.py           Rollen (Anzeige < Festleitung < Admin), Regeln Pfad → Mindestrolle, Passwort-Hash (scrypt)
  users.py          Benutzerverwaltung (Admin) und eigenes Passwort
  system.py         Infos pro Pi, Neu starten / Herunterfahren (einzeln oder alle, auf Wunsch mit Handhelds)
  devices.py        Gerätezertifikate der Handhelds: prüfen, sperren, erneuern, ausstellen
  device_ids.py     Geräte-ID statt Name (Zertifikats-Kette, Handhelds), eindeutige Gerätenamen, Migration
  display.py        Bildschirm am Pi (Einstellungen, Abgleich mit festpos-display)
  funktionen.py     Gerätefunktionen pro Handheld: Bestellen am Tisch/an der Theke/nicht, Ticketkasse,
                    Ticketkontrolle, Gästeanzeige, Mitteilungen senden – eine Stelle, alte Einstellungen gelten weiter
  fully.py          Fully Kiosk: Zertifikat pro Handheld, Abfrage und Befehle nur per HTTPS mit genau diesem Zertifikat;
                    CA und Gerätezertifikat darüber einrichten
  fully_apk.py      Fully-APK: Version aus der APK, Kopie auf alle Pi, auf die Handhelds verteilen und nachliefern,
                    Fully-Version pro Handheld
  apk_sig.py        Signaturzertifikate einer APK (v2/v3-Signaturblock): Fully nur vom Herausgeber, «FestPOS Tap»
                    nur mit dem bekannten Zertifikat
  uplink.py         Mobilfunk-Router: Treiber pro Modell (heute MikroTik RouterOS 7, REST), einheitliche Werte,
                    Bewertung in Balken, Verlauf; nur HTTPS mit übernommenem Zertifikat, nur lesen
  uplink_admin.py   Verwaltung › Mobilfunk-Router: einrichten, prüfen, Zertifikat übernehmen
  dhcp.py           DHCP für die Handhelds: feste Zuteilungen (MAC -> IP) für dnsmasq, MAC aus der ARP-Tabelle
  mac_change.py     Neue MAC bei bekanntem Zertifikat: feste IP umschreiben, Alarm bei zwei Geräten
  rawhttp.py        kleiner HTTPS-Baustein für Fully und Router (Fingerabdruck statt Zertifizierungsstelle)
  release.py        Update-Pakete: Signatur (OpenSSH «SSHSIG», Ed25519, auch mehrere in einer .sig), Versionen, ZIP
                    sicher prüfen/entpacken; zurückgezogene Schlüssel (festpos-update-zurueckgezogen.txt)
  update.py         Verwaltung › Update, Plan im Cluster (wer ist dran, Sperre, Mehrheit), Nachziehen, USB-Stick
  update_net.py     Update aus dem Internet: GitHub-Release suchen/herunterladen, Internet kurz ein (festpos-update);
                    «dauerhaft verbunden»: Verbindung nach einem Neustart übernehmen, Prüfung DNS + HTTPS mit Grund,
                    neu verbinden erst nach 3 Fehlversuchen mit wachsender Pause – sofort, wenn der Pi, über den
                    es geht, nicht mehr antwortet oder kein Internet mehr meldet
  status.py         Statusanzeige (ein Aufruf mit allem)
  status_simple.py  Einfache Statusanzeige als fertiges HTML für alte Browser (/status-einfach, iOS 9; ?teil=1 nur Inhalt)
  ledger.py         Korrekturen früherer Tage (Tabelle corrections): Rückerstattung einer schon abgeschlossenen
                    Bestellung bucht der nächste Abschluss; offene Kartenzahlung sperrt den Abschluss; spät
                    bestätigte Kartenzahlung – extern bezahlt = zu viel, bar = Verwaltung entscheidet (zurück/nachbuchen)
  receipts.py       Quittung für den Gast: Nummer, festgehaltener Inhalt mit Prüfsumme, Kopien, Einzeln pro Person
                    (Prüfsumme Version 2, ganzer gedruckter Inhalt inkl. Empfänger, Zahlart, MWST-Nummer)
  cluster.py        Kurzauskunft über den Raft-Cluster für die anderen Pi
  version.py        liest die Versionsnummer aus der Datei VERSION
  i18n.py + i18n/   Übersetzungen: t(), Sprachwahl pro Anfrage, Standardsprache; i18n/de.json = alle Texte,
                    en/fr/it/rm-vallader.json = Übersetzungen
  catalog.py        Verwaltung › Preisliste: Kategorien, Produkte, Bilder, Logo, Import/Export (CSV, Bilder-ZIP)
  printers.py       Verwaltung › Drucker und Druckaufträge (prüfen, umleiten, nachdrucken, erledigen)
  printer_net.py    Drucker-Netz: Drucker im eigenen VLAN (Einstellung, Datei für festpos-druckernetz, Stand pro Pi)
  tables.py         Verwaltung › Tische und Tischkarten (QR auf dem Bondrucker oder als PDF)
  tabs.py           Offene Tische: Tisch pro Tischnummer, Zahlungen auf dem Server, Rechte, Übergeben, Wechseln, «nicht bezahlt»;
                    Tagesabschluss gesperrt, solange einer offen ist (Zahlart nach den Zahlungen aufgeteilt)
  bon_design.py     Bons & Quittung: Bon-Baukasten (Bausteine, Schema, Vorlagen, alte Form übernehmen), Bon-Logo,
                    Bilder, Vorschau, Probedruck (/api/admin/bon-design)
  bon_preview.py    Vorschau: ESC/POS-Bytes wie ein TM-T20III als PNG zeichnen (Schrift A, Grösse, Raster, QR)
  plan.py           Tischplan: Bereiche mit Grundriss (Bild in images), Lage/Grösse/Drehung/Form der Tische, Beschriftungen;
                    eigene Pläne fürs Ticketing (Bereich «ticket» mit Plätzen); plan_for_phone für /api/bootstrap
  tickets.py        Ticketing: Vorstellungen, Ticketarten, Reservationen (Import CSV/Excel), Verkauf mit Anzahl
                    pro ermässigter Art, Ticket-Bon mit QR, Einlass-Prüfung, Storno, Saisonabschluss
  freibillette.py   Freibillette: ausgeben, sperren, Gestaltung aus Bausteinen (mm), PDF mit reportlab
                    (A6, 4 × A6 auf A4, Etiketten), Prüfen am Einlass (ein Scan für alle Eintritte), Zähler fürs Einlass
  settings_admin.py Einstellungen der Verwaltung (PIN und Test-PIN nur als Hash, Protokolleintrag)
  staff.py          Persönliche Anmeldung am Handheld: Personal (Name, Kürzel, Rolle, PIN als scrypt), Ausweis pro
                    Anfrage (X-Festpos-Staff, ContextVar), «Neu hier?» mit Freigabe, Abrechnung pro Person
  maintenance.py    Verwaltung › Wartung: Sicherung (herunterladen, einspielen: gleiches System / neuer Pi),
                    Sicherungs-Passwort, Bestellungen zurücksetzen, Übungen löschen
  main.py           FastAPI: Start, Middleware, Kellner-API (Bootstrap, Bestellungen), Anmeldung, Health für keepalived
  leitung.py        Leader ohne Geräte-CA o. ä. gibt die Leitung ab; Zustand der Pi, Hinweise, Knopf «Leitung abgeben»
  setup_mode.py     Ersteinrichtung im Browser (nur ohne festpos.conf, festpos-einrichtung.service, https 443
                    mit vorläufigem Zertifikat über setup_serve.py, Port 80 leitet um):
                    Einrichtungscode, neu / Sicherung / Kartenpaket, schreibt über festpos-wiederherstellen;
                    ca.key nur verschlüsselt (Download oder USB-Stick am Pi)
  zertifikate.py    Server-CA (mit Namensbeschränkung), Geräte-CA und Server-Zertifikat wie make-certs.sh;
                    privaten Schlüssel mit Passwort verschlüsseln (PKCS#8, PBES2, 600 000 Runden)
  usbstick.py       USB-Stick finden und kurz einbinden (root-Helfer, z.B. ca.key auf den Stick)
  emergency.py      Notfall-Passwort als Prüfwert (festpos.conf ADMIN_PASSWORD_HASH, Salz aus CLUSTER_SECRET),
                    Umwandeln beim Start (festpos-node), Mindestlänge 16, nur aus dem FestPOS-Netz
  saison.py         Saison abschliessen: verschlüsseltes Archiv (Abschlüsse, Quittungen, PDF), bestätigen (USB-Stick
                    oder wieder hochladen), danach Quittungen samt Gastdaten löschen
  geheim.py         Daten verschlüsselt: geheime Werte aus festpos.conf («im-container») und Schlüssel im Container,
                    Wiederherstellungs-Schlüssel (Format), gemeinsam für festpos-krypt, festpos-node und Kartenpaket
  krypt.py          Daten verschlüsselt in der Verwaltung: Stand pro Pi, Umstellen, Schlüssel sichern (an den eigenen
                    Helfer oder den betroffenen Pi über /api/internal/krypt)
  umzug.py          Netz umziehen im Betrieb: Plan und Prüfung, neue CA, Ablauf pro Pi (Monitor), Adressen in der
                    Datenbank umrechnen und zurück, Bestätigen nur über die neue Adresse, Handhelds über Fully
  netz.py           FestPOS-Netz: Prüfung und Vorschläge bei der Ersteinrichtung, Beispieladressen für die Verwaltung
  ausgehend.py      Firewall ins Internet: erlaubte Ziele (eine Liste) und nft-Regeln pro Modus (root und App)
  firewall.py       Modus der Firewall in der Verwaltung, Wunsch an festpos-firewall, Stand pro Pi
  ereignisse.py     Sicherheitsereignisse sammeln (root-Teil: Journal, Neustart, Prüfsummen der Boot-Partition)
  sicherheit.py     Sicherheitsereignisse ins Protokoll (alle 10 s), Anmeldesperre, Übersicht bis «Gesehen»
  totp.py           Codes der Authenticator-App (TOTP, RFC 6238) und Wiederherstellungs-Codes
  twofa.py          Zweiter Faktor der Verwaltung (Einrichten, Anmeldung in zwei Schritten, Pflicht pro Rolle) und
                    kritische Aktionen bestätigen (Passwort und Code, 5 Minuten, im Token)
  secretbox.py      Geheimnisse der Einstellungen verschlüsselt (AES-GCM, Schlüssel pro Zweck aus CLUSTER_SECRET);
                    Store.setting entschlüsselt selbst, Klartext älterer Versionen wird umgeschrieben, sobald alle Pi
                    die neue Version haben
  gast.py           QR-Bestellung am Tisch: signierte Tische, Speisekarte, Zahlung bei Payrexx, Bestellung erst
                    nach Bestätigung, automatische Rückerstattung, Storno erstattet zurück, Verwaltung, QR-PDF;
                    Rückerstattungen als Aufträge (gast_refunds): im Batch des Stornos, Timeout = «unklar»,
                    nie von selbst wiederholt; nie auf den offenen Tisch, Preise wie bezahlt, Abbruch
                    erst nach Antwort von Payrexx, bezahlt nach Abbruch = zurück
  gast_proxy.py     Gästedienst hinter dem Cloudflare Tunnel (eigener Benutzer, Sandbox): Gästeseite und nur die
                    Gäste-Anfragen an FestPOS, Bremse, Sicherheits-Header
  web.py            Webseite & Rechtliches zur QR-Bestellung: Startseite ohne QR-Code, Impressum, AGB, Datenschutz,
                    Rückerstattung (Text oder Verweis), eigenes CSS (streng geprüft, nur diese Seiten), ZIP für Cloudflare Pages
  tunnel.py         Cloudflare Tunnel aus der Verwaltung: Token verschlüsselt für alle Pi, jeder Pi richtet ihn über
                    festpos-update ein (Auftrag «tunnel»); tunnel_token.py prüft den Token (auch für den Helfer)
  payrexx_api.py    Payrexx-REST-API (Gateway, Stand, Rückerstattung), Schlüssel verschlüsselt
  payrexx.py        Karte/TWINT mit NFC über Payrexx: Zahlung mit Einmal-Schlüssel, Startadresse für «FestPOS Tap»,
                    Ergebnis der Payrexx-App prüfen (Schlüssel, Betrag, Bezug), von Hand bestätigen, Übung simuliert,
                    APK «FestPOS Tap» über Fully verteilen; Tagesabschluss mit eigener Zeile;
                    Bestätigen/Abbrechen nur startendes Handy, Tischberechtigte, Festleitung; Bestätigung und
                    Tischzahlung in einem Batch, nie mehr als offen; eine offene Zahlung pro Bestellung/Tisch und Teil
  serve.py          Server: zwei HTTPS-Ports in einem Prozess (der Druck-Spooler läuft so nur einmal)
  certs.py          Gerätezertifikate der Handhelds (Client-Zertifikate, mTLS)
  passkey.py        Passkeys (WebAuthn) für die Verwaltung statt des Codes aus der Authenticator-App
  gateway.py        Gateway, DNS und Zeitserver für Pi und Handhelds (Geräte & Netz › Netz & Internet)
  monitor.py        Überwachung für die Statusanzeige: Handhelds online, Netzwerkgeräte (Switch, Access Point)
  kds.py            Küchen- und Bar-Monitor: offene Bestellungen einer Station, «Fertig» antippen
  kunde.py          Gästeanzeige: zweiter Bildschirm für den Gast (Bestellung, Betrag, Rückgeld)
  messages.py       Mitteilungen der Festleitung an die Handhelds
  mitnehmen.py      Mitnehmen mit Abholnummer (Kasse & App › Kasse › Mitnehmen)
  options.py        Produkt-Optionen («2 Zucker», «ohne Zwiebeln», Freitext)
  menus.py          Menüs aus Bestandteilen (optional)
  pricing.py        Zeitpreise und Happy Hour pro Produkt oder Kategorie
  produktinfo.py    Allergene und Altersgrenze pro Produkt
  pdf_font.py       Schrift aller PDFs: DejaVu Sans (sonst Vera) statt der eingebauten Helvetica, damit «č», «ł», «ő»
                    erscheinen; die QR-Rechnung bleibt bei der Helvetica und schreibt solche Zeichen um
  ean.py            Strichcode pro Produkt (EAN-13, EAN-8, UPC-A, GTIN-14)
  depot.py          Depot (optional): Becher, Teller … mit Rückgabe und Verrechnung
  vouchers.py       Gutscheine (optional): Wert- und Produktgutscheine
  selfuse.py        Eigenverbrauch der Helfer (optional): Bons ohne Umsatz
  test_mode.py      Testmodus (Üben) der Bestell-App: wer übt, Beenden von aussen, Protokoll
  rechnung.py       Zahlart «auf Rechnung» mit QR-Rechnung, Zahlungseingang (camt.054)
  abrechnung.py     Abrechnung von Karte und TWINT einlesen und mit der Kasse vergleichen
  mwst.py           Hilfe für die MWST-Abrechnung einer Periode aus den Tagesabschlüssen
  accounting.py     Buchungsjournal der Tagesabschlüsse für die Vereinsbuchhaltung (Banana, ClubDesk, Excel)
  analysis.py       Auswertung über die Saison: pro Festtag und Stunde, Renner und Ladenhüter, Vorjahr
  anomalies.py      Auffälligkeiten beim Bargeld im Tagesabschluss (Hinweise, kein Verdacht gegen Personen)
  pruefung.py       Paket für die Steuerprüfung: alle Aufzeichnungen eines Zeitraums in offenem Format
  verfahren.py      Verfahrensdokumentation der Anlage als PDF-Vorlage
  pruefliste.py     Prüfliste für den Betreiber vor und während dem Einsatz
  betreiber.py      Hinweis zur Verantwortung des Betreibers
  einstieg.py       Einstieg für neue Veranstalter: Preislisten-Vorlagen, Karte «Erster Anlass»
  preislisten/      Vorlagen der Preisliste (Festwirtschaft, Bar, Kuchenstand, Hofladen)
  uebergabe.py      Übergabe der Anlage an einen anderen Veranstalter (Verleih)
  saison_inhalt.py  Aufbau eines Saison-Archivs prüfen, ohne FastAPI (auch für tools/archiv.py am PC)
  qr.py             QR-Codes: SVG (Gerätekopplung) und PDF-Tischkarten
VERSION             die einzige Stelle mit der Versionsnummer (Server, app.js und sw.js lesen sie)
requirements.in     direkte Abhängigkeiten; requirements.txt = alle mit exakter Version und Prüfsumme
requirements-dev.txt  Test-Werkzeuge (feste Versionen); requirements-dev-linux.txt = dieselben mit Prüfsummen (Linux, CI)
deploy/
  ANLEITUNG.md      Schritt für Schritt: Zertifikat, Master-Karte, Klonen, Betrieb
  setup.sh          frisches Raspberry Pi OS Lite 64-bit → FestPOS (ohne festpos.conf: Ersteinrichtung im Browser);
                    im Image-Bau mit FESTPOS_CHROOT=1
  pi-gen/           fertiges Image: config, stage-festpos (ruft setup.sh im chroot), clean-image.sh
                    (karte-ohne.txt), build.sh (lokal und CI: .github/workflows/image.yml), os_list.py (Imager-Liste)
  update.sh         neue Version ohne Internet, mit Probelauf und automatischem Rückfall (--zurueck); liegt
                    auch in /opt/festpos/deploy (Zurück ohne Projektordner)
  install-lib.sh    gemeinsame Schritte von setup.sh und update.sh
  rqlite.env        rqlite für den Pi: Version und Prüfsumme (Python-Pakete und rqlite holt tools/pakete.py
                    beim Bauen ins Update-Paket und Image, nicht im Git)
  festpos-node.sh   bei jedem Boot: Rolle a/b/c anwenden (IP, keepalived, chrony, Firewall); ohne festpos.conf:
                    Ersteinrichtung (Einrichtungscode, DHCP + 192.168.55.10, notfalls eigener DHCP, festpos.local)
  festpos-rqlited   startet die Datenbank: Daten da -> normal, leer -> gründen (nur Einzelbetrieb) oder beitreten
  festpos-notfall   status | einzelbetrieb | neu-beitreten | gruenden
  festpos-redirect.py  http:// -> https:// (Port 80), dazu /ca.crt und die Dateien für Fully beim Einrichten
  make-certs.sh     eigene CA (mit Namensbeschränkung, ca.key verschlüsselt ausserhalb des Projekts) + Serverzertifikat
  festpos-zertifikate  neue Zertifikate auf einem Pi prüfen und einspielen
  festpos-settime   root-Helfer: Uhrzeit nach Auftrag der App setzen, auch ins RTC (über festpos-settime.path, kein sudo)
  festpos-haertung  root-Helfer (bei jedem Start und Update): SSH nur mit Schlüssel, Schlüssel von der
                    Boot-Partition (festpos-ssh.pub), sudo nur mit Passwort; Bootloader nur von der SD-Karte
                    (EEPROM BOOT_ORDER=0xf1), Bluetooth aus, keine Anmeldung an der Konsole; «--stand» zeigt den
                    Zustand, /run/festpos-haertung.json für die Verwaltung (Geräte & Netz › Pi)
  festpos-firewall  root-Helfer (festpos-firewall.timer jede Minute, festpos-firewall.path bei Änderung): Firewall
                    ins Internet nach dem Modus der Verwaltung (Tabelle inet festpos_out), Namen alle 10 min neu
                    auflösen, Zähler und verworfene Ziele nach /run/festpos/firewall-stand/stand.json
  festpos-os-update root-Helfer: Sicherheitsupdates des Betriebssystems aus dem Update-Paket einspielen (update.sh,
                    ohne Internet), mit Internet nur aus den Sicherheitsquellen (--online), unterbrochenes apt beim
                    Start reparieren (festpos-node); Stand in /var/lib/festpos-os/stand.json
  festpos-krypt     root-Helfer: Daten verschlüsselt (festpos-krypt.service beim Start vor festpos-node, rqlite und
                    FestPOS): Container /var/lib/festpos-krypt/daten.luks öffnen und nach /var/lib/festpos einhängen,
                    Schlüssel aus dem Chip (rpi-otp-private-key), neuen Pi verschlüsseln, Umstellen mit Rückfall
                    (festpos-krypt-pruefen.service), Geheimnisse von der Boot-Partition in den Container; Stand in
                    /run/festpos-krypt/stand.json
  festpos-netz      root-Helfer: Netz umziehen – neue festpos.conf und Zertifikate bereitlegen, zur gemeinsamen Zeit
                    umstellen (rqlite raft/peers.json, Neustart), ohne Bestätigung zurück (festpos-netz.timer)
  festpos-ereignisse root-Helfer (festpos-ereignisse.timer, alle 20 s): SSH-Anmeldung und sudo aus dem Journal,
                    Neustart, geänderte Boot-Partition -> /var/lib/festpos-ereignisse/ereignisse.json (app/ereignisse.py)
  festpos-handy-usb root-Helfer: Handheld mit USB-Debugging am Pi -> Pi als Zeitserver des Handhelds (adb, udev-Regel)
  festpos-dhcp-reload.py  root-Helfer: geänderte feste DHCP-Zuteilungen und das Gateway der Handhelds übernehmen (über festpos-dhcp-reload.path)
  festpos-druckernetz.py  root-Helfer: VLAN-Schnittstelle der Drucker anlegen/löschen (nmcli; bei jedem Start und über
                    festpos-druckernetz.path)
  festpos-display   root-Helfer: Bildschirm-Treiber und Statusanzeige nach der Verwaltung einrichten
  festpos-update    root-Helfer: signierte Updates prüfen und einspielen (Aufträge der App, USB-Stick, Ordner),
                    Internet kurz ein/aus für «Update aus dem Internet» (--netz-aus); Internet-Aufträge über einen
                    eigenen Dienst (festpos-update-netz.path, --anfrage-netz), Stand in update-status/internet.json
  festpos-usb.rules udev: USB-Stick eingesteckt -> festpos-usb@<gerät>.service -> festpos-update --usb
  festpos-sicherung root-Helfer: alle 15 min (festpos-sicherung.timer) verschlüsselt auf einen USB-Stick mit dem
                    Ordner «festpos-sicherung» sichern, die letzten 20 behalten, Fully-APK einmal daneben
  festpos-wiederherstellen  root-Helfer (festpos-wiederherstellen.path): Schlüssel aus einer Sicherung auf die
                    Boot-Partition, Kartenpaket, Pi A auf 3 Pi, Fully-APK vom Stick, Aufträge für festpos-karte
  festpos-karte     root-Programm (festpos-karte.service): neue SD-Karte im USB-Kartenleser schreiben – System
                    kopieren ohne das, was in karte-ohne.txt steht (Datenbank, Leases, Logs, machine-id, SSH-Schlüssel)
  festpos-conf.sh   Konfiguration sicher lesen und schreiben (von den Skripten eingebunden, nicht ausgeführt)
  festpos-rqcheck.py  vor dem Start von rqlited: gehören die Daten dieses Knotens noch zum laufenden Cluster?
  festpos-leitwache.py  Dienst (nur im Cluster): antwortet die App auf dem Leader 60 s nicht, Leitung abgeben
  festpos-name      Name «festpos.local» per mDNS bekanntgeben, nur auf dem Pi mit der VIP
  festpos-kiosk.sh  Statusanzeige auf einem Bildschirm am Pi (Kiosk-Modus)
  festpos-zuruecksetzen  Konfiguration und Zertifikate auf Werkszustand zurücksetzen
  festpos-handy-usb.rules  udev: Handheld mit USB-Debugging -> festpos-handy-usb
  festpos-tmpfiles.conf  Laufzeit-Ordner unter /run/festpos (systemd-tmpfiles, nach jedem Neustart)
  festpos-swap.conf Swap nur im Arbeitsspeicher (zram), nie auf der SD-Karte
  festpos.conf.example  Vorlage der Konfiguration (Ersteinrichtung, Variante für Fortgeschrittene)
  node.conf.example Vorlage für die Rolle eines Pi (a/b/c)
  festpos-update-projekt.pub  öffentlicher Schlüssel des Projekts (prüft offizielle Updates)
  cloudflare-main.gpg  Schlüssel der Paketquelle von Cloudflare (cloudflared; Fingerabdruck fest in festpos-update)
  os-pakete.txt     Pakete des Images (dpkg-query), Grundlage der OS-Updates; os-pakete/<Tag>.txt pro Image
  systemd/          festpos-node, rqlited, festpos, festpos-settime, festpos-display, festpos-update …
static/             index.html + app.js und app/ (Bestell-App), admin.html + admin/ (Verwaltung), gast/ (Gästeseite der
                    QR-Bestellung), sw.js (offline), i18n.js (Texte),
                    status.html + status.js (Statusanzeige), fonts/ und vendor/ lokal – funktioniert ohne Internet.
                    Keine Skripte direkt in den Seiten (Content-Security-Policy).
  app/              Bestell-App als klassische Skripte (gemeinsame globale Namen), geladen in der Reihenfolge von
                    index.html: zuerst app.js (Version, Hilfen, Zustand), dann device.js, net.js, view.js, order.js,
                    send.js, pay.js, payment.js, storno.js, lock.js, settings.js, tour.js, sheets.js, scanner.js,
                    input.js, zuletzt start.js. Jede Datei steht auch in sw.js (SHELL) – geprüft von test_app_files.py,
                    offline aus dem Service Worker von test_browser_offline.py.
  admin/            Verwaltung als ES-Module ohne Build-Schritt: main.js (Start, Klick-Handler), core.js (api, Anmeldung,
                    Hilfen), shell.js (Menü, Seiten, Reiter; RENDER), ledger.js (Begriffe des Kassenbuchs) und eine Datei
                    pro Seite oder Bereich (products.js, orders.js, settings.js, update.js, devices.js mit
                    device_add.js «Gerät hinzufügen», internet.js …). Was ein Modul von einem
                    anderen braucht, importiert es; Variablen anderer Module setzt es nur über deren setXyz().
                    tools/js_module_check.py prüft Imports und Exports (Teil von check.sh).
tests/              Unit-, API- und Cluster-Failover-Tests, simulierter Epson-Drucker, update.sh im Testverzeichnis,
                    Browser-Rauchtest mit Playwright (übersprungen, wenn Chromium fehlt – in der CI ein Fehler),
                    Kernpfade der API auch gegen echtes rqlite (test_rqlite_api.py)
tools/              check.sh (alle Prüfungen wie die CI), i18n_check.py (Sprachdateien), sicherung_lesen.py (Sicherung am PC
                    entschlüsseln), js_module_check.py
                    (Imports/Exports der ES-Module),
                    pin-requirements.py (Versionen und Prüfsummen neu erzeugen), pakete.py (Python-Pakete und
                    rqlite für den Pi holen und prüfen), build_zip.py (Update-Paket),
                    schreibzugriffe.py (Raft-Einträge im Leerlauf/Betrieb zählen, echter 3er-Cluster),
                    lasttest.py (viele Handhelds, Papierende und Ausfall eines Pi, echter 3er-Cluster),
                    sd-messung.py (auf dem Pi unter /opt/festpos/deploy/: wer schreibt wie viel auf die SD-Karte, liest nur),
                    release_notes.py (Release-Text aus CHANGELOG.md),
                    sbom.py (Paketliste CycloneDX für festpos.zip und das Image),
                    abdeckung.py (Testabdeckung auf Wunsch: Python mit den Root-Helfern, JavaScript aus den
                    Browser-Tests; Bericht in dist/abdeckung/, nicht in der CI)
.github/workflows/  ci.yml: ruff, mypy, shellcheck, JS-Syntax, Sprachdateien, pytest mit echtem rqlite und Chromium;
                    release.yml (Tag vX.Y.Z: prüfen, Update-Paket, Image, App, SBOM, Herkunftsnachweis,
                    Release-Entwurf); image.yml
                    (SD-Karten-Image), android.yml (Begleit-App festpos-tap.apk)
android/festpos-tap/  Begleit-App «FestPOS Tap» (Java, ohne Bibliotheken): startet die Payrexx-App über deren
                    App-zu-App-Schnittstelle und meldet das Ergebnis an den Pi (POST /api/tap/result)
```

## API (Auszug)

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/bootstrap` | Alles fürs Handheld in einem Request: Produkte (mit `allergens`, `min_age`, `by_weight`, `ean` – Strichcode), Kategorien, Tische; `takeaway` (Knopf «Mitnehmen»), `counter` (dieses Handheld an der Theke), `customer_display` (meldet der Gästeanzeige), `age_check` (Rückfrage «Alter geprüft?»), `tickets` (`{mode: both\|only\|check\|order, check, qr, lock, pin}` für dieses Handheld, None = aus) |
| POST | `/api/orders` | Bestellung `{client_uuid, table, device, lines:[{product_id, qty}], test?, payment?, no_print?, client_total?, client_at?, depot_back?, takeaway?, counter?}`; `lines[].grams`: Gewicht bei Produkten nach Gewicht (`products.by_weight`, Preis pro kg; Betrag auf 5 Rappen, Gewicht und Preis pro kg vor den Optionen, `order_items.grams`; fehlt oder passt nicht: 422); `counter`: Theke, vor Ort – wie `takeaway` mit Abholnummer (Tisch «T17»), aber MWST wie vor Ort; `takeaway`: zum Mitnehmen – keine Tischprüfung, nie offener Tisch, Abholnummer pro Festtag (`pickup` in der Antwort, Tisch «M17»), Abholbon mit dem Drucker des Geräts bzw. `pickup_printer_id` (nur mit `pickup_bon`); MWST nach dem Satz beim Mitnehmen (Produkt, Kategorie, sonst wie vor Ort; nur mit `takeaway_enabled`); `depot_back {Art-ID: Stück}`: Depot zurück, verrechnet (das Depot der Produkte setzt der Server selbst als Zeilen ohne Bon und MWST, Total < 0: 422); `no_print`: nachgebucht ohne Bon (Einstellung `nachbuchen`, sonst 422); `client_total`/`client_at` (ms): Total und Zeit am Handy beim Kassieren; `client_sent` (ms, Uhr des Handys beim Senden): liegen mehr als 60 s und höchstens 2 h dazwischen, gelten die Zeitpreise von damals (`price_time`) – weicht das Total ab, gilt der Server-Preis, die Abweichung steht im Protokoll (`price_diff`) und im Abschluss (`price_diff`); dieselbe `client_uuid` mit anderem Inhalt: 422; Optionen, die nicht zum Produkt passen: angenommen, mit `warnings` und Protokoll (`order_options`); ausverkauft / nicht genug: 422 mit `detail`, `stock_problems:[{product_id, name, left}]` (alle) und `stock` (neuer Stand); Gerät «Nur Statusanzeige» oder Rolle «Einlass» (Person in `staff`, ohne gültigen Ausweis die angemeldete): 422 – jede Ablehnung steht im Protokoll (`order_rejected`); eine schon angenommene `client_uuid` mit gleichem Inhalt meldet immer dieselbe Bestellung (`duplicate`), auch wenn Rolle oder Gerät sich inzwischen geändert haben |
| GET | `/i18n/{sprache}.json` | Sprachdatei (`auto` = Standardsprache), fehlende Texte aus `de` ergänzt |
| POST | `/api/admin/test-orders/delete?confirm=JA` | Übungsbestellungen aus dem Testmodus löschen |
| POST | `/api/admin/devices/test-exit` | Testmodus beenden (ab Festleitung): `{key, name}` für ein Handheld (Schlüssel aus `/api/status` bzw. `/api/admin/devices` › `test`) oder `{all: true}` |
| POST | `/api/status/test-exit` | Dasselbe am Bildschirm des Pi, nur vom Pi selbst und ohne Anmeldung |
| GET | `/api/status/orders?before=&limit=50`, `/api/status/orders/{id}` | Statusanzeige: Bestellungen seit dem Tagesabschluss, neueste zuerst, seitenweise (`orders, more, count, total_cents`); eine Bestellung mit Positionen, Stornos, Bons pro Drucker, Zahlart, Trinkgeld. Rechte wie `/api/status` |
| POST | `/api/phone/staff/login` | Persönliche Anmeldung: `{id, pin}` → `{token, exp, staff, offline}` (Ausweis für `X-Festpos-Staff` und das Feld `staff` einer Bestellung; `offline`: PBKDF2-Prüfwert fürs Wiederanmelden ohne Verbindung); 401 falsch, 423 warten/gesperrt, 409 `need_pin` |
| POST | `/api/phone/staff/set-pin` | Erste Anmeldung bzw. nach «PIN zurücksetzen»: `{id, pin, code}` (nur, solange keine PIN gesetzt ist; `code` = Start-Code, R56) → wie Anmelden; falscher, abgelaufener oder fehlender Code: 422 `start_code` (zählt wie eine falsche PIN: 5 → warten, 10 → gesperrt) |
| POST | `/api/phone/staff/check-code` | Start-Code vor der neuen PIN prüfen `{id, code}` → `{ok}`; Fehler wie bei `set-pin` |
| POST | `/api/phone/staff/enrol` | «Neu hier?»: `{name, short, pin}` → wartet auf Freigabe |
| POST | `/api/phone/staff/{id}/approve` | Freigeben: angemeldete Festleitung oder `{lead_id, lead_pin}` am selben Gerät |
| GET/POST | `/api/phone/staff`, `/api/phone/staff/add`, `/api/phone/staff/{id}/manage` | Festleitung am Handheld: Personal ansehen, hinzufügen (Rolle bis Storno), `{action: reset\|block\|unblock\|reject\|role\|code}` (`reset` und `code` geben `start_code` zurück; andere Festleitung geschützt) |
| POST | `/api/phone/staff/transfer` | Offene Tische an eine Person übergeben `{tabs, to}` (eigene; Festleitung alle) |
| POST | `/api/phone/staff/logout` | Abmelden (Protokoll) |
| GET/POST/PUT/DELETE | `/api/admin/staff[/{id}]` | Verwaltung › Personal (Recht «Geräte»; Rolle Festleitung vergibt nur Admin); `DELETE /api/admin/staff` = alles löschen. Erfassen ohne PIN und `{action: "reset"}` geben `start_code` zurück (6 Ziffern, 24 Stunden, einmal; gespeichert nur als Hash, die Liste zeigt `start_until`) |
| POST | `/api/admin/staff/{id}/start-code` | Neuer Start-Code für eine Person ohne PIN → `{start_code}` (der alte gilt nicht mehr; für eine Festleitung nur Admin; Protokoll `staff_code`) |
| POST | `/api/phone/test` | Handheld meldet Beginn/Ende des Testmodus fürs Protokoll: `{on, how}` (`app`, `tour`, `start`, `remote`, `admin`) |
| POST | `/api/time/sync` | Handheld meldet seine Uhr – nur zur Anzeige der Abweichung unter Geräte, stellt den Pi nie |
| GET | `/api/admin/time` | Uhrzeit (ab Festleitung): Zeitstand aller Pi (Zeit, Zeitzone, RTC-Batterie, Quelle), Bestätigung, Gründe für den Hinweis (`never`, `restart`, `old`, `unsure`, `cluster`), Uhren der Handhelds, Zeitserver per USB |
| POST | `/api/admin/time`, `/time/confirm` | Uhrzeit auf allen Pi setzen: `{epoch_ms}` (dieses Gerät) oder `{local: "2026-10-28T15:49:12"}` (Zeitzone des Pi); «Zeit stimmt» setzt alle Pi auf die Uhr dieses Pi – beides zählt als Bestätigung. Vor die letzte Bestellung bzw. das letzte Gerätezertifikat oder mehr als ein Tag Sprung: 428 `confirm_needed` (bestätigt erlaubt, im Protokoll mit `below_floor`) |
| GET | `/api/admin/time/usb?since=` | Ergebnisse von «Handheld per USB» (Zeitserver gesetzt, Modell, WLAN-Adresse) |
| POST | `/api/admin/fully/adb` | `{ip, on}`: ADB über Fully ein-/ausschalten (Werksreset-Einrichtung, Schritt Zeitserver per USB) |
| GET | `/api/internal/time` | Zeitstand dieses Pi für die anderen (mit `CLUSTER_SECRET`) |
| GET | `/api/internal/node` | Infos dieses Pi (Version, Dienste, Temperatur …) und, wenn er druckt, der Stand der Drucker – für die anderen Pi alle 10 s, statt über die Datenbank (mit `CLUSTER_SECRET`) |
| GET | `/api/health/leader` | 200 nur auf dem druckenden Leader (für keepalived) |
| GET | `/api/health/quorum` | 200, solange dieser Pi einen Raft-Leader sieht – sonst gibt keepalived die VIP ab |
| POST | `/api/admin/import/products?commit=` | CSV hochladen: ohne `commit` nur Vorschau |
| POST | `/api/admin/import/images` | ZIP mit Bildern, Dateiname = Produktname; meldet `matched`, `unmatched`, `failed` (unlesbar) |
| GET | `/api/admin/export/products.csv`, `/orders.csv` | Excel-taugliche Exporte |
| GET/POST/PUT/DELETE | `/api/admin/printers`, `/products`, `/categories`, `/tables` | Verwaltung; Drucker mit `monitor_only` (Station nur Monitor, `host` darf leer sein, `fail_target` = Ersatzdrucker) |
| GET/PUT · POST/DELETE · POST · POST · POST | `/api/admin/bon-design` · `/bon-design/logo` · `/bon-design/image` · `/bon-design/preview` · `/bon-design/test` | Bons & Quittung (nur Admin): `{receipt:{blocks:[{type, on, …}], template}, ticket:{…}, pickup:{…}, seat:{…}, voucher:{…}, receipt_printer_id}` (`pickup`/`seat`/`voucher` = Abholbon, Ticket, Gutschein; weggelassen = unverändert) (GET zusätzlich `schema`, `templates`, Drucker, Lieferzeitpunkte; Kopf/Fusszeile als `text` der Bausteine `header`/`footer`; die alte Form mit festen Schaltern wird noch angenommen), Bon-Logo bzw. Bild (Datei → `{id, url}`), Vorschau `{kind (receipt, ticket, pickup, seat, voucher), design:{blocks}, width, delivery}` → PNG mit Kopfzeile `X-Blocks` (wo jeder Baustein steht), Probedruck `{… , printer_id}` direkt auf den Drucker (mit «MUSTER», keine Quittung) |
| GET · POST/PUT/DELETE | `/api/admin/plan` · `/plan/areas`, `/plan/areas/{id}`, `/plan/areas/{id}/image`, `PUT /plan/settings` | Tischplan (ab Festleitung): Bereiche `{name}`, Lage `{tables:[{id, x, y, w, h, rot, shape}], remove, labels, opacity}`, Grundriss (Datei), Startansicht `{start: plan\|number\|off}`; fürs Handheld in `/api/bootstrap` als `plan` |
| PUT | `/api/admin/products/order`, `/api/admin/categories/order` | Reihenfolge per Drag & Drop `{ids: [...]}` (sort = 10, 20, 30 …, im Protokoll) |
| POST | `/api/admin/printers/{id}/test`, `/reroute?to=` | Testdruck, Notfall-Umleitung |
| GET, PUT | `/api/admin/printer-net` | Drucker-Netz (nur Admin): `{vlan, net}` (`vlan` 0 = aus, 2–4094; `net` z.B. `192.168.56`); Antwort mit Adressen der Pi, Stand pro Pi (`pnet`) und Warnungen zu Drucker-Adressen |
| GET/POST | `/api/admin/jobs`, `/jobs/{id}/reprint`, `/resolve` | Druckjobs überwachen |
| GET | `/api/admin/cluster` | Zustand aller Knoten |
| GET | `/api/admin/fully` | Letzte Fully-Abfrage pro Handheld (Akku, Temperatur, Bildschirm, Kiosk, WLAN, Speicher) |
| POST | `/api/admin/fully/cert`, `/check`, `/forget` | `{ip}`: Zertifikat für Fully erstellen (.p12), sofort prüfen, Abfrage abschalten |
| POST | `/api/admin/fully/ca` | `{ip}`: CA des Servers über Fully installieren (Fully holt sie als ZIP mit `loadZipFile`, dann `installUserCa` mit `file://`; ab Festleitung) |
| POST | `/api/admin/fully/device-cert` | `{ip, name}`: Gerätezertifikat ausstellen und über Fully einrichten (als ZIP abholen lassen, `clientCaUrl`/`clientCaPassword` setzen, App neu starten); gleicher Name = erneuern (nur Admin) |
| GET, PUT | `/api/admin/fully/template` | Vorlage der Fully-Einstellungen lesen / als JSON setzen (ohne Geheimes und Gerätebezogenes; nur Admin) |
| PUT | `/api/admin/fully/template/pin` | `{pin, clear?}`: Kiosk-PIN der Vorlage (nie zurückgegeben; Abgleich über `kioskPinEnc`) |
| POST | `/api/admin/fully/template/from` | `{ip}`: Vorlage von diesem Handheld übernehmen (`listSettings`, gefiltert) |
| POST | `/api/admin/fully/settings` | `{ip, apply?}`: Handheld mit der Vorlage vergleichen; mit `apply` die Abweichungen setzen |
| GET, PUT | `/api/admin/fully/provision` | Einstellungen für den Einrichtungs-QR (APK, Prüfsumme, Fully-Code, WLAN; Passwort nur setzen) |
| GET | `/api/admin/fully/provision/qr` | Einrichtungs-QR (Android Enterprise) als SVG |
| GET, POST | `/api/admin/fully/apk` | Fully-APK: Stand (diese Pi, massgebliche `meta`, Stand pro Pi `pis`, Version pro Handheld `phones`, `outdated`; ab Festleitung) / hochladen (nur Admin, kritische Aktion; Version und Paket aus der APK, Play-Store-APK abgewiesen, nur vom Herausgeber von Fully signiert (`apk_sig.FULLY_CERTS`, `meta.signer`), Prüfsumme rechnet der Pi, gilt für alle Pi); ausgeliefert als `http://<Pi>/fully/fully.apk` |
| POST | `/api/admin/fully/apk/distribute` | `{phones?}`: APK an alle abweichenden (oder die genannten) Handhelds mit Fully (`loadApkFile`); nicht erreichbare und beschäftigte bleiben offen und werden nachgeliefert (nur Admin) |
| POST | `/api/admin/fully/update-app` | `{ip}`: Fully auf diesem Handheld mit der APK von einem Pi aktualisieren, der sie hat (`loadApkFile`) |
| GET | `/api/internal/fully/apk` | Die Fully-APK dieses Pi für die anderen (mit `CLUSTER_SECRET`) |
| POST | `/api/admin/fully/rollout` | `{name, ip, cert?}`: Einrichtungs-QR für genau dieses Handheld (30 Minuten; Einstellungsdatei `http://<Pi>/fully/<Code>.json`) |
| GET | `/api/admin/fully/rollout/{code}` | Stand: wartet / Einstellungen abgeholt (Adresse, MAC) / abgelaufen |
| GET | `/api/device-cert/fully/settings/{code}` | Einstellungsdatei für Fully beim Einrichten – nur für den Pi selbst (`festpos-redirect.py`) und nur, solange das Einmal-Passwort gilt; merkt die MAC, trägt die feste DHCP-Zuteilung ein |
| POST | `/api/admin/fully/internet` | `{on, run?, renew?}`: Internet beim Einrichten über diesen Pi an die Handhelds weitergeben – nur wenn unter «Netz & Internet» erlaubt (`net_phones`; Verbindung von «Update aus dem Internet», Weiterleitung + NAT über `festpos-update`, höchstens 30 Minuten); nur auf dem Pi, der DHCP-Gateway ist. Antwort mit `run`: die Verwaltung verlängert mit `{on: true, run, renew: true}`, sonst schaltet der Pi nach 10 Minuten ab; `{on: false, run}` schaltet nur diesen Lauf aus, ohne `run` immer |
| POST | `/api/admin/fully/license` | `{ip, volume?}`: Fully-Lizenz prüfen (lizenziert, Geräte-ID); mit `volume` zuerst die hinterlegte Volumenlizenz setzen |
| POST | `/api/admin/fully/bootstrap` | `{ip, name, plain_ok?}`: frisch eingerichtetes Handheld eintragen und ihm das Zertifikat für die Fernverwaltung geben (nur wenn es noch kein HTTPS spricht); mit QR-Code ausgerollt mit dem Einmal-Passwort und danach über HTTPS auf das echte umgestellt, sonst einmal unverschlüsselt nur mit `plain_ok` |
| GET | `/api/device-cert/fully/{code}` | Einmal-ZIP für Fully – nur für den Pi selbst; `festpos-redirect.py` reicht sie als `http://<Pi>/fully/<code>.zip` weiter |
| POST | `/api/admin/fully/whitelist` | `{ip}`: URL Whitelist von Fully auf die Adresse der Bestell-App setzen (aus der Start-URL; ersetzt die bisherige), danach nachlesen. Geprüft wird sie alle 15 Minuten und mit `/check` (`web` in den Ergebnissen: `ok`, `off`, `missing`, `wide`, `unknown`) |
| POST | `/api/admin/fully/command` | `{ip, cmd, value?}`: `restartApp`, `rebootDevice`, `shutdownDevice`, `screenOff`, `screenOn`, `lockKiosk` (ist der Kiosk-Modus ganz aus, zuerst `kioskMode` ein), `unlockKiosk`, `loadStartURL`, `clearCache` (danach neu laden), `toForeground`, `brightness` mit `value` 0–255 an ein Handheld (Recht «Handhelds und Fully») |
| GET/PUT | `/api/admin/uplink` | Mobilfunk-Router: Einstellung (ohne Passwort), Modelle, Einrichtungsbefehle, letzte Abfrage; ändern nur Admin |
| POST | `/api/admin/uplink/check`, `/trust` | Router jetzt abfragen (ab Festleitung); `{pin}`: gezeigtes Zertifikat übernehmen (Admin) |
| POST | `/api/admin/uplink/active` | `{active}`: Router im Einsatz ein/aus (Admin) – aus: nicht abgefragt, nicht auf der Statusanzeige |
| GET | `/api/admin/system` | Alle Pi mit Modell, OS, Temperatur, Speicher, Laufzeit, Version; Anzahl Handhelds mit Fully |
| GET | `/api/admin/update` | Update: Pi mit Version/Sicherung/Fortschritt, Schlüssel, letztes Paket, Plan, Warnungen (Admin) |
| POST | `/api/admin/update/upload` | `bundle` + `sig` (festpos.zip, festpos.zip.sig): prüfen und ablegen (Admin) |
| POST | `/api/admin/update/start`, `/rollback`, `/cancel`, `/retry` | `{sha, confirm}` verteilen; alle zurück `{confirm}`; abbrechen; erneut versuchen |
| GET, PUT | `/api/admin/update/net` | Aus dem Internet: Einstellungen (Repo, Token gekürzt, Verbindung), Geräte, letzter Vorgang, `allowed` (Schalter `net_updates`; Admin) |
| POST | `/api/admin/update/net/check`, `/download` | Neusten Release suchen; herunterladen und prüfen (läuft im Hintergrund) |
| GET | `/api/internal/update/{sha}.zip`, `.sig` | Für die anderen Pi: Paket abholen (nur mit `CLUSTER_SECRET`) |
| POST | `/api/internal/revoked` | Von einem anderen Pi nach Sperren/Entsperren: Sperrliste sofort neu lesen (nur mit `CLUSTER_SECRET`) |
| POST | `/api/admin/backup` | `{password}` (mind. 12 Zeichen): Sicherung `.festpos` herunterladen – verschlüsselt, mit allem drin (Admin) |
| GET | `/api/admin/backup/password` | Sicherungs-Passwort: Anfang, erzeugt, ausgedruckt; `?show=1` ganz mit QR-Code (Protokoll) |
| POST | `/api/admin/backup/password/printed`, `/new`, `/bon` | Als ausgedruckt bestätigen; neues erzeugen (`?confirm=JA`); `{printer_id}`: als Bon direkt an den Drucker |
| POST | `/api/admin/restore?confirm=JA` | `file` (+ `password`): einspielen; ohne Passwort zuerst das eigene – 428, wenn keines passt. Antwort mit `case` (same/new), `keys`, `restart` |
| POST | `/api/admin/restore/keys` | `file` + `password`: Schlüssel aus der Sicherung übernehmen (Einzel-Pi, Pi startet neu) |
| GET | `/api/admin/restore-check` | Prüfliste nach dem Einspielen; POST `/done`, `/receipt-next {next}`, `/apk` |
| GET | `/api/admin/cluster/expand` | Prüfungen für «Auf 3 Pi erweitern»; POST `?confirm=JA`: Pi A auf 3 Pi umstellen (startet neu) |
| POST | `/api/admin/cluster/kartenpaket` | `{letters}`: Kartenpaket (ZIP, unverschlüsselt) für weitere Karten |
| GET | `/api/admin/cluster/karten` | Kartenleser und Karten (erlaubt / Grund), erlaubte Buchstaben, Stand des Schreibens, geschriebene Karten |
| GET/POST | `/api/admin/cluster/karte` | Stand des Schreibens; POST `{device, serial, size, letter, confirm}` startet das Schreiben (confirm = Buchstabe) |
| POST | `/api/admin/cluster/karte/abbrechen` | Schreiben abbrechen (Karte wird unbrauchbar gemacht) |
| POST | `/api/admin/system/leader` | Leitung, Drucken und VIP an einen anderen bedienbaren Pi abgeben (nur auf dem Leader, kritisch) |
| POST | `/api/admin/system/power` | `{action: reboot\|poweroff, node: all\|a\|b\|c, phones: none\|restart_app\|reboot\|shutdown\|screen_off}` |
| GET/POST/PUT/DELETE | `/api/admin/users`, `/users/{id}` | Benutzer anlegen, Rolle/aktiv/Passwort ändern, löschen (nur Admin); `GET` mit allen Rollen und Rechten; der letzte aktive Admin bleibt (422) |
| POST/PUT/DELETE | `/api/admin/roles`, `/roles/{id}` | Eigene Rolle `{name, perms}` anlegen, ändern, löschen (nur Admin; feste Rollen 422, Rolle mit Benutzern 409) – gespeichert in der Einstellung `user_roles` |
| GET/POST | `/api/admin/me`, `/me/password`, `/me/logout`, `/me/logout-all`, `/me/refresh` | Eigener Name und Rolle, eigenes Passwort ändern, abmelden (diese Anmeldung), überall abmelden, Sitzung nach Bedienung verlängern |
| GET | `/api/admin/lamp` | Ampel der Seitenleiste (jede Rolle): `{level: ok\|wait\|bad, bad: [...], wait: [...]}`, Einträge `{key, name}` bzw. `{key, pi}` (Schlüssel `status.*` aus der Sprachdatei) |
| GET | `/api/logo` | Öffentlich: `{logo: "/media/…" oder null, logo_plate}` (auch in `/api/bootstrap` und `/api/status`) |
| GET | `/api/nav` | Öffentlich: `{phone, phone_port}` – für die Links zwischen Bestell-App, Verwaltung und Statusanzeige |
| GET/POST | `/api/tabs`, `/api/tabs/{id}`, `/{id}/pay`, `/{id}/undo`, `/{id}/close` | Handheld: offene Tische (Stand, darf ich abrechnen), Zahlung `{key, amount_cents, payment, tip_cents, part, items}` (derselbe `key` an einem anderen Tisch: 409), rückgängig `{key}`, schliessen |
| POST | `/api/tabs/{id}/move` | Handheld mit Recht am Tisch: `{table, merge}` – an einen freien Tisch; ist dort schon einer offen: 409, ausser `merge` = dessen `id` (zusammenlegen, Recht an beiden nötig; nicht mit Quittung oder Payrexx-Zahlung am Tisch, der dazukommt; eine Quittung, die im selben Moment für ihn ausgestellt wird, wird mit 409 abgelehnt). Antwort: der Tisch danach |
| POST | `/api/tabs/{id}/storno` | Handheld mit Storno-Rolle und Recht am Tisch: `{client_uuid, lines:[{id, qty, back}], reason, note}` (`back` = «Ware noch da») – `id` = zusammengefasste Position aus `/api/tabs/{id}` (ganz Storniertes bleibt mit `qty` 0 und `cancelled`, die Nummern ändern sich nie); gebucht auf die Bestellungen dahinter, neueste zuerst; nicht über «Einzeln» Bezahltes oder mehr als offen |
| GET/POST | `/api/admin/tabs`, `/tabs/{id}`, `/{id}/settle`, `/{id}/transfer`, `/{id}/unpaid` | Verwaltung (ab Festleitung): offene Tische, Rest abrechnen `{payment}`, übergeben `{device_id}`, nicht bezahlt `{note}` |
| POST | `/api/orders/status` | Handheld: `{uuids: [Kennung …]}` (höchstens 60) → `{states: {Kennung: open\|storno\|tab_done\|closed\|gone}}` – Stand für den Verlauf, nie der Inhalt |
| POST | `/api/orders/payment` | Handheld: `{client_uuid, payment: cash\|card\|twint\|other}` – Zahlart nachreichen |
| POST | `/api/orders/tip` | Handheld: `{client_uuid, tip_cents}` – Trinkgeld der Bestellung (Summe ohne Payrexx, ersetzt den alten Wert) |
| POST/GET | `/api/phone/payrexx`, `/payrexx/{id}` | Handheld: `{client_uuid, amount_cents, tip_cents, part: all\|pN\|sN, key}` → Zahlung mit `launch` (intent:// für «FestPOS Tap»); höchstens, was an der Bestellung noch offen ist (Netto minus Teilzahlungen und Kartenzahlungen anderer Personen, ohne Trinkgeld), abgeschlossene Bestellung 409; Stand abfragen; `/cancel`, `/manual` (Payrexx zeigte «bezahlt») |
| GET/POST | `/api/gast/menu`, `/api/gast/order`, `/order/{beleg}`, `/order/{beleg}/cancel`, `/webhook` | Gästedienst (eigener Schlüssel): Speisekarte eines signierten Tisches (mit `allergens`, `min_age`, `age_check`), Bestellung `{t, s, key, lang, lines, tip_cents}` → Payrexx-Link, Stand |
| GET/PUT | `/api/admin/gast` | Admin: QR-Bestellung `{open, domain, instance, key?, max_cents, refund_min}`; `POST /gast/test`, `GET /gast/qr.pdf`, `GET /gast/orders`, `POST /gast/orders/{id}/refund` (`{amount_cents?}`: leer = alles mit Storno; Teilbetrag erst nach dem Tagesabschluss als Korrektur, vorher 409 – Positionen stornieren) |
| POST | `/api/tap/result` | «FestPOS Tap» (auch Verwaltungs-Port, ohne Gerätezertifikat): `{id, token, ok, result, message}` – Ergebnis der Payrexx-App; eine Transaktion, die schon zu einer anderen Zahlung gehört, bestätigt nicht (`failed`, Fehler `tx_reused`, Protokoll) |
| GET/PUT | `/api/admin/payrexx` | Admin: `{enabled, method: ""\|CONTACTLESS\|TWINT, show_result}`; `POST /payrexx/apk` (festpos-tap.apk; kritische Aktion; nur signiert, anderes Zertifikat als bisher -> 409 `{code: apk_signer, old, new}`, übernehmen mit `?signer=<neues>`), `POST /payrexx/apk/install` (über Fully, im Hintergrund: Installationssperren kurz aus, Ergebnis per `getInstallApkState`; `{ip}` = nur dieses Handheld; Stand pro Handheld in GET › `sent`: installing, dann installed/sent/failed), `GET /payrexx/payments`; `POST /payrexx/payments/{id}/cancel` (offene Kartenzahlung abbrechen) und `POST /payrexx/payments/{id}/late/{refund\|book}` (nach dem Abschluss bestätigt, Bestellung bar: zurückerstattet oder nachbuchen) – beide ab Festleitung |
| GET | `/api/orders/lines?uuid=` | Handheld mit Storno-Rolle: Positionen einer Bestellung mit schon Storniertem |
| POST | `/api/orders/storno` | Handheld mit Storno-Rolle: `{client_uuid, order_uuid, lines:[{line_no, qty, back}] oder null, reason, note}` (`back` = «Ware noch da») – nicht für Bestellungen eines Tisches (409: am Tisch bzw. in der Verwaltung) |
| GET | `/api/phone/status` | Status-Punkt der Bestell-App: Drucker (`ok`/`rerouted`/`down`, Grund, Ziel, wartend, `paper_low` – nur Festleitung zeigt es), Quittungen eingerichtet, `stock: {soldout:[ids], stock:{id: n}, warn:{id: n}}`, `test_exit: true`, wenn der Testmodus von aussen beendet wurde; `ready`: `[{id, table, pickup, station}]` – Bestellungen dieses Handhelds, die eine Station mit «Meldung ans Handheld» in den letzten 10 Minuten auf «Fertig» gesetzt hat |
| GET/POST | `/api/device/cert`, `/api/device/renew` | Handheld: Zustand des eigenen Zertifikats (`renew_due`, `revoked`, `auto` = der Pi erneuert selbst, `fully`; auch gesperrt erreichbar) bzw. neues holen (Download, Einmal-Kennwort) |
| POST | `/api/phone/products/{id}/soldout` | Handheld mit Rolle Festleitung: `{soldout}` – freigeben setzt Restmenge 0 auf „ohne Bestand“ |
| POST | `/api/orders/payments` | Handheld: `{client_uuid, payments: [{key, amount_cents, payment, tip_cents, person, items}]}` – alle Teilzahlungen einer sofort kassierten Bestellung; fehlende gelten als zurückgenommen (bleiben mit `undone_at`), zusammen höchstens das Total (geprüft im Schreibbefehl), abgeschlossen 409, Schlüssel einer anderen Bestellung 409; `payment: payrexx` nur so weit, wie bestätigte Payrexx-Zahlungen der Bestellung es decken |
| POST | `/api/phone/products/{id}/stock` | Handheld mit Rolle Festleitung: `{stock}` – Restmenge (0 = ausverkauft, `null` = ohne Bestand); zählt das Produkt aus einem Vorrat: 409 |
| POST | `/api/phone/pools/{id}/fill`, `/api/phone/pools/{id}/left` | Handheld mit Rolle Festleitung: Vorrat auffüllen `{key, add}` (gleicher `key` zählt nur einmal) bzw. Menge richtigstellen `{left}` |
| POST | `/api/orders/receipt` | Handheld: Quittung `{order_uuid, request_id, items?:[{product_id, qty, options}], part?, copy_of?}` |
| GET | `/api/admin/orders?scope=open\|all&q=`, `/orders/{id}` | Bestellungen mit Storno und Zahlart (ab Anzeige) |
| POST/PUT | `/api/admin/orders/{id}/storno`, `/orders/{id}/payment` | Stornieren, Zahlart ändern (ab Festleitung) |
| POST | `/api/admin/orders/{id}/receipt` | Quittung `{request_id, copy_of?, recipient?}` – noch nicht Quittiertes, sonst Kopien (ab Festleitung) |
| GET/POST | `/api/admin/closings/open`, `/closings` | Offener Zeitraum, Tagesabschluss erstellen `{float_cents, counted_cents, card_cents, twint_cents, other_cents, tip_out_cents, note}` |
| GET | `/api/admin/closings/{id}/pdf`, `/csv`, `/verify` | Abschluss als PDF/CSV, Prüfsumme und Kette prüfen |
| GET, POST, PUT, DELETE | `/api/admin/price-rules`, `/{id}` | Zeitpreise/Happy Hour (`app/pricing.py`, Recht `catalog`): `{name, product_id oder category_id, days "1234567", start, end, kind price\|percent, value, active}`; die Preisliste (`/api/bootstrap`) hat `price_cents` (jetzt), `base_price_cents`, `promo`; `/api/phone/status` `prices` ändert sich, wenn eine Regel beginnt oder endet |
| GET | `/api/kds?station=[&ansicht=abholen]`, `/api/kds/stations` | Küchen- und Bar-Monitor (`app/kds.py`, `static/kds.html`): offene Bestellungen der Station, Abholnummern, `config`, `rerouted` (Drucker, auf die die Bons gerade gehen), `summary` (offene Mengen pro Produkt), `times` (Lieferzeitpunkte), `screen` (nur für den Pi selbst); Zugang wie `/api/status`. Ohne `ansicht=abholen` gilt der Monitor der Station als offen (`kds_seen`) – aber nur für den Bildschirm am Pi und für Geräte mit Gerätezertifikat ohne Anmeldung |
| POST | `/api/kds/done`, `/api/kds/undo` | `{order_id, station}`: fertig bzw. wieder offen (Gerät mit Zertifikat, Pi selbst oder Recht `jobs`) |
| GET, POST | `/api/admin/notice`, `/api/admin/notice/ack` | Hinweis zur Verantwortung des Betreibers (`app/betreiber.py`): Stand lesen (alle), bestätigen (nur Admin, Protokoll `notice_ack`) |
| POST | `/api/kds/item` | `{item_id, station, ok}`: eine Position abhaken bzw. wieder offen (nur Anzeige; Rechte wie `done`) |
| GET, PUT | `/api/admin/kds/{station}` | Einstellungen des Monitors pro Station `{warn, late, pickup_table, notify}` (Minuten bis orange/rot, Tisch auf der Abholanzeige, Meldung «fertig» ans Handheld; Recht `printers`) |
| GET | `/api/phone/helpers` | Eigenverbrauch (`app/selfuse.py`): Helfer mit Rest-Kontingent pro Kategorie (nur mit Kontingent) |
| POST | `/api/orders/invoice` | `{client_uuid, name}`: Zahlart `invoice` vom Handheld, Name in `orders.invoice_to` (nicht im Protokoll); erst mit Konto (`invoice` im Bootstrap), dieselben Regeln wie `POST /api/admin/invoices` (409) |
| POST | `/api/orders/selfuse` | `{client_uuid, helper_id?, name?}`: ganze Bestellung als Eigenverbrauch (Zahlart `selfuse`), Kontingent pro Festtag |
| GET, POST, PUT, DELETE | `/api/admin/helpers`, `/{id}` | Helferliste `{name, group, quota {Kategorie-ID: Stück}, active}` (Recht `catalog`) |
| POST | `/api/orders/voucher/check`, `/api/orders/voucher` | Gutscheine (`app/vouchers.py`): `{code, client_uuid}` prüfen bzw. einlösen `{code, client_uuid, key}` -> Teilzahlung `voucher` (`{key, cents, left_after}`). `key` (`gs-…`) vom Handheld: derselbe Schlüssel nochmals meldet dieselbe Einlösung (`duplicate: true`), bei einer anderen Bestellung 409; ohne `key` (ältere App) vergibt ihn der Server. Das Handheld kann die Teilzahlung nicht selbst anlegen oder zurücknehmen; ein Produktgutschein bezahlt nie ein Stück, das schon ein anderer bezahlt hat |
| GET, POST | `/api/admin/vouchers` | Gutscheine mit Stand (`open`, `used`, `expired`, `voided`) bzw. anlegen `{kind value\|product, value_cents, product_id, count, note, valid_until}` (Recht `catalog`) |
| POST | `/api/admin/vouchers/{id}/void`, `/vouchers/print` | Ungültig machen; `{printer_id, ids}` als QR-Bons drucken |
| POST | `/api/depot/return` | Depot (`app/depot.py`): `{key, back {Art-ID: Stück}, test}` bar auszahlen (nochmals senden = gleich); verrechnen geht über `depot_back` bei `POST /api/orders` |
| GET, POST, PUT, DELETE | `/api/admin/depot`, `/{id}` | Depot-Arten `{name, cents, sort, active}` mit Anzahl Produkte (Recht `catalog`); `/api/bootstrap` hat `depot {kinds, products}` (None = aus) |
| PUT | `/api/admin/products/{id}/depot` | `{depot_id}` (null = ohne Depot) |
| GET | `/api/admin/menus` | Menüs aus Bestandteilen (`app/menus.py`, Recht `catalog`) `{enabled, menus [{id, name, price_cents, menu}]}`; `/api/bootstrap` hat `menus` (IDs, None = aus), `/api/nav` `menus` |
| PUT | `/api/admin/products/{id}/menu` | `{parts [{pid, qty}], choices [{name, pids, qty}]}` (leer = kein Menü): Auswahlgruppen werden Pflicht-Optionen; bestellt: Bestandteile als Positionen zum Preis 0 (`order_items.menu_line`) mit eigenem Bon |
| GET, POST | `/api/admin/messages` | Mitteilungen an die Handhelds: Liste (mit «gelesen» und Handhelds) bzw. `{text, target (Geräte-ID oder leer = alle), minutes 5–720}`; ab Festleitung (Rechte `devices` oder `orders_edit`) |
| POST | `/api/admin/messages/{id}/end` | Mitteilung zurückziehen |
| POST | `/api/phone/messages/{id}/seen` | Handheld: Mitteilung gelesen («OK»); die aktiven kommen mit `/api/phone/status` (`messages` mit `by`, `from` – sendendes Handheld –, `role`; `msg_send`: darf selbst senden) |
| GET, POST | `/api/phone/messages/targets`, `/api/phone/messages` | Handheld sendet: andere Handhelds als Ziel bzw. `{text, target, minutes}` wie in der Verwaltung; nur mit persönlicher Anmeldung und einer Rolle aus `msg_roles` (Standard Festleitung) bzw. ohne Anmeldung mit der Gerätefunktion «Mitteilungen senden», sonst 403; das sendende Handheld bekommt die eigene nicht |
| GET | `/api/admin/accounting/journal?first=&last=&fmt=banana\|csv` | Buchungsjournal der Abschlüsse (`app/accounting.py`, ab Festleitung): Beleg `FP-<Nr>`, über ein Durchlaufkonto |
| GET | `/api/admin/export/pruefung?von=&bis=` | Paket für die Steuerprüfung (`app/pruefung.py`, nur Admin): ZIP mit CSV aller Aufzeichnungen des Zeitraums, Abschlüssen, Stammdaten, Preisverlauf aus dem Protokoll (`stammdaten/preisverlauf.csv`), Protokoll, `inhalt.json` (SHA-256); prüfen mit `tools/archiv.py` |
| GET | `/api/admin/export/verfahren.pdf` | Verfahrensdokumentation als PDF-Vorlage aus dem Stand der Anlage (`app/verfahren.py`, nur Admin; Geräte mit Namen pro Rolle, ohne Geheimnisse, mit Seite zum Unterschreiben) |
| GET | `/api/admin/export/pruefliste.pdf` | Prüfliste für den Betreiber mit dem Stand der Anlage (`app/pruefliste.py`, nur Admin) |
| POST · PUT | `/api/admin/products`, `/api/admin/products/{id}` | Produkt anlegen bzw. ändern; `ean`: Strichcode (EAN-13/EAN-8/UPC, Prüfziffer und eindeutig, sonst 422 bzw. 409; `""` löscht, fehlt = unverändert), `by_weight` |
| PUT | `/api/admin/products/{id}/info` | Allergene (Codes, `null` = keine Angabe) und Altersgrenze (16, 18) eines Produkts (`app/produktinfo.py`, ab Festleitung) |
| GET | `/api/admin/export/allergene.pdf` | Aushang mit Allergenen und Altersgrenzen der aktiven Produkte |
| GET | `/api/admin/closings/signing-key?fmt=json\|pem` | Öffentlicher Schlüssel der Abschluss-Signaturen (Ed25519) mit Fingerabdruck; `verify` meldet zusätzlich `sig` (ok, bad, none) |
| GET/PUT | `/api/admin/vat/report?von=&bis=&method=&extra=&vorsteuer=&fmt=json\|csv` | Hilfe für die MWST-Abrechnung (`app/mwst.py`): Umsatz und MWST einer Periode aus den Abschlüssen, effektiv oder Saldosteuersatz; `extra=normal:120000,reduced:5000` Umsätze ausserhalb FestPOS (Rappen inkl. MWST), `vorsteuer` in Rappen (nur effektiv), beides nicht gespeichert (GET ab Festleitung; PUT Methode und Saldosteuersätze, nur Admin) |
| GET | `/api/admin/analysis?year=&days=&reserve=` | Saison-Auswertung (`app/analysis.py`, ab Festleitung): Festtage, Stunden, Produkte mit Vorjahr und Einkaufsvorschlag; `/analysis/suggest.csv` als Datei, `/analysis/report.pdf?…&sec=top,flop,day,hour,kds,products` als PDF mit den gewählten Abschnitten |
| GET, PUT | `/api/admin/accounting` | Konten für den Export (`{accounts: {cash, card, twint, other, payrexx, clearing, revenue, revenue_reduced, revenue_lodging, tips, difference, selfuse, voucher, depot}}`; ändern nur Admin) |
| POST | `/api/admin/closings/{id}/paper` | `{code}`: Kontrollcode vom Papier prüfen -> `{match, chain_ok, closings, bad}`; im Protokoll |
| POST | `/api/admin/closings/{id}/bon` | `{printer_id}`: Abschluss-Bon mit Kontrollcode drucken (Warteschlange, Art `closing`) |
| GET | `/api/admin/audit?q=` | Protokoll (ab Festleitung) |
| GET/POST | `/api/admin/handover` | (`app/uebergabe.py`, nur Admin, POST mit Bestätigung): Stand der Voraussetzungen bzw. `{confirm, new_event?}` (`confirm`: das Wort `word` aus GET, z.B. «ÜBERGEBEN», in jeder Sprache gültig) – löscht die Daten des bisherigen Veranstalters, neuer Prüfschlüssel für die Signatur (`sign_epoch`), Antwort: Übergabeprotokoll (PDF) mit altem und neuem Fingerabdruck; nicht bereit: 409 |
| GET/PUT | `/api/admin/invoices/config` | (`app/rechnung.py`): Konto (IBAN/QR-IBAN) und Adresse für Rechnungen (GET ab Festleitung, PUT nur Admin) |
| GET/POST | `/api/admin/invoices?status=open\|paid\|cancelled\|all&order_id=` | Rechnungen (offene Posten) bzw. `{order_id \| tab_id, to:{name, street, house_no, zip, town, country}, message}` erstellen – Bestellung: Zahlart wird `invoice` (nicht für Teilzahlungen, Übungen, abgeschlossene Bestellungen); offener Tisch (`tab_id`, Sammelrechnung): Rest als Zahlung `invoice`, Tisch geschlossen, bereits Bezahltes abgezogen; sonst 409 |
| GET/POST | `/api/admin/first-steps`, `/first-steps/hide` | (`app/einstieg.py`, nur Admin): Schritte «Erster Anlass» `{steps: [{key, done, page}], show, templates}`; ausblenden |
| GET | `/api/admin/import/vorlage/{key}.csv` | Vorlage der Preisliste (`festwirtschaft`, `bar`, `kuchenstand`, `hofladen`; Drucker der Anlage eingesetzt); einlesen mit `POST /api/admin/import/products?vorlage=<key>` (Vorschau, `commit=true`) |
| GET/PUT | `/api/admin/kunde` | Gästeanzeige (`app/kunde.py`, nur Admin; die Oberfläche setzt sie über die Gerätefunktionen): `{devices}` – beim Lesen `[{id, name, on}]`, beim Speichern die Geräte-IDs der Handhelds mit Gästeanzeige; Protokoll `customer_display` |
| POST | `/api/phone/kunde` | Handheld meldet den Stand seiner Bezahlseite (auch den Warenkorb beim Aufnehmen, `cart`) `{state: idle\|cart\|pay, title, items:[{qty, name, opt, amount}], total, due, given, change, paid}` – nur gespeichert (`customer_display`, letzter Stand), wenn das Handheld eine Gästeanzeige hat (`ok`) |
| GET | `/api/kunde?g=<Geräte-ID>` | Stand für die Seite `static/kunde.html` mit Logo, Fest und Währung; älter als 15 Minuten: `idle`; Zugang wie `/api/status`; nicht gekoppelt: 404 |
| GET/PUT/POST/DELETE | `/api/admin/tickets`, `/settings`, `/template`, `/template.xlsx`, `/lock-note`, `/shows`, `/shows/{id}`, `/shows/{id}/import`, `/cleanup` | Ticketing (`app/tickets.py`, Recht `tickets`, ab Festleitung): Einstellungen `{enabled?, scope?: all\|devices, devices? {Geräte-ID: off\|both\|only\|check}, release_min, qr, vat_code, printer_id, lock?: free\|pin\|lead, pin?}` (`enabled` nur mit Admin-Recht, sonst 403; `lock` «Vorstellung wechseln»: `pin` braucht eine Ticketing-PIN (422), `lead` die persönliche Anmeldung (409); die PIN wird gesalzen gehasht; bei `devices` sind nicht genannte Geräte aus, nur Mitgeschicktes ändert sich; ohne `scope` bleibt er; welches Gerät verkauft bzw. kontrolliert, setzt die Oberfläche über die Gerätefunktionen: `check` = nur Einlass, Kontrolle in `ticket_check_devices`); Vorstellungen `{day, time?, title?, area_id?, closed?, types [{name, price_cents}] (eigene) \| tpl: true (wie Vorlage)}` (die erste Kategorie ist der Normalpreis; eine neue Vorstellung übernimmt die Vorlage, ohne Vorlage die Kategorien der zuletzt bearbeiteten; Vorlage `PUT /template {types, apply}` – mit `apply` auch auf künftige Vorstellungen «wie Vorlage», Antwort mit `applied`; `template.xlsx` Excel-Vorlage für den Import; `DELETE /lock-note` quittiert den Hinweis nach dem automatischen Umstellen der Sperre; mit Verkäufen nicht löschbar: 409); Import: Datei (CSV oder Excel) und `mode replace\|add`, ohne `commit` nur Vorschau `{reservations, seats, unknown, conflicts, other_days, existing}` – «überschreiben» behält verkaufte Plätze, ohne Reservation in der Datei: 422; `cleanup` löscht die Personendaten der Reservationen vergangener oder geschlossener Vorstellungen (wie der Saisonabschluss) |
| POST · POST | `/api/tickets/unlock` · `/api/tickets/switch` | Vorstellung wechseln: `unlock {lead_id, pin}` prüft die PIN einer Person der Festleitung (persönliche Anmeldung, Fehlversuche wie beim Anmelden; keine Festleitung: 403) und gibt einen Nachweis `proof` (10 Minuten, nur für dieses Gerät); `switch {from_id?, to_id, how: pin\|lead\|self, lead_id?, proof?}` schreibt den Wechsel ins Protokoll (`ticket_switch`) – die Festleitung als `by` nur mit gültigem Nachweis, sonst `unverified`. Die Ticketing-PIN prüft das Handheld selbst (`tickets.lock`, `tickets.pin {salt, hash, length}` in `/api/bootstrap`) |
| GET · POST/PUT/DELETE · POST | `/api/tickets/shows`, `/show/{id}` · `/reservations`, `/reservations/{id}` · `/check` | Handheld (nur mit Gerätezertifikat und Ticketing für dieses Gerät, sonst 403): kommende Vorstellungen mit freien Plätzen; Saalplan mit `taken {Platz: {s: sold\|res, r}}`, Reservationen und `release_due` (ab `release_min` vor Beginn: Hinweis «nicht abgeholt», Freigeben nur von Hand); Reservation anlegen, ändern (`seats` ersetzt die unbezahlten), löschen bzw. freigeben; `check {code, other_day?}` → `valid\|used\|unknown\|cancelled\|other_day` mit Platz und Vorstellung (einmal gültig; Ticket eines anderen Tages: `other_day` mit `day`, nicht entwertet – erst mit `other_day: true` gültig, im Protokoll vermerkt); Freibillett (`festpos-free:…`) → `kind: free`, `valid\|used\|blocked\|wrong_show\|unknown` mit `nr, entries, name, show` (ein Scan entwertet alle Eintritte); `GET /api/tickets/gate` → `{show {id, label, title}, sold, admitted, free}` für die Ansicht Einlass. Rolle «Einlass» (persönliche Anmeldung): nur `check` und `gate`, alles zum Kassieren und Verkaufen 403; eine neue Bestellung (`POST /api/orders`) entscheidet nach der Person, unter der sie gebucht würde (gültiger Ausweis in `staff`, sonst die angemeldete) – «Einlass»: 422 |
| GET/POST · POST · PUT · POST · POST · GET | `/api/admin/tickets/free` · `/free/{id}/block` · `/free/design` · `/free/layout`, `/free/pdf`, `/free/image` · `/free/list.xlsx` | Freibillette (`app/freibillette.py`, Recht `tickets`): Liste mit `sum` und Gestaltung; erstellen `{count 1–500, entries 1–20, show_id?, names?}` (Namen: so viele wie `count`, sonst 422), fortlaufende `nr`, Code 96 Bit; sperren `{blocked}`; Gestaltung `{design {format a6q\|a6h\|label, qr left\|right\|bottom, accent, bar, blocks}}` (PFLICHT-Bausteine kommen zurück, Fehler 422); `layout` gibt die Zeichnung in mm für die Vorschau; `pdf {ids?, sheet single\|a4x4\|labels, dx, dy, test?, design?}` (ohne `ids` ein Beispiel, `test` nur Rahmen); Protokoll `free_create`, `free_block`, `free_unblock`, `free_check` |
| POST | `/api/tickets/sell` | `{client_uuid, show_id, seats, counts {Art-ID: Anzahl}, test?, payment?, client_total?, client_at?}` – die nicht gezählten Plätze sind die erste Art; eine Bestellung «TK <Platz>» mit einer Zeile pro Platz (ohne Tischprüfung, nie offener Tisch), ein Ticket-Bon pro Platz (mit QR, wenn eingeschaltet); schon verkauft: 409; MWST nach `vat_code`; Storno gibt den Platz frei (bzw. zurück an die Reservation) |
| GET/PUT | `/api/admin/pickup` | (`app/mitnehmen.py`, nur Admin; Theke setzt die Oberfläche über die Gerätefunktionen): Mitnehmen und Theke `{enabled, bon, printer_id, devices, counter}`; `devices` beim Lesen `[{id, name, printer_id, counter}]`, beim Speichern `{Geräte-ID: Drucker}` (0 = wie oben, nur Mitgeschicktes ändert sich); `counter`: Geräte-IDs an der Theke (nicht mitgeschickt = unverändert); Protokoll `pickup` |
| POST | `/api/admin/settlement` | (`app/abrechnung.py`, Recht Tagesabschluss): Abrechnung von Karte/TWINT/Payrexx als CSV (multipart `file`, `kind` = `card`/`twint`/`payrexx`) → erkannte Spalten, übersprungene Zeilen, pro Zahlart Summen pro Tag, offener Zeitraum, an der Kasse erfasst, Abweichung, `match` (Zahlungen pro Zeile zugeordnet: zuerst gleiche Transaktionsnummer oder Referenz `FestPOS-…` (`keyed`), dann gleicher Betrag, höchstens 20 Minuten auseinander; was nur in der Datei bzw. nur in der Kasse steht, bei Payrexx mit `tx` und `manual`); speichert nichts ausser dem Protokoll |
| GET/PUT/POST | `/api/admin/invoices/{id}/pdf?erinnerung=`, `/{id}/paid`, `/{id}/open`, `/{id}/cancel`, `/{id}/reminder`, `/invoices/camt` | PDF mit Zahlteil (Swiss QR Code), mit `erinnerung=1` als Zahlungserinnerung; bezahlt `{paid_at, paid_cents?, note}`, wieder offen, stornieren `{reason}`; Zahlungserinnerung zählen (`reminders`, `reminded_at`, nur offene, ohne Gebühren); camt.054 hochladen (Datei oder XML im Body) → `{paid, already, amount, unknown}` |
| GET/PUT/POST/DELETE | `/api/admin/vat`, `/vat/rates`, `/vat/rates/{id}` | MWST ein/aus, MWST-Nr., `takeaway` (veraltet: heute über `/api/admin/pickup`; fehlt = unverändert), Sätze mit „gültig ab“ (ändern nur Admin) |
| PUT | `/api/admin/products/{id}/vat`, `/api/admin/devices/role` | MWST eines Produkts `{vat_code, vat_code_takeaway?}` (Admin; Kategorien: `vat_code_takeaway` bei `PUT /api/admin/categories/{id}`); Rolle eines Geräts `{device, role: service\|storno\|lead}` – `device` = Geräte-ID (Zertifikat) oder ID des Handhelds; alte Form `{name, role}` (ab Festleitung) |
| GET | `/api/admin/devices` | Reiter «Handhelds & PC»: Gerätezertifikate mit `device_id`, Rollen pro Geräte-ID, letzte Meldung pro Gerät (`last_seen`) und pro IP (`last_seen_ip`, Sekunden), `renew_days` und `renew` pro Geräte-ID (`mode`: `auto`/`manual`/`failed`, `state`: `running`/`ok`/`retry`/`failed`, `step`, `detail`) (ab Festleitung) |
| POST | `/api/admin/devices/cert` | `{name, renew?, device?, phone?, role?}`: Gerätezertifikat (QR + Einmal-Kennwort). Name unter den gültigen Geräten eindeutig (sonst 409). `renew`/`device`: neues Zertifikat für dieses Gerät (auch mit neuem Namen = umbenennen), das alte sperrt der Server beim ersten Gebrauch des neuen; `phone`: gehört zu diesem Handheld (ab Festleitung) |
| POST | `/api/admin/devices/{id}/revoke?undo=` | Sperren ab Festleitung, Entsperren (`undo=true`) nur Admin |
| POST | `/api/admin/devices/{id}/remove` | Gesperrtes Gerät endgültig löschen (nur Admin; 409, solange ein Zertifikat gilt): verschwindet aus allen Listen samt Handheld-Eintrag (feste IP, MAC), die Sperre bleibt (`removed_at`) |
| POST | `/api/admin/devices/mac` | `{device, action: take\|keep, mac}`: MAC-Wechsel von Hand entscheiden – neue MAC übernehmen (feste IP umschreiben) oder alte behalten (die andere 24 Stunden lang nicht mehr melden); 409, wenn schon entschieden oder die MAC einem anderen Handheld gehört; ab Festleitung |
| PUT | `/api/admin/devices/phone` | `{id?, name, ip, active, cert?, role?}` (alte Form `old` = bisheriger Name): Handheld auf der Statusanzeige eintragen/ändern (Name unter allen gültigen Geräten, IP unter den Handhelds eindeutig; Fully-Zertifikat und MAC bleiben, neue IP: Fully neu einrichten; `ip` leer: von der Statusanzeige nehmen; ab Festleitung) |
| GET, PUT | `/api/admin/devices/functions`, `/functions/{Geräte-ID}` | Gerätefunktionen (`app/funktionen.py`; lesen ab Festleitung, ändern nur Admin): `{tickets, qr, staff_login, devices {Geräte-ID: {name, order: table\|counter\|none, ticket_sell, ticket_check, guest, messages}}}`; Speichern pro Gerät in die bisherigen Einstellungen (`ticket_devices`, `ticket_check_devices`, `counter_devices`, `customer_display_devices`, `msg_devices`); «nicht bestellen» nur mit Ticketkasse oder -kontrolle, Gästeanzeige nur mit Bestellen (422); Protokoll `device_functions` |
| GET | `/api/admin/devices/wifi-qr` | WLAN-QR (SVG) für das FestPOS-WLAN aus Geräte & Netz › Einstellungen – Passwort nur im Bild (ab Festleitung) |
| POST | `/api/admin/fully/prepare` | `{name}`: «Fully auf vorhandenem Handheld» – Einmal-Passwort für die Fernverwaltung; `bootstrap` mit `token` stellt danach über HTTPS auf das echte um (ab Festleitung) |
| PUT | `/api/admin/products/{id}/stock` | Bestand `{soldout, stock (null = ohne Bestand), stock_warn}` oder `{soldout, pool_id, pool_use}` = aus gemeinsamem Vorrat (ab Festleitung) |
| GET/POST | `/api/admin/pools` | Vorräte mit Produkten und Vorschau (`until`, `mins`, `far`, `low`); anlegen `{name, unit (l, pcs, port), left, warn, refill}` (ab Festleitung) |
| PUT/DELETE | `/api/admin/pools/{id}` | Vorrat ändern (ohne `left` läuft der Zähler weiter) / löschen (Produkte danach ohne Bestand) |
| POST | `/api/admin/pools/{id}/fill` | Vorrat auffüllen `{key, add}` – gleicher `key` zählt nur einmal |
| POST/DELETE | `/api/admin/logo` | Logo hochladen (Datei, wird verkleinert) / entfernen – nur Admin |

Anmeldung der Verwaltung: `POST /api/admin/login` mit `{"name": …, "password": …}` liefert ein Sitzungs-Token
(höchstens 12 Stunden) mit Name und Rolle, danach `Authorization: Bearer <token>`. Ohne Bedienung endet die Sitzung
nach `admin_idle_minutes` (Einstellung, 10–120, Standard 30; Antwort: `idle_in` Sekunden); `POST /api/admin/me/refresh`
gibt nach Bedienung ein neues Token mit neuer Frist und gleichem Ablauf. Rolle Anzeige ohne diese Frist (Statusanzeige).
Eine abgelaufene Frist zählt nicht als Fehlversuch. Name leer oder `admin` = Notfall-Login mit
dem Passwort aus festpos.conf (gesperrt, solange dort der Platzhalter steht). `POST /api/admin/me/logout` sperrt
die eigene Anmeldung auf allen Pi (auch kopierte oder verlängerte Tokens), `POST /api/admin/me/logout-all` beendet
alle Sitzungen des eigenen Kontos. Fehlversuche zählen pro Adresse und Name: eine richtige Anmeldung löscht nur die
eigenen; nach 30 Fehlversuchen für einen Namen (alle Adressen zusammen, 5 Minuten) geht dieser Name nur noch von
Adressen, die sich damit in den letzten 12 Stunden richtig angemeldet haben. Mit `ADMIN_FROM` (festpos.conf) geht die
Verwaltung auf Port 8443 nur von diesen Adressen. Basic Auth (Name + Passwort) geht weiterhin, z.B. für curl; eine
schreibende Anfrage mit Basic Auth, die ein Browser von einer fremden Seite aus schickt (`Sec-Fetch-Site`/`Origin`),
wird abgewiesen (CSRF). `GET /api/admin/settings` (jede Rolle) gibt nie ein Geheimnis zurück (`backup.SECRET_KEYS`).
Welche Rechte ein Pfad braucht, steht an einer Stelle in `app/auth.py` (nicht aufgeführte Pfade: nur Admin);
`/api/admin/me` und die Anmeldung liefern dazu `perms` und den Namen einer eigenen Rolle.

**Zweiter Faktor und kritische Aktionen** (`app/twofa.py`, `app/totp.py`): Hat ein Benutzer einen zweiten Faktor
(TOTP, RFC 6238, 6 Ziffern, 30 s, ±1 Schritt, jeder Code einmal), antwortet `POST /api/admin/login` mit
`{"second_step": true, "pending": …}` statt eines Tokens; `POST /api/admin/login/totp` `{pending, code}` (Code aus der
App oder Wiederherstellungs-Code; `pending` gilt 5 Minuten, danach 409) liefert das Token. Einrichten:
`POST /api/admin/me/totp/start` (QR als SVG, Schlüssel), `/me/totp/confirm` `{code}` (gibt 10
Wiederherstellungs-Codes zurück, gespeichert nur als HMAC), `/me/totp/later` (Pflicht: dreimal), `/me/totp/off` und
`/me/totp/codes` `{password, code}`; `GET /api/admin/me` enthält `totp` (`on`, `required`, `later`, `blocked`, `codes`,
`role_required`). Pflicht pro Rolle: Einstellung `totp_required_roles` (JSON-Liste, Standard `["admin"]`); ist die
Pflicht offen und kein «Später» mehr übrig, antwortet jede andere Anfrage 403 `{"code": "totp_setup"}`. Das Geheimnis
liegt verschlüsselt in `users.totp` (secretbox). Ein Admin setzt es mit `PUT /api/admin/users/{id}` `{"totp_reset": true}`
zurück. Kritische Aktionen (`auth.CRITICAL`, Einstellungen `auth.CRITICAL_SETTINGS`) brauchen ein bestätigtes Token:
ohne antwortet der Server 428 `{"code": "confirm_needed"}`; `POST /api/admin/me/confirm` `{password, code}` gibt ein
neues Token, das 5 Minuten als bestätigt gilt (im signierten Token, auf allen Pi gleich, bleibt beim Verlängern).
Basic Auth gilt als bestätigt, ausser der Benutzer hat einen zweiten Faktor – dann nur lesen. `PUT /api/admin/gast`
verlangt die Bestätigung nur, wenn Payrexx-Instanz, -Schlüssel, Adresse oder Tunnel sich ändern. Falsches Passwort oder
falscher Code in einer laufenden Sitzung (`/me/confirm`, `/me/password`, `/me/totp/off`, `/me/totp/codes`, Passkey
hinzufügen) zählen bei der Anmeldesperre unter einem eigenen Namen mit – eine gewöhnliche Anfrage der Sitzung setzt sie
nicht zurück.

**Passkeys** (`app/passkey.py`, WebAuthn ohne Zusatzpaket: CBOR, ES256/EdDSA/RS256 mit `cryptography`): nur zu einem
eingeschalteten zweiten Faktor, nur unter einem Namen (`festpos.local`, `localhost`; unter einer IP 409). Die Anmeldung
meldet `passkey: true`, wenn der Benutzer einen hat; `POST /api/admin/login/passkey/options` `{pending}` gibt die
Challenge (signiert, 2 Minuten, pro Zweck), `POST /api/admin/login/passkey` `{pending, token, cred_id, client_data,
auth_data, signature}` das Token. Eigene: `GET /api/admin/me/passkeys`, `POST /me/passkeys/options`, `POST /me/passkeys`
`{token, name, password, code, client_data, attestation}` (Passwort und Code), `DELETE /me/passkeys/{id}` (kritische
Aktion: frische Bestätigung); jede Challenge gilt nur einmal (Tabelle `passkey_used`); bestätigen:
`POST /me/confirm/passkey/options`, dann `POST /me/confirm` `{password, passkey: {…}}`. Geprüft werden Herkunft,
Name, Challenge, «Benutzer anwesend», Signatur und Zähler (darf nur steigen). Tabelle `passkeys`. Den Namen
`festpos.local` gibt im Betrieb `deploy/festpos-name` per mDNS (avahi, `/etc/avahi/hosts`) auf dem Pi mit der VIP bekannt.

**Sicherheitsereignisse** (`app/sicherheit.py`, ab Recht «Protokoll»): `GET /api/admin/security` – Ereignisse seit dem
letzten «Gesehen» (`count`, `events`, `last`); `POST /api/admin/security/seen?upto=<id>` blendet sie für alle aus.
Im Protokoll stehen sie als `sec_ssh`, `sec_sudo`, `sec_sudo_failed`, `sec_reboot`, `sec_boot_changed`,
`sec_update_foreign`, `sec_lockout` (dazu `emergency_login`); `GET /api/admin/audit?sec=true` zeigt nur diese.

**Saison abschliessen** (`app/saison.py`, nur Admin): `GET /api/admin/season` (offene Abschlüsse, Archiv in Arbeit,
letzte Saison, Erinnerung), `POST /api/admin/season/archive` `{password}`, `GET /api/admin/season/archive` (Download),
`POST /api/admin/season/usb` (Stick, zurückgelesen), `POST /api/admin/season/verify` (Datei und Passwort: prüfen,
bestätigt bei gleicher SHA-256), `POST /api/admin/season/close` `{sha}` (kritisch: löscht die Quittungen der
archivierten Abschlüsse), `DELETE /api/admin/season/archive`. Am PC: `tools/archiv.py`.

**Betriebssystem** (T-0-N/FestPOS#5): Beim Release holt `tools/os_updates.py` in einer leeren apt-Umgebung (arm64,
nur Debian `<Version>`, `<Version>-updates`, `<Version>-security` und Raspberry Pi, signed-by; die Debian-Version kommt aus
`base-files` der Paketliste, sonst aus `RELEASE` in `deploy/pi-gen/config`; älter als im Image = Abbruch) die Updates für die Pakete aus
`deploy/os-pakete.txt` und `deploy/os-pakete/<Tag>.txt` (Paketlisten der Images, `festpos-pakete.txt` vom Image-Bau; `release.cmd` übernimmt sie nach jedem Release; apt rechnet für jedes Image einzeln, ins Paket kommt alles zusammen – damit auch Pi mit einem älteren Image ihre Updates bekommen) und `build_zip.py --os-updates`
legt sie als `os-updates/` ins Paket. Ohne `deploy/os-pakete.txt` entsteht das Paket wie bisher. Stand pro Pi:
`/api/admin/system` › `info.osup` (Datum, Ergebnis, Grund, Kernel, Neustart nötig); `POST /api/admin/os/online` (kritisch)
holt die Sicherheitsupdates mit Internet, aus den Quellen der eigenen Debian-Version (`/etc/os-release`). Ein Paket für eine
andere Debian-Version spielt der Pi nicht ein (Stand «Fehler», Grund `suite <Paket>/<Pi>`). Pakete entfernen: apt rechnet
zuerst durch (`-s`, Zeilen `Remv`); ersetzte Pakete darf es entfernen (Stand `removed`, «Ersetzt/entfernt»), Pakete
aus `PROTECTED` in `deploy/festpos-os-update` oder mit Priority required/important nie (Stand «Fehler», Grund
`remove: <Namen>`; lässt sich der Plan nicht durchrechnen, läuft apt mit `--no-remove` und der Grund ist die Meldung
von apt). «Mit Internet holen» nimmt dafür `dist-upgrade`. Laufen danach Dienste nicht mehr, die vorher
liefen (`WATCH`), endet der Helfer mit 3 (Grund `services: <Namen>`), und `update.sh` hält den Update-Plan an.

**Netz** (T-0-N/FestPOS#2, `app/netz.py`): `festpos.conf` hat `NET=Adresse/Grösse` (z.B. `10.20.0.0/22`, bei der
Ersteinrichtung /16 bis /27); ältere Dateien mit `NET_PREFIX`/`NET_CIDR` gehen weiter (`festpos_net_from_conf` in
`deploy/festpos-conf.sh`). Firewall, DHCP (`DHCP_POOL` mit ganzen Adressen oder Abstand zur Netzadresse), chrony,
`make-certs.sh` und die Zertifizierungsstelle rechnen mit `NET`. `GET /api/admin/netinfo` gibt Netz, VIP und
Beispieladressen für die Verwaltung (statt fester 192.168.55.x).

**Netz umziehen** (T-0-N/FestPOS#2, `app/umzug.py`, nur Admin): `GET /api/admin/umzug` (Zustand, Stand pro Pi),
`POST /api/admin/umzug/pruefen` `{net, vip, a, b, c, dhcp_from, dhcp_to, gw?}` (Fehler, Hindernisse, Checkliste;
`gw` = Gateway, DNS, Zeitserver im neuen Netz, sonst die jetzigen umgerechnet),
`POST /api/admin/umzug/start` (kritisch), `POST /api/admin/umzug/bestaetigen` (kritisch, nur über eine Adresse im neuen
Netz), `POST /api/admin/umzug/zurueck` (kritisch), `POST /api/admin/umzug/ca-key` `{password}` (kritisch, neuer ca.key
verschlüsselt, danach gelöscht), `GET /api/admin/umzug/ca.crt`. Übergangszeit: `festpos.conf` hat `NET_ALT`, `VIP_ALT`,
`NODE_x_IP_ALT`, `NET_ALT_BIS`; `app/serve.py` lauscht dann pro Adresse (`FESTPOS_LISTEN`, `FESTPOS_LISTEN_ALT`,
`FESTPOS_TLS_ALT_CERT`).

**Gateway, DNS & Zeitserver** (`app/gateway.py`, nur Admin): `GET /api/admin/gateway` (was gilt, Stand pro Pi),
`POST /api/admin/gateway/pruefen` `{mode, gateway, dns, ntp}` (Fehler; antworten Gateway, DNS, Zeitserver?),
`PUT /api/admin/gateway` (kritisch). `mode`: `auto` (wie bisher), `fest` (Router für Pi und Handhelds), `ohne`
(geschlossenes Netz). Massgebend ist `festpos.conf` (`GATEWAY`, `DNS`, `NTP`) – gilt beim Start; die Datenbank hält
den gewünschten Stand mit Nummer, jeder Pi lässt ihn von `festpos-netz --gateway` (root) schreiben und ohne Neustart
übernehmen (NetworkManager, DHCP, chrony, Firewall).

**Daten verschlüsselt** (T-0-N/FestPOS#3, `app/krypt.py`, nur Admin): Stand pro Pi in `/api/admin/system` ›
`info.krypt` (`state`: `aus`, `vorlaeufig`, `aktiv`, `kein_chip`, `umstellen`, `gesperrt`; `chip`, `offen`,
`bestaetigt`, `error`). `POST /api/admin/krypt/schluessel` gibt einen neuen Wiederherstellungs-Schlüssel;
`POST /api/admin/krypt/{pi}/umstellen` `{recovery, printed}`, `GET /api/admin/krypt/{pi}/offen` (Schlüssel eines neuen
Pi) und `POST /api/admin/krypt/{pi}/bestaetigen` `{printed}` sind kritisch. Für einen anderen Pi geht der Auftrag über
`POST /api/internal/krypt` (CLUSTER_SECRET, nur an Adressen aus `FESTPOS_PEERS`).

**Firewall ins Internet** (`app/firewall.py`, nur Admin): `GET /api/admin/firewall` – Modus (`strict`, `watch`,
`open`), `until`, erlaubte Ziele; `PUT /api/admin/firewall` `{mode}` (kritisch). `watch`/`open` gelten 24 Stunden.
Der Stand pro Pi (angewendeter Modus, Zähler `unknown`, zuletzt verworfene Ziele) steht in `/api/admin/system` unter
`info.fw`.

**Verwaltung nur mit Gerätezertifikat** (Benutzer › Zugriff, Einstellung `admin_cert_only`): Port 8443 fragt beim
TLS-Aufbau nach einem Gerätezertifikat (freiwillig – die Pi untereinander haben keines). Eingeschaltet weist der Server
`/api/admin/…` (auch die Anmeldung) ohne gültiges, nicht gesperrtes Zertifikat ab; das Passwort braucht es weiterhin.
Am PC: Zertifikat aus Geräte & Netz › Handhelds & PC (Art «Nur Zugang») im Browser installieren. Einschalten geht nur
von einer Verbindung mit Zertifikat aus; der Pi selbst (localhost, z.B. SSH-Tunnel) bleibt der Notweg. Fehlt dem Pi
`device-ca.crt`, gilt die Sperre für alle (Meldung `admin_ca_missing` mit Grund und Notweg).

Vollständige API-Beschreibung nur auf Wunsch: `FESTPOS_API_DOCS=1` in der Umgebung, dann
`https://192.168.55.10:8443/api/docs`.

## CSV-Preisliste

```
name;preis;kategorie;drucker;einzelbon;sort;aktiv;optionen;freitext;farbe;lieferzeit
Bier 5dl;6.50;Getränke;Getränkeausgabe;0;1;1;;0;#e0a800;
Bratwurst mit Bürli;8,00;Essen;Küche;ja;1;1;"Sauce+: Senf|Ketchup|ohne Sauce";0;;Pflicht
```
Excel-tauglich (Semikolon oder Komma, UTF-8 oder Windows-Umlaute, `6.50` / `6,50` / `6.–`).
Abgleich über den Namen; Option „fehlende Produkte deaktivieren“ für eine komplett neue Liste.
Nur `name` und `preis` sind Pflicht; ein Export enthält zusätzlich Bestand, Allergene, Altersgrenze, Gewicht und EAN.
Vorlage: Verwaltung › Produkte › Import & Export › «Vorlage herunterladen» (`static/preisliste-vorlage.csv`).

## Entwicklung

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.txt     # dieselben Versionen wie auf dem Pi
pip install --require-hashes --no-deps -r requirements-dev-linux.txt   # Test-Werkzeuge mit Prüfsummen (Linux)
# Windows und macOS stattdessen:  pip install -r requirements-dev.txt  (feste Versionen, ohne Prüfsummen)
tools/check.sh                           # ruff, mypy, shellcheck, Testregeln, Sprachdateien, JS-Syntax und -Module, pytest (wie die CI)
tools/check.sh --schnell                 # ohne Cluster-/rqlite-Tests (die brauchen rqlited im PATH oder RQLITED=…)
tools/check.sh -j 16                     # Tests in 16 Prozessen (ohne -j: 2 pro Kern, höchstens 16; -j 1 = nacheinander)
python tools/lasttest.py                 # Lasttest: 20 Handhelds, 5 Minuten, ein Pi fällt aus (--help: Optionen)
python -m tests.fake_printer 9100        # simulierter Drucker, zeigt Bons als Text
FESTPOS_DB=sqlite:///./dev.db FESTPOS_ADMIN_PASSWORD=entwicklung-lokal uvicorn app.main:app --reload
```

Einrichten in einem Schritt: `tools/setup-dev.sh` (Python-Pakete, shellcheck, nft, rqlited, Chromium für die
Browser-Tests). Texte für alle Sprachen eintragen: `python3 tools/i18n_add.py texte.json`. Update-Paket bauen:
`python3 tools/build_zip.py` → `dist/festpos.zip` (bricht bei Windows-Zeilenenden ab; unter Windows mit
`git clone -c core.autocrlf=false …` klonen, siehe `.gitattributes`).

**Release:** Ein Tag `vX.Y.Z` startet `.github/workflows/release.yml`: alle Prüfungen, dann Update-Paket (mit
Python-Paketen und rqlite), Image (ARM-Runner) und App «FestPOS Tap»; daraus wird ein Release-**Entwurf** mit
`SHA256SUMS` und dem Text aus `CHANGELOG.md` (`tools/release_notes.py`). Veröffentlicht wird von Hand, nachdem
`festpos.zip` signiert und `festpos.zip.sig` angehängt ist – die CI hat keinen Update-Schlüssel.

**Neue Version:** die Datei `VERSION` und `CHANGELOG.md`. **Pakete aktualisieren:** `requirements.in` anpassen,
`python3 tools/pin-requirements.py` (braucht Internet), dann `tools/check.sh`; die Pakete für den Pi holt
`tools/pakete.py` beim Bauen. **Test-Werkzeuge:** `requirements-dev.txt` anpassen, dann
`python3 tools/pin-requirements.py --dev` – schreibt `requirements-dev-linux.txt` mit Prüfsummen (Linux und CI). **rqlite:** Version und Prüfsumme in `deploy/rqlite.env` (gleiche Hauptversion). **cloudflared** (Tunnel zur
QR-Bestellung) kommt nicht mit FestPOS: jeder Pi installiert es selbst aus der Paketquelle von Cloudflare, sobald
der Tunnel an ist (`festpos-update`, Auftrag «cloudflared»), und aktualisiert es einmal pro Woche.
