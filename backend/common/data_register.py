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

import functools
import hashlib
import json
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from importlib import import_module

from django.apps import apps
from django.conf import settings
from django.db import models


def always() -> bool:
    return True


# Results of ``per_call`` helpers while ``active_entries`` runs.
_call_cache: ContextVar[dict | None] = ContextVar("data_register_call_cache", default=None)


def per_call(fn: Callable[[], object]) -> Callable[[], object]:
    """Compute a shared helper (e.g. a retention range several entries
    quote) once per ``active_entries`` call instead of once per entry.
    Outside such a call it simply runs."""

    @functools.wraps(fn)
    def wrapper():
        cache = _call_cache.get()
        if cache is None:
            return fn()
        if fn not in cache:
            cache[fn] = fn()
        return cache[fn]

    return wrapper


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
    token = _call_cache.set({})
    try:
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
    finally:
        _call_cache.reset(token)


def snapshot(entries: list[dict]) -> dict:
    """``{key: {"category", "hash"}}`` of the published entries; the hash
    covers the whole entry, so any change to its text shows up."""
    return {
        e["key"]: {
            "category": e["category"],
            "hash": hashlib.sha256(
                json.dumps(e, sort_keys=True).encode("utf-8")
            ).hexdigest(),
        }
        for e in entries
    }


def fingerprint(snap: dict) -> str:
    """sha256 over the whole snapshot (stable JSON): what an admin saw."""
    return hashlib.sha256(
        json.dumps(snap, sort_keys=True).encode("utf-8")
    ).hexdigest()


def register_status() -> dict:
    """Whether the published register differs from what an admin last
    confirmed (``catalog.DataRegisterAck``). Lists category names only."""
    from catalog.models import DataRegisterAck

    ack = DataRegisterAck.objects.filter(pk=1).first()
    confirmed = (ack.snapshot if ack else None) or {}
    current = snapshot(active_entries())
    # Several entries may share a category: list each category once.
    added = list(dict.fromkeys(
        v["category"] for k, v in current.items() if k not in confirmed
    ))
    removed = list(dict.fromkeys(
        v["category"] for k, v in confirmed.items() if k not in current
    ))
    updated = list(dict.fromkeys(
        v["category"]
        for k, v in current.items()
        if k in confirmed and confirmed[k].get("hash") != v["hash"]
    ))
    at = ack.acknowledged_at if ack else None
    return {
        "fingerprint": fingerprint(current),
        "changed": bool(added or removed or updated),
        "added": added,
        "removed": removed,
        "updated": updated,
        "acknowledged_at": at.isoformat() if at else None,
    }


