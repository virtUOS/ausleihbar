# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the lending app."""

from common.data_register import Entry


def _checkin_used() -> bool:
    from django.db.models import Q

    from catalog.models import Product

    from .models import BookingItem

    # Default manager: a trashed product doesn't switch the area on, but
    # stored check-in or release times keep it on.
    return (
        Product.objects.filter(checkin_required=True).exists()
        or BookingItem.objects.filter(
            Q(checked_in_at__isnull=False) | Q(released_at__isnull=False)
        ).exists()
    )


ENTRIES = [
    Entry(
        key="lending.bookings",
        category="Ausleihen und Buchungen",
        data="Wer wann welche Gegenstände ausleihen möchte bzw. ausgeliehen "
        "hat: Ausleihende Person, Buchungscode, Status, Zeiträume, "
        "Zeitpunkte von Bestätigung, Ausgabe und Rückgabe, Hinweis der "
        "ausleihenden Person (Freitext) und Bestätigungsnachricht des "
        "Verleihteams (Freitext). Offene Warenkörbe halten Gegenstände nur "
        "kurz reserviert.",
        purpose="Durchführung der Ausleihe, Verfügbarkeitsplanung, "
        "Ausgabe und Rücknahme, Benachrichtigung per E-Mail.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Bis zur Anonymisierung oder Löschung des Kontos. Bei der "
        "Anonymisierung werden Hinweis und Bestätigungsnachricht entfernt; "
        "die Buchungen bleiben ohne Personenbezug als Verlauf erhalten.",
        fields=(
            "lending.Booking.borrower",
            "lending.Booking.code",
            "lending.Booking.status",
            "lending.Booking.note",
            "lending.Booking.confirmation_message",
            "lending.Booking.expires_at",
            "lending.Booking.pickup_reminded_at",
            "lending.Booking.checkout_id",
            "lending.Booking.confirmed_at",
            "lending.Booking.confirmation_mailed_at",
            "lending.Booking.duration_override",
            "lending.Booking.submitted_at",
            "lending.Booking.resource_pool",
            "lending.Booking.created_at",
            "lending.BookingItem.booking",
            "lending.BookingItem.resource",
            "lending.BookingItem.created_at",
            "lending.BookingItem.period",
            "lending.BookingItem.is_active",
            "lending.BookingItem.handed_out_at",
            "lending.BookingItem.returned_at",
            "lending.BookingItem.missing_notified_at",
        ),
    ),
    Entry(
        key="lending.reminders",
        category="Erinnerungen an überfällige Gegenstände",
        data="Protokoll der Erinnerungs-E-Mails bei überfälliger Abholung "
        "oder Rückgabe: Empfängeradresse, Zeitpunkt, Anzahl überfälliger "
        "Abholungen und Rückgaben sowie Zähler und Zeitpunkte der "
        "letzten Erinnerungen je Position.",
        purpose="Nachweis und Begrenzung der Erinnerungen, Information "
        "des Verleihteams.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Bis zur Anonymisierung oder Löschung des Kontos; die "
        "Empfängeradresse wird bei der Anonymisierung entfernt.",
        fields=(
            "lending.BookingReminder.booking",
            "lending.BookingReminder.recipient",
            "lending.BookingReminder.overdue_pickups",
            "lending.BookingReminder.overdue_returns",
            "lending.BookingItem.overdue_pickup_reminders",
            "lending.BookingItem.overdue_pickup_reminded_at",
            "lending.BookingItem.overdue_return_reminders",
            "lending.BookingItem.overdue_return_reminded_at",
            "lending.BookingItem.overdue_pool_notified_at",
        ),
    ),
    Entry(
        key="lending.checkin",
        category="Check-in bei Vor-Ort-Nutzung",
        data="Bei Gegenständen mit Check-in: ob für eine Buchungsposition "
        "ein Check-in nötig ist, Zeitpunkt des Check-ins (über den QR-Code "
        "am Gegenstand oder durch das Verleihteam) und Zeitpunkt der "
        "automatischen Freigabe, wenn der Check-in nicht rechtzeitig "
        "erfolgt („Nicht wahrgenommen“). Über die Freigabe wird die "
        "ausleihende Person per E-Mail informiert; eine Verwarnung wird "
        "dabei nicht ausgesprochen.",
        purpose="Freigabe nicht genutzter Zeiten für andere Ausleihende.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Wie die zugehörige Buchung: bis zur Anonymisierung oder "
        "Löschung des Kontos; danach ohne Personenbezug als Verlauf.",
        fields=(
            "lending.BookingItem.checkin_required",
            "lending.BookingItem.checked_in_at",
            "lending.BookingItem.released_at",
        ),
        active=_checkin_used,
    ),
]
