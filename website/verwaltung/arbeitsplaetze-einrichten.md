---
title: Arbeitsplätze einrichten
description: Desksharing für einen Pool einschalten und die Struktur aufbauen – Gebäude, Etagen, Grundrisse, Räume, Plätze, Zuordnung zum Pool, Zugriff und Ausstattung.
---

# Arbeitsplätze einrichten

Neben dem Verleih bietet Ausleihbar den Bereich **Arbeitsplätze**:
Arbeitsplätze und Besprechungsräume werden stundenweise gebucht
([so buchen Mitarbeitende](../anleitung/arbeitsplaetze.md)). Diese Seite
beschreibt, wie du ihn für einen **Pool** einschaltest und die Struktur
aufbaust. Im Alltag betreibst du ihn mit den Einstellungen und Auswertungen
auf [Arbeitsplätze betreiben](arbeitsplaetze-betreiben.md). Im Bereich
Arbeitsplätze heißt ein Pool in der englischen Oberfläche *department*; die
deutsche Oberfläche sagt durchgehend **Pool**.

## Wer was darf

Bei den Arbeitsplätzen gibt es drei Rollen mit unterschiedlichen Rechten:

**Admin**
:   Darf alles: Desksharing einschalten, Gebäude, Etagen und Grundrisse
    bearbeiten, Räume anlegen und löschen, Räume und Plätze einem Pool
    zuordnen, das Namensmuster ändern.

**Verleihende des Pools** (Abteilungsadmins)
:   Verwalten ihren Pool: Einstellungen, Plätze und Räume ihres Pools
    bearbeiten, Plätze in ihren Räumen anlegen, Zugriffsgruppen,
    Ausstattung, Statistik, QR-Etiketten, Abwesenheiten. Sie legen weder
    Etagen noch Räume an und ordnen nichts zu.

