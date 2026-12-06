---
title: Einstellungen
description: Für Admins – Sperrtage und Feiertage, die Haltezeit des Warenkorbs, eigene Texte und Versandzeiten der Mails, Inhaltsseiten, Datenverzeichnis, Import und Export des Katalogs und der Papierkorb.
---

# Einstellungen

Administration → **Einstellungen** bündelt alles, was für die ganze
Installation gilt.

## Sperrtage und Feiertage

An einem **Sperrtag** ist keine Abholung und keine Rückgabe möglich;
stunden- und eintägige Buchungen gibt es an ihm nicht. Mehrtägige Zeiträume
dürfen über einen Sperrtag hinweggehen. Ausleihende sehen ihn im Kalender mit
einem Schloss.

![Seite „Sperrtage“: oben „Gesetzliche Feiertage“ mit Land DE, Bundesland NI und dem Knopf „Speichern & Feiertage laden“, darunter das Formular mit Von, Bis (optional), Geltungsbereich „Alle Pools (systemweit)“ und Grund sowie die Liste: Betriebsausflug und Inventur im Medienlabor, Erster und Zweiter Weihnachtstag in allen Pools](../bilder/admin-sperrtage.png)

**Gesetzliche Feiertage**
:   Trage **Land** und **Bundesland / Region** ein (z. B. DE und NI) und
    klicke **Speichern & Feiertage laden**. Ausleihbar trägt die
    gesetzlichen Feiertage als systemweite Sperrtage für den ganzen
    Buchungshorizont ein – so weit, wie der Pool mit dem längsten Horizont
    Buchungen erlaubt. Zum Aktualisieren erneut speichern. Einzelne
    Feiertage kannst du in der Liste entfernen, wenn trotzdem geöffnet ist.

**Eigene Sperrtage**
:   **Von**, optional **Bis**, der **Geltungsbereich** – **Alle Pools
    (systemweit)** oder ein einzelner Pool – und optional ein **Grund**,
    z. B. „Betriebsferien“. Dann **Sperrtag hinzufügen**. Vergangene
    Sperrtage blendet die Liste aus; du kannst sie wieder einblenden.

!!! warning "Was mit bestehenden Buchungen passiert"
    Fällt ein neuer Sperrtag auf vorhandene Buchungen, passt Ausleihbar sie
    an: Eine Abholung am Sperrtag rückt auf den nächsten offenen Tag, eine
    Rückgabe am Sperrtag ebenso. Passt der verschobene Zeitraum nicht mehr
    auf den Gegenstand, nimmt Ausleihbar einen freien gleichen Gegenstand,
    sonst wird die Buchung storniert. Eintägige und stundenweise Buchungen
    am Sperrtag werden storniert. Die Betroffenen bekommen eine Mail, und
    du siehst, wie viele Buchungen umgebucht und storniert wurden.

