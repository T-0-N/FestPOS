# Änderungen

Alle wichtigen Änderungen an FestPOS. Versionen nach [Semantic Versioning](https://semver.org/lang/de/):
MAJOR.MINOR.PATCH – PATCH für Fehlerbehebungen, MINOR für neue Funktionen, MAJOR, wenn ein Update eine Neuinstallation
oder Umstellung braucht. Testversionen heissen `X.Y.Z-rc.N` und sind älter als `X.Y.Z`.

Neue Einträge zuerst unter «Unveröffentlicht» sammeln; beim Release wird daraus die neue Version.

## [Unveröffentlicht]

## [1.2.0]

### Neu
- **Ticketing** (eigener Menüpunkt unter «Vorbereiten», ein- und ausschalten unter Kasse & App › Kasse ›
  Zusatzfunktionen; Recht «Ticketing», bei der Festleitung schon dabei): Vorstellungen mit Ticketkategorien und Preisen, Reservationen aus CSV oder
  Excel (überschreiben oder ergänzen), Saalplan aus dem Tischplan oder einem eigenen Plan. Am Handheld Vorstellung
  wählen, suchen (Platz, Name, Telefon, E-Mail, Adresse), reservieren, Reservationen ändern oder von Hand freigeben
  (Hinweis «nicht abgeholt» ab einstellbaren Minuten vor Beginn) und kassieren – nur die Anzahl ermässigter Tickets
  angeben. Ticket-Bon pro Platz, wahlweise mit QR-Code für die Prüfung beim Einlass. Ticketkasse und
  Ticketkontrolle pro Handheld (Gerätefunktionen); ein Handheld nur für den Einlass startet in der Ansicht «Einlass».
  Reiter Einstellungen, Vorstellungen, Kategorien und Import. **Kategorien als Vorlage:** jede neue Vorstellung
  übernimmt sie (Marke «Vorlage»), pro Vorstellung lassen sie sich anpassen («eigene»); ändert man die Vorlage, fragt
  FestPOS, ob die künftigen Vorstellungen, die noch wie die Vorlage sind, mitgehen. **Excel-Vorlage** für den Import
  mit allen erkannten Spalten und zwei Beispielzeilen. **Vorstellung wechseln** am Handheld: frei, mit
  Ticketing-PIN (prüft das Handheld auch ohne Verbindung) oder mit der PIN einer Person der Festleitung; jeder Wechsel
  mit PIN steht im Protokoll. Wird die persönliche Anmeldung ausgeschaltet, gilt die Ticketing-PIN (wird bei Bedarf
  gleich abgefragt) – mit Hinweis in der Übersicht.
- **Freibillette** (Ticketing › Freibillette), z.B. für Gönnerinnen und Gönner: meist ohne Namen ausgeben, mit der
  Anzahl Eintritte gross auf dem Billett, gültig für alle oder eine Vorstellung. Frei gestaltet wie die Bons
  (Bausteine, Vorlagen, Akzentfarbe) im Format A6 quer, A6 hoch oder als Etikette 105 × 48 mm; als PDF einzeln,
  4 × A6 auf A4 mit Schnittmarken oder 12 Etiketten pro Bogen (mit Testseite und Verschiebung in mm). Jedes
  Freibillett hat einen QR-Code, der sich nicht erraten lässt; am Eingang gilt ein Scan für alle Eintritte, eine
  Kopie zeigt «Bereits eingelöst», verlorene lassen sich sperren. Liste als Excel.
- **Rolle «Einlass»** (persönliche Anmeldung): darf nur Tickets und Freibillette prüfen. Die Ansicht **Einlass** zeigt
  die laufende Vorstellung, wie viele eingelassen sind, die Eintritte mit Freibillett und die letzten Scans.
- **Ticketkasse auf dem Tablet quer:** Saalplan links über die ganze Höhe, rechts Suche, gewählte Plätze (✕),
  Kategorien, Total und «Bezahlen» – ohne Blatt, das den Plan verdeckt.
- **Funktionen pro Handheld** (Geräte & Netz › Handhelds & PC, Spalte «Funktionen»): Bestellen am Tisch, an der
  Theke oder nicht, Ticketkasse, Ticketkontrolle, Gästeanzeige und Mitteilungen senden – an einer Stelle statt
  verteilt auf Kasse, Gästeanzeige und Tickets. Frühere Zuordnungen gelten weiter.
- **Mitteilung vom Handheld:** ☰ › «Mitteilung senden» an alle oder ein Handheld (15 Min, 1 Std, bis Schluss); beim
  Empfang steht, wer von welchem Gerät gesendet hat. Wer darf: mit persönlicher Anmeldung die gewählten Rollen
  (Kasse & App › Bestell-App, Standard Festleitung), sonst die Handhelds mit der Funktion «Mitteilungen senden».
- **Handhelds einrichten** (Geräte & Netz › Einstellungen): eine Kachel mit 4 Schritten – WLAN, Fully-App,
  Einstellungen & Passwort, QR-Code – mit ✓ pro Schritt statt sechs einzelner Karten.
- **Tischplan-Editor:** Hilfslinien beim Ziehen, neue Tische mit Form und Grösse des zuletzt bearbeiteten,
  Beschriftungen drehbar; eigene Pläne mit frei platzierten Plätzen fürs Ticketing.
- **Strichcode pro Produkt** (Produkt › «Strichcode (EAN)», CSV-Spalte `ean`): am Handheld Knopf «EAN» in der
  Bestellung, jeder gescannte Code legt das Produkt in die Bestellung, die Kamera bleibt offen; unbekannte Codes rot.
  Prüfziffer und Eindeutigkeit werden geprüft. Braucht die Strichcode-Erkennung von Chrome (Android).
- **Gästeanzeige** (pro Handheld über die Gerätefunktionen, Link unter Kasse & App › Kasse › Gästeanzeige):
  zweiter Bildschirm (`kunde.html`) zeigt dem Gast «Zu bezahlen» mit Positionen, nach «Gegeben» Total, Erhalten und
  Rückgeld, sonst Logo und Willkommen.
- **Verkauf nach Gewicht** (Produkt › «Nach Gewicht (Preis pro kg)»): am Handheld Gewicht in Gramm eintippen
  oder Schnellwahl, Betrag auf 5 Rappen gerundet; Gewicht und Preis pro kg auf Bon, Quittung, Journal und CSV. Keine
  Waage angeschlossen – ob eine geeichte Waage nötig ist, prüft der Betreiber.
- **Theke** (pro Handheld über die Gerätefunktionen; Abholbon unter Kasse & App › Kasse › Mitnehmen und
  Theke): ohne Tischeingabe gleich zu den Produkten, jede Bestellung mit Abholnummer («Theke 17», MWST wie vor Ort).
  Mit eingeschaltetem «Mitnehmen» oben in der Bestellung «Hier essen | Mitnehmen»; der Standard für neue Bestellungen
  wird am Handheld eingestellt.
- **Persönliche Anmeldung am Handheld** (Verwaltung › Kasse & App › Bestell-App, statt PIN fürs Gerät): jede Person
  meldet sich mit Namen bzw. Kürzel und eigener PIN an; der Server prüft die PIN, ohne Verbindung kommt nur wieder
  hinein, wer schon an diesem Gerät angemeldet war. Personal direkt am Handheld erfassen: «Neu hier?» mit Freigabe
  durch die Festleitung (am selben Gerät, an ihrem Handheld oder in der Verwaltung), die Festleitung erfasst auch
  selbst. Rechte, offene Tische und Warenkorb gehören der Person; beim Abmelden offene Tische behalten oder
  übergeben. Auf dem Bon steht der Vorname (bei gleichen Vornamen mit Kürzel). Neue Seite Verwaltung › **Personal**
  (freigeben, PIN zurücksetzen, sperren, löschen, alles löschen); im Tagesabschluss **Abrechnung pro Person**.
- **Arbeitsspeicher pro Pi:** Geräte & Netz › Pi zeigt bei «RAM frei» auch den tiefsten Wert seit dem Start («am
  wenigsten frei: … (Sa 21:14)») – so lässt sich am vollsten Festtag prüfen, ob der Pi reicht.
- **Warnung bei Bildschirm am Pi mit weniger als 4 GB:** Ist ein Bildschirm gewählt oder angeschlossen, warnen
  Übersicht, Pi-Seite und «Bildschirm am Pi» – die Statusanzeige (Chromium) braucht viel Arbeitsspeicher.

- **Auffälligkeiten im Tagesabschluss:** Vorschau, gespeicherter Abschluss und PDF nennen Stornos lange nach der
  Bestellung, viele Stornos an einem Gerät, «Nachgebucht ohne Bon», nachträglich geänderte Zahlarten, Stornos in der
  Verwaltung und Übungsbestellungen während des Betriebs – mit Betrag und Bestellnummern, als Hinweis.
- **Kontrollcode auf Papier:** Jeder Tagesabschluss hat einen kurzen Kontrollcode (aus der Prüfsumme der Kette), im
  PDF und auf einem neuen **Abschluss-Bon** (nach dem Abschluss automatisch, wenn angekreuzt). «Mit Papier prüfen»
  zeigt, ob dieser und alle früheren Abschlüsse unverändert sind – auch gegenüber jemandem mit dem Schlüssel der Kette.
- **Image und Release prüfbar:** `SHA256SUMS` wird mit dem Update-Schlüssel signiert (`SHA256SUMS.sig`, eigener
  Namensraum); `tools/image_pruefen.py` prüft Signatur und Prüfsumme eines heruntergeladenen Images, ZIPs oder APKs.
- **Passkeys für die Verwaltung:** statt des Codes aus der Authenticator-App bei der Anmeldung und beim Bestätigen
  (Benutzermenü › Zweiter Faktor › Passkeys). Gehen unter `https://festpos.local:8443`; den Namen gibt der Pi mit der
  Adresse für Handhelds und PC im Festnetz per mDNS bekannt (neuer Dienst `festpos-name`, Firewall: mDNS aus dem
  Festnetz). Einen Passkey hinzufügen verlangt Passwort und Code, Löschen eine Bestätigung; jede Passkey-Anmeldung
  gilt nur einmal, über alle Pi und auch bei Passkeys ohne Zähler.

- **Nachschub-Hinweis:** Übersicht der Verwaltung listet knappe und ausverkaufte Produkte; Handhelds der Festleitung
  melden einmal mit Vibration, wenn ein Produkt die Warnschwelle erreicht.

- **Mitteilungen an die Handhelds:** Die Festleitung schickt in der Übersicht eine kurze Meldung an alle oder an ein
  Handheld; die Handhelds zeigen sie als Fenster mit «OK» (vibriert), an alle auch auf der Statusanzeige. Die
  Verwaltung sieht, wer gelesen hat, und kann zurückziehen.

- **Buchhaltungs-Export:** Tagesabschluss › Buchhaltung lädt das Buchungsjournal der Abschlüsse für Banana oder als
  CSV (z.B. ClubDesk, Excel) – Umsatz nach MWST-Satz, Zahlungen nach Zahlart, Trinkgeld, Kassendifferenz; Konten
  einstellbar.

- **Auswertung der Saison** (neue Seite, ab Festleitung): Festtage, Umsatz mit Vorjahr, Bestellungen pro Stunde,
  Renner und Ladenhüter, pro Produkt Menge pro Festtag und ein Einkaufsvorschlag fürs nächste Jahr (auch als CSV).
  Neue Abschlüsse speichern dafür die Bestellungen pro Stunde.

- **Küchen- und Bar-Monitor** (`kds.html`): offene Bestellungen pro Station mit Alter und «Fertig», dazu eine
  Abholanzeige mit den fertigen Nummern – zusätzlich zu den Bons. Link «Monitor» pro Drucker in der Verwaltung.

- **Zeitpreise / Happy Hour:** Produkte › Zeitpreise – fester Preis oder Rabatt für ein Produkt oder eine Kategorie an
  Tagen und Uhrzeiten; Handhelds zeigen die Aktion auf der Kachel, der Pi bucht den Zeitpreis (auch QR-Bestellung).

- **Eigenverbrauch der Helfer** (freiwillig, Kasse › Zusatzfunktionen): an der Kasse unter «Mehr …», ohne oder mit
  Helferliste und Kontingent pro Kategorie und Festtag, mit oder ohne MWST; im Abschluss eigene Zeile, nicht im Bargeld.

- **Gutscheine** (freiwillig): Wert- und Produktgutscheine mit QR anlegen und drucken (Helfer, Gutscheine & Depot), an der
  Kasse unter «Mehr …» scannen oder eintippen; zählt als Teilzahlung, Rest bleibt gültig, Storno gibt den Wert zurück.

- **Depot** (freiwillig): Depot-Arten mit Betrag pro Produkt; an der Kasse automatisch als eigene Zeile ohne MWST und
  ohne Bon, «↩ Depot zurück» auszahlen oder mit der Bestellung verrechnen; im Abschluss ausgegeben, zurück und Saldo
  (kein Umsatz, im erwarteten Bargeld), Export auf das Konto «Depot».

- **Menüs aus Bestandteilen** (freiwillig, Produkte › Menüs): feste Bestandteile und Auswahl («Getränk»); jeder
  Bestandteil auf den Bon seiner Station, Umsatz und MWST auf dem Menü, Restmenge bei den Bestandteilen.

- **Hinweis zur Verantwortung des Betreibers in der Verwaltung**: Übersicht, bis ein Admin ihn bestätigt
  (Protokoll); kurz bei MWST, Quittung, Tagesabschluss, Saison-Archiv, Vorlagen der QR-Bestellung, Ersteinrichtung,
  im Abschluss-PDF und im Archiv.
- **Küchen-Monitor, Einstellungen und Auswertung**: pro Station die Minuten bis orange und rot sowie «Tisch auf
  der Abholanzeige» (Drucker › Bearbeiten); Hinweis am Monitor, wenn die Bons der Station umgeleitet sind; der
  Bildschirm am Pi zeigt wahlweise Küchen-Monitor oder Abholanzeige statt der Statusanzeige; Zeit bis «Fertig» pro
  Station im Tagesabschluss und in der Auswertung der Saison. Am Monitor: Position antippen = abhaken, Leiste «Offen»
  mit den Mengen pro Produkt (pro Monitor ein/aus), Filter und Zwischenzeilen nach Lieferzeit, Ton und grüner Rand bei
  neuer Bestellung. Station «Nur Monitor (ohne Bon)»: Papier nur als Ersatz, wenn kein Monitor offen ist. «Meldung ans
  Handheld»: bei «Fertig» vibriert das Handheld, das bestellt hat, und zeigt «Tisch 7 – Küche».
- **Paket für die Steuerprüfung** (Verwaltung › Tagesabschluss, nur Admin): alle Aufzeichnungen eines Zeitraums
  als ZIP mit offenen CSV-Dateien, Tagesabschlüssen, Stammdaten, Protokoll und Inhaltsangabe mit SHA-256; ohne PIN,
  Schlüssel und Zahlungslinks; `tools/archiv.py` prüft es am PC. Das Saison-Archiv enthält neu auch das Protokoll.
  Mit Preisverlauf (`stammdaten/preisverlauf.csv`): jede Änderung von Preis oder «aktiv» aus Verwaltung und CSV-Import.
- **Verfahrensdokumentation als Vorlage** (Verwaltung › Tagesabschluss, nur Admin): PDF aus dem Stand der
  Anlage (Version, Updates, Drucker, Geräte mit Namen, Einstellungen, Quittungen, Benutzer, Abläufe) mit Zeilen für Ergänzungen und
  Seite zum Unterschreiben – der Betreiber prüft und ergänzt sie.
- **MWST-Nummer prüfen** (Kasse › MWST): Warnung bei falscher Form oder Prüfziffer der UID und ohne Zusatz
  «MWST» – speichern geht trotzdem; Hinweis zur Umsatzgrenze der MWST-Pflicht als Orientierung ohne Gewähr.
- **Hilfe für die MWST-Abrechnung** (Verwaltung › Tagesabschluss): Umsatz und MWST pro Quartal, Semester, Jahr
  oder frei gewählter Periode aus den Tagesabschlüssen, effektiv oder mit Saldosteuersätzen, Ziffern des
  ESTV-Formulars zur Orientierung, als CSV – ohne Gewähr. Umsätze ausserhalb FestPOS und Vorsteuer lassen sich für die
  Berechnung eintippen (nicht gespeichert).
- **Abschlüsse signiert**: jeder neue Tagesabschluss mit Ed25519, verkettet; öffentlicher Prüfschlüssel mit
  Fingerabdruck in der Verwaltung, im Abschluss-PDF und in der Verfahrensdokumentation; `tools/archiv.py --schluessel`
  prüft Saison-Archiv und Prüfungs-Paket ohne Pi.
- **Aufbewahrung**: Passwort-Blatt zum Saison-Archiv, Hinweis auf zwei Kopien an verschiedenen Orten, Datum der
  letzten Prüfung eines Archivs und Erinnerung in der Übersicht, wenn ein Jahr lang keines geprüft wurde.
- **Prüfliste für den Betreiber** (Tagesabschluss › Paket für die Steuerprüfung): PDF mit 14 Punkten zum Abhaken
  und dem Stand dieser Anlage pro Punkt – für Kassier und Revisionsstelle, ohne Bestätigung durch FestPOS.
- **Allergene und Altersgrenze am Handheld**: «i» auf der Kachel, lange drücken zeigt die Allergene unter
  den Optionen (auch bei Produkten ohne Optionen). Neue Einstellung «Altersprüfung am Handheld» (Kasse › Zusatzfunktionen,
  Standard aus): Altersgrenze zuoberst im Blatt und Rückfrage «Alter geprüft – senden» beim Senden. Nur Erinnerung.
- **Allergene und Altersgrenze pro Produkt**: 14 Hauptallergene und «ab 16 / ab 18» in der Verwaltung,
  CSV-Spalten `allergene` und `ab_alter`, Aushang als PDF. In der QR-Bestellung: «i» beim Produkt zeigt die Allergene,
  mit Altersprüfung «Ab 16 Jahren» beim Produkt und ein Hinweis im Warenkorb.
- **Mitnehmen mit Abholnummer** (Kasse & App › Kasse › Mitnehmen, Standard aus): Knopf «Mitnehmen» bei der
  Tischeingabe; der Pi vergibt pro Festtag eine Abholnummer (über alle Handhelds eindeutig), die Kasse zeigt sie gross,
  Küchenbon, Monitor und Abholanzeige zeigen «Mitnehmen 17»; nie offener Tisch. Freiwillig ein Abholbon für den Gast,
  mit eigenem Drucker pro Handheld möglich. MWST: pro Kategorie und Produkt ein Satz beim Mitnehmen; Journal und
  Bestell-CSV (neue Spalte `mitnehmen` am Schluss) zeigen es. Welche Sätze gelten, entscheidet der Betreiber (ohne Gewähr).
- **Auf Rechnung mit QR-Rechnung** (Tagesabschluss › Rechnungen): Rechnung zu einer Bestellung mit fortlaufender
  Nummer und Zahlteil (Swiss QR Code, QR- oder RF-Referenz), Zahlart «Rechnung» (kein Bargeld im Kassensturz),
  offene Posten, bezahlt von Hand oder per camt.054-Datei der Bank, Konto «Forderungen» im Buchhaltungs-Export.
  Am Handheld: Zahlart «Rechnung» mit «Rechnung an (Name oder Firma)», der Name steht im Dialog «Rechnung erstellen».
  Offener Tisch auf Rechnung (Offene Tische › Abrechnen › «Auf Rechnung …»): Sammelrechnung mit allen Positionen,
  bereits Bezahltes abgezogen. Zahlungserinnerung als PDF (gleiche Referenz, ohne Gebühren), Anzahl in der Liste.

- **Andere Geräte**: Anleitung nennt 58-mm-Drucker, Drucker anderer Hersteller, USB über Druckserver,
  Tablets und kleine Handys; automatische Tests dafür.

- **Anlage übergeben** (Wartung › Sicherung, nur Admin): für den Verleih an einen anderen Veranstalter – erst
  wenn alles abgeschlossen, archiviert und exportiert ist; löscht die Daten des bisherigen Veranstalters in einem
  Schritt und erstellt ein Übergabeprotokoll (PDF) zum Unterschreiben. Der neue Betreiber signiert seine Abschlüsse
  mit einem eigenen Prüfschlüssel (neuer Fingerabdruck im Protokoll).

- **Abrechnung von Karte und TWINT einlesen** (Tagesabschluss › Kassensturz): CSV-Export des Anbieters wählen,
  FestPOS erkennt die Spalten, zeigt die Zahlungen pro Tag und die Abweichung zur Kasse und übernimmt den Betrag auf
  Wunsch in den Kassensturz. Jede Zahlung wird einer Buchung der Kasse zugeordnet; was nur auf einer Seite steht,
  ist aufgelistet.

- **Einstieg für neue Veranstalter**: Karte «Erster Anlass» in der Übersicht mit den Schritten bis zum ersten
  Fest; vier Vorlagen der Preisliste (Festwirtschaft, Bar, Kuchenstand, Hofladen) mit Beispielpreisen; Abschnitte
  «Erster Anlass» und «Für den Kassier» in der Anleitung.

### Geändert
- **Bons & Quittung:** auch **Abholbon**, **Ticket** und **Gutschein** lassen sich im Bon-Baukasten gestalten
  (Bausteine, Vorlagen «Standard», «Mit Logo», «Kompakt», Freitext, Bild, QR-Code, gemeinsames Bon-Logo). Ohne
  Änderung drucken sie wie bisher; TEST und NACHDRUCK stehen jetzt immer zuoberst.
- **Gästeanzeige:** zeigt schon beim Aufnehmen jede angetippte Position mit Total, Vermerk «noch nicht bestellt».
- **Auswertung:** Abschnitte lassen sich zuklappen (bleibt gemerkt); neu **Als PDF** mit den Kennzahlen und den
  aufgeklappten Abschnitten.
- **Verwaltung:** Knöpfe zum Erstellen (Gerät, Drucker, Produkt, Person, Benutzer, Rolle) stehen überall oben rechts
  in der Kachel ihrer Liste statt mal im Seitenkopf, mal in der Kachel.
- Doku: **Verantwortung des Betreibers** im README und in der Anleitung – FestPOS gibt keine Gewähr, dass ein
  Einsatz dem geltenden Recht entspricht; dafür ist allein der Betreiber verantwortlich.
- **Swap nur im Arbeitsspeicher (zram):** Raspberry Pi OS schreibt sonst ab und zu Seiten nach `/var/swap` auf die
  SD-Karte («zram+file»). Jetzt nur noch zram, die Datei wird gelöscht; gilt ab dem nächsten Neustart.
- **Speicher knapp:** Der Kernel beendet zuerst Statusanzeige und Gästedienst, die Datenbank und die Kasse zuletzt.
- Doku: Ein Pi 5 mit 2 GB genügt ohne Bildschirm am Pi.
- **Anmeldung der Verwaltung:** Der Cursor steht gleich im Feld «Benutzer». Beim Passwort steht nicht mehr «(aus
  festpos.conf)», der Notfall-Hinweis nennt das Notfall-Passwort aus der Ersteinrichtung.
- **Code aus der Authenticator-App für Passwort-Manager:** Die Code-Felder (Anmeldung, Bestätigen) heissen `totp`, der
  Benutzer steht im selben Formular – Bitwarden und andere erkennen das Feld und füllen den Code ein. Das Feld für den
  Wiederherstellungs-Code wird nicht mehr automatisch gefüllt.
- **Betriebssystem «Mit Internet holen»** nennt im Knopf den Pi, für den es gilt (nur der Pi dieser Verwaltung).
- **Bausteine aktualisiert:** Webserver, PDF-Erzeugung, Verschlüsselung und die Bauumgebung der App FestPOS Tap
  sind auf dem neuesten Stand. An der Bedienung ändert sich nichts.

### Behoben
- Anleitung «Logo»: das Logo lässt sich mit dem Baustein «Logo» auf Bons und Quittungen drucken; die Übergabe
  der Anlage löscht auch das Bon-Logo.
- Verwaltung › Bestellungen: der Umschalter «Seit letztem Abschluss / Alle» war bei 360 px breiter als der Bildschirm.
- Nach einer Durchsicht der neuen Funktionen: Einlass-Prüfung und Verkauf gegen gleichzeitige Änderungen gesichert;
  Nachdruck eines stornierten Tickets als «STORNO» ohne QR-Code; Excel-Import mit Datumssystem 1904, mehreren
  Blättern und Grössengrenze, unlesbare Daten werden gemeldet; «Überschreiben» ohne Reservation in der Datei wird
  abgelehnt; freie Plätze zählen nur im aktuellen Saalplan; Personendaten vergangener Vorstellungen lassen sich auch
  ohne Saisonabschluss löschen; Tischplan-Editor speichert vor dem Bereichswechsel; Gästeanzeige ohne stornierte
  Positionen, meldet sich alle 5 Minuten neu und zeigt bei hängender Verbindung «offline»; Strichcode-Scan meldet
  nur Erfolg, wenn das Produkt dazukam, und nimmt nur Ziffern 0–9 an; Gewichtsprodukte zeigen Allergene und
  Alterscheck und lassen sich nicht über die QR-Bestellung bezahlen; Theke fragt bei ungesendeten Produkten eines
  Tisches nach; Kartenabgleich führt Zahlung und Rückzahlung getrennt; MWST-Bericht lehnt weitere Umsätze ohne Satz
  ab und exportiert CSV nur mit gültigen Ergänzungen; Preisverlauf enthält Wechsel auf «pro kg» aus dem CSV-Import;
  Rechnung: Mahnungstext bleibt über dem Zahlteil, Dateiname passt zum Inhalt; Sammelrechnung offener Tische in
  einem Schritt; Verfahrensdoku bricht lange Gerätelisten auf die nächste Seite um; Übergabe löscht auch Tickets.
- Zweite Durchsicht Tickets und Saalplan: Plätze unabhängig von Gross-/Kleinschreibung bei A–Z («a1» = «A1», wie die Datenbank); ein stornierter
  QR-Code zeigt beim Einlass «storniert», auch wenn der Platz neu verkauft ist; Reservationen nur für Vorstellungen,
  die weder vorbei noch geschlossen sind; gleichzeitige Änderungen derselben Reservation werden erkannt (die zweite
  bekommt «inzwischen geändert»); ein Verkauf mit derselben Nummer gilt auch nach einer Änderung des Plans als schon
  gebucht; Import: Plätze mit Leerzeichen oder Strich im Namen, Datumsangaben, Trennzeichen und dünn besetzte
  Excel-Blätter robuster; «Überschreiben» nur mit bekannten Plätzen. Saalplan-Editor: lange Reihen werden
  umgebrochen, Speichern nacheinander. Handheld: «Nochmals laden», wenn die Vorstellungen nicht geladen werden
  konnten; die gewählte Vorstellung gilt nur bis Mitternacht, auch wenn die App offen bleibt; der Verkauf meldet das
  gezeigte Total (Preisänderung wird vermerkt); Strichcode-Scan nimmt zuerst den genauen Code; ein geschlossener
  Scanner wertet kein Bild mehr aus; Gewichtsprodukte mit Lieferzeit fragen die Lieferzeit. Verwaltung: Ticket-MWST
  auch «Beherbergung», keine negativen Ticketpreise, keine doppelte Vorstellung bei Doppelklick, MWST-Bericht zeigt
  eingegebene Beträge auch ohne Abschluss. Sammelrechnung eines Tisches: Rechnung, Zahlung und Schliessen in einer
  Transaktion; ändert sich der Tisch inzwischen, wird nichts gebucht. Kartenabgleich: Storno einer Bestellung mit
  mehreren Zahlarten steht anteilig pro Zahlart; schneller bei vielen gleichen Beträgen. Übergabe: zwei gleichzeitige
  Übergaben erkennen den neuen Prüfschlüssel. Preisverlauf mit Spalten «pro kg» alt/neu. Excel-Import lehnt Einträge
  nach Spalte 200 ab, statt sie wegzulassen; Saalplan speichert beim Bereichswechsel auch, was während des Speicherns
  geändert wurde.
- Prüfung der Tagesabschlüsse: neue Signaturen (`v2:`) decken auch Wechselgeld und Kartenbeträge ab; eine entfernte
  Signatur nach dem ersten signierten Abschluss gilt als falsch; beschädigte Bestell-CSV ergeben «falsch» statt eines
  Abbruchs. `tools/archiv.py` meldet einen Fehler, wenn signierte Abschlüsse ohne Prüfschlüssel vorliegen oder
  `abschluesse.json` beschädigt ist; mit `--schluessel` muss jeder Abschluss ab `--signiert-ab` (Vorgabe 1, Nummer
  in der Verfahrensdokumentation) signiert sein, die Archiv-Prüfung auf dem Pi nimmt den Beginn aus der eigenen
  Datenbank; `--abschluesse VON-BIS` meldet fehlende Abschlüsse, ein Paket ohne Abschlüsse gilt mit `--schluessel`
  als Fehler; ohne eigenen Beginn der Signaturen (nach der Übergabe) meldet die Archiv-Prüfung auf dem Pi Abschlüsse
  ohne Signatur als «nicht prüfbar». Der Tagesabschluss erkennt auch gleichzeitig getauschte Zahlarten. Ältere Signaturen bleiben gültig.
- Rechnungen: nur für Bestellungen, die noch in keinem Abschluss stehen und nicht über Payrexx bezahlt sind; die
  Zahlart einer Bestellung mit offener Rechnung lässt sich nicht mehr ändern; die Angaben des Vereins werden pro Rechnung
  festgehalten (spätere Änderungen betreffen nur neue Rechnungen); camt.054 in anderer Währung bleibt offen. «Rechnung»
  am Handheld prüft in derselben Änderung, ob inzwischen über Payrexx bezahlt wurde. Wird eine Kartenzahlung erst
  nach der Rechnung bestätigt, meldet die Rechnungsliste das zum Prüfen (nicht bei voller Rückerstattung). Ist eine
  Payrexx-Zahlung ganz zurückerstattet (ausgeführt), lässt sich nach dem Ändern der Zahlart wieder eine Rechnung erstellen. Eine wiederholte Bestätigung einer ganz zurückerstatteten Zahlung setzt die Zahlart nicht mehr auf Payrexx zurück.
- Abgleich Karte/TWINT: Status wie «nicht bezahlt», «unsuccessful», «abgelehnt» oder «ausstehend» zählen nicht als
  Zahlung, auch bei Rückerstattungen; Trinkgeld wird auf beiden Seiten gleich gerechnet, auch bei «Betrag inkl.
  Trinkgeld» oder «pourboire compris» (nicht aber bei «excluding tip»; «including tip (excluding fees)» zählt als
  inklusive) und bei negativen Beträgen. Allergene: «aucun», «nessuno»
  und «ingüns» gelten wie «keine».
- Übergabe: das Protokoll entsteht vor dem Löschen; ändert sich in der Zwischenzeit etwas, wird nichts gelöscht.
- Der Tischname «@M» ist reserviert (Mitnehmen); ein bestehender Tisch dieses Namens heisst nach dem Update «M»
  (vergeben: `M-2`, `M-3` …), ein offener Tisch geht mit (auch ohne Tisch in der Liste; dann wird er eingetragen). Saison abschliessen löscht nur, wenn Rechnungen, Quittungen und
  Kopien seit dem Archiv unverändert sind – der Stand wird vor der Prüfung festgehalten und beim Löschen verglichen. Paket für die Steuerprüfung: Abschlüsse über Mitternacht gehören zu beiden Tagen.
- Küchen-Monitor: Einstellungen mehrerer Stationen überschreiben sich nicht mehr; ausgeblendete Positionen verhindern
  «ganzes Ticket fertig»; Positionen per Tastatur abhakbar. Abholbon ohne Menü-Bestandteile.
- **Nicht gespeicherte Einstellungen:** Auf Seiten mit eigenem «Speichern» pro Karte (z.B. Tickets, MWST, Rechnungen,
  Geräte › Einstellungen, Netz, Drucker-Netz, Zugang) fehlte der Hinweis, dass noch nicht gespeichert ist, und beim
  Verlassen kam keine Rückfrage. Jetzt erscheint überall derselbe Balken «Geändert – Verwerfen · Speichern»; speichert
  eine andere Karte und zeichnet die Seite neu, bleiben die Eingaben der übrigen Karten stehen.
- **Mitteilung an die Handhelds:** In der Übersicht liess sich kein Text eingeben – die Seite frischt alle 5 Sekunden
  auf und löschte dabei das Feld. Solange etwas eingetippt und noch nicht gesendet ist, wartet das Auffrischen jetzt.
- **Mitteilung am Handheld:** Tippen neben das Fenster verwies auf «Abbrechen», den es dort nicht gibt. Der Hinweis
  nennt jetzt den Knopf, der das Fenster schliesst («OK, gelesen»), und hebt ihn hervor.
- **Tischplan:** Einen gedrehten Tisch vergrössern oder verkleinern verschob ihn, und der Anfasser sass nicht an der
  Ecke. Jetzt dreht der ganze Tisch samt Anfassern (die Nummer bleibt gerade), die gegenüberliegende Ecke bleibt stehen.
- **Bons gestalten am Handy:** Die Vorschau schob sich beim Scrollen über die Karte darunter (z. B. «TEST /
  Umgeleitet»); einspaltig scrollt sie jetzt normal mit.
- **Fehlermeldungen in Fenstern der Verwaltung** (z. B. Import der Reservationen) lagen hinter dem Fenster; sie
  erscheinen jetzt darin und bleiben nach dem Schliessen noch kurz stehen.
- **Drucker-Netz:** Nach dem Speichern konnte für einige Sekunden noch die vorherige Einstellung gelten.
- **Teilen pro Person:** Wurde die nächste Person kassiert, während die vorherige Zahlung noch zum Server unterwegs war, kam die neue Zahlung nie an – in der Abrechnung fehlte sie bei ihrer Zahlart (z.B. TWINT).
- **Sicherung:** Nach «Ausgedruckt und aufbewahrt» fragte «Einspielen» doppelt nach und schickte die Sicherung zweimal; dabei konnte das eben eingetippte Passwort wieder verschwinden.
- Verwaltung: Das Menü zeigt «Helfer, Gutscheine & Depot» und den Reiter «Menüs» gleich nach dem Einschalten
  (bisher erst nach dem Neuladen).
- **«Zugangsdaten fehlen: GitHub-Token»** nach dem Einspielen einer Sicherung auch bei einem öffentlichen Repo. Das
  Projekt-Repo braucht keinen Token, ebenso ein Repo, das schon einmal ohne Token geantwortet hat.

### Bekannte Einschränkungen
- **Payrexx ist weiterhin ungetestet.** Alles mit Payrexx (Karte/TWINT mit NFC samt App «FestPOS Tap»,
  QR-Bestellung am Tisch, Rückerstattungen) lief noch nie gegen ein echtes Payrexx-Konto. Vor dem Einsatz:
  `docs/testplan-payrexx.md`.

## [1.1.3]

### Behoben
- **Sicherheitsupdates blieben hängen, wenn ein Paket ersetzt wird** («Packages need to be removed but remove is
  disabled», «Zurückgehalten: libcamera…»). Ersetzt ein Update ein Paket durch ein neues, entfernt der Pi jetzt das
  alte und zeigt es unter «Ersetzt/entfernt». Pakete, ohne die der Pi nicht läuft (Netz, SSH, Python, Anzeige …),
  entfernt er nie – dann nennt die Verwaltung sie. Läuft nach dem Update ein wichtiger Dienst nicht mehr, hält der
  Update-Plan an, bevor der nächste Pi drankommt.
- **Text-Schlüssel statt Text in der Verwaltung** (z.B. «admin.os.e_kept»): War ein Pi nach einem Update beim
  Öffnen der Seite zu langsam, galten die im Browser gespeicherten, älteren Texte. Fehlt ein Text, lädt die Seite die
  Texte jetzt selbst neu.

## [1.1.2]

Bringt die Korrekturen von 1.1.1: Das Update-Paket für 1.1.1 liess sich nicht bauen und ist nie erschienen.

### Behoben
- **Sicherheitsupdates für die falsche Debian-Version.** Die CI holte die Updates des Betriebssystems aus Debian 12
  (bookworm), das Image ist aber Debian 13 (trixie): Das Paket enthielt Rückschritte und Pakete, die es auf dem Pi gar
  nicht gibt, das Einspielen scheiterte. Die Debian-Version kommt jetzt aus der Paketliste des Images; ist ein Paket
  älter als im Image, bricht der Bau ab. Zudem plante apt fast jedes Paket auf die gleiche Version «neu» – ins Paket
  kommen jetzt nur echt neuere Versionen und was sie neu brauchen (geprüft gegen die echten Quellen: 13 Pakete statt
  über 800). Der Pi spielt ein Paket für eine andere Debian-Version nicht ein, «Mit Internet holen» nimmt die Quellen
  der eigenen Version, und die Verwaltung zeigt bei «Fehler» den Grund. Die CI rechnet für jedes Image einzeln
  (`deploy/os-pakete/`) und legt alles zusammen, nicht nur gegen das neuste – sonst fehlten Updates, die das
  neue Image schon hat, auf Pi mit älterem Image. Wer 1.1.0 oder eine Testversion davor
  eingespielt hat, bekommt die Updates des Betriebssystems mit 1.1.2.

## [1.1.1]

Nicht erschienen (das Update-Paket liess sich nicht bauen) – alle Korrekturen kommen mit 1.1.2.

## [1.1.0]

### Neu
- **Preis beim Kassieren im Tagesabschluss.** Das Handheld schickt mit jeder Bestellung das Total und die Zeit, mit
  denen kassiert wurde. Wurde ein Preis geändert, während die Bestellung offline wartete, steht die Abweichung im
  Protokoll, in der Bestellung und im Tagesabschluss (Seite und PDF) – die Differenz in der Kasse ist erklärbar.
  Die Bestellung zeigt auch, wann am Handheld kassiert wurde, wenn sie später ankam.
- **Optionen auf dem Server geprüft.** Fehlt eine Pflichtauswahl oder gibt es eine Auswahl nicht mehr, geht die
  Bestellung weiter durch (Offline-Puffer), das Handheld zeigt einen Hinweis, das Protokoll einen Eintrag.
- **Storno am Handheld:** Hinweis, dass die Restmenge nicht zurückgebucht wird.
- **Gateway, DNS & Zeitserver einstellbar.** Geräte & Netz › Netz & Internet, oben: **automatisch** (wie bisher:
  mobiler Router oder der Pi), **fester Router** (z.B. Firewall im Firmennetz, mit eigenen DNS-Servern) für die Pi und
  die Handhelds, oder **ohne Internet** (geschlossenes Netz); ein eigener Zeitserver in jeder Art. Gespeichert in
  `festpos.conf` (`GATEWAY`, `DNS`, `NTP`), gilt schon beim Start; die Pi übernehmen eine Änderung selbst, ohne
  Neustart, mit Stand pro Pi. Auch bei der Ersteinrichtung (unter «Erweitert») und beim Netz-Umzug (vorgeschlagen,
  umgerechnet, änderbar; die Checkliste nennt die neue Adresse des Routers).
- **Netz im Betrieb umziehen.** Geräte & Netz › Pi › «Netz umziehen …»: planen (Prüfung, Checkliste was automatisch und
  was von Hand geht), neue CA für das neue Netz (Server-Schlüssel und Gerätezertifikate bleiben), CA über Fully auf die
  Handhelds, alle Pi stellen gleichzeitig um (rqlite mit den neuen Adressen), Adressen in Einstellungen, Druckern und
  DHCP-Zuteilungen umgerechnet. Bestätigt wird über die neue Adresse innert 10 Minuten, sonst stellen alle Pi selbst
  zurück. Die alten Adressen bleiben 24 Stunden mit den alten Zertifikaten (Handhelds, die aus waren). Sicherungen aus
  dem alten Netz werden umgerechnet, ihre Schlüssel nie eingespielt.
- **Netz bei der Ersteinrichtung frei wählen.** Netz mit Grösse (z.B. `10.20.0.0/22`, /16 bis /27), Adressen der Pi und
  DHCP-Bereich; die Seite zeigt den Umfang und schlägt passende Adressen vor, geprüft wird auf Überschneidungen (auch
  mit dem Druckernetz). `festpos.conf` hat dafür `NET`; ältere Dateien mit `NET_PREFIX`/`NET_CIDR` gehen weiter.
  Firewall, DHCP, Zeitserver, Zertifikate und die Vorschläge in der Verwaltung rechnen mit dem gewählten Netz.

### Sicherheit
- **Kassenbuch und Bestellung genauer geprüft.** Teilzahlungen «Payrexx» vom Handheld zählen nur, soweit eine bestätigte
  Kartenzahlung der Bestellung sie deckt (sonst wie die Zahlart der Bestellung) – wie schon bei der Zahlart der
  Bestellung. Teilzahlungen werden im Schreibbefehl gegen das Total und einen Abschluss geprüft (ein Storno
  dazwischen lässt keine Überzahlung zurück), das Protokoll nennt nur, was wirklich geschah. Ein Zahlungsschlüssel
  eines anderen Tisches oder einer anderen Bestellung wird mit 409 abgelehnt statt still übergangen; die Schlüssel
  am Handheld entstehen aus kryptographischem Zufall. Dieselbe Bestellnummer mit anderem Inhalt lehnt der Server ab.
- **Hinweise in der Übersicht:** Gerätezertifikate aus (jedes Gerät im WLAN kann bestellen) und, bei 3 Pi, Datenbank
  zwischen den Pi unverschlüsselt (`RAFT_TLS=0`).
- **Korrekturen nach Review:** Eine unlesbare Liste zurückgezogener Update-Schlüssel sperrt alle Schlüssel (statt sie
  zu übergehen); beim Schlüsselwechsel zuerst die neuen ablegen. Zweiter Faktor: ein eingeschalteter lässt sich nicht
  mit der Sitzung allein ersetzen, jeder Code gilt auch bei gleichzeitigen Anfragen nur einmal. Bootloader: Werte aus
  EEPROM-Abschnitten, die für diesen Pi nicht gelten, zählen nicht. Geheimnisse der Einstellungen werden erst
  verschlüsselt geschrieben, wenn alle Pi die neue Version haben (das Umschlüsseln startete im Betrieb bisher nie).
  Firewall: zuerst die strengen Regeln laden, dann DNS; Zähler bleiben über ein Neuladen erhalten. Sicherheitsupdates:
  jede Paketquelle muss aktuell sein, abgebrochene Installationen werden zuerst repariert. Boot-Partition: nach einem
  Neustart jede Prüfsumme neu rechnen.
- **Daten verschlüsselt, Schlüssel im Chip des Pi.** Datenbank, Druckaufträge, Gastdaten und alle Geheimnisse
  (`CLUSTER_SECRET`, Notfall-Passwort, Tunnel-Token, `server.key`, `device-ca.key`) liegen in einem verschlüsselten
  Container (LUKS2, AES-XTS) auf der bestehenden Partition; in `festpos.conf` steht dafür nur noch `im-container`, ein
  am PC neu eingetragener Wert wird beim nächsten Start übernommen. Der Schlüssel liegt einmalig im Chip des Pi (OTP) –
  eine gestohlene Karte ist ohne genau diesen Pi unlesbar. Ausnahme: Kann ein Pi keinen Schlüssel im Chip speichern
  (älteres Modell oder alte Firmware), liegt er auf der Karte – verschlüsselt, aber mit der Karte allein lesbar; die
  Verwaltung zeigt das an. Neue Pi verschlüsseln sich beim ersten Start selbst (vorläufig, bis ihr
  Wiederherstellungs-Schlüssel in der Verwaltung gesichert ist; bis dahin ist die Karte allein lesbar); bestehende Pi werden unter Geräte &
  Netz › Pi «Umstellen …» umgestellt (Schlüssel drucken, zwei Neustarts, Rückfall bei einem Fehler). Mit dem
  Wiederherstellungs-Schlüssel lässt sich die Karte eines defekten Pi in einem anderen Pi oder am Linux-PC lesen.
  Arbeitskopien der Geheimnisse (`/etc/festpos/env`, `tls`, Tunnel, Schlüssel des Gästedienstes) liegen nur noch im
  Arbeitsspeicher. Das Update-Paket bringt `cryptsetup` für ältere Images mit.
- **Sicherheitsupdates für das Betriebssystem.** Das Update-Paket bringt die Sicherheitsupdates von Debian und
  Raspberry Pi für die Pakete des Images mit (in der CI aus den offiziellen, signierten Quellen geholt); jeder Pi spielt
  sie nach dem FestPOS-Update ohne Internet ein und repariert ein unterbrochenes apt beim nächsten Start selbst.
  Wartung › Update zeigt pro Pi Stand, Ergebnis, Kernel und «Neustart nötig»; mit Internet geht es auch direkt (nur
  Sicherheitsquellen). Hinweis in der Übersicht, wenn der Stand älter als 6 Monate ist. Grenze für das Paket: 600 MB.
- **Saison abschliessen.** Unter Tagesabschluss entsteht ein verschlüsseltes Archiv aller Tagesabschlüsse und
  Quittungen der Saison (unverändert, mit Prüfsummen, dazu jeder Abschluss als PDF). Nach dem Sichern auf den
  USB-Stick (zurückgelesen) oder dem Herunterladen und Wiederhochladen löscht FestPOS die Quittungen samt Gastdaten
  auf dem Pi; die Nummern laufen weiter. Erinnerung in der Übersicht nach 3 Monaten. Am PC: `tools/archiv.py`.
- **Quittung über CHF 400 nur mit Name und Ort** des Gastes (Art. 26 MWSTG) statt der ganzen Adresse.
- **Firewall ins Internet mit drei Modi.** Die Pi selbst verbinden sich nur noch mit Payrexx, Cloudflare (Tunnel,
  Paketquelle), GitHub, den Paketquellen von Debian und Raspberry Pi, Zeitservern und DNS; alles andere wird
  verworfen und gezählt (Netz & Internet › Firewall, pro Pi mit dem zuletzt verworfenen Ziel). «Beobachten» erlaubt
  alles und zählt nur, «Offen» wie bisher – beide höchstens 24 Stunden. Die Handhelds sind nicht betroffen.
- **Sicherheitsereignisse in der Verwaltung.** SSH-Anmeldungen (Benutzer, Adresse), `sudo`, Neustarts, geänderte
  Dateien auf der Boot-Partition (Prüfsumme beim Start), abgewiesene fremd signierte Updates, Anmeldesperren und
  Notfall-Logins stehen im Protokoll (Häkchen «Nur Sicherheit») und als gelbe Karte oben in der Übersicht, bis
  jemand «Gesehen» klickt – auf allen Pi, innert einer Minute. Gesammelt vom neuen root-Dienst `festpos-ereignisse`.
- **Zweiter Faktor und Bestätigung für kritische Aktionen.** Wer die Rolle Admin hat, richtet nach der Anmeldung einen
  zweiten Faktor ein: einen Code aus einer Authenticator-App (QR-Code, dazu 10 Wiederherstellungs-Codes zum
  Ausdrucken). Dreimal geht «Später», danach ist die Verwaltung bis zum Einrichten gesperrt. Für welche Rollen er
  Pflicht ist, steht unter Benutzer › Zugriff (Standard: Admin); alle anderen schalten ihn freiwillig ein
  (Benutzermenü › Zweiter Faktor). Ein Admin setzt ihn bei verlorenem Handy zurück. Kritische Aktionen – Update
  verteilen und zurück, Update aus dem Internet, Benutzer und Rollen, Netz, Drucker-Netz, Sicherung einspielen,
  Bestellungen löschen, neues Sicherungs-Passwort, Kartenpaket und Karte schreiben, Zugriffs-Einstellungen – verlangen
  Passwort und Code nochmals; die Bestätigung gilt 5 Minuten (auf allen Pi) und steht im Protokoll. Mit zweitem
  Faktor geht Basic Auth nur noch zum Lesen. Der Notfall-Login bleibt ohne zweiten Faktor (nur im FestPOS-Netz).
- **Verwaltung: Abmelden nach Inaktivität** statt fester 12 Stunden: Ohne Bedienung endet die Anmeldung nach 30 Minuten
  (einstellbar 10–120 Minuten unter Benutzer › Zugriff auf die Verwaltung), eine Minute vorher fragt die Verwaltung
  «Noch da?». Klicken, Tippen und Eingaben verlängern, das automatische Aktualisieren nicht. Die Frist prüft der Server
  (im Sitzungs-Token, auf allen Pi gleich); die Höchstdauer bleibt 12 Stunden. Rolle Anzeige (Statusanzeige) bleibt
  angemeldet.
- **Ersteinrichtung: `ca.key` nur verschlüsselt.** Der Schlüssel der Zertifizierungsstelle geht nur noch mit einem
  Passwort verschlüsselt hinaus (mindestens 12 Zeichen, PKCS#8 mit AES-256 und 600 000 PBKDF2-Runden – liest
  OpenSSL) – als Download oder direkt auf einen USB-Stick am Pi (`festpos-ca/`). `make-certs.sh` erzeugt neue CAs
  ebenfalls verschlüsselt und fragt beim Erneuern des Server-Zertifikats nach dem Passwort
  (`FESTPOS_CA_PASS_FILE` für Skripte); ein älterer, unverschlüsselter `ca.key` geht weiter, mit Hinweis.
- **Notfall-Passwort nur als Prüfwert.** In `festpos.conf` steht statt des Passworts ein Prüfwert (scrypt,
  `ADMIN_PASSWORD_HASH`); ein Passwort im Klartext wandelt der Pi beim nächsten Start um, ohne Handgriff. Neu
  mindestens 16 Zeichen (die Ersteinrichtung schlägt eines vor); kürzer sperrt den Notfall-Login, sobald es einen
  eigenen Admin-Benutzer gibt, sonst nur Warnung. Der Notfall-Login geht nur noch aus dem FestPOS-Netz oder am Pi
  selbst und steht jedes Mal im Protokoll. Sitzungen hängen nicht mehr am Klartext-Passwort. Sicherungen tragen den
  Prüfwert.
- **Herkunftsnachweis und Paketliste für Releases.** Der Release-Workflow erstellt für ZIP, Image, App und
  Paketlisten einen Herkunftsnachweis von GitHub (`gh attestation verify festpos.zip -R T-0-N/FestPOS`) und legt
  eine SBOM (CycloneDX) für `festpos.zip` und das Image bei (Python-Pakete, rqlite, beim Image alle Debian-Pakete).
  Dependabot meldet neue Versionen der Python-Pakete, der Android-App und der GitHub Actions.
- **Update-Schlüssel zurückziehen und ersetzen.** Fingerabdrücke in `festpos-update-zurueckgezogen.txt` (Boot-Partition)
  gelten nie mehr, auch nicht für ein Paket vom USB-Stick. Ein vertrauenswürdig signiertes Paket kann in
  `deploy/update-keys/` neue Schlüssel und Rückzüge mitbringen; der Pi übernimmt sie nach dem Einspielen. Eine
  `.sig`-Datei darf mehrere Signaturen enthalten (alter und neuer Schlüssel). Ablauf in `SECURITY.md`.
- **Alle gespeicherten Geheimnisse verschlüsselt.** Sicherungs-Passwort, Fully-, WLAN- und Router-Passwort,
  Kiosk-PIN, Fully-Lizenz, Token für ein privates Repo, Payrexx-Schlüssel und Tunnel-Token liegen mit AES-GCM
  verschlüsselt in der Datenbank, mit einem eigenen Schlüssel pro Zweck (aus `CLUSTER_SECRET`). Bestehende Werte
  schreibt FestPOS um, sobald alle Pi die neue Version haben; Sicherung einspielen und Kartenschreiben gehen weiter.
- **Pi startet nur von der SD-Karte, Bluetooth aus, keine Anmeldung am Bildschirm.** `festpos-haertung` stellt bei
  Ersteinrichtung, Start und Update den Bootloader auf «nur SD-Karte» (`BOOT_ORDER=0xf1`, keine
  Netzwerk-Installation; wirkt nach dem nächsten Neustart), schaltet Bluetooth ab und nimmt an der Konsole keine
  Anmeldung mehr an (Hinweistext und Einrichtungscode bleiben sichtbar). Verwaltung › Geräte & Netz › Pi zeigt den
  Zustand pro Pi und warnt, solange ein Pi noch von USB startet (auch in der Übersicht). Rückgängig mit einer
  Wiederherstellungs-Karte (Anleitung).

### Behoben
- **Sicherheitsupdates aus dem Update-Paket wurden nie eingespielt.** apt installiert mit `--no-download` keine
  Paketdateien («Pathname to install is not absolute»). Eingespielt wird jetzt mit leerer Quellenliste: apt sieht nur
  das Installierte und die Dateien des Pakets und lädt nichts. Die Reparatur danach (`apt-get -f install`) entfernt
  nie mehr Pakete (`--no-remove`) – sie konnte z.B. NetworkManager entfernen; müsste etwas weg, steht der Stand auf
  «fehlgeschlagen». «Abgebrochen, repariert» nur noch, wenn apt mitten im Einspielen abbrach und danach alle Pakete
  auf dem Stand sind; «Mit Internet holen» meldet zurückgehaltene Pakete als «fehlgeschlagen» statt «in Ordnung».
- **Internet «dauerhaft verbunden»: schneller ein anderer Weg.** Startet der Pi mit dem WLAN neu oder verliert er es,
  verbinden die anderen Pi nach ein bis zwei Minuten neu, statt drei Prüfungen abzuwarten; wer jetzt die
  VIP hat, geht selbst ans WLAN. Ein Pi, dessen eigene Prüfung scheitert, wird nicht mehr als Weg gewählt.
- **Wartung › Wiederherstellen lud auf den Pi nicht** (Fehler im Punkt «Sicherung auf USB-Stick», sobald die
  Sicherung eingerichtet ist).
- **Internet «dauerhaft verbunden» bricht nach Neustart oder Update nicht mehr ab.** Nach einem Neustart der App (auch
  beim Update) übernimmt sie die bestehende Verbindung, statt sie abzubauen; während eines Updates bleibt der Funk an,
  und Internet-Aufträge laufen in einem eigenen Dienst (`festpos-update-netz`), statt hinter dem Update zu warten.
  «Online» heisst jetzt DNS **und** HTTPS; neu verbunden wird erst nach 3 Fehlversuchen, danach mit wachsender Pause
  (1 bis 15 Minuten). Der Grund steht in der Verwaltung (mit letztem und nächstem Versuch) und auf der Statusanzeige.
  Weg «Router im Netz»: Route und DNS über NetworkManager (bleiben, wenn eth0 kurz weg war; Rückfall auf den alten
  Weg). WLAN: Land CH im Image und beim Verbinden, Suche bis 30 s, mit 3 Pi nur der Pi mit der VIP am Hotspot.

### Geändert
- **Kassenbuch aufgeteilt:** Rechnung ohne Datenbank in `app/ledger_calc.py`, PDF in `app/ledger_pdf.py` (ohne
  Änderung im Verhalten). Die Schranken der App (Handy-Port, Verwaltungs-Port, Sperrliste, Kopfzeilen) laufen als eine
  ASGI-Middleware statt acht einzelner Schichten. Die Kennzahlen der Übersicht lesen die ganze Saison nur noch, wenn
  eine Bestellung oder ein Storno dazukam. Typprüfung (mypy) für die Kassen-Module und alle Bugbear-Regeln von ruff in
  `tools/check.sh`.
- **Python-Pakete und GitHub Actions aktualisiert:** Pillow 13.0, ReportLab 5.1, python-multipart 0.0.34, Starlette
  1.10, Pydantic 2.14.4 und weitere; in der CI checkout 7, setup-python 7, setup-java 6 und attest-build-provenance 4.
- **Einfache Statusanzeige** (`/status-einfach`, iPad mini mit iOS 9): aktualisiert sich ohne weisses Aufblitzen –
  ein kleines Skript (ES5, für Safari 9) holt alle 10 s nur den Inhalt und tauscht ihn aus, statt die ganze Seite neu
  zu laden. Ohne Verbindung zum Server erscheint ein Hinweis und die Anzeige wird abgedunkelt; nach einem Update lädt
  sie sich selbst neu. Ohne JavaScript wie bisher mit Neuladen.

## [1.0.0]

Erste öffentliche Version.

### Enthalten
- **Bestell-App** für Android-Handhelds (Fully Kiosk): Tisch per Ziffernblock, Tischplan oder QR-Code, Produkte nach
  Kategorie mit Optionen, Ausgang ohne Verbindung (wird nachgesendet), Verlauf, Rechenhilfe, Teilen und Einzeln
  kassieren, Trinkgeld, offene Tische, Ausverkauft und Restmengen.
- **Bondruck** auf Epson TM-T20III (ESC/POS, Port 9100): Küchen- und Getränkebons pro Station, Quittung mit
  fortlaufender Nummer und Prüfsumme, Nachdruck als KOPIE, MWST optional, Bon-Baukasten mit Vorschau.
- **Kassenbuch**: Zahlart, Storno als Gegenbuchung, Tagesabschluss mit Kassensturz, verketteten Prüfsummen, PDF und
  CSV, Protokoll. Keine zertifizierte Registrierkasse.
- **Verwaltung** im Browser: Produkte, Tische, Drucker, Handhelds (Gerätezertifikate, Fully-Fernverwaltung), Benutzer
  und Rollen, Sicherung auf USB-Stick, Statusanzeige.
- **Betrieb**: ein Raspberry Pi 5 oder drei Pi mit rqlite-Cluster (ausfallsicher), fertiges Image für den Raspberry Pi
  Imager, Ersteinrichtung im Browser, weitere Karten schreibt der Pi selbst.
- **Updates**: signiertes Update-Paket über die Verwaltung, einen USB-Stick oder aus dem Internet (GitHub-Release);
  Pi für Pi mit automatischem Rückfall. Bringt Python-Pakete und rqlite mit (ohne Internet am Pi).
- **Optional**: Karte/TWINT mit NFC am Handheld und QR-Bestellung am Tisch über Payrexx (siehe unten), Tunnel über
  Cloudflare (`cloudflared` installiert jeder Pi bei Bedarf selbst).
- Oberfläche in Deutsch, Englisch, Französisch, Italienisch und Rumantsch Vallader.

### Bekannte Einschränkungen
- **Payrexx ist ungetestet.** Alles mit Payrexx (Karte/TWINT mit NFC samt App «FestPOS Tap», QR-Bestellung am Tisch,
  Rückerstattungen) lief noch nie gegen ein echtes Payrexx-Konto. Vor dem Einsatz: `docs/testplan-payrexx.md`.

### Umstieg von einer Version vor 1.0
Pi mit einer früheren Version (Format `JJJJ.M.T-N`) brauchen zuerst die Version `2026.10.10-102` oder neuer; sie kennt das neue
Versionsformat und nimmt danach `1.0.0` an.
