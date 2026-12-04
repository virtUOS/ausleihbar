# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Register of the personal data the system stores — the single source of
truth for the data overview on the privacy page.

Each app keeps its own entries in ``<app>/data_register.py`` (``ENTRIES``);
whoever adds personal data adds an entry there. Only entries whose ``active``
check is true are published (``GET /api/data-register/``). Text is German on
purpose: it feeds a legal page of a German university.

``fields`` lists the model fields an entry covers (``app_label.Model.field``);
a coverage test checks that no personal-data field is left unmapped.
"""

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module

from django.apps import apps


def always() -> bool:
    return True


@dataclass(frozen=True)
class Entry:
    key: str
    category: str
    data: str
    purpose: str
    legal_basis: str
    retention: str | Callable[[], str]
    fields: tuple[str, ...] = ()
    active: Callable[[], bool] = always

    def retention_text(self) -> str:
        return self.retention() if callable(self.retention) else self.retention


# Fixed order of the apps in the published table.
APP_ORDER = ("accounts", "lending", "catalog", "desksharing", "lti")


def all_entries() -> list[Entry]:
    """Every entry of the installed apps (active or not), then the entries of
    ``common``. Apps without a register module are skipped."""
    entries: list[Entry] = []
    for app in APP_ORDER:
        if not apps.is_installed(app):
            continue
        try:
            module = import_module(f"{app}.data_register")
        except ModuleNotFoundError as exc:
            if exc.name != f"{app}.data_register":
                raise
            continue
        entries.extend(module.ENTRIES)
    entries.extend(ENTRIES)
    return entries


def active_entries() -> list[dict]:
    """The entries shown on the privacy page, retention resolved to text."""
    return [
        {
            "key": e.key,
            "category": e.category,
            "data": e.data,
            "purpose": e.purpose,
            "legal_basis": e.legal_basis,
            "retention": e.retention_text(),
        }
        for e in all_entries()
        if e.active()
    ]


ENTRIES: list[Entry] = [
    Entry(
        key="common.session",
        category="Sitzung",
        data="Technisch notwendige Cookies: ein Sitzungs-Cookie nach der "
        "Anmeldung und ein Cookie zum Schutz vor Formular-Fälschung (CSRF). "
        "Auf dem Server wird zur Sitzung ein Datensatz gespeichert, der auch "
        "das ID-Token des Hochschul-Logins (Name, E-Mail-Adresse und "
        "übermittelte Attribute) enthält.",
        purpose="Aufrechterhaltung der angemeldeten Sitzung und Schutz vor "
        "Missbrauch.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO; § 25 Abs. 2 TDDDG "
        "(unbedingt erforderlich).",
        retention="Mit der Abmeldung endet die Sitzung und der Sitzungsdatensatz "
        "auf dem Server wird gelöscht. Ohne Abmeldung läuft die Sitzung "
        "nach 14 Tagen ab; der abgelaufene Datensatz bleibt dann bis zur "
        "Bereinigung durch den Betrieb bestehen.",
    ),
]

# Explicit reassurances. Each claim was checked against the code.
NOT_COLLECTED: list[str] = [
    "Es werden keine Profilbilder oder Dateien von Ausleihenden gespeichert.",
    "Versandte E-Mails werden nicht archiviert; darin enthaltene Freitexte "
    "(Bestätigungsnachricht, Verwarnungsnotiz) sind Teil der Buchungs- bzw. "
    "Verwarnungsdaten. Protokolliert wird zusätzlich, an wen und wann eine "
    "Erinnerung wegen überfälliger Gegenstände gesendet wurde.",
    "Es werden keine Tracking- oder Analyse-Cookies gesetzt.",
    "Meldungen über blockierte Inhalte (Content-Security-Policy) enthalten "
    "keine personenbezogenen Daten; gespeichert werden nur der Seitenpfad "
    "ohne Parameter und die betroffene Ressource.",
    "Die Anwendung speichert keine IP-Adressen in der Datenbank; zur "
    "Missbrauchsbegrenzung werden sie nur flüchtig im Arbeitsspeicher "
    "gezählt.",
]
