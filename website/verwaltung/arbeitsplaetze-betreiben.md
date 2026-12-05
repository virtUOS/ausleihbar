---
title: Arbeitsplätze betreiben
description: Desksharing im Alltag steuern – Öffnungszeiten, Freigabe ungenutzter Buchungen, Buchungsfenster, Assistenz, Abwesenheiten, QR-Etiketten, Statistik, Aufbewahrung und Datenschutz.
---

# Arbeitsplätze betreiben

Ist die Struktur
[eingerichtet](arbeitsplaetze-einrichten.md), steuerst du den Betrieb im
Bereich **Arbeitsplätze** → **Verwaltung**. Was Mitarbeitende dabei sehen,
steht unter [Arbeitsplätze buchen](../anleitung/arbeitsplaetze.md). Wer was
darf: Die **Einstellungen**, die **Statistik** und die **QR-Etiketten**
sind Sache der Verleihenden des Pools und der Admins; **Abwesenheiten**
und das Buchen für andere sind außerdem der **Assistenz** vorbehalten.

## Die Einstellungen eines Pools

![Der Reiter Einstellungen: „Desksharing in diesem Pool“ mit aktiviertem Häkchen, der Assistenz-Gruppe und den Öffnungszeiten je Wochentag](../bilder/arbeitsplaetze-einstellungen.png)

Im Reiter **Einstellungen** gelten alle Werte **je Pool**. Änderungen
gelten nach **Einstellungen speichern**.

### Öffnungszeiten

