# 0024. Mitarbeiter-Übersicht als dritte Display-Art

- **Status:** Accepted (ergänzt ADR-0022 und ADR-0023)
- **Date:** 2026-12-02

## Context
Ein großer Farbbildschirm im Flur soll zeigen, wer heute gebucht ist und wo
man die Person findet, plus die heutige Zeitleiste der Besprechungsräume
(Spec `docs/superpowers/specs/2026-12-01-desk-staff-board-design.md`). Er
hängt öffentlich, zeigt Buchungen und keine Anwesenheit und darf nur
bestimmte Personengruppen namentlich zeigen. Kopplung, Sperren und
Drosselung für Geräte gibt es bereits bei den Türschildern.

## Decision
- **`Display.kind` = `door` | `board`.** Die Übersicht ist eine dritte Art
  von `Display` neben Raum- und Gegenstandsschildern. `panel` ist für sie
  leer; „gekoppelt“ heißt „beansprucht“ (`paired_at`). Die Ziel-Regel
  (Raum oder Gegenstand) gilt je Art. Konfiguration: `board_pools`,
  `board_groups`, `board_theme` (hell/dunkel/auto).
- **Kiosk-Browser mit selbst erzeugtem Secret.** Die Seite `/board` (SPA,
  ohne Sitzung und ohne App-Rahmen) erzeugt beim ersten Start ein
  Zufalls-Secret, speichert es im Local Storage
  (`ausleihbar.board.secret`) und sendet es als `Authorization: Bearer`;
  nie in der URL. Sie meldet sich als `kind=board` an und kann daher nur als
  Übersicht beansprucht werden (Beanspruchen: 400 `wrong_kind` sonst; die
  Geräte-Endpunkte antworten bei falscher Art mit 409 `wrong_kind`). Ungekoppelt zeigt
  sie den 8-stelligen Code, App-Admins beanspruchen ihn unter
  „Verbindungen → Türschilder“ wie bei Türschildern.
- **JSON statt Bild.** `GET /api/displays/board/` liefert das Modell
  (`desksharing.board_view`) oder den Kopplungszustand, mit ETag/304 über
  den Inhalt ohne Uhrzeit. Die Seite fragt alle 60 s (ungekoppelt alle 15 s)
  und blättert alle 15 s.
- **Datenschutz zentral:** `privacy.board_member_ids` (wer namentlich
  erscheinen darf: effektive Mitglieder der Gruppen, nie Opt-out) und
  `privacy.board_slot_text` (Besprechungsraum: Kommentar, sonst Name nur für
  Gruppenmitglieder, sonst „belegt“). „Alle Angemeldeten“ ist als
  Gruppe nicht wählbar. Der Status wird wie am Türschild gezeigt.
- **Verwaltung nur für App-Admins** (wie ADR-0023); API unter
  `/api/desks/manage/displays/` (Beanspruchen mit `kind=board`, PATCH,
  `board-options/`, Vorschau `<id>/board/`). Kein neuer Dienst, keine neue
  Umgebungsvariable.

## Nachtrag 2026-12: Inhalt „Gegenstände“
- **Ein Typ, ein Schalter:** Statt einer dritten Display-Art hat ein Board
  `board_content` (`staff` | `items`). Kopplung, Secret, Sperre, Drosselung,
  Kiosk-Seite und Verwaltung bleiben dieselben; nur der Builder
  (`desksharing.item_board_view`) und der Bildschirm („Was ist frei?“)
  unterscheiden sich.
- **Quelle:** alle nicht ausgemusterten Selbstbedienungs-Gegenstände der
  gewählten aktiven Verleih-Pools (statt Arbeitsplatz-Abteilungen); Zustände
  wie am Gegenstands-Türschild (`item_view`), dazu die heutigen Zeitfenster.
- **Keine Personendaten:** nur Zeiten und Buchungscode, nie die ausleihende
  Person; keine Zugriffsgruppen, der Bildschirm ist wie Gegenstands-
  Türschilder öffentlich im Raum. Es kommen keine neuen gespeicherten
  Personendaten hinzu.
- Wechsel Mitarbeitende → Gegenstände leert die Gruppen; zurück braucht
  wieder Gruppen.

## Consequences
- Wiederverwendet werden Kopplung, Sperre, Drosselung und Verwaltungsseite;
  Teil 3 (DigiLab-Gegenstandsübersicht) kann denselben Weg gehen.
- Neu gespeichert werden nur Konfigurationsdaten des Geräts, keine
  personenbezogenen Daten. Wie bei Türschildern gibt es keine Audit-Zeilen
  für die Kopplung. Die Datenschutzseite ist dennoch zu prüfen.
- Das Secret liegt im Browser des Kiosks: löscht dieser seine Website-Daten,
  muss neu gekoppelt werden. Der Browser muss sie behalten.
- Die Oberfläche ist an einen Browser gebunden; ein Absturz oder Neustart ist
  Sache des Kiosk-Betriebs (Autostart).

## Alternatives considered
- **B: eigenes Board-Modell mit Geheimlink:** weniger Code, aber das Secret
  stünde in URLs, Verlauf und Screenshots, Sperren hieße Neuinstallation,
  Teil 3 müsste es wiederholen. Verworfen.
- **C: Kiosk als normaler angemeldeter Benutzer:** SSO-Sitzungen laufen ab,
  und die Datenschutzregeln hängen an Personen, nicht an Geräten. Verworfen.
