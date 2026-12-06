---
title: Türschilder und Infotafeln
description: Für Admins – E-Ink-Türschilder an Räumen und Gegenständen sowie Infotafeln im Browser koppeln, was sie zeigen, wie sie mit Namen und Datenschutz umgehen und wo die Hardware-Anleitung steht.
---

# Türschilder und Infotafeln

Ausleihbar kann seinen Stand auf Bildschirmen vor Ort zeigen: auf
batteriebetriebenen **E-Ink-Türschildern** an Räumen und Gegenständen und
auf **Infotafeln**, großen Farbbildschirmen im Flur. Alles läuft über eine
Seite: Administration → **Verbindungen** → **Türschilder**
(`/admin/displays`). Die Seite ist **nur für Admins**; Verleihende der
Pools sehen die Vorschau eines Raumschilds, aber koppeln nichts.

![Seite „Türschilder“: oben die Knöpfe „Aktualisieren“ und „Türschild koppeln“, darunter die gekoppelten Schilder – ein Gegenstandsschild für eine Sprecherkabine, eine Infotafel „Sekretariat“ und ein Türschild für einen Raum – mit Pool, Display-Größe, letztem Kontakt und Firmware](../bilder/admin-anzeigen.png)

Türschilder und Infotafeln gehören zu [Arbeitsplätzen](arbeitsplaetze-einrichten.md):
Ein Schild für einen Raum braucht einen Pool mit Desksharing. Schilder
an Gegenständen und Infotafeln für Gegenstände gehören dagegen zur
[Nutzung vor Ort](produkte.md#ausleihe) ohne Ausgabe und brauchen
kein Desksharing.

## Koppeln

1. Schalte das Schild ein. Es zeigt einen **Kopplungscode** aus acht
   Zeichen (zehn Minuten gültig). Schalte neue Schilder erst ein, wenn
   du sie koppeln willst: Ein ungekoppeltes Schild fragt den Server
   alle 30 Sekunden.
2. Klicke auf **Türschild koppeln**, gib den Code ein, wähle das **Ziel**
   (einen **Raum**, einen **Gegenstand** oder **Übersicht**) und gib
   optional einen Namen an. Nach etwa einer Minute zeigt das Schild den
   Inhalt.
3. Mit dem Auge siehst du eine **Vorschau** ohne Hardware, mit dem Stift
   änderst du Name, Ziel und Einstellungen, mit dem Papierkorb
   (**Entfernen**) sperrst du ein Schild sofort: Es zeigt dann wieder einen
   Kopplungscode. Ein defektes Schild ersetzt du, indem du es entfernst
   und das neue demselben Raum zuordnest.

Die Liste zeigt je Schild den Pool, die Größe des **Displays**, den
**letzten Kontakt**, die Firmware und die Batterie (wird derzeit nicht
gemessen und steht als „—“). Ein stilles Schild erkennst du am
letzten Kontakt.

## Türschilder an Räumen

Der Server zeichnet das Bild des Schilds; das Schild zeigt es nur an. Das
2,1-Zoll-Schild eignet sich für einzelne Büros, das 5,79-Zoll-Schild für
Besprechungsräume und Büros mit mehreren Arbeitsplätzen.

![Vorschau eines Türschilds im Schwarz-Weiß-Look: links „Gebucht 13:00 – 14:00“, „Teamrunde“ und „Jona Muster · noch nicht eingecheckt“, rechts oben „Freigabe 13:15“ mit „Einchecken“, darunter „Keine weiteren Buchungen“ und „Stand 13:00“](../bilder/tuerschild-vorschau.png)

- **Inhalt:** wer heute an den Arbeitsplätzen des Raums eingecheckt oder
  gebucht ist, was im Besprechungsraum frei ist und wann die nächste
  Buchung beginnt, außerhalb der Öffnungszeiten „Geschlossen“ und die
  nächste Öffnung. Ein QR-Code erscheint nur, wenn etwas buchbar ist.
- **Namen:** Das Schild hängt im Flur und zeigt Namen für alle. Personen,
  die ihren Namen [verborgen](../anleitung/arbeitsplaetze.md#datenschutz-deinen-namen-verbergen)
  haben, erscheinen nie – der Arbeitsplatz steht als „belegt“. Besprechungsräume
  zeigen den Kommentar der Buchung, sonst den Namen des Inhabers oder der
  Inhaberin. Ein freiwilliger
  persönlicher Status steht in einer Zeile unter dem Namen.
- **Tasten:** Mit den Tasten am Schild lässt sich eine Buchung ein- und
  auschecken, und ein freier Besprechungsraum wird spontan belegt
  („Spontan belegt“). Diese Aktionen handeln **als das Schild, nie als
  Person**: Zugriffsgruppen schränken sie nicht ein, beim Auschecken geht
  **keine Mail** raus, und die spontane Buchung hat keine Person. Das
  Protokoll hält Schild, Raum, Platz, Buchung und Zeitpunkt fest, nie die
  handelnde Person. Arbeitsplätze buchst du für dich selbst per QR-Code.

## Schilder an Gegenständen

Ein Schild kann statt an einem Raum an einem **Gegenstand** hängen, der zur
Nutzung vor Ort ohne Ausgabe gebucht wird (Selbstbedienung, z. B. eine
Sprecherkabine oder ein 3D-Drucker). Wähle dazu beim Koppeln den
Gegenstand über die Suche nach Inventarnummer oder Produkt.

- **Zustände:** **Frei**, **Reserviert**, **Verspätet** (Zeitfenster
  hat begonnen, noch nicht eingecheckt; die Frist läuft noch), **In Benutzung**, **Geschlossen**
  oder **Außer Betrieb**, dazu der **Buchungscode**.
- **Nie ein Name.** Das Schild zeigt Zeiten und Buchungscode, nie die
  ausleihende Person. Die Tasten aktualisieren nur das Bild.
- Ein Pool ohne Öffnungszeiten gilt als offen, außer an seinen
  Schließtagen. Ein Sperrtag für den Gegenstand zeigt „Außer Betrieb“;
  wird der Gegenstand ausgemustert, ist das Schild wieder ungekoppelt.
- Das Einchecken geschieht am Handy über den QR-Aufkleber des
  Gegenstands ([Check-in](produkte.md#check-in-bei-selbstbedienung)).

## Infotafeln

Eine Infotafel ist kein E-Ink-Schild, sondern ein **Browser im Kiosk-Modus**
(Raspberry Pi, Tablet, Info-Bildschirm), der die Seite `/board` öffnet,
quer und ohne Anmeldung.

![Infotafel „Wer ist heute da?“: links ein Alphabet zum Blättern, in der Mitte die Liste mit Name, Platz und Status, rechts die Zeitleiste „Besprechungsräume heute“ von 7 bis 19 Uhr mit der aktuellen Besprechung als gelbem Balken an der roten Uhrzeitlinie](../bilder/infotafel.png)

Beim ersten Start legt die Seite ein Zufallsgeheimnis im lokalen Speicher
des Browsers an und zeigt den Kopplungscode. Der Browser muss seine
Website-Daten behalten (kein privater Modus, kein Löschen beim Beenden),
sonst muss die Tafel neu gekoppelt werden. Du koppelst sie wie ein
Schild mit dem Ziel **Übersicht** und stellst ein:

**Inhalt**
:   **Mitarbeitende** zeigt, wer heute wo arbeitet – **Gegenstände** zeigt
    „Was ist frei?“.

**Mitarbeitende**
:   Wähle die **Abteilungen** (Pools mit Desksharing), die **Gruppen**
    und das **Farbschema** (**Hell**, **Dunkel**, **Automatisch**). Die
    Tafel zeigt Nachname und Vorname der Mitglieder dieser Gruppen, die
    heute einen Arbeitsplatz gebucht oder einen festen Platz haben und
    nicht ganztägig abwesend sind, mit Platz, Beginn und optionalem
    Status, blätterbar nach Anfangsbuchstaben. Rechts steht die Zeitleiste
    der Besprechungsräume mit Kommentar; den Namen sehen dort nur
    Mitglieder der gewählten Gruppen, sonst steht „belegt“. „Alle
    Angemeldeten“ lässt sich nicht als Gruppe wählen.

**Gegenstände**
:   Wähle die **Verleih-Pools**. Die Tafel listet alle Gegenstände dieser
    Pools, die ohne Ausgabe vor Ort genutzt werden, mit denselben
    Zuständen wie die Gegenstandsschilder und den heutigen Zeitfenstern
    samt Buchungscode. Namen zeigt sie nie, und sie filtert nicht nach
    Zugriffsgruppen: Sie ist wie ein Schild öffentlich im Raum.

Die Tafel fragt jede Minute neu an, die Uhr läuft lokal und zeigt immer
die Zeit von Berlin. Die Verwaltungsseite hat eine Vorschau ohne Hardware.
Entfernst du die Tafel, zeigt sie spätestens nach etwa einer Minute wieder
den Kopplungscode.

## Datenschutz

- **Gegenstandsschilder und Infotafeln für Gegenstände** zeigen **nie
  Namen** oder andere Angaben zu Ausleihenden.
- **Türschilder an Räumen und Infotafeln für Mitarbeitende** zeigen **nie
  Namen von Personen, die sie verborgen haben**.
- Die **Mitarbeiterübersicht zeigt Buchungen, nie Anwesenheit**: Ob
  jemand tatsächlich da ist (Check-in), steht dort nicht.
- Gegenstandsschilder und Tafeln speichern keine eigenen Daten; sie zeigen
  den aktuellen Stand der Buchungen. Nur die Tastenaktionen am Raumschild
  werden ohne handelnde Person protokolliert und nach der
  Aufbewahrungsfrist der Abteilung gelöscht.
- Bild, Namen und Texte entstehen ohne Anmeldung und sind für alle sichtbar,
  die vor dem Schild stehen. Wähle den Ort und bei Tafeln die Gruppen
  entsprechend.

Diese Angaben stehen auch im [Datenverzeichnis](einstellungen.md#datenverzeichnis-und-datenschutzseite)
der Datenschutzseite.

## Hardware und Betrieb

Welche Panels, Firmware und Netzwerkfreigaben (nur TCP 443) nötig sind,
wie man flasht, montiert und Batterien wechselt, steht in der
[Anleitung für Türschilder im Repository](https://github.com/virtUOS/ausleihbar/blob/main/docs/door-displays.md).
Der Server braucht dafür keinen neuen Dienst, keine neue
Umgebungsvariable und keinen neuen Cron-Job.
