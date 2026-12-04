# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the lending app."""

from common.data_register import Entry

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
]
