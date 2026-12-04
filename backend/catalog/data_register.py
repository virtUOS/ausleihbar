# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the catalog app."""

from common.data_register import Entry


def _gitlab_used() -> bool:
    from .models import ResourcePool

    # Default manager: trashed pools don't count.
    return ResourcePool.objects.exclude(defect_gitlab_url="").exists()


def _ai_used() -> bool:
    from basicbar_integrations import ai

    return ai.is_enabled()


def _translation_used() -> bool:
    from basicbar_integrations import translation_service

    return translation_service.is_enabled()


ENTRIES = [
    Entry(
        key="catalog.favorites",
        category="Merkliste",
        data="Von angemeldeten Personen als Favorit markierte Produkte.",
        purpose="Schnelles Wiederfinden und gemeinsame Verfügbarkeitsprüfung "
        "der markierten Produkte.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Bis die Person den Favoriten entfernt. Bei der Anonymisierung des "
        "Kontos bleiben die Favoriten am anonymisierten Konto bestehen, "
        "sind aber keiner Person mehr zuzuordnen.",
        fields=(
            "catalog.Favorite.user",
            "catalog.Favorite.product",
        ),
    ),
    Entry(
        key="catalog.defect_gitlab",
        category="Defektmeldungen an GitLab",
        data="Wird ein Gegenstand als defekt gemeldet, legt die Anwendung für "
        "Pools mit eingerichteter GitLab-Anbindung ein Ticket im "
        "GitLab-Projekt des Pools an: Pool, Produkt, Inventar- und "
        "Seriennummer des Gegenstands und die freie Defektbeschreibung des "
        "Verleihteams. Angaben zu Ausleihenden werden nicht übermittelt; "
        "die Defektbeschreibung sollte keine Personen nennen.",
        purpose="Weitergabe von Defekten an die zuständige technische "
        "Betreuung.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="In der Anwendung wird nur der Link auf das Ticket "
        "gespeichert. Die Speicherung in GitLab richtet sich nach dem "
        "Betrieb des GitLab-Projekts.",
        active=_gitlab_used,
    ),
    Entry(
        key="catalog.ai",
        category="KI-Vorschläge",
        data="Auf Anforderung des Verleihteams werden Katalogtexte (Namen und "
        "Beschreibungen von Produkttypen und Produkten, Kategorienamen) "
        "sowie der Text hochgeladener PDF-Dokumente (z. B. "
        "Bedienungsanleitungen) an das konfigurierte KI-Sprachmodell "
        "gesendet, um Eigenschaften, Texte oder Kategorien vorzuschlagen. "
        "Daten aus Konten oder Buchungen werden nicht übermittelt.",
        purpose="Unterstützung beim Pflegen des Katalogs.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Die Anwendung speichert nur die übernommenen Vorschläge. "
        "Die Verarbeitung beim KI-Dienst richtet sich nach dessen Betrieb.",
        active=_ai_used,
    ),
    Entry(
        key="catalog.translation",
        category="Maschinelle Übersetzung",
        data="Auf Anforderung werden Inhaltstexte (z. B. Produkt-, Kategorie- "
        "oder Seitentexte) an den konfigurierten Übersetzungsdienst "
        "(LibreTranslate) gesendet, um eine Übersetzung vorzuschlagen. "
        "Daten aus Konten oder Buchungen werden nicht übermittelt.",
        purpose="Vorbefüllung von Übersetzungen der Inhalte.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Die Anwendung speichert nur die übernommenen "
        "Übersetzungen. Die Verarbeitung beim Übersetzungsdienst richtet "
        "sich nach dessen Betrieb.",
        active=_translation_used,
    ),
]
