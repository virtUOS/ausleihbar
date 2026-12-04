# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Privacy-policy draft: the hand-written data inventory gives way to the
code-maintained data register (ADR-0025).

The section "Welche personenbezogenen Daten werden gespeichert?" is replaced
by a short intro pointing to the register shown below the page text, and the
placeholder heading "Zweck, Rechtsgrundlage, Aufbewahrung, Rechte der
Betroffenen" becomes "Rechte der Betroffenen" (purpose, legal basis and
retention now come from the register). The draft banner's second sentence
is replaced too.

Published pages are never touched. On an unpublished page each part is
handled on its own: the banner sentence is replaced wherever it is still
found as seeded (even when the headings are gone), and the inventory section
is replaced only while both seeded headings are still present in that
order — whatever stands between them, edited or not, is replaced with it.
Text outside these parts stays as it is. Idempotent. Reversible while the
replacements are unchanged: the seeded inventory and banner sentence are
restored from the copies kept below (not on published pages; edits made to
the inventory before the migration are not restored).
"""
import re

from django.db import migrations

FIELDS = ("body", "body_de")

START = "<h2>Welche personenbezogenen Daten werden gespeichert?</h2>"
END = "<h2>Zweck, Rechtsgrundlage, Aufbewahrung, Rechte der Betroffenen</h2>"
RIGHTS = "<h2>Rechte der Betroffenen</h2>"

NEW = (
    "<p>Welche personenbezogenen Daten wir zu welchem Zweck, auf welcher "
    "Rechtsgrundlage und wie lange verarbeiten, zeigt die Übersicht unten auf "
    "dieser Seite. Sie wird aus dem System erzeugt und zeigt nur die Bereiche, "
    "die hier genutzt werden. Protokolle des Webservers richten sich nach den "
    "Vorgaben des Betriebs: <em>(durch den Betrieb zu ergänzen)</em>.</p>\n"
    "<p><strong>Entwurf:</strong> Rechtsgrundlagen und Speicherdauern in der "
    "Übersicht sind mit der/dem Datenschutzbeauftragten abzustimmen.</p>\n"
)

# Second sentence of the draft banner (the bold first sentence stays).
BANNER_OLD = (
    "Dieser Text listet die im System gespeicherten personenbezogenen Daten "
    "auf und ist die Grundlage für die Datenschutz- erklärung. Er muss "
    "aktualisiert werden, sobald sich die gespeicherten Daten ändern."
)
BANNER_NEW = (
    "Die Übersicht der verarbeiteten Daten unten auf dieser Seite wird aus dem "
    "System erzeugt; der übrige Text wird von Hand gepflegt."
)

# The inventory as seeded (0019 + 0028 + 0046 + 0074), for the reverse step.
OLD = """<h2>Welche personenbezogenen Daten werden gespeichert?</h2>
<h3>Benutzerkonto</h3>
<p>Beim Login über das zentrale Anmeldesystem (SSO/OIDC) werden gespeichert:</p>
<ul>
<li><strong>Benutzername</strong>, <strong>Vor- und Nachname</strong>, <strong>E-Mail-Adresse</strong></li>
<li>ein stabiler <strong>Identifikator</strong> des Anmeldedienstes (OIDC „subject")</li>
<li>die <strong>Anmelde-Claims</strong> des Identity Providers im Originalzustand (z. B. Gruppen-/Abteilungszugehörigkeit) – bei jeder Anmeldung aktualisiert</li>
<li>bevorzugte <strong>Sprache</strong></li>
<li>Zeitpunkt der <strong>Verifizierung</strong> des Kontos</li>
<li>ggf. <strong>Sperrstatus</strong> (befristet/dauerhaft) bei Regelverstößen</li>
</ul>
<h3>Ausleihvorgänge (Buchungen)</h3>
<ul>
<li><strong>Wer</strong> (Bezug zum Benutzerkonto) <strong>was</strong>, in <strong>welchem Pool</strong>, <strong>wann</strong> ausleiht bzw. reserviert</li>
<li>die <strong>Buchungsnummer</strong> und die Statuszeitpunkte (Absenden der Buchung, Hinzufügen einzelner Positionen, Ausgabe, Rückgabe,
Ablauf der Reservierung)</li>
<li>eine optionale <strong>Nachricht an das Verleihteam</strong> (Freitext, kann z. B. einen abholenden Namen enthalten)</li>
<li>eine optionale <strong>Nachricht des Verleihteams</strong> zur Bestätigung der Reservierung (Freitext)</li>
<li>bei Gegenständen mit <strong>Check-in</strong> (z. B. 3D-Drucker zur Nutzung vor Ort): der Zeitpunkt des <strong>Check-ins</strong> bzw. der <strong>automatischen Freigabe</strong>, wenn eine Reservierung nicht rechtzeitig begonnen wurde („Nicht wahrgenommen“)</li>
</ul>
<h3>Erinnerungs-E-Mails</h3>
<ul>
<li>ein <strong>Versandprotokoll</strong> für Überfälligkeits-Erinnerungen mit der <strong>Empfänger-E-Mail-Adresse</strong> und dem Versandzeitpunkt</li>
</ul>
<h3>Rollen und Zugriff</h3>
<ul>
<li><strong>Pool-Zuständigkeiten</strong> (welche/r Mitarbeitende welchen Pool verwaltet)</li>
<li><strong>Zugriffsgruppen</strong> (manuelle Mitgliedschaft bzw. Zuordnung über Anmelde-Claims)</li>
</ul>
<h3>Verwarnungen (Strikes)</h3>
<ul>
<li><strong>Verwarnungen</strong> mit <strong>Begründung</strong> (Freitext), <strong>ausstellender Person</strong>, Bezug zur betroffenen Buchung sowie Ausstellungs- und Ablaufdatum</li>
</ul>
<h3>Türschilder an Gegenständen</h3>
<ul>
<li>Elektronische Schilder an einzelnen Gegenständen zeigen öffentlich lesbar, ob der Gegenstand frei, reserviert oder in Benutzung ist, die <strong>Zeiten</strong> der laufenden und der nächsten Reservierungen des Tages sowie die <strong>Buchungsnummer</strong>. <strong>Namen</strong> werden dort <strong>nie</strong> angezeigt; über die Buchungsnummer allein können Dritte keine weiteren Daten abrufen.</li>
</ul>
<h3>Technisch notwendige Daten</h3>
<ul>
<li><strong>Sitzungsdaten</strong> (Server-seitig, enthält die Benutzerkennung) zur Aufrechterhaltung der Anmeldung</li>
</ul>
<h3>Was NICHT gespeichert wird</h3>
<ul>
<li>keine Profilbilder oder von Nutzenden hochgeladene persönliche Dateien</li>
<li>E-Mail-Benachrichtigungen werden versendet, aber ihr Inhalt wird – mit Ausnahme des oben genannten Versandprotokolls – nicht dauerhaft gespeichert</li>
</ul>
"""


def _pattern(text):
    """``text`` as a regex matching any whitespace run where it has one (fresh
    installs keep the seed's line wraps, editor-saved pages don't)."""
    return re.compile(r"\s+".join(re.escape(word) for word in text.split()))


def replace_inventory(apps, schema_editor):
    Page = apps.get_model("catalog", "Page")
    page = Page.objects.filter(slug="privacy").first()
    if page is None or page.is_published:
        return
    changed = False
    for field in FIELDS:
        value = getattr(page, field, None)
        if not value:
            continue
        banner = _pattern(BANNER_OLD).search(value)
        if banner is not None:
            value = value[: banner.start()] + BANNER_NEW + value[banner.end():]
            changed = True
        start = _pattern(START).search(value)
        end = _pattern(END).search(value)
        if start is not None and end is not None and start.start() < end.start():
            value = value[: start.start()] + NEW + RIGHTS + value[end.end():]
            changed = True
        setattr(page, field, value)
    if changed:
        page.save()


def restore_inventory(apps, schema_editor):
    Page = apps.get_model("catalog", "Page")
    page = Page.objects.filter(slug="privacy").first()
    if page is None or page.is_published:
        return
    changed = False
    for field in FIELDS:
        value = getattr(page, field, None)
        if not value:
            continue
        if BANNER_NEW in value:
            value = value.replace(BANNER_NEW, BANNER_OLD, 1)
            changed = True
        if NEW + RIGHTS in value:
            value = value.replace(NEW + RIGHTS, OLD + END, 1)
            changed = True
        setattr(page, field, value)
    if changed:
        page.save()


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0074_privacy_checkin"),
        ("catalog", "0075_dataregisterack"),
    ]

    operations = [
        migrations.RunPython(replace_inventory, restore_inventory),
    ]
