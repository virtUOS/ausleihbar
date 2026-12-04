# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Tests for the personal-data register and its public endpoint."""
from basicbar_lti.models import LtiPlatform
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import RetentionSetting
from catalog.models import Product, ProductType, Resource, ResourcePool
from common.data_register import active_entries
from desksharing.models import Building, DeskSettings, Display, Floor, Room

URL = "/api/data-register/"
ENTRY_KEYS = {"key", "category", "data", "purpose", "legal_basis", "retention"}


class DataRegisterEndpointTests(TestCase):
    def _entries(self):
        return {e["key"]: e for e in self.client.get(URL).json()["collected"]}

    def test_public_endpoint_anonymous(self):
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(set(body), {"collected", "not_collected"})
        self.assertTrue(body["collected"])
        self.assertTrue(body["not_collected"])
        for item in body["collected"]:
            self.assertEqual(set(item), ENTRY_KEYS)
            self.assertTrue(all(isinstance(v, str) and v for v in item.values()))

    def test_base_entries_always_listed(self):
        keys = set(self._entries())
        self.assertLessEqual(
            {
                "accounts.account",
                "lending.bookings",
                "lending.reminders",
                "accounts.roles",
                "accounts.strikes",
                "catalog.favorites",
                "common.session",
            },
            keys,
        )

    def test_account_retention_follows_setting(self):
        RetentionSetting.objects.create(enabled=True, retention_days=730)
        retention = self._entries()["accounts.account"]["retention"]
        self.assertIn("2 Jahre", retention)
        self.assertIn("anonymisiert", retention)

        RetentionSetting.load()
        RetentionSetting.objects.update(enabled=False)
        retention = self._entries()["accounts.account"]["retention"]
        self.assertNotIn("2 Jahre", retention)
        self.assertIn("nicht aktiviert", retention)

    def test_no_internals_leak(self):
        ResourcePool.objects.create(
            name="Geheimpool-XYZ", defect_gitlab_url="https://gitlab.example/x"
        )
        text = self.client.get(URL).content.decode()
        self.assertNotIn("Geheimpool-XYZ", text)
        self.assertNotIn("gitlab.example", text)


# Optional areas ---------------------------------------------------------------

OPTIONAL_KEYS = {
    "lending.checkin",
    "desksharing.item_signs",
    "desksharing.room_signs",
    "desksharing.staff_board",
    "desksharing.item_board",
    "desksharing.reservations",
    "desksharing.absences",
    "desksharing.requests",
    "desksharing.preferences",
    "desksharing.personal_status",
    "lti.course_pools",
    "catalog.defect_gitlab",
    "catalog.ai",
    "catalog.translation",
}
ALWAYS_KEYS = {
    "common.browser_storage", "common.recipients", "common.administration",
    "catalog.pool_contacts", "catalog.item_notes",
}
SERVICES_OFF = {
    "AI_PROVIDER": "none",
    "CONTENT_TRANSLATION_PROVIDER": "none",
    "LIBRETRANSLATE_URL": "",
}
AI_ON = {
    "AI_PROVIDER": "litellm",
    "AI_BASE_URL": "https://ai.example/v1",
    "AI_API_KEY": "k",
    "AI_MODEL": "m",
}
TRANSLATION_ON = {
    "CONTENT_TRANSLATION_PROVIDER": "libretranslate",
    "LIBRETRANSLATE_URL": "https://lt.example",
}


def _keys():
    return {e["key"] for e in active_entries()}


