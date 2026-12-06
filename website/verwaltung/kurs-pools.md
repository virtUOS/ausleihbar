---
title: Kurs-Pools (LMS)
description: Für Admins und Lehrende – ein LMS wie Moodle anbinden, Kurse mit einem Pool verknüpfen, was Teilnehmende sehen und wie nicht öffentliche Pools in der Übersicht erscheinen.
---

# Kurs-Pools (LMS)

Lehrende besitzen oft Gegenstände, die sie nur an die Teilnehmenden ihrer
Kurse verleihen wollen. Dafür ist Ausleihbar ein **LTI-1.3-Tool**: Wer
Ausleihbar aus einem verknüpften Kurs im Lernmanagementsystem (LMS, z. B.
Moodle, Stud.IP oder ILIAS) öffnet, kann den Pool des Kurses sehen und
buchen. Ohne Registrierung eines LMS passiert nichts; die
Teilnehmendenseite steht unter
[Anmelden](../anleitung/anmelden.md#aus-dem-kurs-im-lms).

## Ein LMS anbinden (Admins)

Administration → **Verbindungen** → **LMS-Plattformen** (`/admin/lms`).

![Seite „LMS-Plattformen“: oben der Schalter „Lehrende dürfen eigene Pools anlegen“, darunter die Tool-Endpunkte Login-URL, Launch-/Redirect-URL und Keyset-URL mit Kopierknöpfen sowie der öffentliche Schlüssel](../bilder/admin-lms.png)

- **Tool-Endpunkte:** Login-URL, Launch-/Redirect-URL, Keyset-URL (JWKS)
  und öffentlicher Schlüssel – diese Werte trägst du bei der
  Tool-Registrierung im LMS ein. Jeder Wert hat einen Kopierknopf.
- **Registrierungs-Link erzeugen:** Für Moodle der bequemste Weg. Der
  Link wird **einmal** angezeigt, gilt sieben Tage und ist einmal
  benutzbar; die LMS-Administration trägt ihn als Tool-URL ein, und die
  Plattform entsteht automatisch. Offene Links kannst du in der Liste
  widerrufen.
- **Plattformen:** Ohne Registrierungs-Link legst du die Plattform mit
  **Neue Plattform** an (Aussteller, Client-ID, Deployment-IDs und die
  URLs, die das LMS nach der Registrierung nennt). Mit **Konten per
  E-Mail verknüpfen** ordnet Ausleihbar eine startende Person einem
  vorhandenen SSO-Konto mit derselben E-Mail-Adresse zu – nur sinnvoll,
  wenn das LMS die Adressen prüft.
- **Lehrende dürfen eigene Pools anlegen:** Der Schalter ist standardmäßig
  **aus**. Dann legt ein Admin den Pool an und macht die Lehrperson zur
  Verleihenden ([Personen und Zugriff](personen.md)); die Lehrperson
  verknüpft nur ihre Kurse. Eingeschaltet kann sie beim Öffnen aus dem
  Kurs selbst einen Pool anlegen.

Die Schritte im LMS – Tool registrieren, Start in einem **neuen Fenster**,
Name und E-Mail der startenden Person weitergeben – und die Einrichtung
auf dem Server stehen in der englischen
[Installationsanleitung](../installation.md), Abschnitt „LMS course pools
(LTI 1.3)“ (§ 6.3).

## Einen Kurs verknüpfen (Lehrende)

Öffnet eine Lehrperson Ausleihbar aus einem Kurs, der noch nicht
verknüpft ist, landet sie auf der Seite **Kurs verknüpfen**.

![Seite „Kurse von Seminar Medienpraxis“ in der Verleihtheke: der Pool ist als „Persönlich“ gekennzeichnet, die Tabelle zeigt den Kurs Medienpraxis WiSe 2026/27 mit Plattform, Mitgliederzahl, Datum und einem Schalter „Aktiv“](../bilder/kurs-pool.png)

- **Einen deiner Pools verknüpfen:** wähle einen Pool, in dem du
  Verleihende bist, und klicke **Verknüpfen**.
- **Eigenen Pool anlegen:** nur, wenn die Administration es erlaubt hat.
  Gib den **Namen des Pools** ein und klicke **Pool anlegen und
  verknüpfen**. Trage danach im Pool die Öffnungszeiten ein – ohne sie
  kann niemand buchen.
- **Weiter zur Verleihtheke** führt zu deinen Pools.

Ist der Kurs schon verknüpft, führt der Start wie bei Teilnehmenden direkt
in den Pool; dort steht **Kurs-Verknüpfung bearbeiten**, solange du aus
dem Kurs angemeldet bist. Ein Pool, den eine Lehrperson selbst anlegt, ist
ein **persönlicher Pool**. Sie ist seine Verleihende und ändert nur die
Einstellungen des Pools (Name, Texte, Adresse, Kontakt, Öffnungszeiten,
Vorlauf, Buchungshorizont, Ausleihdauern, Benachrichtigungen); Aktivstatus,
Zugriffsgruppen und Löschen bleiben bei der Administration.

Unter Verleihtheke → Buchungen & Ausgabe → **Pools & Kurse** (und am Pool
über **Kurse**) siehst du je Kurs die **Plattform**, die Zahl der
**Mitglieder** und das Datum der Verknüpfung. Der Schalter **Aktiv**
nimmt einem Kurs den Zugang: Ein ausgeschalteter Kurs behält seine
Mitglieder, beim Wiedereinschalten haben sie wieder Zugriff. Löschen
entfernt die Verknüpfung samt Kursgruppe.

## Was Teilnehmende bekommen

- Wer den Kurs öffnet, bekommt bei Bedarf ein Konto und ist Mitglied der
  **Kursgruppe**. Ein Pool lässt sich so von den Kursteilnehmenden buchen.
  Mitglied wird man nur durch einen Start aus dem Kurs; eine
  Synchronisation der Teilnehmendenliste gibt es nicht. Endet die
  Verknüpfung, endet der Zugang; bestehende Buchungen bleiben.
- Eine Kursgruppe gibt **nur zusätzlichen** Zugang. Sie öffnet einen Pool
  nie für alle und schließt keinen: Ein Pool, der allen Angemeldeten
  offensteht, bleibt es.
- Ein Start macht nie jemanden zu Verleihenden oder Admins, und Angaben
  aus dem LMS wirken nie auf [Claim-Regeln](zugriffsgruppen.md) von
  Zugriffsgruppen.
- Ein Kurs, der nicht oder nur inaktiv verknüpft ist, bekommt kein Konto:
  Teilnehmende sehen **Dieser Kurs ist noch nicht mit Ausleihbar
  verknüpft**.

## Persönliche Pools und die Startseite

Persönliche Pools bekommen nicht automatisch die Gruppe **„Alle
Angemeldeten“**; sie sind darum nur für die Kursgruppen, Verleihenden und
Admins sichtbar. Ein Admin kann die Gruppe im Pool-Formular ergänzen
([Pools](katalog.md#pools)).

Pools, die ein Admin nur wegen seiner Rolle erreicht – etwa die Kurs-Pools
von Lehrenden –, erscheinen auf seiner Startseite getrennt unter **Nicht
öffentliche Pools**, nicht im Pool-Wechsler. Für alle anderen ändert sich
nichts.

!!! note "Datenschutz"
    Beim Start übermittelt das LMS Name, E-Mail-Adresse und
    Kursangaben; Ausleihbar speichert sie am Konto, die Verknüpfung mit der
    Plattform und die Kursgruppe. Launch-Daten liegen kurz im
    Zwischenspeicher und werden täglich bereinigt. Was genau gespeichert
    wird, steht im [Datenverzeichnis](einstellungen.md#datenverzeichnis-und-datenschutzseite)
    der Datenschutzseite.
