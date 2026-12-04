# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of desksharing and the displays.

Desk entries are shown while a live department has desksharing enabled;
display entries only while a display of that kind is paired. Retention texts
read the departments' live ``retention_days`` (``privacy.anonymize_due``).
"""

from django.contrib.auth import get_user_model
from django.db.models import Q

from common.data_register import Entry

LEGAL_BASIS = "Art. 6 Abs. 1 lit. e DSGVO."


def _desks_enabled() -> bool:
    from .models import DeskSettings

    return DeskSettings.objects.filter(
        enabled=True, pool__is_active=True, pool__deleted_at__isnull=True
    ).exists()


def _door_signs(**target) -> bool:
    from .models import Display

    # A door sign is paired once it has a room or an item (``is_paired``).
    return Display.objects.filter(kind=Display.Kind.DOOR, **target).exists()


def _room_signs() -> bool:
    return _door_signs(room__isnull=False)


def _item_signs() -> bool:
    return _door_signs(resource__isnull=False, resource__deleted_at__isnull=True)


def _board(content: str) -> bool:
    from .models import Display

    # A board is paired once claimed (``is_paired``).
    return Display.objects.filter(
        kind=Display.Kind.BOARD, paired_at__isnull=False, board_content=content
    ).exists()


def _retention_range() -> tuple[int, int]:
    """Lowest and highest retention ``privacy.anonymize_due`` applies to the
    stored data: the departments with places, bookings or series, the
    enabled ones, the departments of door-display events, and the default
    for data without a department (bookings, series and events without one,
    absences of people in no department)."""
    from . import privacy, rights
    from .models import Absence, DeskSettings, DisplayEvent, Reservation, Series

    default = privacy.DEFAULT_RETENTION_DAYS
    by_pool = privacy.retention_by_pool()
    days = set(by_pool.values()) | set(
        DeskSettings.objects.filter(
            enabled=True, pool__is_active=True, pool__deleted_at__isnull=True
        ).values_list("retention_days", flat=True)
    )
    # Door-display events: their department's setting, else the default.
    event_pools = set(
        DisplayEvent.objects.filter(pool__isnull=False).values_list("pool_id", flat=True)
    )
    configured = dict(
        DeskSettings.objects.filter(pool_id__in=event_pools).values_list(
            "pool_id", "retention_days"
        )
    )
    days |= {configured.get(pid, default) for pid in event_pools}
    # Data without a department falls back to the default.
    if (
        Reservation.objects.filter(pool__isnull=True)
        .filter(privacy.personal_data_q()).exists()
        or Series.objects.filter(pool__isnull=True)
        .filter(Q(holder__isnull=False) | Q(booked_by__isnull=False) | ~Q(comment=""))
        .exists()
        or DisplayEvent.objects.filter(pool__isnull=True).exists()
    ):
        days.add(default)
    # Absences: the shortest retention of the person's departments.
    absent_users = get_user_model().objects.filter(
        pk__in=Absence.objects.values("user_id")
    )
    for user in absent_users:
        pools = rights.member_pool_ids(user)
        days.add(min((by_pool.get(p, default) for p in pools), default=default))
    if not days:
        days = {privacy.DEFAULT_RETENTION_DAYS}
    return min(days), max(days)


def _days(n: int) -> str:
    return "1 Tag" if n == 1 else f"{n} Tage"


def _after_end() -> str:
    """"N Tage nach Ende" or "je nach Pool zwischen A und B Tagen nach Ende"."""
    low, high = _retention_range()
    if low == high:
        return f"{_days(low)} nach Ende"
    return f"je nach Pool zwischen {low} und {high} Tagen nach Ende"


def _reservation_retention() -> str:
    return (
        "Gebuchte und buchende Person sowie Kommentar werden "
        f"{_after_end()} der Buchung entfernt, bei Arbeitsplätzen von "
        "Personen, die ihren Namen verbergen, direkt nach dem Ende. "
        "Serienbuchungen ebenso nach ihrem letzten Tag bzw. ihrer "
        "Beendigung. Die Buchungen bleiben danach ohne Personenbezug für "
        "die Statistik erhalten. Die Zuordnung fester Arbeitsplätze gilt, "
        "bis sie geändert wird."
    )


def _absence_retention() -> str:
    return (
        f"Abwesenheiten werden {_after_end()} der Abwesenheit gelöscht; "
        "gehört die Person mehreren Pools an, gilt die kürzeste Frist."
    )


def _request_retention() -> str:
    return (
        f"Anfragen werden {_after_end()} der betroffenen Buchung gelöscht."
    )


def _display_retention() -> str:
    low, high = _retention_range()
    if low == high:
        window = "nach 1 Tag" if low == 1 else f"nach {low} Tagen"
    else:
        window = f"je nach Pool nach {low} bis {high} Tagen"
    return (
        f"Die Protokolleinträge der Tasten werden {window} gelöscht. Am "
        "Schild vorgenommene Buchungen von Besprechungsräumen sind keiner "
        "Person zugeordnet. Das Schild selbst speichert "
        "keine Namen."
    )


ENTRIES = [
    Entry(
        key="desksharing.reservations",
        category="Buchungen von Arbeitsplätzen und Besprechungsräumen",
        data="Gebuchte Person und buchende Person (bei Buchungen für andere "
        "eine andere Person), "
        "Platz, Pool, Zeitraum, Kommentar (Freitext), Status, Zeitpunkte "
        "von Check-in und Freigabe, Grund einer Freigabe (z. B. "
        "Abwesenheit) und Nichterscheinen; bei Serienbuchungen Wochentage, "
        "Uhrzeiten, Gültigkeitszeitraum und versandte "
        "Verlängerungserinnerungen; die Zuordnung fester Arbeitsplätze zu "
        "Personen. Bei Arbeitsplätzen können Personen ihren Namen "
        "verbergen: Er wird dann niemandem außer ihnen selbst angezeigt, "
        "auch nicht Administrierenden. Bei Besprechungsräumen werden Name "
        "und Kommentar den Berechtigten immer angezeigt.",
        purpose="Vergabe von Arbeitsplätzen und Besprechungsräumen, Check-in "
        "und Freigabe ungenutzter Plätze, Benachrichtigung per E-Mail, "
        "Statistik ohne Personenbezug.",
        legal_basis=LEGAL_BASIS,
        retention=_reservation_retention,
        fields=(
            "desksharing.Reservation.holder",
            "desksharing.Reservation.booked_by",
            "desksharing.Reservation.comment",
            "desksharing.Reservation.place",
            "desksharing.Reservation.pool",
            "desksharing.Reservation.period",
            "desksharing.Reservation.group",
            "desksharing.Reservation.series",
            "desksharing.Reservation.status",
            "desksharing.Reservation.checked_in_at",
            "desksharing.Reservation.late_until",
            "desksharing.Reservation.potentially_free_at",
            "desksharing.Reservation.released_at",
            "desksharing.Reservation.release_reason",
            "desksharing.Reservation.no_show",
            "desksharing.Reservation.holder_hidden",
            "desksharing.Reservation.owner_use",
            "desksharing.Reservation.created_at",
            "desksharing.Series.holder",
            "desksharing.Series.booked_by",
            "desksharing.Series.comment",
            "desksharing.Series.place",
            "desksharing.Series.pool",
            "desksharing.Series.weekdays",
            "desksharing.Series.start_hour",
            "desksharing.Series.end_hour",
            "desksharing.Series.valid_from",
            "desksharing.Series.valid_until",
            "desksharing.Series.cancelled_at",
            "desksharing.Series.reminder_28_sent",
            "desksharing.Series.reminder_7_sent",
            "desksharing.Series.created_at",
            "desksharing.Place.fixed_owner",
        ),
        active=_desks_enabled,
    ),
    Entry(
        key="desksharing.absences",
        category="Abwesenheiten",
        data="Zeitraum einer Abwesenheit (erster und letzter Tag), betroffene "
        "Person und eintragende Person. Ein Grund oder eine Art der "
        "Abwesenheit wird nicht gespeichert. Angezeigt wird eine "
        "Abwesenheit nur der Person selbst sowie den Administrierenden "
        "und Assistenzen des Pools. Andere sehen den festen Arbeitsplatz "
        "einer abwesenden Person in dieser Zeit als frei; auf "
        "Anzeigetafeln erscheint sie an ganztägig abwesenden Tagen nicht.",
        purpose="Freigabe gebuchter und fester Arbeitsplätze während der "
        "Abwesenheit.",
        legal_basis=LEGAL_BASIS,
        retention=_absence_retention,
        fields=(
            "desksharing.Absence.user",
            "desksharing.Absence.created_by",
            "desksharing.Absence.start_date",
            "desksharing.Absence.end_date",
            "desksharing.Absence.created_at",
        ),
        active=_desks_enabled,
    ),
    Entry(
        key="desksharing.requests",
        category="Tausch- und Freigabeanfragen",
        data="Anfragen, Plätze zu tauschen oder einen gebuchten Platz "
        "freizugeben: anfragende Person, betroffene Buchungen, gewünschte "
        "Zeiten, Status und Zeitpunkt sowie ob der Name der anfragenden "
        "Person angezeigt werden darf.",
        purpose="Abstimmung zwischen Buchenden ohne direkten Kontakt.",
        legal_basis=LEGAL_BASIS,
        retention=_request_retention,
        fields=(
            "desksharing.ReleaseRequest.requester",
            "desksharing.ReleaseRequest.reservation",
            "desksharing.ReleaseRequest.show_name",
            "desksharing.ReleaseRequest.wanted_period",
            "desksharing.ReleaseRequest.result",
            "desksharing.ReleaseRequest.series",
            "desksharing.ReleaseRequest.status",
            "desksharing.ReleaseRequest.created_at",
            "desksharing.SwapRequest.from_reservation",
            "desksharing.SwapRequest.to_reservation",
            "desksharing.SwapRequest.status",
            "desksharing.SwapRequest.created_at",
        ),
        active=_desks_enabled,
    ),
    Entry(
        key="desksharing.preferences",
        category="Einstellungen bei Arbeitsplätzen",
        data="Die Wahl, den eigenen Namen bei Arbeitsplätzen zu verbergen, "
        "Benachrichtigungseinstellungen je Ereignis, als Favoriten "
        "markierte Arbeitsplätze und Besprechungsräume, selbst "
        "gespeicherte Statustexte und das Datum der letzten "
        "Tageszusammenfassung per E-Mail.",
        purpose="Berücksichtigung persönlicher Einstellungen.",
        legal_basis=LEGAL_BASIS,
        retention="Bis die Person die Einstellung ändert oder den Favoriten "
        "entfernt; Favoriten von Plätzen, die die Person nicht mehr buchen "
        "darf, werden beim nächsten Abruf entfernt. Bei der Anonymisierung "
        "des Kontos werden die gespeicherten Statustexte gelöscht; die "
        "übrigen Einstellungen bleiben ohne Personenbezug am "
        "anonymisierten Konto.",
        fields=(
            "desksharing.DeskProfile.user",
            "desksharing.DeskProfile.hide_name",
            "desksharing.DeskProfile.last_summary_date",
            "desksharing.DeskProfile.own_statuses",
            "desksharing.NotificationPreference.user",
            "desksharing.NotificationPreference.event",
            "desksharing.NotificationPreference.channel",
            "desksharing.FavoritePlace.user",
            "desksharing.FavoritePlace.place",
            "desksharing.FavoritePlace.created_at",
        ),
        active=_desks_enabled,
    ),
    Entry(
        key="desksharing.personal_status",
        category="Persönlicher Status",
        data="Ein freiwilliger einzeiliger Status (z. B. „Gleich zurück“, "
        "höchstens 30 Zeichen) mit Ablaufzeit. Er wird nur dort angezeigt, "
        "wo auch der Name der Person sichtbar ist, also nie bei Personen, "
        "die ihren Namen verbergen (außer ihnen selbst).",
        purpose="Information der Kolleginnen und Kollegen über die "
        "Erreichbarkeit.",
        legal_basis=LEGAL_BASIS,
        retention="Höchstens bis zum Ende des Tages; danach wird der Status "
        "automatisch gelöscht, ebenso wenn die Person ihn entfernt, "
        "Administrierende des Pools ihn entfernen oder das Konto "
        "anonymisiert wird.",
        fields=(
            "desksharing.PersonalStatus.user",
            "desksharing.PersonalStatus.text",
            "desksharing.PersonalStatus.until",
            "desksharing.PersonalStatus.set_at",
        ),
        active=_desks_enabled,
    ),
    Entry(
        key="desksharing.room_signs",
        category="Türschilder an Räumen",
        data="Türschilder zeigen öffentlich die heutige Belegung der Plätze "
        "eines Raums: bei Arbeitsplätzen den Namen der gebuchten Person "
        "bzw. der Person mit festem Arbeitsplatz (nicht bei Personen, die "
        "ihren Namen verbergen) und ggf. ihren "
        "persönlichen Status, bei Besprechungsräumen den Kommentar oder "
        "den Namen. Über die Tasten am Schild lassen sich Buchungen ein- "
        "und auschecken und Besprechungsräume spontan ohne Personenbezug "
        "buchen. Diese Aktionen werden mit Schild, Raum, Platz, betroffener "
        "Buchung und Zeitpunkt protokolliert, ohne die handelnde Person.",
        purpose="Information vor Ort über die Belegung, Check-in und "
        "spontane Nutzung von Besprechungsräumen.",
        legal_basis=LEGAL_BASIS,
        retention=_display_retention,
        fields=(
            "desksharing.Reservation.display",
            "desksharing.DisplayEvent.reservation",
            "desksharing.DisplayEvent.pool",
            "desksharing.DisplayEvent.display_label",
            "desksharing.DisplayEvent.place",
            "desksharing.DisplayEvent.room",
            "desksharing.DisplayEvent.action",
            "desksharing.DisplayEvent.created_at",
        ),
        active=_room_signs,
    ),
    Entry(
        key="desksharing.item_signs",
        category="Schilder an Gegenständen",
        data="Schilder an Gegenständen zur Vor-Ort-Nutzung zeigen öffentlich "
        "den Zustand des Gegenstands und die heutigen Buchungszeiten mit "
        "Buchungscode, nie Namen oder andere Angaben zu Ausleihenden. Die "
        "Tasten aktualisieren nur die Anzeige.",
        purpose="Information vor Ort, ob und wann der Gegenstand frei ist.",
        legal_basis=LEGAL_BASIS,
        retention="Es werden keine zusätzlichen Daten gespeichert; die "
        "angezeigten Buchungen folgen den Fristen der Ausleihen.",
        active=_item_signs,
    ),
    Entry(
        key="desksharing.staff_board",
        category="Anzeigetafeln: Anwesenheit",
        data="Die Tafel zeigt die Namen (Nachname, Vorname) der Mitglieder "
        "der für sie gewählten Gruppen, die heute einen Arbeitsplatz "
        "gebucht oder einen festen Arbeitsplatz haben und nicht ganztägig "
        "abwesend sind, mit Platz, Beginn und ggf. persönlichem Status; "
        "Personen, die ihren Namen verbergen, erscheinen nicht. Für "
        "Besprechungsräume zeigt sie die heutigen Belegungen mit Kommentar "
        "oder, nur bei Mitgliedern dieser Gruppen, mit Namen. Ob jemand "
        "tatsächlich anwesend ist (Check-in), zeigt sie nicht.",
        purpose="Orientierung, wer heute an welchem Platz arbeitet, und "
        "Übersicht über die Besprechungsräume.",
        legal_basis=LEGAL_BASIS,
        retention="Die Tafel speichert keine eigenen Daten; sie zeigt den "
        "aktuellen Stand der Buchungen.",
        active=lambda: _board("staff"),
    ),
    Entry(
        key="desksharing.item_board",
        category="Anzeigetafeln: Gegenstände",
        data="Die Tafel listet die Gegenstände zur Vor-Ort-Nutzung der "
        "gewählten Pools mit Zustand und den heutigen Buchungszeiten und "
        "Buchungscodes; Namen oder andere Angaben zu Ausleihenden zeigt sie "
        "nie.",
        purpose="Information vor Ort, welche Gegenstände wann frei sind.",
        legal_basis=LEGAL_BASIS,
        retention="Die Tafel speichert keine eigenen Daten; die angezeigten "
        "Buchungen folgen den Fristen der Ausleihen.",
        active=lambda: _board("items"),
    ),
]
