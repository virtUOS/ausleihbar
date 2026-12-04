# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Coverage guard of the personal-data register: every field that looks like
personal data must be mapped to a register entry or explicitly excepted."""
from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.test import SimpleTestCase

from common.data_register import EXCEPTIONS, all_entries, personal_fields


def _covered() -> set[str]:
    return {name for entry in all_entries() for name in entry.fields}


class DataRegisterCoverageTests(SimpleTestCase):
    def test_every_personal_field_is_registered(self):
        missing = sorted(personal_fields() - _covered() - set(EXCEPTIONS))
        self.assertFalse(
            missing,
            "Personal-data fields not in the data register: "
            + ", ".join(missing)
            + " — add it to an Entry.fields in <app>/data_register.py or to "
            "EXCEPTIONS with a reason.",
        )

    def test_registered_fields_exist(self):
        stale = []
        for name in sorted(_covered() | set(EXCEPTIONS)):
            try:
                app_label, model_name, field_name = name.split(".")
                apps.get_model(app_label, model_name)._meta.get_field(field_name)
            except (ValueError, LookupError, FieldDoesNotExist):
                stale.append(name)
        self.assertFalse(stale, f"Unknown fields in the data register: {stale}")

    def test_exceptions_have_reasons(self):
        empty = [name for name, reason in EXCEPTIONS.items() if not reason.strip()]
        self.assertFalse(empty, f"Exceptions without a reason: {empty}")

    def test_heuristic_finds_known_fields(self):
        found = personal_fields()
        for name in (
            "accounts.User.email",            # EmailField
            "lending.Booking.borrower",       # FK to the user model
            "lending.Booking.note",           # free text next to a user FK
            "accounts.User.claims",           # JSON on the user model
            "accounts.AccessGroup.members",   # M2M to the user model
        ):
            self.assertIn(name, found)
        # One hop: relations to and free text on models next to a user-linked one.
        self.assertIn("lending.BookingItem.booking", found)
        self.assertIn("desksharing.DisplayEvent.reservation", found)
        self.assertIn("catalog.ResourceDefect.note", found)
        self.assertNotIn("lending.Booking.id", found)
        self.assertNotIn("lending.Booking.status", found)  # CharField with choices
