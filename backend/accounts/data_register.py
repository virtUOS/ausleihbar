# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the accounts app."""

from common.data_register import Entry


def _account_retention() -> str:
    from .models import RetentionSetting

    # Read-only: this runs on an anonymous public endpoint, never create.
    setting = RetentionSetting.objects.filter(pk=1).first() or RetentionSetting()
    base = "Bis zur Löschung des Kontos. "
    if not setting.enabled:
        return base + (
            "Eine automatische Anonymisierung inaktiver Konten ist derzeit "
            "nicht aktiviert."
        )
    years, rest = divmod(setting.retention_days, 365)
    if rest or not years:
        window = f"{setting.retention_days} Tage"
    else:
        window = "1 Jahr" if years == 1 else f"{years} Jahre"
    return base + (
        f"Konten ohne Aktivität seit {window} und ohne laufende Ausleihe "
        "werden automatisch anonymisiert (Name, E-Mail-Adresse, Kennungen "
        "und freie Texte werden entfernt; die Vorgangshistorie bleibt "
        "ohne Personenbezug erhalten). Administrierende sind davon "
        "ausgenommen."
    )


def _strike_retention() -> str:
    from .models import StrikeSetting

    setting = StrikeSetting.objects.filter(pk=1).first() or StrikeSetting()
    days = setting.strike_expiry_days
    return (
        f"Eine Verwarnung gilt {days} Tage; danach wird sie nicht mehr "
        "gewertet, bleibt aber bis zur Anonymisierung bzw. Löschung des "
        "Kontos gespeichert (Grund und Notiz werden dabei entfernt)."
    )


ENTRIES = [
    Entry(
        key="accounts.account",
        category="Konto",
        data="Name, E-Mail-Adresse, Nutzerkennung und OIDC-Kennung (Subject) "
        "sowie die bei der Anmeldung übermittelten Attribute (Claims, z. B. "
        "Gruppen- oder Zugehörigkeitsangaben des Hochschul-Logins), "
        "bevorzugte Sprache, bei lokalen Konten (nur "
        "Administrations-Notzugänge) der Passwort-Hash, Zeitpunkt der "
        "letzten Anmeldung und der Verifizierung sowie der Sperrstatus.",
        purpose="Anmeldung, Zuordnung von Ausleihen, Benachrichtigung per "
        "E-Mail, Zugriffssteuerung über Gruppen und Sperrung bei "
        "Verstößen.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO (Wahrnehmung einer Aufgabe im "
        "öffentlichen Interesse – Ausleihe von Gegenständen der Hochschule).",
        retention=_account_retention,
        fields=(
            "accounts.User.username",
            "accounts.User.password",
            "accounts.User.first_name",
            "accounts.User.last_name",
            "accounts.User.email",
            "accounts.User.subject",
            "accounts.User.claims",
            "accounts.User.language",
            "accounts.User.verified_at",
            "accounts.User.last_login",
            "accounts.User.date_joined",
            "accounts.User.blocked_until",
            "accounts.User.blocked_permanently",
            "accounts.User.anonymized_at",
        ),
    ),
    Entry(
        key="accounts.roles",
        category="Rollen und Zugriffsgruppen",
        data="Zugehörigkeit zu Zugriffsgruppen und Rollen (Verleihende, "
        "Administrierende): manuell zugeordnet oder anhand der "
        "Login-Attribute automatisch ermittelt.",
        purpose="Steuerung, wer welche Pools sehen, ausleihen oder "
        "verwalten darf.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Bis zur Entfernung aus der Gruppe bzw. zur Anonymisierung "
        "oder Löschung des Kontos; über Login-Attribute ermittelte Gruppenzugehörigkeiten "
        "werden nicht gespeichert, sondern bei Bedarf berechnet; nur die "
        "Administrationsrolle, die aus einer Gruppe des Hochschul-Logins "
        "abgeleitet wird, wird am Konto gespeichert.",
        fields=(
            "accounts.AccessGroup.members",
            "accounts.User.is_staff",
            "accounts.User.is_superuser",
        ),
    ),
    Entry(
        key="accounts.strikes",
        category="Verwarnungen",
        data="Von Verleihenden ausgesprochene Verwarnungen: betroffene "
        "Person, Begründung, ggf. zugehörige Ausleihe, ausstellende Person, "
        "Zeitpunkt und Ablauf. Eine optionale persönliche Notiz wird nur in "
        "der Verwarnungs-E-Mail mitgeschickt und intern für das "
        "Verleihteam gespeichert, nie der betroffenen Person in der "
        "Anwendung angezeigt.",
        purpose="Durchsetzung der Ausleihregeln, ggf. zeitweise oder "
        "dauerhafte Sperrung des Kontos.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention=_strike_retention,
        fields=(
            "accounts.Strike.user",
            "accounts.Strike.booking",
            "accounts.Strike.reason",
            "accounts.Strike.note",
            "accounts.Strike.issued_by",
            "accounts.Strike.created_at",
            "accounts.Strike.expires_at",
        ),
    ),
]
