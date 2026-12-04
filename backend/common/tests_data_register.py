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
        building, _ = Building.objects.get_or_create(code="B1")
        floor, _ = Floor.objects.get_or_create(building=building, name="EG")
        room, _ = Room.objects.get_or_create(floor=floor, pool=self.pool, name="R1")
        return room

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
        self.pool.soft_delete()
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
        product.soft_delete()
        self.assertNotIn("lending.checkin", _keys())

    def test_trashed_gitlab_pool_does_not_activate(self):
        pool = ResourcePool.objects.create(
            name="G", pool_id="g", defect_gitlab_url="https://gitlab.example/x"
        )
        pool.soft_delete()
        self.assertNotIn("catalog.defect_gitlab", _keys())

    def test_desk_retention_range(self):
        other = ResourcePool.objects.create(name="Q", pool_id="q")
        self._enable_desks(days=30)
        self._enable_desks(other, days=120)
        text = self._desk_retention()
        self.assertIn("zwischen 30 und 120 Tagen nach Ende", text)

    def test_desk_retention_always_includes_default(self):
        # Data without a department falls back to the default.
        self._enable_desks(days=45)
        self.assertIn("zwischen 45 und 90 Tagen nach Ende", self._desk_retention())

    def test_desk_retention_single_value(self):
        self._enable_desks(days=90)
        self.assertIn("90 Tage nach Ende", self._desk_retention())

    def test_desk_retention_counts_disabled_departments(self):
        # Settings of a switched-off department still govern its old data.
        other = ResourcePool.objects.create(name="Q", pool_id="q")
        DeskSettings.objects.filter(pk=DeskSettings.for_pool(other).pk).update(
            retention_days=10
        )
        self._enable_desks(days=90)
        self.assertIn("zwischen 10 und 90 Tagen nach Ende", self._desk_retention())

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

    def test_retention_range_computed_once_per_call(self):
        """One settings query per call, however many people or entries."""
        from datetime import date

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from accounts.models import User
        from desksharing.models import Absence

        self._enable_desks(days=30)

        def capture():
            with CaptureQueriesContext(connection) as ctx:
                active_entries()
            return ctx.captured_queries

        capture()  # first call creates the singleton settings rows
        without = capture()
        for i in range(5):
            Absence.objects.create(
                user=User.objects.create_user(f"a{i}", password="x"),
                start_date=date(2027, 1, 4), end_date=date(2027, 1, 5),
            )
        queries = capture()
        self.assertEqual(len(queries), len(without), [q["sql"] for q in queries])
        settings_reads = [
            q for q in queries
            if "desksharing_desksettings" in q["sql"] and "retention_days" in q["sql"]
        ]
        self.assertEqual(len(settings_reads), 1, settings_reads)

    def test_fingerprint_independent_of_data(self):
        """Once the area is on, stored rows alone don't change the snapshot
        (which would ask admins to re-confirm the privacy page)."""
        from datetime import date

        from accounts.models import User
        from common.data_register import snapshot
        from desksharing.models import Absence, DisplayEvent, Place, Reservation

        self._enable_desks(days=30)
        room = self._room()
        self._display(room=room)
        before = snapshot(active_entries())
        person = User.objects.create_user("nobody", password="x")
        Absence.objects.create(
            user=person, start_date=date(2027, 1, 4), end_date=date(2027, 1, 5)
        )
        place = Place.objects.create(room=room, name="A")
        start = timezone.now().replace(minute=0, second=0, microsecond=0)
        Reservation.objects.create(
            place=place, pool=None, holder=person,
            period=(start, start + timezone.timedelta(hours=1)),
        )
        DisplayEvent.objects.create(display_label="Tür", action="book")
        self.assertEqual(snapshot(active_entries()), before)

    # Areas stay listed while their data is still stored ------------------

    def _user(self, name="u"):
        from accounts.models import User

        return User.objects.create_user(name, password="x")

    def _place(self, **kw):
        from desksharing.models import Place

        room = self._room()
        return Place.objects.create(room=room, name=f"A{room.places.count()}", **kw)

    def _reservation(self, place, **kw):
        from desksharing.models import Reservation

        start = timezone.now().replace(minute=0, second=0, microsecond=0)
        return Reservation.objects.create(
            place=place, pool=self.pool,
            period=(start, start + timezone.timedelta(hours=1)), **kw,
        )

    def _switch_desks_off(self):
        DeskSettings.objects.update(enabled=False)

    def test_desk_entries_stay_while_data_stored(self):
        from datetime import date

        from desksharing.models import (
            Absence, DeskProfile, FavoritePlace, NotificationPreference,
            PersonalStatus, ReleaseRequest, Series, SwapRequest,
        )

        person = self._user()

        def reservation():
            self._reservation(self._place(), holder=person)

        def series():
            Series.objects.create(
                place=self._place(), pool=self.pool, holder=person,
                weekdays=[0], start_hour=8, end_hour=9,
                valid_from=date(2027, 1, 4), valid_until=date(2027, 2, 4),
            )

        def swap():
            from desksharing.models import Place

            place = self._place()
            a = self._reservation(place)
            b = self._reservation(Place.objects.create(room=place.room, name="Z"))
            SwapRequest.objects.create(from_reservation=a, to_reservation=b)

        def release():
            ReleaseRequest.objects.create(
                reservation=self._reservation(self._place()), requester=person
            )

        cases = {
            "desksharing.reservations": [
                reservation, series, lambda: self._place(fixed_owner=person),
            ],
            "desksharing.absences": [
                lambda: Absence.objects.create(
                    user=person, start_date=date(2027, 1, 4), end_date=date(2027, 1, 5)
                ),
            ],
            "desksharing.requests": [swap, release],
            "desksharing.preferences": [
                lambda: DeskProfile.objects.create(user=person, hide_name=True),
                lambda: NotificationPreference.objects.create(user=person, event="x"),
                lambda: FavoritePlace.objects.create(user=person, place=self._place()),
            ],
            "desksharing.personal_status": [
                lambda: PersonalStatus.objects.create(
                    user=person, text="Gleich zurück", until=timezone.now()
                ),
            ],
        }
        for key, creators in cases.items():
            for i, create in enumerate(creators):
                with self.subTest(key=key, case=i):
                    sid = transaction.savepoint()
                    try:
                        self._enable_desks()
                        create()
                        self.assertIn(key, _keys())
                        self._switch_desks_off()
                        self.assertIn(key, _keys())
                    finally:
                        transaction.savepoint_rollback(sid)

    def test_anonymous_reservation_does_not_activate(self):
        self._reservation(self._place())
        self.assertNotIn("desksharing.reservations", _keys())

    def test_room_signs_stay_while_events_stored(self):
        from desksharing.models import DisplayEvent

        display = self._display(room=self._room())
        DisplayEvent.objects.create(display=display, display_label="Tür", action="book")
        self.assertIn("desksharing.room_signs", _keys())
        display.room = None  # unpaired
        display.save()
        self.assertIn("desksharing.room_signs", _keys())
        DisplayEvent.objects.all().delete()
        self.assertNotIn("desksharing.room_signs", _keys())

    def test_checkin_stays_while_times_stored(self):
        from datetime import timedelta

        from psycopg.types.range import TimestamptzRange

        from lending.models import Booking, BookingItem

        product = self._product(
            use_type="onsite", requires_handout=False,
            lending_type="hours", checkin_required=True,
        )
        resource = Resource.objects.create(
            product=product, resource_pool=self.pool,
            inventory_number="I-9", qr_code_id="QR-9",
        )
        booking = Booking.objects.create(
            borrower=self._user(), resource_pool=self.pool,
            status=Booking.Status.CONFIRMED,
        )
        start = timezone.now()
        BookingItem.objects.create(
            booking=booking, resource=resource,
            period=TimestamptzRange(start, start + timedelta(hours=1)),
            checked_in_at=start,
        )
        product.checkin_required = False
        product.save()
        self.assertIn("lending.checkin", _keys())
        product.soft_delete()
        self.assertIn("lending.checkin", _keys())

    def test_lti_stays_while_lms_accounts_stored(self):
        from accounts.models import User

        platform = LtiPlatform.objects.create(
            name="LMS", issuer="https://lms.example", client_id="c",
            auth_login_url="https://lms.example/a",
            auth_token_url="https://lms.example/t",
        )
        User.objects.create_user("lti1", password="x", subject=f"lti:{platform.pk}:s")
        platform.delete()
        self.assertIn("lti.course_pools", _keys())

    def test_lti_stays_for_trashed_personal_pool(self):
        pool = ResourcePool.objects.create(
            name="Mein Pool", pool_id="mine", owner=self._user()
        )
        pool.soft_delete()  # keeps the owner
        self.assertIn("lti.course_pools", _keys())


class RegisterStructureTests(TestCase):
    def test_entry_keys_unique(self):
        from collections import Counter

        from common.data_register import all_entries

        counts = Counter(e.key for e in all_entries())
        self.assertEqual([k for k, n in counts.items() if n > 1], [])