def _administration_retention() -> str:
    from catalog.models import TrashSetting

    days = TrashSetting.objects.filter(pk=1).values_list(
        "retention_days", flat=True
    ).first() or TrashSetting._meta.get_field("retention_days").default
    return (
        "Protokolleinträge werden nicht automatisch gelöscht; sie bleiben "
        "auch nach der Anonymisierung eines Kontos erhalten. Die Angabe, "
        f"wer einen Eintrag gelöscht hat, wird nach {days} Tagen mit dem "
        "Eintrag aus dem Papierkorb endgültig gelöscht. "
        "Registrierungsschlüssel bleiben bis zu ihrer Löschung durch "
        "Administrierende gespeichert."
    )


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
        fields=(
            "sessions.Session.session_data",
            "basicbar_auth.UserSession.user",
            "basicbar_auth.UserSession.session_key",
        ),
    ),
    Entry(
        key="common.browser_storage",
        category="Speicher im Browser",
        data="Im Browser (Local Storage) werden nur Bedienungseinstellungen "
        "abgelegt: Sprache, Farbschema, zuletzt gewählter Pool und je Pool "
        "die zuletzt gewählte Etage bei den Arbeitsplätzen, Plan- oder "
        "Listenansicht und Sortierung, auf- oder zugeklappte Bereiche, "
        "zuletzt geöffnete Seite und Pool-Auswahl im Verwaltungs- und "
        "Verleihbereich. Für die Dauer des Browser-Tabs (Session Storage) "
        "werden die Seite, zu der nach der Anmeldung zurückgekehrt wird, "
        "und ein Merker für den automatischen Anmeldeversuch gespeichert. "
        "Ein als Anzeigetafel eingerichteter Browser speichert dort seine "
        "Gerätekennung, mit der er sich beim Server ausweist.",
        purpose="Bedienkomfort (Einstellungen bleiben erhalten) und "
        "Wiedererkennung einer Anzeigetafel.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO; § 25 Abs. 2 TDDDG "
        "(unbedingt erforderlich).",
        retention="Bis die Angaben im Browser gelöscht werden; die Angaben "
        "im Session Storage bis zum Schließen des Tabs. Auf dem Server "
        "werden sie nicht gespeichert.",
    ),
    Entry(
        key="common.recipients",
        category="Empfänger und Übermittlungen",
        data="E-Mail-Benachrichtigungen (z. B. Buchungsbestätigungen, "
        "Erinnerungen, Verwarnungen) werden mit Name, E-Mail-Adresse und "
        "dem Inhalt der Nachricht über den konfigurierten Mailserver "
        "versandt. Die Anmeldung erfolgt über den Identitätsanbieter des "
        "Hochschul-Logins (OpenID Connect): Er übermittelt Name, "
        "E-Mail-Adresse, Kennung und Attribute; meldet sich eine Person "
        "dort ab, teilt er dies der Anwendung mit, die dann die Sitzungen "
        "dieser Person beendet.",
        purpose="Benachrichtigung der Nutzenden und Anmeldung über das "
        "zentrale Hochschul-Login.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Die Anwendung speichert versandte Nachrichten nicht. Die "
        "Speicherung beim Mailserver und beim Identitätsanbieter richtet "
        "sich nach deren Betrieb.",
    ),
    Entry(
        key="common.administration",
        category="Verwaltungsprotokoll",
        data="Änderungen im technischen Administrationsbereich werden mit "
        "handelnder Person, Zeitpunkt, Art der Änderung, Bezeichnung des "
        "geänderten Datensatzes (bei Konten z. B. Name oder Nutzerkennung) "
        "und einer Änderungsbeschreibung protokolliert. Bei Katalogeinträgen "
        "im Papierkorb (z. B. Pools, Produkte, Gegenstände) wird gespeichert, "
        "wer sie gelöscht hat. Bei Registrierungsschlüsseln für "
        "Lernplattformen wird gespeichert, wer sie ausgestellt hat, mit "
        "einer optionalen Notiz. Wenn Administrierende Änderungen am "
        "Datenverzeichnis der Datenschutzseite bestätigen, wird gespeichert, "
        "wer das wann getan hat.",
        purpose="Nachvollziehbarkeit von Änderungen durch Administrierende "
        "und Verleihende, Wiederherstellung aus dem Papierkorb.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention=_administration_retention,
        fields=(
            "admin.LogEntry.user",
            "admin.LogEntry.action_time",
            "admin.LogEntry.object_id",
            "admin.LogEntry.object_repr",
            "admin.LogEntry.change_message",
            "catalog.Category.deleted_by",
            "catalog.Product.deleted_by",
            "catalog.ProductSet.deleted_by",
            "catalog.ProductType.deleted_by",
            "catalog.Resource.deleted_by",
            "catalog.ResourcePool.deleted_by",
            "catalog.Section.deleted_by",
            "basicbar_lti.LtiRegistrationToken.created_by",
            "basicbar_lti.LtiRegistrationToken.note",
            "catalog.DataRegisterAck.acknowledged_by",
        ),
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


# Fields the coverage heuristic flags that hold no personal data, each with
# the reason. Catalog content sits on models that merely record who trashed
# them (``deleted_by``); the reason applies to every language variant.
def _content(model: str, names: tuple[str, ...], reason: str, langs=("", "_de", "_en")):
    return {f"{model}.{name}{lang}": reason for name in names for lang in langs}


_CATALOG_TEXT = "catalog content written by lenders/admins about the object, not a person"
EXCEPTIONS: dict[str, str] = {
    **_content("catalog.Category", ("name", "description"), _CATALOG_TEXT),
    **_content("catalog.Section", ("title", "description"), _CATALOG_TEXT),
    **_content("catalog.ProductType", ("name", "description"), _CATALOG_TEXT),
    "catalog.ProductType.attribute_schema": "attribute template of a product type",
    **_content("catalog.ProductSet", ("name", "description"), _CATALOG_TEXT),
    **_content(
        "catalog.Product",
        ("title", "short_description", "description", "return_info"),
        _CATALOG_TEXT,
    ),
    "catalog.Product.attributes": "product properties (e.g. weight, connectors)",
    "catalog.Resource.attributes": "device properties of an item (e.g. last maintenance)",
    "catalog.Resource.inventory_number": "identifier of an item",
    "catalog.Resource.qr_code_id": "identifier of an item's QR label",
    "catalog.Resource.serial_number": "manufacturer serial number of an item",
    "catalog.Resource.storage_location": "where an item is stored",
    "catalog.Resource.owning_institution": "organisational unit owning an item",
    "catalog.Resource.procuring_institution": "organisational unit that bought an item",
    **_content(
        "catalog.ResourcePool",
        ("name", "description", "address", "room", "directions", "email_note"),
        "pool configuration shown in the shop",
    ),
    "catalog.ResourcePool.pool_id": "pool slug",
    "catalog.ResourcePool.accent_color": "pool colour",
    "catalog.ResourcePool.opening_hours": "pool opening hours",
    "catalog.ResourcePool.defect_gitlab_url": "GitLab project URL of a pool (configuration)",
    "catalog.ResourcePool.defect_gitlab_token": "GitLab access token (secret, not personal)",
    "accounts.AccessGroup.name": "name of a group",
    "accounts.AccessGroup.description": "description of a group",
    "accounts.AccessGroup.claim_key": "claim rule of a group (which login attribute to match)",
    **_content("desksharing.Place", ("name",), "name of a desk or meeting room"),
    "desksharing.Place.plan_symbol": "position of a place on the floor plan",
    "desksharing.Place.qr_token": "token of a place's QR label",
    "catalog.DataRegisterAck.snapshot": "register keys, category names and content hashes, no personal data",
    "basicbar_lti.LtiRegistrationToken.token_hash": "hash of a one-time registration secret",
    # One hop from a user-linked model (``personal_fields``):
    "catalog.ProductImage.product": "gallery image of a product",
    "catalog.ProductSetImage.product_set": "gallery image of a set",
    "catalog.ProductSetItem.product": "product contained in a set",
    "catalog.ProductSetItem.product_set": "set a product belongs to",
    "lending.Block.product": "product a closure applies to",
    "lending.Block.resource": "item a closure applies to",
    "lending.Block.resource_pool": "pool a closure applies to",
    "lending.Block.reason": "public reason of a closure (e.g. holiday)",
    **_content("desksharing.Room", ("name",), "name of a room"),
    "desksharing.Room.pool": "department a room belongs to",
    "desksharing.DeskSettings.pool": "department the settings belong to",
    "desksharing.DeskSettings.assistant_group": "group of a department's assistants",
    "desksharing.DeskSettings.business_hours": "department business hours",
    "desksharing.DeskSettings.status_presets": "department's status suggestions",
    "desksharing.Display.resource": "item a sign is attached to",
    "desksharing.Display.name": "name of a display",
    "desksharing.Display.firmware": "firmware version of a display",
    "desksharing.Display.last_etag": "cache tag of a display's last frame",
    "desksharing.Display.pairing_code": "short-lived pairing code of a display",
    "desksharing.Display.secret_hash": "hash of a display's device secret",
    "desksharing.Display.ui_state": "button-session state of a display (no person)",
}


def _is_text(field) -> bool:
    return isinstance(field, (models.TextField, models.JSONField)) or (
        isinstance(field, models.CharField) and not field.choices
    )


def personal_fields() -> set[str]:
    """Fields of all installed models that look like personal data
    (``app_label.Model.field``):

    - relations to the user model, e-mail and IP fields;
    - on the user model or a model with a user relation ("user-linked"):
      free text (``TextField``, ``CharField`` without choices) and
      ``JSONField``;
    - one hop further, on models with a FK/O2O to a user-linked model
      (e.g. a booking position of a booking): that relation and their free
      text / JSON.

    Auto-created fields and reverse relations never count. Limit: models two
    or more hops away from a user, and personal data in other field types
    (dates, numbers, flags), are only covered where an entry maps them by
    hand."""
    user_model = apps.get_model(settings.AUTH_USER_MODEL)
    concrete = [m for m in apps.get_models() if not m._meta.proxy]

    def relations(model):
        return [
            f for f in (*model._meta.fields, *model._meta.many_to_many)
            if f.is_relation and not f.auto_created
        ]

    linked = {
        m for m in concrete
        if m is user_model or any(f.related_model is user_model for f in relations(m))
    }
    found: set[str] = set()
    for model in concrete:
        own = [
            f for f in (*model._meta.local_fields, *model._meta.local_many_to_many)
            if not f.auto_created
        ]
        hops = {
            f for f in relations(model)
            if (f.many_to_one or f.one_to_one)
            and f.related_model in linked and f.related_model is not user_model
        }
        near_user = model in linked or bool(hops)
        for field in own:
            if field.is_relation:
                personal = field.related_model is user_model or (
                    model not in linked and field in hops
                )
            elif isinstance(field, (models.EmailField, models.GenericIPAddressField)):
                personal = True
            else:
                personal = near_user and _is_text(field)
            if personal:
                found.add(f"{model._meta.label}.{field.name}")
    return found