**Assistenz**
:   Eine Gruppe pro Pool (z. B. das Sekretariat). Sie bucht für andere und
    trägt Abwesenheiten ein, verwaltet aber nichts. Mehr dazu unter
    [Arbeitsplätze betreiben](arbeitsplaetze-betreiben.md#assistenz-und-verwaltung-im-alltag).

Wer einen Pool als Verleihende betreut, ist dort automatisch
Abteilungsadmin; die Rolle vergibt die Administration wie im Verleih über
die [Zugriffsgruppe](personen.md#zugriffsgruppen) „Verleiher ‹Pool›“.

## Desksharing einschalten

Desksharing gilt **pro Pool** und ist zunächst aus. Ein Pool darf es nur
einschalten, wenn er mindestens eine **Zugriffsgruppe** hat: Nur deren
Mitglieder (und die Verleihenden des Pools) können dann Arbeitsplätze und
Besprechungsräume buchen. Eine hochschulweite Namensliste gibt es nicht.

1. Lege den Pool an und gib ihm unter [Pools](katalog.md#pools) eine
   Zugriffsgruppe. Die Gruppe **Alle Angemeldeten** und Kursgruppen aus dem
   LMS zählen dafür nicht: „Alle Angemeldeten“ öffnet am Pool nur den
   Verleih, nie die Arbeitsplätze.
2. Öffne als Admin im Bereichswechsler **Arbeitsplätze**. Gibt es noch
   keinen Pool mit Desksharing, landest du auf der Seite **Desksharing
   einrichten** (`/desks/setup`): Wähle den **Pool** und schalte
   Desksharing ein. Für weitere Pools gibt es später im Reiter
   **Einstellungen** die Auswahl **Desksharing für einen weiteren Pool
   einschalten**.
3. Danach richtest du Gebäude, Etagen und Räume ein (siehe unten).

Verleihende können Desksharing für ihren Pool auch selbst im Reiter
**Einstellungen** mit **Desksharing ist aktiviert** einschalten. Fehlt die
Zugriffsgruppe, sagt die Seite: „Zum Aktivieren braucht der Pool mindestens
eine Zugriffsgruppe.“ Auch die erste Zuordnung eines Raums zu einem Pool
schaltet Desksharing ein, wenn der Pool eine Zugriffsgruppe hat; sonst wird
sie abgelehnt. Ein Pool mit Desksharing bleibt nie ohne Zugriffsgruppe.

Die **Verwaltung** im Bereich Arbeitsplätze hat die Reiter **Plätze**,
**Einstellungen**, **Abwesenheiten**, **Statistik** und **QR-Etiketten**.
Verleihende und Admins sehen alle; die Assistenz nur **Abwesenheiten**.
Betreust du mehrere Pools, wählst du oben den **Pool**.

## Die Struktur: Gebäude, Etage, Raum, Platz

Alles hängt in einer Hierarchie: **Gebäude** → **Etage** → **Raum** →
**Platz**. Gebäude und Etagen gehören der ganzen Hochschule, nicht einem
Pool: Teilen sich zwei Pools eine Etage, gibt es sie nur einmal, mit einem
Grundriss. Pools bekommen **Räume** darin oder auch einzelne **Plätze**
(siehe [Dem Pool zuordnen](#dem-pool-zuordnen)).

![Der Reiter Plätze: Gebäude „D“ und Etage „1. OG“, die Karte „Grundriss“ mit „Plan bearbeiten“ und die Räume D/1.01 und D/1.02 mit ihren Plätzen und Pool-Marken](../bilder/arbeitsplaetze-plaetze.png)

Im Reiter **Plätze** wählst du oben **Gebäude** und **Etage**; darunter
stehen die Karte **Grundriss** und die **Räume** der Etage, jeder Raum zum
Aufklappen mit seinen Plätzen. Über **+ Einstellung** legst du Gebäude und
Etagen an.

### Gebäude

**+ Einstellung** → **Neues Gebäude**: Gib ein kurzes **Gebäudekürzel**
(z. B. „15“ oder „AX“, ohne Rücksicht auf Groß- und Kleinschreibung
eindeutig), optional eine **Beschreibung** und die **Adresse** an.

Gebäude anlegen dürfen auch Verleihende. Ändern und löschen dürfen sie nur
Admins, und gelöscht wird nur ein Gebäude ohne Etagen. Ein neues Gebäude
erscheint bei Verleihenden erst, wenn es eine Etage mit Räumen ihres Pools
hat.

### Etagen

**+ Einstellung** → **Neue Etage** (nur Admins): Wähle das Gebäude, gib der
Etage einen Namen (je Gebäude eindeutig, z. B. „1. OG“) und bei Bedarf eine
**Position (Reihenfolge)**. Mit dem Aktionsmenü der Etage kannst du sie
bearbeiten, **deaktivieren** oder löschen.

!!! warning "Deaktivieren ist nicht folgenlos"
    Beim **Deaktivieren** einer Etage werden ihre Plätze stillgelegt und
    **kommende Buchungen storniert**. Löschen geht nur für eine Etage ohne
    Räume. Verleihende sehen nur Etagen, in denen ihr Pool Räume oder Plätze
    hat.

### Grundriss zeichnen

Jede Etage hat genau einen Grundriss, den alle Pools gemeinsam nutzen. Auf
der Karte **Grundriss** steht, ob ein Plan gezeichnet ist, wie viele Plätze
bereits im Plan liegen und ob ein Maßstab gesetzt ist. **Plan anlegen**
bzw. **Plan bearbeiten** öffnet den Editor. Er braucht einen größeren
Bildschirm (Computer oder Tablet).

![Der Plan-Editor: Zeichenwerkzeuge oben, drei Räume mit runden Platzsymbolen, Türen und Fenstern, rechts die Felder Vorlage und Maßstab](../bilder/arbeitsplaetze-plan.png)

Die Zeichenwerkzeuge oben:

- **Auswählen und verschieben**,
- **Rechteckiger Raum** (diagonal ziehen; die Ecken docken an Nachbarräume
  an) und **Raumumriss** (Ecken anklicken, Doppelklick schließt),
- **Punkt einfügen** an einer Raumkante, **Wand**, **Tür** und **Fenster**
  (an Raumkanten oder, bei Türen, durch Klick auf beide Enden der Öffnung),
- **Beschriftung** für Text und **Platzsymbol**: Platz wählen, dann seine
  Position im Plan anklicken,
- **Maßstab setzen**: beide Enden einer bekannten Strecke anklicken und
  ihre Länge in Metern eingeben.

Dazu kommen **Rückgängig**, **Wiederholen** und der Zoom. Mit **Speichern**
sicherst du den Plan. Rechts kannst du eine **Vorlage hochladen** (etwa
einen eingescannten Fluchtplan), um sie nachzuzeichnen; die Vorlage ist nur
im Editor sichtbar, Mitarbeitende sehen den gezeichneten Plan. **Am
10-cm-Raster ausrichten** hilft beim Zeichnen; mit gedrückter Alt-Taste
setzt du Elemente frei.

Formen, Maßstab und Vorlage bearbeiten **nur Admins**. Verleihende öffnen
den Editor ebenfalls, können darin aber nur die **Symbole ihrer eigenen
Plätze** verschieben.

### Räume anlegen

Räume legen Admins an: **Hinzufügen** → **Räume hinzufügen**.

- **Anzahl der Räume**: **Ein Raum** oder **Mehrere Räume**. Bei mehreren
  gibst du einen **Namensanfang** (z. B. „Raum “) und den Nummernbereich
  **Von** … **Bis** an.
- **Art**: **Büro** oder **Besprechungsbereich**.
- **Pool (optional)**: der Pool, dem die Plätze des Raums standardmäßig
  gehören; oder **Keinem Pool zugeordnet**.

**Vorschau** zeigt, was angelegt wird und was übersprungen wird, weil der
Name auf der Etage schon existiert (ohne Rücksicht auf Groß- und
Kleinschreibung). **Anlegen** erzeugt die Räume.

Über das Menü eines Raums bearbeitest du ihn (**Raum bearbeiten**: Name,
Art, Zugriffsgruppen, **Aktiv (buchbar)**) oder löschst ihn. Ein Raum ohne
Buchungshistorie wird endgültig entfernt, sonst nur **deaktiviert**: Seine
Plätze werden stillgelegt und kommende Buchungen storniert.

### Plätze anlegen

Plätze legen Verleihende in den Räumen ihres Pools an, Admins in allen:
**Hinzufügen** → **Plätze hinzufügen**.

- Wähle die **Räume**, die **Plätze pro Raum** (1 bis 50), die **Art**
  (**Arbeitsplatz** oder **Besprechungsraum**) und bei Besprechungsräumen
  die **Kapazität (Personen)**.
- **Vorschau** zeigt die Namen, **Anlegen** erzeugt die Plätze.
- Für **Einzelnen Platz mit eigenem Namen anlegen** vergibst du den Namen
  selbst.

Die Namen schlägt Ausleihbar nach dem **Namensmuster für Plätze** vor
(Reiter **Einstellungen**, nur Admins, gilt für alle Pools): **Buchstaben**
(`15/201 A`, `15/201 B` …, Standard) oder **Zahlen** (`15/201-1`,
`15/201-2` …). Neue Plätze führen den Raumnamen fort; vorhandene Namen
werden übersprungen. Platznamen sind je Gebäude eindeutig.

Mit **Platz bearbeiten** (Menü am Platz) stellst du ein:

- **Raum**, **Art** und **Kapazität (Personen)**,
- **Ausstattung** (siehe unten),
- **Wer darf buchen** (siehe [Zugriff](#zugriff-wer-darf-buchen)),
- **Besonderer Platz**: Er wird in der
  [Statistik](arbeitsplaetze-betreiben.md#statistik) einzeln ausgewiesen,
  statt nur als Quote. Gedacht für knappe Spezialplätze, z. B. einen
  Videoschnittplatz.
- **Fester Inhaber / feste Inhaberin (optional)**: Ein fester Arbeitsplatz
  ist für diese Person reserviert, solange sie anwesend ist; während einer
  [Abwesenheit](arbeitsplaetze-betreiben.md#abwesenheiten-für-andere-eintragen)
  können andere ihn buchen. Sie muss Mitglied des Pools sein; Besprechungsräume
  haben keinen festen Inhaber.
- **Aktiv (buchbar)**.

!!! note "Feste Plätze sind nie besondere Plätze"
    „Ein fester Arbeitsplatz kann kein besonderer Platz sein“ – und auch
    nicht umgekehrt. Sonst ließen sich aus den Einzelwerten des Platzes die
    Abwesenheitstage der Inhaberin ablesen. Die Datenbank verhindert die
    Kombination.

**Platz löschen** entfernt einen Platz ohne Buchungshistorie endgültig,
sonst wird er nur stillgelegt; kommende Buchungen werden storniert und die
Personen informiert. Mit **QR-Code neu erzeugen** bekommt ein Platz einen
neuen Code; der **gedruckte Aufkleber funktioniert dann nicht mehr** und
muss ersetzt werden ([QR-Etiketten](arbeitsplaetze-betreiben.md#qr-etiketten)).

## Dem Pool zuordnen

Ein Raum oder Platz ohne Pool ist **nicht zugeordnet**: Er ist nicht
buchbar, für Mitglieder unsichtbar und fehlt in jeder Statistik. Zuordnen
dürfen nur Admins.

- Ein **Raum** hat einen Standard-Pool und gibt ihn an alle seine Plätze
  weiter, die ihm folgen. Ein **Platz** kann bewusst **abweichen** (Marke
  **abweichend**); er behält dann seinen eigenen Pool. Neue Plätze erben den
  Pool ihres Raums.
- Markiere Räume oder Plätze und wähle in der Auswahlleiste **Pool
  zuordnen** (oder im Menü eines Raums **Pool zuordnen …**). Marken an den
  Zeilen zeigen den Stand: der Pool, **ohne Pool**, **gemischt** oder
  **Anderer Pool**.
- Im Dialog wählst du den **Pool** oder **Kein Pool (Zuordnung aufheben)**.
  **Plätze folgen wieder ihrem Raum** hebt Abweichungen auf. Du kannst auch
  einen neuen Pool anlegen.
- Optional ergänzt der Dialog **Zugriffsgruppen** und **Admin-Gruppen** des
  Pools. Beides wird hier **nur hinzugefügt, nie entfernt** (Entfernen geht
  im Pool-Formular, weil der Verleih dieselben Gruppen nutzt). Mitglieder
  einer Admin-Gruppe werden auch Verleihende des Pools.

!!! info "Laufende Buchungen"
    Wird ein Platz umgehängt oder seine Zuordnung aufgehoben, **laufen
    bestehende Buchungen und Serien bis zu ihrem Ende weiter** – nichts wird
    storniert oder gemailt. Statistik und Aufbewahrung zählen eine Buchung
    immer für den Pool, in dem sie entstand. Eine feste Inhaberin bleibt
    eingetragen, bis ein Admin sie bewusst entfernt.

## Zugriff: wer darf buchen

Welche Personen einen Pool und seine Plätze sehen, regeln seine
**Zugriffsgruppen**. Für einzelne Räume und Plätze kannst du es feiner
einstellen:

- **Räume** haben Standardgruppen (Raummenü → **Zugriffsgruppen …**). Ihre
  Plätze **folgen** ihnen, solange sie keine eigenen haben („Wie der
  Raum“). Verleihende ändern das für Räume und Plätze ihres Pools, Admins
  auch für viele auf einmal über die Auswahlleiste.
- Ein **Platz** kann eigene Gruppen haben (**Wer darf buchen** im
  Platzformular). **Plätze folgen wieder ihrem Raum** setzt ihn zurück.
- Ohne Gruppe darf jedes Mitglied des Pools buchen; mit Gruppen nur deren
  Mitglieder – **auch Personen außerhalb des Pools**.

!!! warning "Gruppen entfernen kann Buchungen beenden"
    „Das Entfernen von Gruppen kann Buchungen von Personen beenden, die
    dadurch den Zugriff verlieren.“ Prüfe vorher, wer betroffen ist.

**Gäste.** Wer einen Platz nur über dessen eigene Gruppe erreicht, aber
nicht zum Pool gehört, sieht genau diesen Platz – keine anderen Plätze und
keine Raumnachbarn – und die Assistenz bucht nicht für ihn. Das eignet sich
z. B. für einen mit einem anderen Institut geteilten Platz.

**„Alle Angemeldeten“ an Raum oder Platz** öffnet ihn für alle, die
angemeldet sind. Diese Personen sehen nur die Belegung („Belegt“), nie
Namen, Kommentare oder feste Inhaber. Am Pool selbst öffnet dieselbe Gruppe
nur den Verleih, nie die Arbeitsplätze. Die Gruppe wird in den Auswahlen
angeboten, aber nie vorausgewählt.

## Ausstattung

Ausstattung (Steckdosen, zweiter Bildschirm, Höhenverstellbarkeit …) ist ein
**gemeinsamer Katalog für alle Pools**. Du pflegst ihn unten im Reiter
**Einstellungen**, Abschnitt **Ausstattung**, mit **Neue Ausstattung**, und
ordnest sie im Platzformular den Plätzen zu. Mitarbeitende filtern darüber
im Überblick.

Verleihende legen neue Ausstattung an. **Beschreibung und Bilder** pflegen,
ändern und löschen nur Admins, und gelöscht wird nur Ausstattung, die kein
Platz mehr nutzt („Diese Ausstattung wird noch verwendet.“).

## Weiter

- [Arbeitsplätze betreiben](arbeitsplaetze-betreiben.md): Öffnungszeiten,
  Freigabe, Buchungsfenster, Assistenz, Statistik und Datenschutz.
- [Arbeitsplätze buchen](../anleitung/arbeitsplaetze.md): die Sicht der
  Mitarbeitenden.