Unter **Öffnungszeiten** legst du je Wochentag fest, ob der Pool
**Geöffnet** ist und von wann bis wann – in **vollen Stunden zwischen 06:00
und 20:00**. Standard: Montag bis Freitag 06:00 bis 20:00, Wochenende
geschlossen. An geschlossenen Tagen kann nicht gebucht werden. Gesetzliche
Feiertage und [Sperrtage](einstellungen.md#sperrtage-und-feiertage), die für
das ganze System oder für den Pool gelten, schließen die Arbeitsplätze
ebenfalls und geben bestehende Buchungen frei.

### Freigabe ungenutzter Buchungen

Damit reservierte, aber nicht genutzte Plätze nicht blockiert bleiben,
checken Mitarbeitende ein ([so geht das](../anleitung/arbeitsplaetze.md#einchecken)).
Was ohne Check-in passiert, stellst du **getrennt für Arbeitsplätze und
Besprechungsräume** ein:

**Karenzzeit, knapp (Minuten)**
:   Standard **15**. Nach dieser Zeit wird eine nicht eingecheckte Buchung
    **freigegeben**, aber nur, wenn Plätze der Art knapp sind.

**Karenzzeit, normal (Minuten)**
:   Standard **60**. Sind Plätze nicht knapp, gilt die Buchung nach dieser
    Zeit als **Potenziell frei**: Die Person behält den Platz, bekommt eine
    Erinnerung, und er wird freigegeben, sobald Plätze knapp werden.

**Knapp, wenn weniger als … frei sind**
:   Standard **2**. Bei weniger freien Plätzen der Art im Pool gelten
    Plätze als knapp.

Eine so freigegebene oder nicht eingecheckte Buchung zählt in der Statistik
einmalig als „nicht erschienen“ – nur als Summe, nie je Person. Wer
**später kommt**, schiebt die Prüfung mit „Ich komme später“ hinaus; wer
seinen **eigenen festen Platz** nutzt, muss nicht einchecken.

!!! note "Läuft im Hintergrund"
    Die Freigabe prüft ein regelmäßiger Hintergrundauftrag (`desks_tick`,
    alle 5 Minuten). Ohne ihn werden Buchungen weder freigegeben noch als
    „Potenziell frei“ markiert; die Einrichtung steht in der
    [Installation](../installation.md).

### Buchungsfenster und Vorausbuchung

Damit niemand Plätze für ein ganzes Jahr sperrt, buchen Mitarbeitende in
einem **Buchungsfenster** (Abschnitt **Buchungsfenster**):

**Zykluslänge (Monate)**
:   1, 2, 3, 4, 6 oder 12; Standard **3**. Zyklen beginnen am 1. Januar, die
    Standardlänge ergibt Quartale. Gebucht werden kann **bis zum Ende des
    laufenden Zyklus**.

**Übergangszeit vor dem nächsten Zyklus (Wochen)**
:   Standard **4**, höchstens 26 und kürzer als ein Zyklus. Ab so vielen
    Wochen vor Zyklusende ist auch der **nächste Zyklus** offen. Darin gibt
    es keine Mengenbegrenzung.

**Vorausbuchung bis (Monate im Voraus)**
:   Standard **12** (1 bis 24, mindestens die Zykluslänge). Darüber hinaus
    darf jede Person noch einzelne Tage buchen – bis zu diesem Horizont,
    zusätzlich begrenzt durch den **Maximalen Buchungshorizont** des Pools ([Pools](katalog.md#pools)).

**Vorausbuchung: Tage pro Person** / **Plätze pro Tag**
:   Standard **15** Tage (1 bis 366) und **10** Plätze pro Tag (1 bis 50),
    jeweils je Person und Pool, Arbeitsplätze und Besprechungsräume
    zusammen. Gezählt werden künftige Buchungen und offene Freigabeanfragen.

Das Fenster und das Kontingent prüft Ausleihbar bei **jedem** Buchungsweg
(Einzel-, Mehrtages-, Serien- und Schnellbuchung), nicht nur im Formular.
**Ausgenommen** sind Umziehen, Tausch und Umbuchungen durch das System
(etwa bei einem Defekt). Bestehende Buchungen jenseits des Fensters,
z. B. alte Serien, bleiben bestehen, zählen aber mit. **Serien** reichen
nur bis zum Ende des offenen Fensters und lassen sich verlängern, sobald
das Fenster weitergewandert ist; Mitarbeitende erinnert Ausleihbar 28 und 7
Tage vor dem Serienende per Mail.

Buchen **Assistenz oder Verleihende für andere**, überschreiten sie Fenster
oder Kontingent mit einer **Warnung** statt einer Ablehnung. Der Horizont
der Vorausbuchung gilt immer.

### Assistenz-Gruppe und Status-Texte

**Assistenz-Gruppe**
:   Wähle die Gruppe, deren Mitglieder für andere buchen und Abwesenheiten
    eintragen dürfen („Keine Assistenz“ schaltet es ab). Angeboten werden
    gewöhnliche Zugriffsgruppen und die Verleiher-Gruppen anderer aktiver
    Pools, etwa das Verleihteam eines Sekretariats. „Alle Angemeldeten“ und
    Kursgruppen sind nicht wählbar; die Gruppe des eigenen Pools brächte
    nichts, deren Mitglieder verwalten ihn ohnehin.

**Status-Texte**
:   Die Auswahlliste für den freiwilligen
    [Status](../anleitung/arbeitsplaetze.md#status) („Gleich zurück“,
    „Mittagspause“ …), höchstens 20 Texte mit je bis zu 30 Zeichen. Wer
    heute einen Platz hat, kann daraus wählen oder einen eigenen Text tippen.

## Assistenz und Verwaltung im Alltag

Die drei Rollen im Betrieb:

| | Admin | Verleihende des Pools | Assistenz |
| --- | --- | --- | --- |
| Für andere Person buchen | ja | ja | ja |
| Abwesenheiten eintragen und löschen | ja | ja | ja |
| Buchungen anderer verschieben oder stornieren | ja | ja | nein |
| Vergangene Tage im Überblick sehen | ja | ja | nein |
| Einstellungen, Statistik, QR-Etiketten | ja | ja | nein |

Wer für eine andere Person gebucht hat, kann diese Buchung oder Serie nur
ändern oder stornieren, solange sie oder er noch Assistenz oder Admin des
Pools ist; die Person wird benachrichtigt.

Verleihende und Admins sehen im Überblick bei einem Tag den Knopf **Buchungen
verwalten**. Damit **verschieben** sie eine Buchung auf einen freien Platz
derselben Art, den die Person buchen darf, oder **stornieren** sie als
Ausnahme mit einer **Pflicht-Begründung**; eine bereits laufende Buchung
wird ab der aktuellen Stunde freigegeben. Die Person wird jeweils per Mail
benachrichtigt. Die Verwaltung handelt über die Buchung und sieht dabei
keine verborgenen Namen (siehe [Datenschutz](#datenschutz-und-aufbewahrung)).

## Abwesenheiten für andere eintragen

Im Reiter **Abwesenheiten** (auch für die Assistenz) trägst du über **Person
als abwesend eintragen** eine **Person** und einen Zeitraum ein. Die
Buchungen der Person in diesem Zeitraum werden freigegeben, ihr fester Platz
steht anderen offen. **Ein Grund wird nicht gespeichert** – nur der
Zeitraum. Die Liste **Aktuelle und kommende Abwesenheiten** zeigt laufende
und künftige Einträge; vergangene erscheinen hier nicht mehr.

Beim Löschen einer Abwesenheit werden bereits freigegebene Plätze **nicht
wiederhergestellt**. Hatten andere inzwischen den festen Platz der Person
gebucht, bleiben diese Buchungen gültig; Ausleihbar meldet, wie viele das
sind.

## QR-Etiketten

Jeder Platz hat einen QR-Code. Wer ihn scannt, checkt in seine Buchung ein
oder bucht einen freien Platz spontan ([so geht das](../anleitung/arbeitsplaetze.md#einchecken)).
Im Reiter **QR-Etiketten** druckst du die Etiketten: Wähle den **Pool**
und das **Format** – Etikettenband (Brother P-touch, 24 oder 36 mm),
Rollen (Brother QL, DYMO) oder einen **A4-Blatt (zum Ausschneiden)** – und
drucke alle Plätze des Pools. Auf jedem Etikett steht „Scannen: buchen oder
einchecken“.

Erzeugst du den Code eines Platzes neu (Menü am Platz im Reiter
**Plätze**), ist der gedruckte Aufkleber ungültig und muss ersetzt werden.

## Statistik

![Die Statistik: Zeitraum-Auswahl und CSV-Download, Kennzahlen für Arbeitsplätze und Besprechungsräume, darunter je eine Auslastungs-Heatmap nach Wochentag und Stunde](../bilder/arbeitsplaetze-statistik.png)

Die **Statistik** zeigt, wie viele Plätze tatsächlich gebraucht werden. Sie
sehen **nur die Verleihenden des Pools und die Admins**. Zeitraum:
**30 Tage**, **90 Tage**, **12 Monate** oder **Eigener Zeitraum** (bis zu
fünf Jahre); **CSV herunterladen** exportiert dieselben Zahlen.

Je Art (**Arbeitsplätze**, **Besprechungsräume**) siehst du:

- **Gebucht (Std.)**, **Eingecheckt (Std.)**, **Nicht erschienen** (Anzahl
  und Stunden),
- **Freigegeben (Std.)** und **Nach Freigabe neu gebucht (Std.)**,
- **Zugewiesen (Std., feste Plätze)**: die Sollstunden fester Plätze,
- die **Auslastung nach Wochentag und Stunde** als Heatmap in Prozent.

!!! info "Was die Statistik nie zeigt"
    Sie liest **keine Personen** aus: Es gibt weder Zahlen je Person noch
    eine Anwesenheitsliste, und der Inhaber einer Buchung wird gar nicht
    abgefragt. **Normale** Arbeitsplätze und Besprechungsräume erscheinen
    nur als **Quote je Art**, nie je Einzelplatz. Nur als **Besonderer
    Platz** markierte Plätze stehen einzeln in der Tabelle **Besondere
    Plätze** – damit der Pool über einen Ausbau entscheiden kann. **Feste
    Plätze** sind nie besonders und zählen immer nur in die Quote.

    Für lange zurückliegende Zeiträume sind die zugewiesenen Stunden zu hoch
    angesetzt: Abwesenheiten werden nach der Aufbewahrungsfrist gelöscht und
    lassen sich dann nicht mehr abziehen.

## Datenschutz und Aufbewahrung

Desksharing ist so gebaut, dass es **keine Leistungs- oder
Verhaltenskontrolle** ermöglicht. Die Regeln im Klartext:

**Wer wen sieht.** Mitglieder eines Pools sehen bei **Arbeitsplätzen**, wer
gebucht hat. Jede Person kann das für sich abschalten
([Namen verbergen](../anleitung/arbeitsplaetze.md#datenschutz-deinen-namen-verbergen)).
Dann sind Name und Kommentar an Arbeitsplätzen für **alle anderen**
verborgen, auch für Assistenz, Verleihende und Admins; sie sehen „Gebucht“
bzw. „Person (verborgen)“ und handeln über die Buchung, ohne den Namen zu
sehen. Eine Person wählst du nur in den Formularen **Für andere Person** und
**Person als abwesend eintragen** aus, indem du ihren Namen selbst eingibst.
**Besprechungsräume** zeigen immer Inhaber und Kommentar. Wer einen Platz nur
über „Alle Angemeldeten“ erreicht, sieht nur die Belegung. Ein freiwilliger
Status folgt dem Namen. Türschilder und Infotafeln zeigen verborgene Namen
ebenfalls nicht.

**Was nicht gespeichert wird.** Kein Abwesenheitsgrund, keine Ortung, keine
automatische Anwesenheitserkennung – Anwesenheit entsteht nur durch eine
bewusste Handlung (Check-in) oder die Buchung. Abwesenheiten sehen nur die
Person selbst, die Assistenz und die Verwaltung des Pools, nie Kolleginnen
und Kollegen.

**Aufbewahrung.** Der Wert **Personen in Reservierungen anonymisieren nach
(Tagen)** im Abschnitt **Aufbewahrung** gilt je Pool; Standard **90 Tage**.
Ein täglicher Hintergrundauftrag (`desks_daily`) räumt auf:

- Bei Buchungen und Serien werden **Person, buchende Person und Kommentar**
  so viele Tage nach dem Ende entfernt; die Buchung bleibt ohne
  Personenbezug für die Statistik. Bei **Arbeitsplätzen von Personen, die
  ihren Namen verbergen**, geschieht das direkt nach dem Ende.
- **Abwesenheiten** werden nach Ende plus Aufbewahrungsfrist gelöscht (bei
  mehreren Pools gilt die kürzeste Frist), Tausch- und Freigabeanfragen,
  sobald ihre Buchung länger als die Frist beendet ist.
- Ein **Status** verschwindet spätestens zum Tagesende.
- Die Statistik-Summen bleiben, ohne Personenbezug.

Das tägliche Aufräumen und die tägliche Übersichts-Mail (ab
`DESKS_SUMMARY_HOUR`, Standard 7 Uhr) laufen im selben Auftrag; ohne ihn
werden personenbezogene Daten vergangener Buchungen nicht entfernt.
Einrichtung: [Installation](../installation.md).

!!! note "Datenschutzseite und Verzeichnis"
    Die Datenschutzseite von Ausleihbar zieht ihre Angaben zu Desksharing aus
    dem Verzeichnis der personenbezogenen Daten; Änderungen daran bestätigt
    die Administration unter **Administration**. Für das Gespräch mit dem
    Personalrat gibt es im Repository die Zusammenfassung
    `docs/desksharing-personalrat.md`.