@override_settings(**SERVICES_OFF)
class OptionalAreaTests(TestCase):
    def setUp(self):
        self.pool = ResourcePool.objects.create(name="P", pool_id="p")

    def _product(self, **kw):
        ptype, _ = ProductType.objects.get_or_create(name="T")
        return Product.objects.create(product_type=ptype, title="X", **kw)

    def _resource(self):
        return Resource.objects.create(
            product=self._product(use_type="onsite", requires_handout=False),
            resource_pool=self.pool, inventory_number="I-1", qr_code_id="QR-1",
        )

    def _room(self):
        floor = Floor.objects.create(
            building=Building.objects.create(code="B1"), name="EG"
        )
        return Room.objects.create(floor=floor, pool=self.pool, name="R1")

    def _display(self, n=0, **kw):
        return Display.objects.create(secret_hash=f"{n:064d}", **kw)

    def _enable_desks(self, pool=None, days=None):
        settings_ = DeskSettings.for_pool(pool or self.pool)
        settings_.enabled = True
        if days is not None:
            settings_.retention_days = days
        settings_.save()

    def test_optional_areas_hidden_by_default(self):
        keys = _keys()
        self.assertFalse(keys & OPTIONAL_KEYS, keys & OPTIONAL_KEYS)
        self.assertLessEqual(ALWAYS_KEYS, keys)

    def test_each_area_activates(self):
        now = timezone.now()
        cases = {
            "lending.checkin": lambda: self._product(
                use_type="onsite", requires_handout=False,
                lending_type="hours", checkin_required=True,
            ),
            "desksharing.item_signs": lambda: self._display(resource=self._resource()),
            "desksharing.room_signs": lambda: self._display(room=self._room()),
            "desksharing.staff_board": lambda: self._display(
                kind=Display.Kind.BOARD, paired_at=now,
                board_content=Display.BoardContent.STAFF,
            ),
            "desksharing.item_board": lambda: self._display(
                kind=Display.Kind.BOARD, paired_at=now,
                board_content=Display.BoardContent.ITEMS,
            ),
            "desksharing.reservations": self._enable_desks,
            "desksharing.absences": self._enable_desks,
            "desksharing.requests": self._enable_desks,
            "desksharing.preferences": self._enable_desks,
            "desksharing.personal_status": self._enable_desks,
            "lti.course_pools": lambda: LtiPlatform.objects.create(
                name="LMS", issuer="https://lms.example", client_id="c",
                auth_login_url="https://lms.example/a",
                auth_token_url="https://lms.example/t",
            ),
            "catalog.defect_gitlab": lambda: ResourcePool.objects.create(
                name="G", pool_id="g", defect_gitlab_url="https://gitlab.example/x",
            ),
            "catalog.ai": lambda: None,
            "catalog.translation": lambda: None,
        }
        overrides = {"catalog.ai": AI_ON, "catalog.translation": TRANSLATION_ON}
        self.assertEqual(set(cases), OPTIONAL_KEYS)
        for key, create in cases.items():
            with self.subTest(key=key):
                sid = transaction.savepoint()
                try:
                    self.assertNotIn(key, _keys())
                    with self.settings(**overrides.get(key, {})):
                        create()
                        self.assertIn(key, _keys())
                finally:
                    transaction.savepoint_rollback(sid)

    def test_disabled_or_trashed_department_does_not_activate(self):
        DeskSettings.for_pool(self.pool)  # exists, not enabled
        self.assertNotIn("desksharing.reservations", _keys())
        self._enable_desks()
        self.pool.delete()  # soft delete
        self.assertNotIn("desksharing.reservations", _keys())

    def test_pending_display_does_not_activate(self):
        # A door sign is paired once it has a room or item; a pending one
        # has neither. A board is paired once claimed (``paired_at``).
        self._display(n=1, pairing_code="ABCD2345")
        self._display(n=2, kind=Display.Kind.BOARD)
        self._display(
            n=3, kind=Display.Kind.BOARD, board_content=Display.BoardContent.ITEMS
        )
        self.assertFalse(
            _keys() & {
                "desksharing.room_signs", "desksharing.item_signs",
                "desksharing.staff_board", "desksharing.item_board",
            }
        )

    def test_trashed_checkin_product_does_not_activate(self):
        product = self._product(
            use_type="onsite", requires_handout=False,
            lending_type="hours", checkin_required=True,
        )
        self.assertIn("lending.checkin", _keys())
        product.delete()  # soft delete
        self.assertNotIn("lending.checkin", _keys())

    def test_trashed_gitlab_pool_does_not_activate(self):
        pool = ResourcePool.objects.create(
            name="G", pool_id="g", defect_gitlab_url="https://gitlab.example/x"
        )
        pool.delete()  # soft delete
        self.assertNotIn("catalog.defect_gitlab", _keys())

    def test_desk_retention_range(self):
        other = ResourcePool.objects.create(name="Q", pool_id="q")
        self._enable_desks(days=30)
        self._enable_desks(other, days=90)
        entries = {e["key"]: e for e in active_entries()}
        text = entries["desksharing.reservations"]["retention"]
        self.assertIn("30", text)
        self.assertIn("90", text)

    def test_desk_retention_single_value(self):
        self._enable_desks(days=45)
        entries = {e["key"]: e for e in active_entries()}
        self.assertIn("45 Tage nach Ende", entries["desksharing.reservations"]["retention"])

    def test_active_entries_complete(self):
        """With every area switched on, each entry has all texts filled."""
        with self.settings(**AI_ON, **TRANSLATION_ON):
            self._enable_desks()
            self._display(room=self._room())
            entries = active_entries()
        for item in entries:
            self.assertTrue(all(isinstance(v, str) and v for v in item.values()), item)
        self.assertIn("desksharing.room_signs", {e["key"] for e in entries})

    def _desk_retention(self):
        entries = {e["key"]: e for e in active_entries()}
        return entries["desksharing.reservations"]["retention"]

    def test_desk_retention_counts_default_for_data_without_department(self):
        from desksharing.models import DisplayEvent

        self._enable_desks(days=30)
        self.assertIn("30 Tage nach Ende", self._desk_retention())
        DisplayEvent.objects.create(display_label="Tür", action="book")
        text = self._desk_retention()
        self.assertIn("30", text)
        self.assertIn("90", text)

    def test_desk_retention_counts_absence_of_person_in_no_department(self):
        from datetime import date

        from accounts.models import User
        from desksharing.models import Absence

        self._enable_desks(days=30)
        person = User.objects.create_user("nobody", password="x")
        Absence.objects.create(
            user=person, start_date=date(2027, 1, 4), end_date=date(2027, 1, 5)
        )
        text = self._desk_retention()
        self.assertIn("30", text)
        self.assertIn("90", text)