Sperrtage für einen einzelnen Pool kannst du auch direkt im
[Pool-Formular](katalog.md#pools) pflegen.

## Warenkorb

Legt jemand ein Produkt in den Warenkorb, ist ein Gegenstand für ihn
reserviert. Die **Warenkorb-Haltedauer (Minuten)** bestimmt, wie lange
(ohne eigene Einstellung 30 Minuten). Jede Aktion im Warenkorb erneuert die
Frist; läuft sie ab, ist der Gegenstand wieder frei. Abgeschickte Buchungen
betrifft das nicht. Wie das für Ausleihende aussieht, steht in
[Reserviert – aber nicht ewig](../anleitung/warenkorb.md#reserviert--aber-nicht-ewig).

## Benachrichtigungen

Hier passt du die Mails an Ausleihende an. Die persönliche Anrede, die
Buchungsnummer, die Buchungsdetails und der Link bleiben immer drin; dein
Text wird darum herum eingefügt.

![Seite „Benachrichtigungen“: links die Versandzeit für gesammelte Bestätigungen (17:00) und die Felder für Einleitungs- und Schlusstext bei eingehenden Reservierungen, jeweils DE/EN; rechts die Auswahl der Mails (Reservierung eingegangen, Bestätigung, Umbuchung, Storniert, Erinnerung, Gegenstand defekt, Gegenstand fehlt, Abholerinnerung), die Vorschausprache und die Live-Vorschau mit Musterdaten](../bilder/admin-benachrichtigungen.png)

**Versandzeit für gesammelte Bestätigungen**
:   Bei Bestellungen über mehrere Pools sammelt Ausleihbar
    Teilbestätigungen und verschickt sie zu dieser Uhrzeit
    ([mehr dazu](tagesuebersicht.md#buchungen-bestätigen)).

**Eigene Texte**
:   Je Mail gibt es passende Felder, etwa Einleitungs- und Schlusstext bei
    eingehenden Reservierungen, eine Begründung und einen zusätzlichen
    Absatz bei Umbuchung oder Stornierung wegen eines Sperrtags, einen
    Absatz in den Überfällig-Erinnerungen (z. B. „Verspätete Rückgaben können
    zu einem Strike führen.“) und in der Mail, wenn ein reservierter
    Gegenstand ausfällt. Alle Felder sind optional und haben Deutsch und
    Englisch. Ist eine Sprache leer, nimmt Ausleihbar die andere; sind
    beide leer, den eingebauten Standardtext.

**Erinnerung vor der Abholung**
:   **Abholerinnerung einen Tag vorher senden** schaltet die Mail am Vortag
    der Abholung ein oder aus. Sie enthält Adresse, Öffnungszeiten und
    Wegbeschreibung. Die **Versandzeit** legt fest, ab wann am Vortag sie
    rausgeht; dazu kommt ein optionaler eigener Text, etwa „Bitte bring
    deinen Studierendenausweis mit.“

**Erinnerungen bei Überfälligkeit**
:   Getrennt für **verpasste Abholung** und **verpasste Rückgabe**: ein
    Schalter, die **Anzahl** der Erinnerungen (1–10), der **Abstand** in
    Tagen (1–14) und ein optionaler eigener Text. Standard: eine Mail am
    Tag nach der verpassten Abholung, bis zu drei tägliche Mails bei
    überfälliger Rückgabe. Gezählt wird je Gegenstand (höchstens „Anzahl“
    Erinnerungen je Gegenstand). Nach der letzten Rückgabe-Erinnerung eines
    Gegenstands plus einem Abstand bekommt zusätzlich die Kontaktadresse
    des Pools einmal je Gegenstand eine Mitteilung; gleichzeitig fällige
    Gegenstände stehen in einer Mail je Buchung und Pool (siehe
    [Pools](katalog.md#pools)). Ob ein Produkt Erinnerungen auslöst, stellst
    du am [Produkt](produkte.md) ein.

**Vorschau**
:   Rechts siehst du jede Mail mit Musterdaten, auf Deutsch oder Englisch.
    Farben zeigen, was von dir kommt (**Dein Text**), was aus dem Pool
    (**Aus dem Pool**) und was automatisch eingesetzt wird.

Hinweise, die nur einen Pool betreffen, pflegst du am Pool
(**Hinweis in Bucher-Mails**, siehe [Pools](katalog.md#pools)). Welche Mails
Ausleihende bekommen, steht in
[E-Mails und Erinnerungen](../anleitung/mails.md).

## Seiten

Unter **Seiten** pflegst du Inhaltsseiten wie Impressum oder Datenschutz.
Jede Seite hat einen **Titel**, ein **URL-Kürzel**, einen formatierten
**Inhalt** (Deutsch und Englisch) und ist **Veröffentlicht** oder
**Entwurf**. Mit **In Fußzeile anzeigen** erscheint sie als Link in der
Fußzeile; die Reihenfolge stellst du mit **Neu anordnen** ein.

Zwei eingebaute Seiten haben eigene Formulare:

- **Startseite** – der Begrüßungstext für Besucher, die nicht angemeldet
  sind. Darunter listet Ausleihbar automatisch die Pools mit ihren Bildern.
  Das **Verleih-Logo** wird in der Verleih-Kopfzeile angezeigt, für alle.
- **Verleih-Startseite** – was Angemeldete auf der Startseite sehen:
  ob die Zeilen **„Gerade beliebt“** und **„Neu dazugekommen“** erscheinen
  und wie viele Tage neue Produkte das Label „Neu“ tragen.

!!! note "Datenschutzerklärung pflegen"
    Die Datenschutzseite wird von Hand geschrieben; Ausleihbar erzeugt sie
    nicht. Sie ist zu prüfen, wenn sich ändert, welche Daten gespeichert werden, etwa bei einer
    neuen Datenaufbewahrungsregel ([Datenaufbewahrung](personen.md#datenaufbewahrung)).
    Die Übersicht der verarbeiteten Daten dagegen entsteht aus dem Programm,
    siehe [Datenverzeichnis](#datenverzeichnis-und-datenschutzseite).

## Datenverzeichnis und Datenschutzseite

Unter dem Text der Seite **Datenschutz** zeigt Ausleihbar automatisch die
**Übersicht der verarbeiteten Daten** als Karten: je Bereich Daten, Zweck,
Rechtsgrundlage und Speicherdauer, dazu „Was nicht gespeichert wird“.
Sie kommt aus dem Programm und kann nicht von den tatsächlich gespeicherten
Daten abweichen. Optionale Bereiche wie Desksharing, Kurs-Pools,
Türschilder, KI oder Übersetzung erscheinen nur, solange die Installation
sie nutzt oder noch Daten dazu speichert. Rechtsgrundlage und
Speicherdauer sind Entwürfe: Stimme sie mit eurer Datenschutzbeauftragten
oder eurem Datenschutzbeauftragten ab.

![Hinweiskarte auf der Administrationsseite: „Das Datenverzeichnis der Datenschutzseite hat sich geändert“, „Das Datenverzeichnis wurde noch nicht geprüft“, dazu „Datenschutzseite öffnen“ und „Geprüft“](../bilder/admin-datenschutz.png)

Ändert sich das Verzeichnis – etwa nach einem Update oder weil du einen
Bereich einschaltest oder eine Aufbewahrungsfrist änderst –, zeigen
**Administration** und **Seiten** den Hinweis **Das Datenverzeichnis der
Datenschutzseite hat sich geändert**, mit den neuen, entfallenen und
geänderten Einträgen. Öffne die Datenschutzseite, prüfe die Änderungen und
bestätige mit **Geprüft**. Neue Buchungen allein lösen den Hinweis nicht
aus. Der Einleitungstext und der Abschnitt zu den Rechten der Betroffenen
bleiben von Hand geschrieben; eine bereits veröffentlichte Seite fasst
Ausleihbar nicht an, ein alter Inventartext dort bleibt neben dem
Verzeichnis stehen, bis du ihn entfernst.

## Import und Export

**Import / Export** exportiert den Katalog als ZIP-Archiv oder überträgt ihn
in eine andere Installation: Sparten, Kategorien, Produkttypen, Produkte,
Sets, Pools und Inventar, mit Bildern, dazu die Seiten (CMS) sowie die
Einstellungen für Shop und Startseite. **Buchungen, Benutzer und andere
personenbezogene Daten sind nie enthalten.**

- **Export:** **Gesamtsystem exportieren** oder einen einzelnen Pool mit den
  Produkten, die seine Gegenstände brauchen (**Pool exportieren**). Nur das
  Gesamtsystem-Archiv trägt außerdem die **Zugriffsgruppen der Pools**
  (nur Namen, ohne Mitglieder) und die **Struktur der Arbeitsplätze**
  (Gebäude, Etagen mit Plänen, Räume, Plätze, Ausstattung und die
  Einstellungen je Pool). Das Zielsystem muss Version 2.0 haben.
- **Import:** Archiv bis 2 GB wählen und zuerst **Probelauf (Vorschau)**
  ausführen – er zeigt, was neu angelegt, aktualisiert oder umgewandelt
  würde, ohne etwas zu speichern. Vorhandene Einträge erkennt Ausleihbar an
  ihrem Schlüssel (Name, Inventarnummer …) und aktualisiert sie; fehlende
  legt es neu an.

!!! note "Umzug von Arbeitsplätzen und Gruppen"
    Fehlende Gruppen legt der Import **leer** an – Mitglieder trägst du von
    Hand ein. Die Desksharing-Einstellung eines Pools kommt **ausgeschaltet**
    an, wenn er nur „Alle Angemeldeten“ oder eine Kursgruppe als Gruppe
    hat. Ein Import öffnet nie einen bestehenden Pool für „Alle
    Angemeldeten“. Gedruckte Arbeitsplatz-Etiketten kodieren die Adresse
    des alten Servers: auf dem neuen **neu drucken**. Nie enthalten sind
    Buchungen, Abwesenheiten, Anfragen, feste Plätze, Profile, Favoriten,
    Kurs-Verknüpfungen sowie Türschilder und Infotafeln (neu koppeln).
    Vorsicht bei einem laufenden System: Ein erneuter Import ersetzt die
    Zugriffsgruppen jedes Raums und Platzes im Archiv; nutze zuerst den
    Probelauf.

!!! warning "Kein Ersatz für eine Datensicherung"
    Das Archiv enthält nur Katalog, Seiten und Einstellungen. Für eine
    vollständige Sicherung ist ein Backup von Datenbank und Mediendateien (siehe
    [Installation](../installation.md)) nötig.

Den Bestand aus **leihs** übernimmt ein Kommandozeilenbefehl der
Installation; Details stehen in der
[leihs-Anleitung im Repository](https://github.com/virtUOS/ausleihbar/blob/main/docs/leihs-import.md).
Das Archivformat – auch für Gruppen und Arbeitsplätze – beschreibt
[data-transfer.md](https://github.com/virtUOS/ausleihbar/blob/main/docs/data-transfer.md).

## Papierkorb

Gelöschte Sparten, Kategorien, Produkttypen, Produkte, Gegenstände, Sets
und Pools landen zuerst im **Papierkorb**. Dort siehst du, wer sie wann
gelöscht hat und wann sie automatisch endgültig gelöscht werden.

- **Wiederherstellen** holt einen Eintrag zurück.
- **Endgültig löschen** bzw. **Papierkorb leeren** entfernt Einträge sofort –
  das lässt sich nicht rückgängig machen.
- Unter **Aufbewahrung** legst du fest, wie viele Tage gelöschte Einträge
  aufbewahrt werden (ohne eigene Einstellung 30).
