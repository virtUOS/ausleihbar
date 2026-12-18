# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Tests for the lending booking engine (ADR-0006)."""
import json
from datetime import datetime, time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone, translation
from rest_framework.test import APITestCase

from accounts.models import AccessGroup
from accounts.testing import make_lender
from catalog.models import Product, ProductType, Resource, ResourcePool

from .models import Block, Booking, BookingItem
from .services import (
    apply_block_to_bookings,
    availability,
    availability_by_pool,
    availability_on_date,
    availability_per_day,
    available_resources,
    cancel_uncollected_bookings,
    create_reservation,
    import_holidays,
    notify_missing_products,
)
from .stats import stats_overview
from accounts.testing import open_pool

User = get_user_model()


def _make_product_with_resources(count, suffix=""):
    """Create a product with ``count`` resources in an all-week-open pool.

    Pass a unique ``suffix`` to build a second, independent product within the
    same test (all catalog names are unique).
    """
    product_type = ProductType.objects.create(name=f"Camera{suffix}")
    product = Product.objects.create(product_type=product_type, title=f"GoPro{suffix}")
    # Open every day by default so availability tests are date-independent;
    # closed-weekday tests set this explicitly. max_booking_months=0 disables
    # the booking horizon so existing far-future fixtures stay valid (the
    # horizon itself is covered by BookingHorizonTests).
    pool = ResourcePool.objects.create(
        name=f"DigiLab{suffix}", pool_id=f"DigiLab{suffix}", closed_weekdays=[],
        max_booking_months=0,
    )
    open_pool(pool)
    resources = [
        Resource.objects.create(
            product=product,
            resource_pool=pool,
            inventory_number=f"DigiLab{suffix}-{i:03d}",
            qr_code_id=f"QR{suffix}-{i:03d}",
        )
        for i in range(count)
    ]
    return product, resources


def _two_pool_product():
    """A product stocked with one resource each in two independent, open pools.

    Used to test the borrower's pool choice (#10): both pools are eligible
    (both carry "Alle Angemeldeten"), so availability/add-to-cart may be scoped to either.
    """
    product_type = ProductType.objects.create(name="TwoPoolCam")
    product = Product.objects.create(product_type=product_type, title="Multi-pool camera")
    pool1 = ResourcePool.objects.create(
        name="PoolOne", pool_id="PoolOne", closed_weekdays=[], max_booking_months=0,
    )
    open_pool(pool1)
    pool2 = ResourcePool.objects.create(
        name="PoolTwo", pool_id="PoolTwo", closed_weekdays=[], max_booking_months=0,
    )
    open_pool(pool2)
    r1 = Resource.objects.create(
        product=product, resource_pool=pool1,
        inventory_number="PoolOne-001", qr_code_id="QR-PoolOne-001",
    )
    r2 = Resource.objects.create(
        product=product, resource_pool=pool2,
        inventory_number="PoolTwo-001", qr_code_id="QR-PoolTwo-001",
    )
    return product, pool1, pool2, r1, r2


class BookingOrderModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice")
        self.product, res = _make_product_with_resources(1)
        self.pool = res[0].resource_pool

    def test_confirm_records_time_and_message(self):
        b = Booking.objects.create(borrower=self.user, status=Booking.Status.PENDING,
                                   resource_pool=self.pool)
        b.confirm("Bitte um 10 Uhr")
        b.refresh_from_db()
        self.assertEqual(b.status, Booking.Status.CONFIRMED)
        self.assertIsNotNone(b.confirmed_at)
        self.assertEqual(b.confirmation_message, "Bitte um 10 Uhr")

    def test_order_parts(self):
        import uuid
        other = ResourcePool.objects.create(name="Zeta", pool_id="zeta", position=5)
        self.pool.position = 1
        self.pool.save(update_fields=["position"])
        cid = uuid.uuid4()
        b2 = Booking.objects.create(borrower=self.user, status="pending",
                                    resource_pool=other, checkout_id=cid)
        b1 = Booking.objects.create(borrower=self.user, status="pending",
                                    resource_pool=self.pool, checkout_id=cid)
        self.assertEqual(b2.order_parts(), [b1, b2])
        lone = Booking.objects.create(borrower=self.user, status="pending",
                                      resource_pool=self.pool)
        self.assertEqual(lone.order_parts(), [lone])

    def test_send_time_default(self):
        from datetime import time
        from catalog.models import NotificationSetting
        self.assertEqual(NotificationSetting.load().confirmation_send_time, time(17, 0))


class BookingEngineTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.start = timezone.now() + timedelta(days=1)
        self.end = self.start + timedelta(days=2)

    def test_exclusion_constraint_blocks_overlapping_active_booking(self):
        _, resources = _make_product_with_resources(1)
        resource = resources[0]
        create_reservation(self.borrower, [(resource, self.start, self.end)])

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                create_reservation(
                    self.borrower,
                    [(resource, self.start + timedelta(days=1), self.end + timedelta(days=1))],
                )

    def test_availability_counts_free_resources(self):
        product, resources = _make_product_with_resources(3)
        create_reservation(self.borrower, [(resources[0], self.start, self.end)])

        result = availability(product, self.start, self.end)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["available"], 2)

    def test_cancelled_booking_frees_the_slot(self):
        product, resources = _make_product_with_resources(1)
        booking = create_reservation(self.borrower, [(resources[0], self.start, self.end)])
        booking.cancel()

        result = availability(product, self.start, self.end)
        self.assertEqual(result["available"], 1)

    def test_expired_cart_hold_is_free(self):
        product, resources = _make_product_with_resources(1)
        booking = create_reservation(
            self.borrower, [(resources[0], self.start, self.end)],
            status=Booking.Status.CART,
        )
        booking.expires_at = timezone.now() - timedelta(minutes=1)
        booking.save(update_fields=["expires_at"])

        result = availability(product, self.start, self.end)
        self.assertEqual(result["available"], 1)


class BlockTests(TestCase):
    def setUp(self):
        self.start = timezone.now() + timedelta(days=1)
        self.end = self.start + timedelta(days=2)
        self.period = DateTimeTZRange(self.start, self.end)

    def _available(self, product):
        return availability(product, self.start, self.end)["available"]

    def test_resource_block_reduces_availability(self):
        product, resources = _make_product_with_resources(3)
        Block.objects.create(period=self.period, resource=resources[0])
        self.assertEqual(self._available(product), 2)

    def test_product_block_blocks_all(self):
        product, _ = _make_product_with_resources(2)
        Block.objects.create(period=self.period, product=product)
        self.assertEqual(self._available(product), 0)

    def test_pool_block_blocks_pool_resources(self):
        product, resources = _make_product_with_resources(2)
        Block.objects.create(period=self.period, resource_pool=resources[0].resource_pool)
        self.assertEqual(self._available(product), 0)

    def test_system_block_blocks_everything(self):
        product, _ = _make_product_with_resources(2)
        Block.objects.create(period=self.period)  # all targets empty = system
        self.assertEqual(self._available(product), 0)

    def test_block_outside_window_has_no_effect(self):
        product, resources = _make_product_with_resources(2)
        far = DateTimeTZRange(self.start + timedelta(days=10), self.end + timedelta(days=10))
        Block.objects.create(period=far, resource=resources[0])
        self.assertEqual(self._available(product), 2)

    def test_blocked_resource_cannot_be_reserved(self):
        from .services import available_resources

        product, resources = _make_product_with_resources(1)
        Block.objects.create(period=self.period, resource=resources[0])
        self.assertFalse(available_resources(product, self.start, self.end).exists())


class ClosedWeekdayTests(TestCase):
    def _day(self):
        # A fixed datetime; its weekday drives the test.
        return timezone.make_aware(timezone.datetime(2099, 6, 6, 10, 0))

    def test_closed_weekday_makes_resources_unavailable(self):
        product, resources = _make_product_with_resources(2)
        day = self._day()
        pool = resources[0].resource_pool
        pool.closed_weekdays = [day.weekday()]
        pool.save()
        result = availability(product, day, day + timedelta(hours=2))
        self.assertEqual(result["available"], 0)

    def test_open_weekday_is_available(self):
        product, resources = _make_product_with_resources(2)
        day = self._day()
        pool = resources[0].resource_pool
        pool.closed_weekdays = [(day.weekday() + 1) % 7]  # a different weekday
        pool.save()
        result = availability(product, day, day + timedelta(hours=2))
        self.assertEqual(result["available"], 2)


class HourlyAvailabilityTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")

    def test_slots_follow_opening_hours_and_occupancy(self):
        from .services import availability_per_hour

        product, resources = _make_product_with_resources(2)
        day = timezone.datetime(2099, 6, 3).date()
        key = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][day.weekday()]
        pool = resources[0].resource_pool
        pool.opening_hours = {key: [["09:00", "12:00"]]}
        pool.save()

        slots = availability_per_hour(product, day)
        self.assertEqual([s["label"] for s in slots], ["09:00", "10:00", "11:00"])
        self.assertTrue(all(s["available"] == 2 for s in slots))

        # Occupy 10:00–11:00 on one room.
        start = timezone.make_aware(timezone.datetime(2099, 6, 3, 10, 0))
        create_reservation(self.borrower, [(resources[0], start, start + timedelta(hours=1))])
        by_label = {s["label"]: s["available"] for s in availability_per_hour(product, day)}
        self.assertEqual(by_label["10:00"], 1)
        self.assertEqual(by_label["09:00"], 2)

    def test_closed_weekday_has_no_slots(self):
        from .services import availability_per_hour

        product, resources = _make_product_with_resources(1)
        day = timezone.datetime(2099, 6, 3).date()
        pool = resources[0].resource_pool
        pool.opening_hours = {}  # no opening hours for that weekday
        pool.save()
        self.assertEqual(availability_per_hour(product, day), [])

    def test_utilization_percentage_per_day(self):
        from .services import hourly_utilization_per_day

        product, resources = _make_product_with_resources(2)
        day = timezone.datetime(2099, 6, 3).date()
        key = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][day.weekday()]
        pool = resources[0].resource_pool
        pool.opening_hours = {key: [["09:00", "12:00"]]}  # 3h × 2 rooms = 6 capacity
        pool.save()
        start = timezone.make_aware(timezone.datetime(2099, 6, 3, 9, 0))
        create_reservation(self.borrower, [(resources[0], start, start + timedelta(hours=2))])

        days = hourly_utilization_per_day(product, day, day + timedelta(days=1))
        self.assertFalse(days[0]["closed"])
        self.assertEqual(days[0]["booked_pct"], 33)  # 2 of 6 resource-hours

    def test_utilization_marks_closed_day(self):
        from .services import hourly_utilization_per_day

        product, resources = _make_product_with_resources(1)
        day = timezone.datetime(2099, 6, 3).date()
        pool = resources[0].resource_pool
        pool.opening_hours = {}
        pool.save()
        days = hourly_utilization_per_day(product, day, day + timedelta(days=1))
        self.assertTrue(days[0]["closed"])
        self.assertIsNone(days[0]["booked_pct"])


class LeadTimeTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")

    def _product_with_lead(self, hours, count=2):
        product, resources = _make_product_with_resources(count)
        pool = resources[0].resource_pool
        pool.lead_time_hours = hours
        pool.save()
        return product

    def test_pickup_within_lead_time_is_unavailable(self):
        product = self._product_with_lead(48)
        start = timezone.now() + timedelta(hours=24)  # too soon for a 48h lead
        result = availability(product, start, start + timedelta(days=1))
        self.assertEqual(result["available"], 0)

    def test_pickup_after_lead_time_is_available(self):
        product = self._product_with_lead(48)
        start = timezone.now() + timedelta(hours=72)
        result = availability(product, start, start + timedelta(days=1))
        self.assertEqual(result["available"], 2)

    def test_zero_lead_time_allows_immediate_pickup(self):
        product = self._product_with_lead(0, count=1)
        start = timezone.now() + timedelta(minutes=5)
        result = availability(product, start, start + timedelta(days=1))
        self.assertEqual(result["available"], 1)


class LeadTimeApiTests(APITestCase):
    def test_booking_within_lead_time_is_rejected(self):
        user = User.objects.create_user(username="alice")
        product, resources = _make_product_with_resources(1)
        pool = resources[0].resource_pool
        pool.lead_time_hours = 48
        pool.save()
        self.client.force_login(user)
        start = (timezone.now() + timedelta(hours=12)).isoformat()
        end = (timezone.now() + timedelta(hours=36)).isoformat()
        response = self.client.post(
            "/api/cart/items/",
            {"product": product.id, "start": start, "end": end},
            format="json",
        )
        self.assertEqual(response.status_code, 409)


class BridgingTests(TestCase):
    """A booking may span blocked/closed days as long as the pickup and return
    days are open — the device is simply kept over the closure."""

    def _window(self):
        start = timezone.make_aware(timezone.datetime(2099, 6, 1, 10, 0))  # pickup
        return start, start + timedelta(days=3)  # return day = June 4

    def _full_day_block(self, product, day_number):
        day_start = timezone.make_aware(timezone.datetime(2099, 6, day_number, 0, 0))
        Block.objects.create(
            period=DateTimeTZRange(day_start, day_start + timedelta(days=1)),
            product=product,
        )

    def test_booking_bridges_a_blocked_middle_day(self):
        from .services import available_resources

        product, _ = _make_product_with_resources(2)
        start, end = self._window()
        self._full_day_block(product, 2)  # block the middle day (June 2)
        self.assertEqual(available_resources(product, start, end).count(), 2)

    def test_block_on_pickup_day_prevents_booking(self):
        from .services import available_resources

        product, _ = _make_product_with_resources(2)
        start, end = self._window()
        self._full_day_block(product, 1)  # block the pickup day
        self.assertEqual(available_resources(product, start, end).count(), 0)

    def test_block_on_return_day_prevents_booking(self):
        from .services import available_resources

        product, _ = _make_product_with_resources(2)
        start, end = self._window()
        self._full_day_block(product, 4)  # block the return day
        self.assertEqual(available_resources(product, start, end).count(), 0)

    def test_calendar_marks_blocked_day_closed_not_zero(self):
        from .services import availability_per_day

        product, _ = _make_product_with_resources(2)
        self._full_day_block(product, 2)
        days = availability_per_day(
            product, timezone.datetime(2099, 6, 1).date(), timezone.datetime(2099, 6, 4).date()
        )
        by_date = {d["date"]: d for d in days}
        blocked = by_date["2099-06-02"]
        self.assertTrue(blocked["closed"])
        self.assertEqual(blocked["available"], 0)
        self.assertFalse(by_date["2099-06-01"]["closed"])
        self.assertEqual(by_date["2099-06-01"]["available"], 2)


class HolidayImportTests(TestCase):
    def test_import_creates_blocks_and_is_idempotent(self):
        created = import_holidays("DE", "NI", 2026)
        self.assertEqual(len(created), 10)
        self.assertEqual(Block.objects.count(), 10)
        again = import_holidays("DE", "NI", 2026)  # no duplicates
        self.assertEqual(len(again), 0)
        self.assertEqual(Block.objects.count(), 10)

    def test_holiday_block_makes_day_unavailable(self):
        product, _ = _make_product_with_resources(2)
        import_holidays("DE", "NI", 2026)
        new_year = timezone.make_aware(timezone.datetime(2026, 1, 1, 10, 0))
        result = availability(product, new_year, new_year + timedelta(hours=2))
        self.assertEqual(result["available"], 0)


class HolidayImportApiTests(APITestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="b")
        self.admin = User.objects.create_user(
            username="a", is_staff=True, is_superuser=True
        )

    def _import(self, **body):
        return self.client.post("/api/manage/holidays/import/", body, format="json")

    def test_requires_lender(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self._import(country="DE", subdiv="NI", year=2026).status_code, 403)

    def test_admin_imports(self):
        self.client.force_login(self.admin)
        response = self._import(country="DE", subdiv="NI", year=2026)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 10)

    def test_invalid_country_returns_400(self):
        self.client.force_login(self.admin)
        self.assertEqual(self._import(country="ZZ", year=2026).status_code, 400)

    def test_admin_without_pool_creates_system_wide_blocks(self):
        self.client.force_login(self.admin)
        self.assertEqual(self._import(country="DE", subdiv="NI", year=2026).status_code, 200)
        self.assertTrue(Block.objects.exists())
        self.assertFalse(Block.objects.filter(resource_pool__isnull=False).exists())


class HolidayImportPoolScopeTests(APITestCase):
    """Lenders may only import holidays for pools they manage (never system-wide)."""

    def setUp(self):
        self.lender = User.objects.create_user(username="len")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.other_pool = ResourcePool.objects.create(name="Other", pool_id="OTHER")
        make_lender(self.lender, self.pool)
        self.client.force_login(self.lender)

    def _import(self, **body):
        return self.client.post(
            "/api/manage/holidays/import/",
            {"country": "DE", "subdiv": "NI", "year": 2026, **body},
            format="json",
        )

    def test_lender_without_pool_forbidden(self):
        self.assertEqual(self._import().status_code, 403)
        self.assertEqual(Block.objects.count(), 0)

    def test_lender_other_pool_forbidden(self):
        self.assertEqual(self._import(pool=self.other_pool.id).status_code, 403)
        self.assertEqual(Block.objects.count(), 0)

    def test_lender_own_pool_ok(self):
        response = self._import(pool=self.pool.id)
        self.assertEqual(response.status_code, 200)
        self.assertGreater(Block.objects.count(), 0)
        self.assertFalse(Block.objects.exclude(resource_pool=self.pool).exists())


class AvailabilityApiTests(APITestCase):
    def test_availability_endpoint(self):
        borrower = User.objects.create_user(username="bob")
        product, resources = _make_product_with_resources(2)
        start = timezone.now() + timedelta(days=1)
        create_reservation(borrower, [(resources[0], start, start + timedelta(days=1))])

        response = self.client.get(
            f"/api/products/{product.id}/availability/",
            {"start": "2099-01-01", "end": "2099-01-02"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(response.data["available"], 2)  # far future: nothing booked

    def test_availability_requires_valid_range(self):
        product, _ = _make_product_with_resources(1)
        response = self.client.get(f"/api/products/{product.id}/availability/")
        self.assertEqual(response.status_code, 400)

    def test_availability_calendar_per_day(self):
        borrower = User.objects.create_user(username="dave")
        product, resources = _make_product_with_resources(2)
        start = timezone.make_aware(timezone.datetime(2099, 8, 10, 9, 0))
        create_reservation(borrower, [(resources[0], start, start + timedelta(days=2))])

        response = self.client.get(
            f"/api/products/{product.id}/availability/calendar/",
            {"from": "2099-08-09", "to": "2099-08-13"},
        )
        self.assertEqual(response.status_code, 200)
        by_date = {d["date"]: d["available"] for d in response.data["days"]}
        self.assertEqual(by_date["2099-08-09"], 2)  # free
        self.assertEqual(by_date["2099-08-10"], 1)  # booked
        self.assertEqual(by_date["2099-08-11"], 1)  # booked
        self.assertEqual(by_date["2099-08-12"], 1)  # booking runs until 09:00

    def test_bulk_availability_for_date(self):
        borrower = User.objects.create_user(username="erin")
        product, resources = _make_product_with_resources(2)
        start = timezone.make_aware(timezone.datetime(2099, 9, 5, 9, 0))
        create_reservation(borrower, [(resources[0], start, start + timedelta(days=1))])

        response = self.client.get(
            "/api/availability/", {"date": "2099-09-05", "products": str(product.id)}
        )
        self.assertEqual(response.status_code, 200)
        entry = response.data["availability"][str(product.id)]
        self.assertEqual(entry["total"], 2)
        self.assertEqual(entry["available"], 1)

    def test_single_day_window_spans_the_whole_day(self):
        """A date-only start == end must cover that day, not be rejected."""
        borrower = User.objects.create_user(username="carol")
        product, resources = _make_product_with_resources(2)
        # Book one resource across 2099-03-10.
        day_start = timezone.make_aware(timezone.datetime(2099, 3, 10, 9, 0))
        create_reservation(borrower, [(resources[0], day_start, day_start + timedelta(hours=2))])

        response = self.client.get(
            f"/api/products/{product.id}/availability/",
            {"start": "2099-03-10", "end": "2099-03-10"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(response.data["available"], 1)


class BookingApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice")
        self.product, self.resources = _make_product_with_resources(2)
        self.window = {"start": "2099-05-01", "end": "2099-05-03"}

    def _add(self):
        return self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, **self.window},
            format="json",
        )

    def _submit(self, note=""):
        return self.client.post("/api/cart/submit/", {"note": note}, format="json")

    def test_add_requires_authentication(self):
        self.assertEqual(self._add().status_code, 403)

    def test_cart_submit_creates_listed_reservation(self):
        self.client.force_login(self.user)
        self.assertEqual(self._add().status_code, 201)
        submitted = self._submit(note="for the music seminar")
        self.assertEqual(submitted.status_code, 201)
        booking = submitted.data["bookings"][0]
        self.assertEqual(booking["status"], "pending")
        self.assertEqual(booking["note"], "for the music seminar")
        self.assertTrue(booking["code"])  # reservation number assigned

        listing = self.client.get("/api/bookings/")
        self.assertEqual(listing.data["count"], 1)

    def test_required_note_blocks_empty_submit(self):
        pool = self.resources[0].resource_pool
        pool.require_booking_note = True
        pool.save(update_fields=["require_booking_note"])
        self.client.force_login(self.user)
        self.assertEqual(self._add().status_code, 201)
        # Cart signals the requirement so the UI can mark the field.
        self.assertTrue(self.client.get("/api/cart/").data["cart"]["note_required"])
        # Empty note is rejected; a note goes through.
        self.assertEqual(self._submit(note="").status_code, 400)
        self.assertEqual(self._submit(note="for class").status_code, 201)

    def test_note_not_required_when_pool_does_not_ask(self):
        self.client.force_login(self.user)
        self._add()
        self.assertFalse(self.client.get("/api/cart/").data["cart"]["note_required"])
        self.assertEqual(self._submit(note="").status_code, 201)

    def test_cart_is_excluded_from_my_bookings(self):
        self.client.force_login(self.user)
        self._add()  # sits in the cart, not yet submitted
        self.assertEqual(self.client.get("/api/bookings/").data["count"], 0)

    def test_current_count_counts_only_active_bookings(self):
        self.client.force_login(self.user)
        # Nothing submitted yet.
        self.assertEqual(
            self.client.get("/api/bookings/current-count/").data["count"], 0
        )
        # A submitted (pending) booking is "current".
        self._add()
        booking = self._submit().data["bookings"][0]
        self.assertEqual(
            self.client.get("/api/bookings/current-count/").data["count"], 1
        )
        # Cancelling drops it back out of the count.
        self.client.delete(f"/api/bookings/{booking['id']}/")
        self.assertEqual(
            self.client.get("/api/bookings/current-count/").data["count"], 0
        )

    def test_overbooking_returns_409(self):
        self.client.force_login(self.user)
        self.assertEqual(self._add().status_code, 201)  # resource 1
        self.assertEqual(self._add().status_code, 201)  # resource 2
        self.assertEqual(self._add().status_code, 409)  # none left

    def test_cancel_frees_the_resource(self):
        self.client.force_login(self.user)
        self._add()
        self._add()  # both resources held by the cart
        booking = self._submit().data["bookings"][0]
        self.assertEqual(self._add().status_code, 409)  # none free
        self.assertEqual(
            self.client.delete(f"/api/bookings/{booking['id']}/").status_code, 204
        )
        self.assertEqual(self._add().status_code, 201)  # free again

    def test_borrower_cannot_cancel_handed_out_booking(self):
        # #125: like the lender-side cancel, nothing that is out (or closed)
        # can be cancelled by the borrower — no mail, items stay active.
        from django.core import mail

        pool = self.resources[0].resource_pool
        pool.email = "desk@example.org"
        pool.save(update_fields=["email"])
        self.client.force_login(self.user)
        self._add()
        booking_id = self._submit().data["bookings"][0]["id"]
        booking = Booking.objects.get(pk=booking_id)
        booking.items.update(handed_out_at=timezone.now())
        Booking.objects.filter(pk=booking_id).update(status=Booking.Status.HANDED_OUT)
        mail.outbox.clear()
        res = self.client.delete(f"/api/bookings/{booking_id}/")
        self.assertEqual(res.status_code, 400)
        self.assertIn("detail", res.data)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.HANDED_OUT)
        self.assertTrue(booking.items.filter(is_active=True).exists())
        self.assertEqual(len(mail.outbox), 0)
        # A confirmed booking with one item already out is refused too.
        Booking.objects.filter(pk=booking_id).update(status=Booking.Status.CONFIRMED)
        self.assertEqual(self.client.delete(f"/api/bookings/{booking_id}/").status_code, 400)
        # Closed bookings can't be cancelled again.
        booking.items.update(returned_at=timezone.now())
        Booking.objects.filter(pk=booking_id).update(status=Booking.Status.RETURNED)
        self.assertEqual(self.client.delete(f"/api/bookings/{booking_id}/").status_code, 400)

    def test_cancel_notifies_pool_contact(self):
        pool = self.resources[0].resource_pool
        pool.email = "desk@example.org"
        pool.save(update_fields=["email"])  # notify_on_cancellation defaults True
        self.client.force_login(self.user)
        self._add()
        booking = self._submit().data["bookings"][0]
        mail.outbox.clear()
        self.client.delete(f"/api/bookings/{booking['id']}/")
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["desk@example.org"])
        self.assertIn(booking["code"], msg.subject)

    def test_cancel_does_not_notify_when_opted_out(self):
        pool = self.resources[0].resource_pool
        pool.email = "desk@example.org"
        pool.notify_on_cancellation = False
        pool.save(update_fields=["email", "notify_on_cancellation"])
        self.client.force_login(self.user)
        self._add()
        booking = self._submit().data["bookings"][0]
        mail.outbox.clear()
        self.client.delete(f"/api/bookings/{booking['id']}/")
        self.assertEqual(len(mail.outbox), 0)

    def test_cancel_without_pool_email_sends_nothing(self):
        self.client.force_login(self.user)
        self._add()
        booking = self._submit().data["bookings"][0]
        mail.outbox.clear()
        self.client.delete(f"/api/bookings/{booking['id']}/")
        self.assertEqual(len(mail.outbox), 0)

    def test_only_own_bookings_are_listed(self):
        other = User.objects.create_user(username="bob")
        self.client.force_login(other)
        self._add()
        self._submit()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/api/bookings/").data["count"], 0)

    def test_expired_cart_hold_is_reaped_and_slot_reusable(self):
        # A slot held by an expired cart must be re-bookable.
        product, resources = _make_product_with_resources(1, suffix="-exp")
        other = User.objects.create_user(username="bob")
        start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        end = timezone.make_aware(timezone.datetime(2099, 5, 3))
        cart = create_reservation(
            other, [(resources[0], start, end)], status=Booking.Status.CART
        )
        cart.expires_at = timezone.now() - timedelta(minutes=1)
        cart.save(update_fields=["expires_at"])

        self.client.force_login(self.user)
        response = self.client.post(
            "/api/cart/items/",
            {"product": product.id, "start": "2099-05-01", "end": "2099-05-03"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        cart.refresh_from_db()
        self.assertEqual(cart.status, "cancelled")

    def test_live_reservation_blocks_the_slot(self):
        # A submitted reservation by someone else blocks adding the slot.
        product, resources = _make_product_with_resources(1, suffix="-live")
        other = User.objects.create_user(username="carol")
        create_reservation(
            other,
            [(resources[0],
              timezone.make_aware(timezone.datetime(2099, 5, 1)),
              timezone.make_aware(timezone.datetime(2099, 5, 3)))],
        )
        self.client.force_login(self.user)
        response = self.client.post(
            "/api/cart/items/",
            {"product": product.id, "start": "2099-05-01", "end": "2099-05-03"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)


class SplitSubmitTests(APITestCase):
    """Submitting a multi-pool cart splits it into one booking per pool (#26)."""

    def setUp(self):
        self.user = User.objects.create_user(username="alice", email="a@example.org")
        self.p1, r1 = _make_product_with_resources(1)
        self.p2, r2 = _make_product_with_resources(1, suffix="B")
        self.pool_a, self.pool_b = r1[0].resource_pool, r2[0].resource_pool
        self.pool_a.position, self.pool_b.position = 1, 2
        self.pool_a.save(update_fields=["position"]); self.pool_b.save(update_fields=["position"])
        self.client.force_login(self.user)
        for p in (self.p1, self.p2):
            self.client.post("/api/cart/items/",
                             {"product": p.id, "start": "2099-05-01", "end": "2099-05-02"},
                             format="json")

    def test_two_pool_cart_becomes_two_reservations(self):
        mail.outbox = []
        res = self.client.post("/api/cart/submit/", {"note": "Seminar"}, format="json")
        self.assertEqual(res.status_code, 201)
        codes = [b["code"] for b in res.data["bookings"]]
        self.assertEqual(len(codes), 2)
        self.assertEqual(len(set(codes)), 2)
        parts = list(Booking.objects.filter(borrower=self.user).exclude(status="cart")
                     .order_by("resource_pool__position"))
        self.assertEqual([p.resource_pool_id for p in parts], [self.pool_a.id, self.pool_b.id])
        self.assertEqual(len({p.checkout_id for p in parts}), 1)
        self.assertTrue(all(p.status == Booking.Status.PENDING for p in parts))
        self.assertTrue(all(p.note == "Seminar" for p in parts))
        for p in parts:
            self.assertEqual({i.resource.resource_pool_id for i in p.items.all()}, {p.resource_pool_id})
        self.assertEqual(len(mail.outbox), 1)           # one combined received mail
        for code in codes:
            self.assertIn(code, mail.outbox[0].body)

    def test_submit_response_groups_only_own_pool(self):
        # The first reservation reuses the cart object; its prefetched items
        # must not still list the items moved to the second reservation.
        res = self.client.post("/api/cart/submit/", {"note": ""}, format="json")
        self.assertEqual(res.status_code, 201)
        pools = [[g["pool_id"] for g in b["groups"]] for b in res.data["bookings"]]
        self.assertEqual(pools, [[self.pool_a.id], [self.pool_b.id]])
        self.assertEqual(
            [[i["pool_id"] for i in b["items"]] for b in res.data["bookings"]],
            [[self.pool_a.id], [self.pool_b.id]],
        )

    def test_received_mail_lists_each_pool_under_its_own_code(self):
        mail.outbox = []
        res = self.client.post("/api/cart/submit/", {"note": ""}, format="json")
        code_a, code_b = [b["code"] for b in res.data["bookings"]]
        body = mail.outbox[0].body
        first_part = body.split(code_a, 1)[1].split(code_b, 1)[0]
        self.assertIn(self.pool_a.name, first_part)
        self.assertNotIn(self.pool_b.name, first_part)

    def test_single_pool_cart_keeps_cart_code(self):
        cart = Booking.objects.get(borrower=self.user, status="cart")
        cart.items.filter(resource__resource_pool=self.pool_b).delete()
        res = self.client.post("/api/cart/submit/", {"note": ""}, format="json")
        self.assertEqual([b["code"] for b in res.data["bookings"]], [cart.code])
        cart.refresh_from_db()
        self.assertEqual(cart.resource_pool_id, self.pool_a.id)


class SplitCodeLookupTests(APITestCase):
    """Legacy pickup codes still resolve correctly after a split (#26, I2)."""

    def setUp(self):
        import uuid

        self.borrower = User.objects.create_user(username="alice", email="a@x.test")
        self.lender_b = User.objects.create_user(username="lenb")
        self.lender_c = User.objects.create_user(username="lenc")
        self.p1, r1 = _make_product_with_resources(1, suffix="X")
        self.p2, r2 = _make_product_with_resources(1, suffix="Y")
        self.pool_a, self.pool_b = r1[0].resource_pool, r2[0].resource_pool
        self.pool_c = ResourcePool.objects.create(
            name="PoolC", pool_id="PC", closed_weekdays=[], max_booking_months=0
        )
        # lender_b manages only pool_b (the sibling part's pool); lender_c
        # manages neither part's pool at all.
        make_lender(self.lender_b, self.pool_b)
        make_lender(self.lender_c, self.pool_c)

        far = timezone.make_aware(datetime(2099, 5, 1, 10, 0))
        self.part_a = create_reservation(
            self.borrower, [(r1[0], far, far + timedelta(days=1))]
        )
        self.part_b = create_reservation(
            self.borrower, [(r2[0], far, far + timedelta(days=1))]
        )
        cid = uuid.uuid4()
        Booking.objects.filter(id__in=[self.part_a.id, self.part_b.id]).update(
            checkout_id=cid
        )
        self.part_a.refresh_from_db()
        self.part_b.refresh_from_db()

    def test_lender_of_sibling_pool_gets_their_own_part_by_code(self):
        # Scanning/looking up part_a's code as a lender who only manages
        # pool_b (part_b's pool) must return part_b — the same order's own
        # part in scope — never part_a itself.
        self.client.force_login(self.lender_b)
        res = self.client.get(f"/api/manage/bookings/by-code/?code={self.part_a.code}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["code"], self.part_b.code)
        self.assertEqual(res.json()["id"], self.part_b.id)

    def test_lender_of_neither_pool_gets_404_by_code(self):
        self.client.force_login(self.lender_c)
        res = self.client.get(f"/api/manage/bookings/by-code/?code={self.part_a.code}")
        self.assertEqual(res.status_code, 404)

    def test_lender_of_sibling_pool_scan_routes_to_their_own_part(self):
        self.client.force_login(self.lender_b)
        res = self.client.get(
            "/api/manage/bookings/scan/", {"value": self.part_a.code}
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["kind"], "booking")
        self.assertEqual(res.data["mode"], "handout")
        self.assertEqual(res.data["booking"]["code"], self.part_b.code)

    def test_lender_of_neither_pool_scan_is_404(self):
        self.client.force_login(self.lender_c)
        res = self.client.get(
            "/api/manage/bookings/scan/", {"value": self.part_a.code}
        )
        self.assertEqual(res.status_code, 404)


class ExpireUncollectedBookingsTests(TestCase):
    """cancel_uncollected_bookings cancels past, never-collected reservations."""

    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.product, self.resources = _make_product_with_resources(3)
        self.now = timezone.now()

    def _reservation(self, resource, start, end, status=Booking.Status.CONFIRMED):
        return create_reservation(self.borrower, [(resource, start, end)], status=status)

    def test_past_uncollected_reservation_is_cancelled(self):
        booking = self._reservation(
            self.resources[0],
            self.now - timedelta(days=3),
            self.now - timedelta(days=1),
        )
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        # The slot is freed (its item deactivated).
        self.assertFalse(booking.items.filter(is_active=True).exists())

    def test_dry_run_reports_without_cancelling(self):
        booking = self._reservation(
            self.resources[0],
            self.now - timedelta(days=3),
            self.now - timedelta(days=1),
        )
        self.assertEqual(cancel_uncollected_bookings(dry_run=True), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_future_reservation_is_kept(self):
        booking = self._reservation(
            self.resources[0],
            self.now + timedelta(days=1),
            self.now + timedelta(days=3),
        )
        self.assertEqual(cancel_uncollected_bookings(), 0)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_ongoing_reservation_is_kept(self):
        # Started yesterday, ends tomorrow — still within its window.
        booking = self._reservation(
            self.resources[0],
            self.now - timedelta(days=1),
            self.now + timedelta(days=1),
        )
        self.assertEqual(cancel_uncollected_bookings(), 0)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_collected_booking_is_kept(self):
        # A picked-up item in the past is a real (overdue-return) lending, not a no-show.
        booking = self._reservation(
            self.resources[0],
            self.now - timedelta(days=3),
            self.now - timedelta(days=1),
            status=Booking.Status.HANDED_OUT,
        )
        booking.items.update(handed_out_at=self.now - timedelta(days=3))
        self.assertEqual(cancel_uncollected_bookings(), 0)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.HANDED_OUT)

    def test_partially_collected_reservation_is_kept(self):
        # Two items, both past; one was handed out → the booking is a real lending.
        start, end = self.now - timedelta(days=3), self.now - timedelta(days=1)
        booking = create_reservation(
            self.borrower,
            [(self.resources[0], start, end), (self.resources[1], start, end)],
            status=Booking.Status.CONFIRMED,
        )
        booking.items.first().__class__.objects.filter(
            pk=booking.items.first().pk
        ).update(handed_out_at=start)
        self.assertEqual(cancel_uncollected_bookings(), 0)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)


class CartApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice")
        self.product, self.resources = _make_product_with_resources(2)
        self.client.force_login(self.user)

    def _add(self, start="2099-05-01", end="2099-05-03"):
        return self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "start": start, "end": end},
            format="json",
        )

    def test_empty_cart(self):
        self.assertIsNone(self.client.get("/api/cart/").data["cart"])

    def test_add_creates_cart_with_code_and_groups(self):
        self._add()
        cart = self.client.get("/api/cart/").data["cart"]
        self.assertEqual(cart["status"], "cart")
        self.assertTrue(cart["code"])
        self.assertEqual(len(cart["items"]), 1)
        # Grouped by pool, then period.
        self.assertEqual(len(cart["groups"]), 1)
        self.assertEqual(cart["groups"][0]["pool"], "DigiLab")
        self.assertEqual(len(cart["groups"][0]["periods"]), 1)

    def test_cart_items_carry_pool_accent_color(self):
        # Cart items (and the grouped-by-pool view) must expose the pool's
        # accent colour so the frontend can colour each pool's cart group (#16).
        self.resources[0].resource_pool.accent_color = "sky"
        self.resources[0].resource_pool.save(update_fields=["accent_color"])
        self._add()
        cart = self.client.get("/api/cart/").data["cart"]
        self.assertEqual(cart["items"][0]["accent_color"], "sky")
        self.assertEqual(
            cart["groups"][0]["periods"][0]["items"][0]["accent_color"], "sky"
        )

    def test_remove_item(self):
        self._add()
        cart = self.client.get("/api/cart/").data["cart"]
        item_id = cart["items"][0]["id"]
        response = self.client.delete(f"/api/cart/items/{item_id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["items"]), 0)

    def test_submit_empty_cart_is_rejected(self):
        self.assertEqual(
            self.client.post("/api/cart/submit/", {}, format="json").status_code, 400
        )

    def test_double_submit_of_the_same_cart_is_rejected(self):
        # M1: a concurrent second submit racing on the same (now-stale)
        # in-memory cart object must abort instead of creating a duplicate
        # reservation — submit_cart re-checks the status under a row lock.
        from .services import get_active_cart, submit_cart

        self._add()
        cart = get_active_cart(self.user)
        submit_cart(cart)  # first submit succeeds
        before = Booking.objects.filter(borrower=self.user).count()
        with self.assertRaises(ValueError):
            submit_cart(cart)  # same (stale) cart object, submitted again
        self.assertEqual(Booking.objects.filter(borrower=self.user).count(), before)

    def test_view_returns_400_when_cart_already_submitted_concurrently(self):
        from unittest.mock import patch

        from .services import get_active_cart

        self._add()
        cart = get_active_cart(self.user)
        # Simulate a request that raced ahead and already submitted this
        # same cart between this request's own lookup and its submit call.
        Booking.objects.filter(pk=cart.pk).update(status=Booking.Status.PENDING)
        with patch("lending.views.get_active_cart", return_value=cart):
            res = self.client.post("/api/cart/submit/", {"note": ""}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("already submitted", res.data["detail"])

    def test_discard_cart_releases_slots(self):
        self._add()
        self.assertEqual(self.client.delete("/api/cart/").status_code, 204)
        self.assertIsNone(self.client.get("/api/cart/").data["cart"])

    def test_one_cart_per_user_accumulates_items(self):
        self._add()
        self._add(start="2099-06-01", end="2099-06-03")  # different period
        cart = self.client.get("/api/cart/").data["cart"]
        self.assertEqual(len(cart["items"]), 2)
        self.assertEqual(len(cart["groups"][0]["periods"]), 2)  # two periods, one pool

    def test_add_response_includes_the_just_added_item(self):
        # The POST response must reflect the item added in that very call (no
        # off-by-one from a stale prefetch cache on the existing cart).
        self._add()
        second = self._add(start="2099-06-01", end="2099-06-03")
        self.assertEqual(second.status_code, 201)
        self.assertEqual(len(second.data["items"]), 2)


class PoolChoiceApiTests(APITestCase):
    """Borrower picks the pool a booking comes from (#10, task 4)."""

    def setUp(self):
        self.user = User.objects.create_user(username="pat")
        self.product, self.pool1, self.pool2, self.r1, self.r2 = _two_pool_product()
        self.client.force_login(self.user)
        self.window = {"start": "2099-05-01", "end": "2099-05-03"}

    def test_add_to_cart_with_pool_allocates_from_that_pool(self):
        response = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": self.pool1.id, **self.window},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        item = response.data["items"][0]
        self.assertEqual(item["pool_id"], self.pool1.id)

        # Booking again with the other pool comes from that one instead.
        response = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": self.pool2.id, **self.window},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        pool_ids = {i["pool_id"] for i in response.data["items"]}
        self.assertIn(self.pool2.id, pool_ids)

    def test_availability_with_pool_counts_only_that_pool(self):
        response = self.client.get(
            f"/api/products/{self.product.id}/availability/",
            {"pool": self.pool1.id, **self.window},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 1)
        self.assertEqual(response.data["available"], 1)

        # Without a pool, both pools' units are counted.
        response = self.client.get(
            f"/api/products/{self.product.id}/availability/", self.window,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(response.data["available"], 2)

    def test_add_to_cart_with_pool_lacking_resource_falls_back(self):
        empty_pool = ResourcePool.objects.create(
            name="EmptyPool", pool_id="EmptyPool", closed_weekdays=[], max_booking_months=0,
        )
        open_pool(empty_pool)
        response = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": empty_pool.id, **self.window},
            format="json",
        )
        self.assertEqual(response.status_code, 201)  # not a 500; falls back
        item = response.data["items"][0]
        self.assertNotEqual(item["pool_id"], empty_pool.id)
        self.assertIn(item["pool_id"], {self.pool1.id, self.pool2.id})

    def test_add_to_cart_with_garbage_pool_param_falls_back(self):
        response = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": "not-a-number", **self.window},
            format="json",
        )
        self.assertEqual(response.status_code, 201)  # tolerant parsing, not a 500

    def test_stepper_plus_one_stays_in_the_lines_pool(self):
        """The cart's "+1 of this line" stepper (CartItemView.post) must pull
        the extra unit from the SAME pool as the rest of the line, never a
        different eligible pool — otherwise one product/period line would
        silently split across pickup locations (#10 follow-up)."""
        # A second free unit in pool1, so the "+1" has somewhere to come from
        # if (and only if) it stays scoped to pool1.
        Resource.objects.create(
            product=self.product, resource_pool=self.pool1,
            inventory_number="PoolOne-002", qr_code_id="QR-PoolOne-002",
        )
        add = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": self.pool1.id, **self.window},
            format="json",
        )
        self.assertEqual(add.status_code, 201)
        item_id = add.data["items"][0]["id"]
        self.assertEqual(add.data["items"][0]["pool_id"], self.pool1.id)

        stepped = self.client.post(f"/api/cart/items/{item_id}/", format="json")
        self.assertEqual(stepped.status_code, 201)
        pool_ids = {i["pool_id"] for i in stepped.data["items"]}
        # Both units of the line must be pool1 — never pool2, even though
        # pool2 also holds a free, eligible unit of this product.
        self.assertEqual(pool_ids, {self.pool1.id})

    def test_stepper_plus_one_409s_when_the_lines_pool_has_no_more_units(self):
        """If the line's own pool has no further free unit, the stepper must
        not reach into a different pool — it should just report none free."""
        add = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "pool": self.pool1.id, **self.window},
            format="json",
        )
        self.assertEqual(add.status_code, 201)
        item_id = add.data["items"][0]["id"]

        # pool1 only ever had one resource (self.r1, now held by this line);
        # pool2's free unit must not be used as a fallback.
        stepped = self.client.post(f"/api/cart/items/{item_id}/", format="json")
        self.assertEqual(stepped.status_code, 409)


class PoolAvailabilityBreakdownTests(APITestCase):
    """Per-pool availability breakdown, used to let the borrower pick a pickup
    pool AFTER choosing a date (#10, task 1)."""

    def setUp(self):
        self.user = User.objects.create_user(username="breakdown-user")
        self.restricted_user = User.objects.create_user(username="breakdown-restricted")

        product_type = ProductType.objects.create(name="BreakdownCam")
        self.product = Product.objects.create(
            product_type=product_type, title="Breakdown Camera"
        )

        # pool_b has a lower curated position than pool_a, so it must come
        # first in the breakdown even though it was created second.
        self.pool_b = ResourcePool.objects.create(
            name="BreakdownPoolB", pool_id="BreakdownPoolB",
            closed_weekdays=[], max_booking_months=0, position=0,
        )
        open_pool(self.pool_b)
        self.pool_a = ResourcePool.objects.create(
            name="BreakdownPoolA", pool_id="BreakdownPoolA",
            closed_weekdays=[], max_booking_months=0, position=1,
        )
        open_pool(self.pool_a)
        # pool_c holds no resource for this product -> omitted from any result.
        self.pool_c = ResourcePool.objects.create(
            name="BreakdownPoolC", pool_id="BreakdownPoolC",
            closed_weekdays=[], max_booking_months=0, position=2,
        )
        open_pool(self.pool_c)
        self.resource_a = Resource.objects.create(
            product=self.product, resource_pool=self.pool_a,
            inventory_number="BreakdownPoolA-001", qr_code_id="QR-BreakdownPoolA-001",
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool_b,
            inventory_number="BreakdownPoolB-001", qr_code_id="QR-BreakdownPoolB-001",
        )

        # A pool gated behind an access group neither user is a member of
        # (except via manual membership, added only where needed) -- must
        # never appear in a breakdown for a user who lacks access.
        self.restricted_pool = ResourcePool.objects.create(
            name="BreakdownRestrictedPool", pool_id="BreakdownRestrictedPool",
            closed_weekdays=[], max_booking_months=0, position=3,
        )
        group = AccessGroup.objects.create(name="BreakdownGroup")
        group.pools.add(self.restricted_pool)
        Resource.objects.create(
            product=self.product, resource_pool=self.restricted_pool,
            inventory_number="BreakdownRestrictedPool-001",
            qr_code_id="QR-BreakdownRestrictedPool-001",
        )

        self.start = timezone.now() + timedelta(days=1)
        self.end = self.start + timedelta(days=2)
        self.start_iso = self.start.date().isoformat()
        self.end_iso = self.end.date().isoformat()

    def test_availability_by_pool_lists_only_pools_with_resources_ordered_by_position(self):
        result = availability_by_pool(
            self.product, self.start, self.end,
            {self.pool_a.id, self.pool_b.id, self.pool_c.id},
        )
        # C omitted; ordered by position -> B (0) before A (1)
        self.assertEqual([r["pool_id"] for r in result], [self.pool_b.id, self.pool_a.id])
        self.assertTrue(all("total" in r and "available" in r for r in result))

    def test_availability_by_pool_includes_pool_with_zero_free(self):
        # occupy every unit in pool A for the range
        create_reservation(self.user, [(self.resource_a, self.start, self.end)])

        result = availability_by_pool(self.product, self.start, self.end, {self.pool_a.id})
        row = next(r for r in result if r["pool_id"] == self.pool_a.id)
        self.assertGreater(row["total"], 0)
        self.assertEqual(row["available"], 0)

    def test_pool_availability_endpoint_returns_eligible_breakdown(self):
        self.client.force_login(self.user)
        resp = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": self.start_iso, "end": self.end_iso},
        )
        self.assertEqual(resp.status_code, 200)
        pools = resp.json()["pools"]
        self.assertIn("accent_color", pools[0])
        self.assertIn("name", pools[0])

    def test_pool_availability_endpoint_ignores_pool_param(self):
        # passing ?pool=<one id> must NOT narrow the breakdown
        self.client.force_login(self.user)
        base = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": self.start_iso, "end": self.end_iso},
        ).json()["pools"]
        scoped = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": self.start_iso, "end": self.end_iso, "pool": self.pool_a.id},
        ).json()["pools"]
        self.assertEqual([p["pool_id"] for p in base], [p["pool_id"] for p in scoped])

    def test_pool_availability_endpoint_excludes_ineligible_pools(self):
        # a pool the user cannot access (behind an access group) must not appear
        self.client.force_login(self.restricted_user)
        resp = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": self.start_iso, "end": self.end_iso},
        )
        ids = [p["pool_id"] for p in resp.json()["pools"]]
        self.assertNotIn(self.restricted_pool.id, ids)

    def test_pool_availability_endpoint_400_on_bad_bounds(self):
        self.client.force_login(self.user)
        resp = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": "nope", "end": "nope"},
        )
        self.assertEqual(resp.status_code, 400)


class ManageBookingApiTests(APITestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.product, resources = _make_product_with_resources(1)
        self.pool = resources[0].resource_pool
        start = timezone.now() + timedelta(days=1)
        self.booking = create_reservation(
            self.borrower, [(resources[0], start, start + timedelta(days=1))]
        )

    def _extra_resource(self, suffix):
        return Resource.objects.create(
            product=self.product,
            resource_pool=self.pool,
            inventory_number=f"DigiLab-1{suffix:02d}",
            qr_code_id=f"QR-1{suffix:02d}",
        )

    def test_borrower_cannot_access_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/bookings/").status_code, 403)

    def test_admin_lists_all_with_borrower(self):
        self.client.force_login(self.admin)
        response = self.client.get("/api/manage/bookings/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["borrower"], "alice")
        self.assertTrue(response.data["results"][0]["code"])  # reservation number

    def test_return_info_visible_to_lender_only(self):
        self.product.return_info = "Check the lens before taking it back."
        self.product.save(update_fields=["return_info"])

        # Lender/admin booking view exposes the product's return information.
        self.client.force_login(self.admin)
        item = self.client.get("/api/manage/bookings/").data["results"][0]["items"][0]
        self.assertEqual(item["return_info"], "Check the lens before taking it back.")

        # The borrower's own booking view does not.
        self.client.force_login(self.borrower)
        b_item = self.client.get("/api/bookings/").data["results"][0]["items"][0]
        self.assertNotIn("return_info", b_item)

    def test_search_by_reservation_number_and_customer(self):
        self.client.force_login(self.admin)
        bob = User.objects.create_user(username="bob")
        other = self._extra_resource(0)
        start = timezone.now() + timedelta(days=1)
        booking2 = create_reservation(bob, [(other, start, start + timedelta(days=1))])

        # By reservation number → only that booking.
        by_code = self.client.get("/api/manage/bookings/", {"search": self.booking.code})
        self.assertEqual(by_code.data["count"], 1)
        self.assertEqual(by_code.data["results"][0]["code"], self.booking.code)

        # By customer name.
        by_customer = self.client.get("/api/manage/bookings/", {"search": "bob"})
        self.assertEqual(by_customer.data["count"], 1)
        self.assertEqual(by_customer.data["results"][0]["borrower"], "bob")
        self.assertEqual(by_customer.data["results"][0]["id"], booking2.id)

    def test_confirm_includes_custom_message_in_email(self):
        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        self.client.force_login(self.admin)
        mail.outbox.clear()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/confirm/",
            {"message": "Pickup Tuesday 10:00 works."},
            format="json",
        )
        self.assertEqual(res.data["status"], "confirmed")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Pickup Tuesday 10:00 works.", mail.outbox[0].body)

    def test_confirm_without_message_sends_plain_email(self):
        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        self.client.force_login(self.admin)
        mail.outbox.clear()
        self.client.post(f"/api/manage/bookings/{self.booking.id}/confirm/")
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("lending team:", mail.outbox[0].body)

    def test_confirm_returns_200_when_mail_dispatch_raises(self):
        # I1: a mail/dispatch error must never turn a successful confirm into
        # a 500 — the confirmation itself stays saved and is retried later.
        from unittest.mock import patch

        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        self.client.force_login(self.admin)
        mail.outbox.clear()
        with patch(
            "lending.views.dispatch_confirmation_mails",
            side_effect=RuntimeError("smtp down"),
        ):
            res = self.client.post(f"/api/manage/bookings/{self.booking.id}/confirm/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "confirmed")
        self.assertEqual(mail.outbox, [])
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.CONFIRMED)
        self.assertIsNotNone(self.booking.confirmed_at)

    def test_scan_pickup_code_returns_booking_for_handout(self):
        self.client.force_login(self.admin)
        res = self.client.get("/api/manage/bookings/scan/", {"value": self.booking.code})
        self.assertEqual(res.data["kind"], "booking")
        self.assertEqual(res.data["mode"], "handout")
        self.assertEqual(res.data["booking"]["code"], self.booking.code)

    def test_scan_idle_device_shows_storage_and_defect(self):
        self.client.force_login(self.admin)
        qr = self.booking.items.first().resource.qr_code_id
        # The setUp booking is pending and starts tomorrow → device is idle.
        res = self.client.get("/api/manage/bookings/scan/", {"value": qr})
        self.assertEqual(res.data["mode"], "idle")
        self.assertIsNone(res.data["booking"])
        self.assertIn("storage_location", res.data["resource"])

    def test_scan_handed_out_device_offers_return(self):
        self.client.force_login(self.admin)
        base = f"/api/manage/bookings/{self.booking.id}"
        self.client.post(f"{base}/confirm/")
        self.client.post(f"{base}/handout/")
        qr = self.booking.items.first().resource.qr_code_id
        res = self.client.get("/api/manage/bookings/scan/", {"value": qr})
        self.assertEqual(res.data["mode"], "return")
        self.assertEqual(res.data["booking"]["id"], self.booking.id)

    def test_scan_due_reservation_offers_handout(self):
        self.client.force_login(self.admin)
        res = self._extra_resource(9)
        past = timezone.now() - timedelta(hours=1)
        create_reservation(
            self.borrower, [(res, past, past + timedelta(days=1))],
            status=Booking.Status.CONFIRMED,
        )
        out = self.client.get("/api/manage/bookings/scan/", {"value": res.qr_code_id})
        self.assertEqual(out.data["mode"], "handout")
        self.assertEqual(out.data["kind"], "resource")

    def test_scan_unknown_value_is_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get("/api/manage/bookings/scan/", {"value": "NOPE-1"}).status_code,
            404,
        )

    def test_status_transitions(self):
        self.client.force_login(self.admin)
        base = f"/api/manage/bookings/{self.booking.id}"
        self.assertEqual(self.client.post(f"{base}/confirm/").data["status"], "confirmed")
        self.assertEqual(self.client.post(f"{base}/handout/").data["status"], "handed_out")
        self.assertEqual(self.client.post(f"{base}/return/").data["status"], "returned")

    def test_invalid_transition_is_rejected(self):
        self.client.force_login(self.admin)
        # A pending booking cannot be handed out before being confirmed.
        response = self.client.post(f"/api/manage/bookings/{self.booking.id}/handout/")
        self.assertEqual(response.status_code, 400)

    def test_manage_calendar_counts(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        today = timezone.localdate()
        res = [self._extra_resource(i) for i in range(2)]
        create_reservation(self.borrower, [(res[0], now, now + timedelta(days=1))]).confirm()
        create_reservation(self.borrower, [(res[1], now - timedelta(days=2), now)]).hand_out()

        response = self.client.get(
            "/api/manage/bookings/calendar/",
            {"from": today.isoformat(), "to": (today + timedelta(days=1)).isoformat()},
        )
        self.assertEqual(response.status_code, 200)
        by_date = {d["date"]: d for d in response.data["days"]}
        self.assertEqual(by_date[today.isoformat()]["pickups"], 1)
        self.assertEqual(by_date[today.isoformat()]["returns"], 1)

    def test_calendar_counts_each_period_and_skips_pending(self):
        # A confirmed multi-period booking shows a pickup per period; a pending
        # (unconfirmed) reservation is not desk work yet, so it isn't counted —
        # keeping the calendar in step with the day overview.
        self.client.force_login(self.admin)
        today = timezone.localdate()
        start1 = timezone.make_aware(timezone.datetime(today.year, today.month, today.day))
        res = [self._extra_resource(i) for i in range(3)]
        create_reservation(
            self.borrower,
            [
                (res[0], start1, start1 + timedelta(days=1)),
                (res[1], start1 + timedelta(days=2), start1 + timedelta(days=3)),
            ],
        ).confirm()
        # A separate pending reservation starting today must NOT be counted.
        create_reservation(self.borrower, [(res[2], start1, start1 + timedelta(days=1))])

        response = self.client.get(
            "/api/manage/bookings/calendar/",
            {"from": today.isoformat(), "to": (today + timedelta(days=5)).isoformat()},
        )
        by_date = {d["date"]: d for d in response.data["days"]}
        day0 = today.isoformat()
        day2 = (today + timedelta(days=2)).isoformat()
        self.assertEqual(by_date[day0]["pickups"], 1)  # confirmed first period only
        self.assertEqual(by_date[day2]["pickups"], 1)  # confirmed second period

    def test_lender_can_cancel_confirmed_booking(self):
        self.client.force_login(self.admin)
        self.booking.confirm()
        response = self.client.post(f"/api/manage/bookings/{self.booking.id}/cancel/")
        self.assertEqual(response.status_code, 200)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, "cancelled")
        self.assertFalse(self.booking.items.filter(is_active=True).exists())

    def test_lender_cancel_mails_the_borrower(self):
        """#150: a lender's cancellation tells the borrower, with an optional
        message from the team."""
        from django.core import mail

        self.borrower.email = "alice@example.org"
        self.borrower.language = "de"
        self.borrower.save(update_fields=["email", "language"])
        self.client.force_login(self.admin)
        self.booking.confirm()
        mail.outbox = []
        response = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/cancel/",
            {"message": "Das Gerät ist leider defekt."},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["alice@example.org"])
        self.assertIn(self.booking.code, msg.subject)
        self.assertIn("storniert", msg.subject)
        self.assertIn("vom Verleihteam storniert", msg.body)
        self.assertIn("Das Gerät ist leider defekt.", msg.body)
        title = self.booking.items.first().resource.product.title
        self.assertIn(title, msg.body)

    def test_lender_cancel_without_message_or_email(self):
        from django.core import mail

        self.client.force_login(self.admin)
        self.booking.confirm()
        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        mail.outbox = []
        self.client.post(f"/api/manage/bookings/{self.booking.id}/cancel/")
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("A note from the lending team", mail.outbox[0].body)
        self.assertNotIn("Eine Nachricht vom Verleihteam", mail.outbox[0].body)
        # No address → no mail, cancelling still works.
        other = create_reservation(
            self.borrower, [(self._extra_resource(0), timezone.now() + timedelta(days=3),
                             timezone.now() + timedelta(days=4))]
        )
        self.borrower.email = ""
        self.borrower.save(update_fields=["email"])
        mail.outbox = []
        self.assertEqual(
            self.client.post(f"/api/manage/bookings/{other.id}/cancel/").status_code, 200
        )
        self.assertEqual(mail.outbox, [])

    def test_lender_cannot_cancel_handed_out_booking(self):
        self.client.force_login(self.admin)
        self.booking.confirm()
        self.booking.hand_out()  # now handed_out
        response = self.client.post(f"/api/manage/bookings/{self.booking.id}/cancel/")
        self.assertEqual(response.status_code, 400)

    # --- cancel single items (#220) -----------------------------------------

    def _multi_booking(self, count=3, confirm=True, days=2):
        """A booking with ``count`` items (the setUp booking's resource plus
        extras) for the borrower, with an e-mail address."""
        self.borrower.email = "alice@example.org"
        self.borrower.language = "de"
        self.borrower.save(update_fields=["email", "language"])
        start = timezone.now() + timedelta(days=days)
        resources = [self._extra_resource(20 + i) for i in range(count)]
        booking = create_reservation(
            self.borrower, [(r, start, start + timedelta(days=1)) for r in resources]
        )
        if confirm:
            booking.confirm()
        mail.outbox = []
        return booking, list(booking.items.order_by("id"))

    def _cancel_items(self, booking, ids, **extra):
        return self.client.post(
            f"/api/manage/bookings/{booking.id}/cancel-items/",
            {"item_ids": ids, **extra},
            format="json",
        )

    def test_cancel_items_partial_drops_and_mails(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking()
        response = self._cancel_items(
            booking, [items[0].id], message="Gerät defekt."
        )
        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        items[0].refresh_from_db()
        self.assertFalse(items[0].is_active)
        self.assertTrue(items[0].is_dropped)
        self.assertTrue(
            all(i["dropped"] == (i["id"] == items[0].id) for i in response.data["items"])
        )
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["alice@example.org"])
        self.assertIn("Gegenstände storniert", msg.subject)
        self.assertIn("einige Gegenstände", msg.body)
        self.assertIn("Gerät defekt.", msg.body)
        self.assertIn(items[0].resource.inventory_number, msg.body.split("bleiben")[0])
        self.assertIn(items[1].resource.inventory_number, msg.body.split("bleiben")[1])
        self.assertNotIn(items[0].resource.inventory_number, msg.body.split("bleiben")[1])

    def test_cancel_items_all_cancels_booking_with_full_mail(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking(2)
        response = self._cancel_items(booking, [i.id for i in items])
        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertFalse(booking.items.filter(is_active=True).exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("vom Verleihteam storniert", mail.outbox[0].body)
        self.assertNotIn("einige Gegenstände", mail.outbox[0].body)

    def test_cancel_items_rest_returned_rolls_up_to_returned(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking(2, days=0)
        booking.hand_out_items([items[0].id])
        booking.return_items([items[0].id])
        response = self._cancel_items(booking, [items[1].id])
        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        items[1].refresh_from_db()
        self.assertTrue(items[1].is_dropped)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("einige Gegenstände", mail.outbox[0].body)

    def test_cancel_items_pending_shows_dropped_and_confirm_mail_lists_rest(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking(3, confirm=False)
        response = self._cancel_items(booking, [items[0].id, items[1].id])
        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.PENDING)
        dropped = {i["id"]: i["dropped"] for i in response.data["items"]}
        self.assertEqual(
            dropped, {items[0].id: True, items[1].id: True, items[2].id: False}
        )
        mail.outbox = []
        self.client.post(f"/api/manage/bookings/{booking.id}/confirm/")
        bodies = "\n".join(m.body for m in mail.outbox)
        self.assertIn(items[2].resource.inventory_number, bodies)
        self.assertNotIn(items[0].resource.inventory_number, bodies)
        self.assertNotIn(items[1].resource.inventory_number, bodies)

    def test_cancel_items_refuses_handed_out_or_foreign_or_empty(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking(3, days=0)
        booking.hand_out_items([items[0].id])
        other = create_reservation(
            self.borrower,
            [(self._extra_resource(40), timezone.now() + timedelta(days=5),
              timezone.now() + timedelta(days=6))],
        )
        foreign = other.items.get()
        for ids in ([], [items[0].id], [items[1].id, foreign.id],
                    [items[1].id, 999999], [items[1].id, items[1].id]):
            response = self._cancel_items(booking, ids)
            self.assertEqual(response.status_code, 400, ids)
        # Not a list / missing.
        self.assertEqual(
            self.client.post(
                f"/api/manage/bookings/{booking.id}/cancel-items/", {}, format="json"
            ).status_code,
            400,
        )
        # Closed booking.
        other.cancel()
        self.assertEqual(self._cancel_items(other, [foreign.id]).status_code, 400)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(booking.items.filter(is_active=True).count(), 3)
        foreign.refresh_from_db()
        self.assertFalse(foreign.is_active)  # untouched by the failed calls

    def test_cancel_items_rejects_non_int_ids(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking()
        for bad in ([items[0].id + 0.5], [str(items[0].id)], [True]):
            response = self._cancel_items(booking, bad)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data["code"], "invalid_items")
        self.assertTrue(booking.items.filter(is_active=True).count() == len(items))

    def test_borrower_cancel_after_team_dropped_item(self):
        """A dropped self-service item that has since started does not block
        the borrower's cancel, and the pool notice lists only the items freed
        now (#220)."""
        from catalog.models import Product

        self.pool.email = "pool@example.org"
        self.pool.notify_on_cancellation = True
        self.pool.save(update_fields=["email", "notify_on_cancellation"])
        onsite = Product.objects.create(
            title="Study room",
            product_type=self.product.product_type,
            use_type=Product.UseType.ONSITE,
            requires_handout=False,
        )
        room = Resource.objects.create(
            product=onsite, resource_pool=self.pool,
            inventory_number="ROOM-9", qr_code_id="QR-ROOM-9",
        )
        soon = timezone.now() + timedelta(hours=1)
        future = timezone.now() + timedelta(days=3)
        loan_res = self._extra_resource(60)
        booking = create_reservation(
            self.borrower,
            [(room, soon, soon + timedelta(hours=2)),
             (loan_res, future, future + timedelta(days=1))],
        )
        booking.confirm()
        room_item = booking.items.get(resource=room)
        self.client.force_login(self.admin)
        self.assertEqual(self._cancel_items(booking, [room_item.id]).status_code, 200)
        # The dropped use's start passes.
        BookingItem.objects.filter(pk=room_item.pk).update(
            period=(timezone.now() - timedelta(minutes=5), timezone.now() + timedelta(hours=1))
        )
        mail.outbox = []
        self.client.force_login(self.borrower)
        response = self.client.delete(f"/api/bookings/{booking.id}/")
        self.assertEqual(response.status_code, 204)
        pool_mails = [m for m in mail.outbox if m.to == ["pool@example.org"]]
        self.assertEqual(len(pool_mails), 1)
        self.assertIn(loan_res.inventory_number, pool_mails[0].body)
        self.assertNotIn("ROOM-9", pool_mails[0].body)

    def test_cancel_items_self_service_started_refused(self):
        from catalog.models import Product

        self.client.force_login(self.admin)
        onsite = Product.objects.create(
            title="Study room",
            product_type=self.product.product_type,
            use_type=Product.UseType.ONSITE,
            requires_handout=False,
        )
        room = Resource.objects.create(
            product=onsite, resource_pool=self.pool,
            inventory_number="ROOM-1", qr_code_id="QR-ROOM-1",
        )
        room2 = Resource.objects.create(
            product=onsite, resource_pool=self.pool,
            inventory_number="ROOM-2", qr_code_id="QR-ROOM-2",
        )
        started = timezone.now() - timedelta(hours=1)
        future = timezone.now() + timedelta(days=3)
        loan_res = self._extra_resource(50)
        booking = create_reservation(
            self.borrower,
            [
                (room, started, started + timedelta(days=1)),
                (room2, future, future + timedelta(days=1)),
                (loan_res, future, future + timedelta(days=1)),
            ],
        )
        booking.confirm()
        items = {i.resource_id: i for i in booking.items.all()}
        mail.outbox = []
        self.assertEqual(
            self._cancel_items(booking, [items[room.id].id]).status_code, 400
        )
        self.assertTrue(booking.items.get(resource=room).is_active)
        # A self-service item that has not started yet may be cancelled.
        self.assertEqual(
            self._cancel_items(booking, [items[room2.id].id]).status_code, 200
        )
        self.assertFalse(booking.items.get(resource=room2).is_active)

    def test_cancel_items_other_pool_lender_404(self):
        booking, items = self._multi_booking()
        other_pool = ResourcePool.objects.create(name="Elsewhere", pool_id="ELSE")
        lender = User.objects.create_user(username="lena")
        make_lender(lender, other_pool)
        self.client.force_login(lender)
        self.assertEqual(self._cancel_items(booking, [items[0].id]).status_code, 404)
        self.assertTrue(booking.items.get(id=items[0].id).is_active)
        # A lender of the booking's pool may.
        own = User.objects.create_user(username="paul")
        make_lender(own, self.pool)
        self.client.force_login(own)
        self.assertEqual(self._cancel_items(booking, [items[0].id]).status_code, 200)

    def test_cancel_items_no_email_no_mail(self):
        self.client.force_login(self.admin)
        booking, items = self._multi_booking()
        self.borrower.email = ""
        self.borrower.save(update_fields=["email"])
        self.assertEqual(self._cancel_items(booking, [items[0].id]).status_code, 200)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(booking.items.get(id=items[0].id).is_active)

    def test_cancelled_item_not_overdue(self):
        from .services import overdue_items

        self.client.force_login(self.admin)
        booking, items = self._multi_booking(2, days=-3)
        booking = Booking.objects.get(pk=booking.pk)
        self.assertEqual(len(overdue_items(booking)[0]), 2)
        self.assertEqual(self._cancel_items(booking, [items[0].id]).status_code, 200)
        booking = Booking.objects.get(pk=booking.pk)
        pickups, _returns = overdue_items(booking)
        self.assertEqual([i.id for i in pickups], [items[1].id])

    def test_remind_sends_email_for_overdue(self):
        from django.core import mail

        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        # An overdue pickup: confirmed, start in the past, not handed out.
        res = self._extra_resource(0)
        start = timezone.now() - timedelta(days=2)
        overdue = create_reservation(self.borrower, [(res, start, start + timedelta(days=1))])
        overdue.confirm()
        self.client.force_login(self.admin)
        mail.outbox.clear()
        response = self.client.post(f"/api/manage/bookings/{overdue.id}/remind/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        # Borrower has no language set -> institution default (German).
        self.assertIn("abholung überfällig", mail.outbox[0].subject.lower())
        # Not counted towards the automatic schedule (#221), but stamped so
        # the next automatic reminder waits one interval.
        item = overdue.items.get()
        self.assertEqual(item.overdue_pickup_reminders, 0)
        self.assertIsNotNone(item.overdue_pickup_reminded_at)
        # A reminder is recorded in the history and exposed by the API.
        self.assertEqual(overdue.reminders.count(), 1)
        self.assertEqual(len(response.data["reminders"]), 1)
        self.assertEqual(response.data["reminders"][0]["overdue_pickups"], 1)

        # A second reminder appends to the history.
        self.client.post(f"/api/manage/bookings/{overdue.id}/remind/")
        self.assertEqual(overdue.reminders.count(), 2)

    def test_remind_rejects_when_nothing_overdue(self):
        self.client.force_login(self.admin)
        self.booking.confirm()  # starts tomorrow -> not overdue
        response = self.client.post(f"/api/manage/bookings/{self.booking.id}/remind/")
        self.assertEqual(response.status_code, 400)

    def test_overdue_reminders_command_is_deduped(self):
        from django.core import mail
        from django.core.management import call_command

        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        res = self._extra_resource(1)
        start = timezone.now() - timedelta(days=2)
        overdue = create_reservation(self.borrower, [(res, start, start + timedelta(days=1))])
        overdue.confirm()

        mail.outbox.clear()
        call_command("send_overdue_reminders")
        self.assertEqual(len(mail.outbox), 1)  # the overdue one (not the future booking)
        call_command("send_overdue_reminders")
        self.assertEqual(len(mail.outbox), 1)  # not resent within the window

    def test_handout_and_return_per_appointment(self):
        self.client.force_login(self.admin)
        res = [self._extra_resource(i) for i in range(2)]
        start = timezone.now() + timedelta(days=1)
        booking = create_reservation(
            self.borrower,
            [
                (res[0], start, start + timedelta(days=1)),
                (res[1], start + timedelta(days=5), start + timedelta(days=6)),
            ],
        )
        booking.confirm()
        items = list(booking.items.order_by("id"))
        base = f"/api/manage/bookings/{booking.id}"

        # Hand out only the first appointment's item.
        r = self.client.post(f"{base}/handout/", {"item_ids": [items[0].id]}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["status"], "handed_out")
        items[0].refresh_from_db(); items[1].refresh_from_db()
        self.assertIsNotNone(items[0].handed_out_at)
        self.assertIsNone(items[1].handed_out_at)  # second appointment untouched

        # Return that item; nothing is out anymore -> back to confirmed.
        r = self.client.post(f"{base}/return/", {"item_ids": [items[0].id]}, format="json")
        self.assertEqual(r.data["status"], "confirmed")
        items[0].refresh_from_db()
        self.assertIsNotNone(items[0].returned_at)
        self.assertFalse(items[0].is_active)

        # Hand out and return the second -> all items returned -> returned.
        self.client.post(f"{base}/handout/", {"item_ids": [items[1].id]}, format="json")
        r = self.client.post(f"{base}/return/", {"item_ids": [items[1].id]}, format="json")
        self.assertEqual(r.data["status"], "returned")

    def test_return_shown_on_last_booked_day(self):
        # Booking with exclusive end 2099-06-20 00:00 → last booked day is the
        # 19th; the return must show on the 19th, not the (closed) 20th.
        self.client.force_login(self.admin)
        res = self._extra_resource(0)
        start = timezone.make_aware(timezone.datetime(2099, 6, 15))
        end = timezone.make_aware(timezone.datetime(2099, 6, 20))
        booking = create_reservation(self.borrower, [(res, start, end)])
        booking.hand_out()

        calendar = self.client.get(
            "/api/manage/bookings/calendar/", {"from": "2099-06-14", "to": "2099-06-25"}
        )
        by_date = {d["date"]: d for d in calendar.data["days"]}
        self.assertEqual(by_date["2099-06-19"]["returns"], 1)
        self.assertNotIn("2099-06-20", by_date)  # no activity on the exclusive end

        day = self.client.get("/api/manage/bookings/day/", {"date": "2099-06-19"})
        self.assertIn(booking.id, {b["id"] for b in day.data["returns"]})

    def test_day_overview_buckets(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        today = timezone.localdate()
        res = [self._extra_resource(i) for i in range(4)]

        pickup = create_reservation(self.borrower, [(res[0], now, now + timedelta(days=2))])
        pickup.confirm()  # confirmed, starts today -> pickup
        ret = create_reservation(self.borrower, [(res[1], now - timedelta(days=2), now)])
        ret.hand_out()  # handed out, ends today -> return
        overdue = create_reservation(
            self.borrower, [(res[2], now - timedelta(days=3), now - timedelta(days=1))]
        )
        overdue.hand_out()  # handed out, ended yesterday -> overdue
        create_reservation(self.borrower, [(res[3], now + timedelta(days=5), now + timedelta(days=6))])

        response = self.client.get("/api/manage/bookings/day/", {"date": today.isoformat()})
        self.assertEqual(response.status_code, 200)
        ids = lambda key: {b["id"] for b in response.data[key]}
        self.assertIn(pickup.id, ids("pickups"))
        self.assertIn(ret.id, ids("returns"))
        self.assertIn(overdue.id, ids("overdue"))
        # setUp's pending booking + the new one.
        self.assertEqual(len(response.data["to_confirm"]), 2)

    def _day(self, **params):
        params.setdefault("date", timezone.localdate().isoformat())
        return self.client.get("/api/manage/bookings/day/", params)

    def test_day_stats_pickups_partial_items_stay_open(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        res = [self._extra_resource(i) for i in range(4)]
        partial = create_reservation(
            self.borrower,
            [(res[0], now, now + timedelta(days=2)), (res[1], now, now + timedelta(days=2))],
        )
        partial.confirm()
        first = partial.items.order_by("id").first()
        partial.hand_out_items([first.id])
        done = create_reservation(self.borrower, [(res[2], now, now + timedelta(days=2))])
        done.confirm()
        done.hand_out()
        stats = self._day().data["stats"]
        self.assertEqual(stats["pickups"], {"open": 1, "done": 1})
        # Handing out the rest completes the partial one.
        partial.hand_out()
        self.assertEqual(self._day().data["stats"]["pickups"], {"open": 0, "done": 2})

    def test_day_stats_returns_open_and_done(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        res = [self._extra_resource(i) for i in range(3)]
        out = create_reservation(self.borrower, [(res[0], now - timedelta(days=2), now)])
        out.hand_out()
        back = create_reservation(self.borrower, [(res[1], now - timedelta(days=2), now)])
        back.hand_out()
        back.mark_returned()  # status RETURNED must still count as done
        stats = self._day().data["stats"]
        self.assertEqual(stats["returns"], {"open": 1, "done": 1})
        self.assertEqual(stats["lent_out"], 1)

    def test_day_stats_overdue_to_confirm_and_lent_out(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        res = [self._extra_resource(i) for i in range(3)]
        overdue = create_reservation(
            self.borrower, [(res[0], now - timedelta(days=3), now - timedelta(days=1))]
        )
        overdue.hand_out()
        # Out and not due today -> lent_out regardless of the viewed date.
        far = create_reservation(self.borrower, [(res[1], now, now + timedelta(days=9))])
        far.hand_out()
        response = self._day(date=(timezone.localdate() + timedelta(days=30)).isoformat())
        stats = response.data["stats"]
        self.assertEqual(stats["overdue"], 1)
        self.assertEqual(stats["to_confirm"], 1)  # setUp's pending booking
        self.assertEqual(stats["lent_out"], 2)
        self.assertEqual(stats["pickups"], {"open": 0, "done": 0})

    def _second_pool_booking(self):
        product, resources = _make_product_with_resources(1, suffix="Z")
        start = timezone.now() + timedelta(days=1)
        booking = create_reservation(
            self.borrower, [(resources[0], start, start + timedelta(days=1))]
        )
        return resources[0].resource_pool, booking

    def test_day_pool_filter(self):
        self.client.force_login(self.admin)
        other_pool, other = self._second_pool_booking()
        self.assertNotEqual(other_pool.id, self.pool.id)
        data = self._day(pool=other_pool.id).data
        self.assertEqual({b["id"] for b in data["to_confirm"]}, {other.id})
        self.assertEqual(data["stats"]["to_confirm"], 1)
        self.assertEqual(self._day().data["stats"]["to_confirm"], 2)

    def test_day_pool_filter_permissions_and_validation(self):
        lender = User.objects.create_user(username="lena")
        make_lender(lender, self.pool)
        other_pool, _ = self._second_pool_booking()
        self.client.force_login(lender)
        self.assertEqual(self._day(pool=self.pool.id).status_code, 200)
        self.assertEqual(self._day(pool=other_pool.id).status_code, 403)
        self.assertEqual(self._day(pool="abc").status_code, 400)
        cal = {"from": "2099-06-14", "to": "2099-06-20"}
        base = "/api/manage/bookings/calendar/"
        self.assertEqual(self.client.get(base, {**cal, "pool": other_pool.id}).status_code, 403)
        self.assertEqual(self.client.get(base, {**cal, "pool": "x"}).status_code, 400)
        self.client.force_login(self.admin)
        self.assertEqual(self._day(pool=other_pool.id).status_code, 200)

    def test_calendar_pool_filter(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        today = timezone.localdate()
        self.booking.cancel()
        mine = create_reservation(
            self.borrower, [(self._extra_resource(5), now, now + timedelta(days=1))]
        )
        mine.confirm()
        other_pool, other = self._second_pool_booking()
        other.confirm()
        other.items.update(period=(now, now + timedelta(days=1)))
        params = {"from": today.isoformat(), "to": (today + timedelta(days=2)).isoformat()}
        base = "/api/manage/bookings/calendar/"
        by = lambda r: {d["date"]: d["pickups"] for d in r.data["days"]}
        self.assertEqual(by(self.client.get(base, params))[today.isoformat()], 2)
        self.assertEqual(by(self.client.get(base, {**params, "pool": self.pool.id}))[today.isoformat()], 1)
        self.assertEqual(by(self.client.get(base, {**params, "pool": other_pool.id}))[today.isoformat()], 1)

    def test_calendar_counts_reservations_not_items(self):
        # Two devices in one reservation count once per day (like the tiles).
        self.client.force_login(self.admin)
        self.booking.cancel()
        today = timezone.localdate()
        start = timezone.make_aware(timezone.datetime(today.year, today.month, today.day))
        res = [self._extra_resource(i) for i in range(4)]
        create_reservation(
            self.borrower,
            [(res[0], start, start + timedelta(days=1)), (res[1], start, start + timedelta(days=1))],
        ).confirm()
        out = create_reservation(
            self.borrower,
            [(res[2], start - timedelta(days=2), start + timedelta(days=1)),
             (res[3], start - timedelta(days=2), start + timedelta(days=1))],
        )
        out.hand_out()
        response = self.client.get(
            "/api/manage/bookings/calendar/",
            {"from": today.isoformat(), "to": (today + timedelta(days=3)).isoformat()},
        )
        by_date = {d["date"]: d for d in response.data["days"]}
        self.assertEqual(by_date[today.isoformat()]["pickups"], 1)
        self.assertEqual(by_date[today.isoformat()]["returns"], 1)

    def test_day_pool_filter_applies_to_buckets_and_lent_out(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        mine_res = self._extra_resource(7)
        pickup = create_reservation(self.borrower, [(mine_res, now, now + timedelta(days=2))])
        pickup.confirm()
        out = create_reservation(
            self.borrower, [(self._extra_resource(8), now - timedelta(days=2), now)]
        )
        out.hand_out()
        other_pool, other = self._second_pool_booking()
        other_res = other.items.first().resource
        other.items.update(period=(now - timedelta(days=2), now))
        other.confirm()
        other.hand_out()
        other_pickup_res = Resource.objects.create(
            product=other_res.product, resource_pool=other_pool, inventory_number="Z-extra"
        )
        other_pickup = create_reservation(
            self.borrower, [(other_pickup_res, now, now + timedelta(days=2))]
        )
        other_pickup.confirm()

        mine = self._day(pool=self.pool.id).data
        self.assertEqual({b["id"] for b in mine["pickups"]}, {pickup.id})
        self.assertEqual({b["id"] for b in mine["returns"]}, {out.id})
        self.assertEqual(mine["stats"]["lent_out"], 1)
        theirs = self._day(pool=other_pool.id).data
        self.assertEqual({b["id"] for b in theirs["pickups"]}, {other_pickup.id})
        self.assertEqual({b["id"] for b in theirs["returns"]}, {other.id})
        self.assertEqual(theirs["stats"]["lent_out"], 1)
        self.assertEqual(self._day().data["stats"]["lent_out"], 2)

    def test_day_and_calendar_forbidden_for_lender_without_pools(self):
        nobody = User.objects.create_user(username="nobody")
        self.client.force_login(nobody)
        self.assertEqual(self._day().status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/manage/bookings/calendar/", {"from": "2099-06-14", "to": "2099-06-20"}
            ).status_code,
            403,
        )

    def test_day_ignores_returned_bookings_not_touching_the_day(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        old = create_reservation(
            self.borrower, [(self._extra_resource(9), now - timedelta(days=10), now - timedelta(days=8))]
        )
        old.hand_out()
        old.mark_returned()
        data = self._day().data
        self.assertEqual(data["stats"]["returns"], {"open": 0, "done": 0})
        past = self._day(date=(timezone.localdate() - timedelta(days=9)).isoformat()).data
        self.assertEqual(past["stats"]["returns"]["done"] + past["stats"]["pickups"]["done"], 0)
        start_day = self._day(date=(timezone.localdate() - timedelta(days=10)).isoformat()).data
        self.assertEqual(start_day["stats"]["pickups"], {"open": 0, "done": 1})

    def test_list_pool_filter_and_invalid_value(self):
        self.client.force_login(self.admin)
        other_pool, other = self._second_pool_booking()
        url = "/api/manage/bookings/"
        ids = lambda r: {b["id"] for b in r.data["results"]}
        self.assertEqual(ids(self.client.get(url, {"pool": other_pool.id})), {other.id})
        self.assertEqual(ids(self.client.get(url, {"pool": self.pool.id})), {self.booking.id})
        r = self.client.get(url, {"pool": "\u00b2"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ids(r), {self.booking.id, other.id})

    def test_booking_exposes_borrower_name_and_id(self):
        self.borrower.first_name = "Alice"
        self.borrower.last_name = "Doe"
        self.borrower.save(update_fields=["first_name", "last_name"])
        self.client.force_login(self.admin)
        row = self.client.get("/api/manage/bookings/").data["results"][0]
        self.assertEqual(row["borrower_name"], "Alice Doe")
        self.assertEqual(row["borrower_id"], self.borrower.id)

    def test_borrower_name_falls_back_to_username(self):
        self.client.force_login(self.admin)
        row = self.client.get("/api/manage/bookings/").data["results"][0]
        self.assertEqual(row["borrower_name"], "alice")

    def test_day_lists_pending_until_confirmed(self):
        self.client.force_login(self.admin)
        # setUp creates one pending (submitted) reservation.
        day = self.client.get("/api/manage/bookings/day/").data
        self.assertEqual(day["stats"]["to_confirm"], 1)
        self.assertEqual([b["id"] for b in day["to_confirm"]], [self.booking.id])
        self.client.post(f"/api/manage/bookings/{self.booking.id}/confirm/")
        day = self.client.get("/api/manage/bookings/day/").data
        self.assertEqual(day["stats"]["to_confirm"], 0)
        self.assertEqual(day["to_confirm"], [])

    def test_day_sorts_pending_oldest_first(self):
        self.client.force_login(self.admin)
        start = timezone.now() + timedelta(days=3)
        older = create_reservation(
            self.borrower,
            [(self._extra_resource(7), start, start + timedelta(days=1))],
        )
        now = timezone.now()
        Booking.objects.filter(pk=self.booking.pk).update(created_at=now)
        Booking.objects.filter(pk=older.pk).update(created_at=now - timedelta(hours=2))
        ids = [b["id"] for b in self.client.get("/api/manage/bookings/day/").data["to_confirm"]]
        self.assertEqual(ids, [older.id, self.booking.id])

    def test_pending_count_endpoint_removed(self):
        self.client.force_login(self.admin)
        res = self.client.get("/api/manage/bookings/pending-count/")
        self.assertEqual(res.status_code, 404)


class ManageResourceApiTests(APITestCase):
    def setUp(self):
        self.product, resources = _make_product_with_resources(1)
        self.resource = resources[0]
        self.pool = self.resource.resource_pool
        self.borrower = User.objects.create_user(username="alice")
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        make_lender(self.lender, self.pool)

    def _defective(self, note=None):
        body = {"note": note} if note is not None else {}
        return self.client.post(
            f"/api/manage/resources/{self.resource.id}/defective/", body, format="json"
        )

    def test_borrower_cannot_mark_defective(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self._defective().status_code, 403)

    def test_lender_marks_defective_and_back(self):
        self.client.force_login(self.lender)
        response = self._defective()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "defective")
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.status, Resource.Status.DEFECTIVE)
        # A defective resource drops out of availability.
        start = timezone.now() + timedelta(days=1)
        self.assertEqual(availability(self.product, start, start + timedelta(days=1))["available"], 0)
        # Marking available restores it.
        restored = self.client.post(f"/api/manage/resources/{self.resource.id}/available/")
        self.assertEqual(restored.data["status"], "available")
        self.assertEqual(
            availability(self.product, start, start + timedelta(days=1))["available"], 1
        )

    def test_defect_note_is_stored_and_cleared_on_repair(self):
        self.client.force_login(self.lender)
        response = self._defective(note="Lens cracked")
        self.assertEqual(response.data["defect_note"], "Lens cracked")
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.defect_note, "Lens cracked")
        # Repair clears the note.
        self.client.post(f"/api/manage/resources/{self.resource.id}/available/")
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.defect_note, "")

    def test_marking_defective_emails_pool_contact(self):
        self.pool.email = "lab@uni.example"
        self.pool.save(update_fields=["email"])  # notify_on_defect defaults True
        self.client.force_login(self.lender)
        mail.outbox.clear()
        self._defective(note="Lens cracked")
        pool_mails = [m for m in mail.outbox if "lab@uni.example" in m.to]
        self.assertEqual(len(pool_mails), 1)
        # Pool contact mails use the institution default language (German).
        self.assertIn("defekt", pool_mails[0].subject.lower())
        self.assertIn("Gegenstand in", pool_mails[0].body)
        self.assertIn(self.resource.inventory_number, pool_mails[0].body)

    @override_settings(MODELTRANSLATION_DEFAULT_LANGUAGE="en")
    def test_defect_notice_follows_default_language(self):
        # The pool email language is gone (#83): pool contact mails follow
        # the instance default content language.
        self.pool.email = "lab@uni.example"
        self.pool.save(update_fields=["email"])
        self.client.force_login(self.lender)
        mail.outbox.clear()
        self._defective(note="Lens cracked")
        pool_mails = [m for m in mail.outbox if "lab@uni.example" in m.to]
        self.assertEqual(len(pool_mails), 1)
        # English source text present (override("en") renders the msgid).
        self.assertIn("an item in", pool_mails[0].body)
        self.assertIn("was marked defective", pool_mails[0].body)

    def test_pool_defect_notice_can_be_disabled(self):
        self.pool.email = "lab@uni.example"
        self.pool.notify_on_defect = False
        self.pool.save(update_fields=["email", "notify_on_defect"])
        self.client.force_login(self.lender)
        mail.outbox.clear()
        self._defective()
        self.assertEqual([m for m in mail.outbox if "lab@uni.example" in m.to], [])

    def test_no_pool_notice_without_contact_email(self):
        self.assertEqual(self.pool.email, "")  # no contact email configured
        self.client.force_login(self.lender)
        mail.outbox.clear()
        self._defective()
        self.assertEqual(mail.outbox, [])

    def test_lender_cannot_touch_other_pool(self):
        other_product, other_res = _make_product_with_resources(1, suffix="-other")
        self.client.force_login(self.lender)
        response = self.client.post(
            f"/api/manage/resources/{other_res[0].id}/defective/"
        )
        self.assertEqual(response.status_code, 404)

    def test_cannot_mark_available_resource_available(self):
        self.client.force_login(self.admin)
        # Already available -> the "available" action is rejected.
        response = self.client.post(f"/api/manage/resources/{self.resource.id}/available/")
        self.assertEqual(response.status_code, 400)


class DefectTicketTests(APITestCase):
    """Per-pool GitLab defect-ticket settings + issue creation on defect."""

    def setUp(self):
        self.product, resources = _make_product_with_resources(1)
        self.resource = resources[0]
        self.pool = self.resource.resource_pool
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        make_lender(self.lender, self.pool)

    # --- settings endpoint -------------------------------------------------

    def test_token_is_write_only_and_reported_as_set(self):
        self.client.force_login(self.lender)
        patch = self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {
                "defect_gitlab_url": "https://gitlab.example.com/grp/proj",
                "defect_gitlab_token": "secret-token",
            },
            format="json",
        )
        self.assertEqual(patch.status_code, 200)
        # The response never echoes the token, only that one is stored.
        self.assertNotIn("defect_gitlab_token", patch.data)
        self.assertTrue(patch.data["defect_gitlab_token_set"])
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "secret-token")

        listing = self.client.get("/api/manage/defect-tickets/")
        self.assertEqual(listing.status_code, 200)
        row = next(r for r in listing.data if r["id"] == self.pool.id)
        self.assertNotIn("defect_gitlab_token", row)
        self.assertTrue(row["defect_gitlab_token_set"])

    def test_token_kept_when_omitted_and_cleared_when_blank(self):
        self.pool.defect_gitlab_token = "keep-me"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        # Omitting the token leaves it untouched.
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_url": "https://gitlab.example.com/grp/other"},
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "keep-me")
        # An explicit empty string clears it.
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_token": ""},
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "")

    def test_token_is_encrypted_at_rest(self):
        self.client.force_login(self.lender)
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {
                "defect_gitlab_url": "https://gitlab.example.com/g/p",
                "defect_gitlab_token": "secret-token",
            },
            format="json",
        )
        # The raw column holds ciphertext, not the plaintext token …
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT defect_gitlab_token FROM catalog_resourcepool WHERE id = %s",
                [self.pool.id],
            )
            raw = cursor.fetchone()[0]
        self.assertTrue(raw)
        self.assertNotEqual(raw, "secret-token")
        self.assertNotIn("secret-token", raw)
        # … yet the model transparently decrypts it back.
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "secret-token")

    def test_token_cleared_when_url_host_changes_without_new_token(self):
        # A lender must not be able to redirect a stored (admin-set) token to
        # a host of their choosing by changing only the URL.
        self.pool.defect_gitlab_token = "admin-token"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        patch = self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_url": "https://attacker.example/grp/proj"},
            format="json",
        )
        self.assertEqual(patch.status_code, 200)
        self.assertFalse(patch.data["defect_gitlab_token_set"])
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "")

    def test_token_cleared_when_url_port_changes(self):
        self.pool.defect_gitlab_token = "admin-token"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_url": "https://gitlab.example.com:8443/grp/proj"},
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "")

    def test_token_cleared_when_url_scheme_changes(self):
        # https → http on the same host would send the token in clear text.
        self.pool.defect_gitlab_token = "admin-token"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_url": "http://gitlab.example.com/grp/proj"},
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "")

    def test_token_kept_when_host_case_differs_only(self):
        self.pool.defect_gitlab_token = "admin-token"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {"defect_gitlab_url": "https://GitLab.Example.com/grp/other"},
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_token, "admin-token")

    def test_new_host_with_new_token_in_same_request_is_stored(self):
        self.pool.defect_gitlab_token = "admin-token"
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.save()
        self.client.force_login(self.lender)
        self.client.patch(
            f"/api/manage/defect-tickets/{self.pool.id}/",
            {
                "defect_gitlab_url": "https://gitlab.other.org/grp/proj",
                "defect_gitlab_token": "new-token",
            },
            format="json",
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.defect_gitlab_url, "https://gitlab.other.org/grp/proj")
        self.assertEqual(self.pool.defect_gitlab_token, "new-token")

    def test_lender_scoped_to_managed_pools(self):
        other_product, other_res = _make_product_with_resources(1, suffix="-other")
        other_pool = other_res[0].resource_pool
        self.client.force_login(self.lender)
        listing = self.client.get("/api/manage/defect-tickets/")
        self.assertEqual({r["id"] for r in listing.data}, {self.pool.id})
        # And cannot patch a pool they don't manage.
        denied = self.client.patch(
            f"/api/manage/defect-tickets/{other_pool.id}/",
            {"defect_gitlab_url": "https://gitlab.example.com/x/y"},
            format="json",
        )
        self.assertEqual(denied.status_code, 404)

    # --- issue creation on defect -----------------------------------------

    def _mark_defective(self):
        from lending.services import mark_resource_defective

        mark_resource_defective(self.resource, "Lens cracked")

    def test_marking_defective_opens_issue_when_configured(self):
        self.pool.defect_gitlab_url = "https://gitlab.example.com/grp/proj"
        self.pool.defect_gitlab_token = "secret-token"
        self.pool.save()
        with mock.patch("lending.gitlab_service._open") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = (
                b'{"web_url": "https://gitlab.example.com/grp/proj/-/issues/1"}'
            )
            self._mark_defective()
            self.assertEqual(urlopen.call_count, 1)
            req = urlopen.call_args.args[0]
            self.assertEqual(
                req.full_url,
                "https://gitlab.example.com/api/v4/projects/grp%2Fproj/issues",
            )
            self.assertEqual(req.headers["Private-token"], "secret-token")
            # The issue body links back to the resource's manage page so whoever
            # resolves the ticket knows how to return the device to service.
            import json

            body = json.loads(req.data.decode())
            self.assertIn(
                f"/manage/inventory/{self.resource.id}", body["description"]
            )
        # The created issue URL is stored on the open defect record.
        from catalog.models import ResourceDefect

        defect = ResourceDefect.objects.get(
            resource=self.resource, resolved_at__isnull=True
        )
        self.assertEqual(
            defect.gitlab_issue_url,
            "https://gitlab.example.com/grp/proj/-/issues/1",
        )

    def _configure(self, url="https://gitlab.example.com/grp/proj"):
        self.pool.defect_gitlab_url = url
        self.pool.defect_gitlab_token = "secret-token"
        self.pool.save()

    def _open_defect(self):
        from catalog.models import ResourceDefect

        return ResourceDefect.objects.get(
            resource=self.resource, resolved_at__isnull=True
        )

    def test_foreign_or_unsafe_web_url_is_not_stored(self):
        self._configure()
        for web_url in (
            "javascript:alert(document.cookie)",
            "https://phish.example/grp/proj/-/issues/1",
            "http://gitlab.example.com/grp/proj/-/issues/1",
            "https://gitlab.example.com.evil.org/x",
            "//gitlab.example.com/grp/proj/-/issues/1",
        ):
            with self.subTest(web_url=web_url):
                from lending.gitlab_service import create_defect_issue

                with mock.patch("lending.gitlab_service._open") as opener:
                    opener.return_value.__enter__.return_value.read.return_value = (
                        json.dumps({"web_url": web_url}).encode()
                    )
                    self.assertIsNone(
                        create_defect_issue(self.pool, self.resource, "x")
                    )
        with mock.patch("lending.gitlab_service._open") as opener:
            opener.return_value.__enter__.return_value.read.return_value = (
                b'{"web_url": "javascript:alert(1)"}'
            )
            self._mark_defective()
        self.assertEqual(self._open_defect().gitlab_issue_url, "")

    def test_http_web_url_accepted_for_http_configured_host(self):
        # Local test setups may run GitLab over plain http.
        from lending.gitlab_service import create_defect_issue

        self._configure("http://gitlab.local:8929/grp/proj")
        with mock.patch("lending.gitlab_service._open") as opener:
            opener.return_value.__enter__.return_value.read.return_value = (
                b'{"web_url": "http://gitlab.local:8929/grp/proj/-/issues/3"}'
            )
            self.assertEqual(
                create_defect_issue(self.pool, self.resource),
                "http://gitlab.local:8929/grp/proj/-/issues/3",
            )

    def test_redirects_are_not_followed(self):
        # A (malicious) GitLab host must not be able to bounce the request —
        # token header included — on to another (internal) URL.
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from lending.gitlab_service import create_defect_issue

        hits = []

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                hits.append((self.command, self.path))
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path.startswith("/internal"):
                    body = b'{"web_url": "http://127.0.0.1/internal"}'
                    self.send_response(201)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(302)
                self.send_header("Location", "/internal/secret")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _handle

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            self._configure(f"http://127.0.0.1:{port}/grp/proj")
            self.assertIsNone(create_defect_issue(self.pool, self.resource))
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(hits[0][0], "POST")

    def test_no_request_for_non_http_scheme(self):
        from lending.gitlab_service import _api_base_and_project

        self.assertEqual(
            _api_base_and_project("ftp://gitlab.example.org/g/p"), (None, None)
        )
        # Stored directly (bypassing serializer validation, e.g. legacy data).
        self.pool.defect_gitlab_url = "ftp://gitlab.example.org/g/p"
        self.pool.defect_gitlab_token = "secret-token"
        self.pool.save()
        with mock.patch("lending.gitlab_service._open") as urlopen:
            self._mark_defective()
            urlopen.assert_not_called()

    def test_no_issue_when_pool_not_configured(self):
        with mock.patch("lending.gitlab_service._open") as urlopen:
            self._mark_defective()
            urlopen.assert_not_called()


class NotificationTests(APITestCase):
    def setUp(self):
        self.product, self.resources = _make_product_with_resources(2)
        self.pool = self.resources[0].resource_pool
        self.pool.address = "Building A"
        self.pool.room = "Room 1.01"
        self.pool.opening_hours = {"mon": [["09:00", "17:00"]]}
        self.pool.phone = "0541-1234"
        self.pool.save()
        self.user = User.objects.create_user(username="alice", email="alice@example.org")

    def _reserve(self, user):
        self.client.force_login(user)
        self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "start": "2099-05-01", "end": "2099-05-03"},
            format="json",
        )
        return self.client.post("/api/cart/submit/", {"note": ""}, format="json")

    def test_reservation_sends_email_with_pool_info(self):
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["alice@example.org"])
        # Borrower has no language set -> institution default (German).
        self.assertIn("wartet auf Best", msg.subject)
        self.assertIn("Building A", msg.body)
        self.assertIn("Room 1.01", msg.body)
        self.assertIn("09:00", msg.body)
        self.assertIn("0541-1234", msg.body)

    def test_no_email_when_borrower_has_no_address(self):
        no_email = User.objects.create_user(username="bob")
        response = self._reserve(no_email)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(mail.outbox), 0)

    def test_borrower_email_uses_borrower_language(self):
        self.user.language = "en"
        self.user.save(update_fields=["language"])
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        # English source text present (override("en") renders the msgid).
        self.assertIn("we received your reservation", mail.outbox[0].body)

    def test_borrower_email_defaults_to_institution_language_when_unset(self):
        self.user.language = ""
        self.user.save(update_fields=["language"])
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        # Institution default is "de": the English source must NOT appear
        # verbatim, and the German catalog's own text must be present.
        self.assertNotIn("we received your reservation", mail.outbox[0].body)
        self.assertIn("wir haben deine Reservierung erhalten", mail.outbox[0].body)

    def test_reservation_email_includes_pool_note(self):
        # Only the English column is set; this checks the modeltranslation
        # fallback (content in an unset language falls back to English),
        # independent of the mail's own active language (German by default).
        self.pool.email_note_en = "Only for students of subject XY."
        self.pool.save(update_fields=["email_note_en"])
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        self.assertIn("Only for students of subject XY.", mail.outbox[0].body)

    def test_reservation_email_renders_html_directions_as_plain_text(self):
        # Directions are stored as sanitized rich HTML (#5); the plain-text
        # mail must show readable text, not markup.
        self.pool.directions = "<p>Eingang Nord</p><ul><li>2. OG</li></ul>"
        self.pool.save(update_fields=["directions"])
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        body = mail.outbox[0].body
        self.assertIn("Eingang Nord", body)
        self.assertIn("- 2. OG", body)
        self.assertNotIn("<", body)

    def test_reservation_email_omits_directions_block_when_empty(self):
        # M1: a value can be truthy, sanitize-clean and still render as no
        # visible text (e.g. "<p>&nbsp;</p>" — clean_rich's own emptiness
        # check works on the raw markup and doesn't unescape entities, so it
        # keeps this value; only html_to_text's rendered-text view sees it as
        # blank). The "Directions:" block must not appear in that case.
        self.pool.directions = "<p>&nbsp;</p>"
        self.pool.save(update_fields=["directions"])
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.directions, "<p>&nbsp;</p>")
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("Directions:", mail.outbox[0].body)

    def test_reservation_email_uses_custom_intro_and_footer(self):
        from catalog.models import NotificationSetting

        setting = NotificationSetting.load()
        # Only the English column is set; this checks the modeltranslation
        # fallback (content in an unset language falls back to English),
        # independent of the mail's own active language (German by default).
        setting.reservation_intro_en = "Thanks for booking with us!"
        setting.reservation_footer_en = "Pickup Wednesdays 10 to 12 only."
        setting.save()

        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        body = mail.outbox[0].body
        self.assertIn("Thanks for booking with us!", body)
        self.assertIn("Pickup Wednesdays 10 to 12 only.", body)
        # Custom intro replaces the default boilerplate…
        self.assertNotIn("we received your reservation", body)
        # …but the reservation number and pickup details are always kept.
        # Borrower has no language set -> institution default (German).
        self.assertIn(
            f"Buchungsnummer: {response.data['bookings'][0]['code']}", body
        )
        self.assertIn("Building A", body)
        self.assertIn("Room 1.01", body)

    def test_confirmation_sends_email(self):
        start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        booking = create_reservation(
            self.user, [(self.resources[0], start, start + timedelta(days=2))]
        )
        admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin)
        mail.outbox.clear()  # create_reservation (service) sends nothing itself
        response = self.client.post(f"/api/manage/bookings/{booking.id}/confirm/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        # Borrower has no language set -> institution default (German).
        self.assertIn("bestätigt", mail.outbox[0].subject.lower())

    def test_reservation_mail_shows_inclusive_selected_days(self):
        # Reserve 1–3 May (period stored as [01, 04)); the mail must show the
        # last *selected* day (03 May), not the exclusive day after (04 May),
        # and no midnight times for a day booking.
        response = self._reserve(self.user)
        self.assertEqual(response.status_code, 201)
        body = mail.outbox[0].body
        # Borrower has no language set -> German localised dates.
        self.assertIn("Fr., 01.05.2099", body)
        self.assertIn("So., 03.05.2099", body)
        self.assertNotIn("04.05.2099", body)
        self.assertNotIn("00:00", body)

    def test_hourly_mail_shows_times(self):
        from lending.notifications import send_reservation_email

        pt = ProductType.objects.create(name="Beamer")
        hourly = Product.objects.create(
            product_type=pt, title="Beamer", lending_type=Product.LendingType.HOURS
        )
        pool = ResourcePool.objects.create(
            name="AV", pool_id="AV", closed_weekdays=[], max_booking_months=0
        )
        open_pool(pool)
        res = Resource.objects.create(
            product=hourly, resource_pool=pool,
            inventory_number="AV-1", qr_code_id="QR-AV-1",
        )
        start = timezone.make_aware(timezone.datetime(2099, 5, 1, 9, 0))
        end = timezone.make_aware(timezone.datetime(2099, 5, 1, 12, 0))
        booking = create_reservation(self.user, [(res, start, end)], status="pending")
        mail.outbox.clear()
        send_reservation_email(booking)
        body = mail.outbox[0].body
        self.assertIn("09:00", body)
        self.assertIn("12:00", body)

    def test_confirmation_ics_is_all_day_for_day_booking(self):
        start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        booking = create_reservation(
            self.user, [(self.resources[0], start, start + timedelta(days=2))]
        )
        admin = User.objects.create_user(
            username="boss3", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin)
        mail.outbox.clear()
        self.client.post(f"/api/manage/bookings/{booking.id}/confirm/")
        ics = next(
            content
            for (name, content, _mime) in mail.outbox[0].attachments
            if name.endswith(".ics")
        )
        # All-day event spanning 1–2 May (exclusive DTEND = 3 May per RFC 5545).
        self.assertIn("DTSTART;VALUE=DATE:20990501", ics)
        self.assertIn("DTEND;VALUE=DATE:20990503", ics)

    def test_confirmation_ics_location_has_full_address(self):
        self.pool.address = (
            "Studierendenzentrum (StudZ)\nGebäude 53\nKolpingstraße 1a\n49074 Osnabrück"
        )
        self.pool.save(update_fields=["address"])
        start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        booking = create_reservation(
            self.user, [(self.resources[0], start, start + timedelta(days=2))]
        )
        admin = User.objects.create_user(
            username="boss2", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin)
        mail.outbox.clear()
        self.client.post(f"/api/manage/bookings/{booking.id}/confirm/")
        ics = next(
            content
            for (name, content, _mime) in mail.outbox[0].attachments
            if name.endswith(".ics")
        ).replace("\r\n ", "")  # unfold RFC 5545 continuation lines
        # LOCATION folds room + every address line into one navigable string.
        self.assertIn("Room 1.01", ics)
        self.assertIn("Kolpingstra", ics)
        self.assertIn("49074 Osnabr", ics)


class NotificationExtraTextTests(TestCase):
    """Configured per-mail notes + per-pool notes reach the other borrower mails."""

    def setUp(self):
        from catalog.models import NotificationSetting

        self.product, self.resources = _make_product_with_resources(2)
        self.pool = self.resources[0].resource_pool
        self.pool.email_note_en = "Only for subject XY students."
        self.pool.save(update_fields=["email_note_en"])
        self.user = User.objects.create_user(
            username="alice", email="alice@example.org"
        )
        setting = NotificationSetting.load()
        setting.rescheduled_note_en = "RESCHEDULE-NOTE"
        setting.cancellation_note_en = "CANCEL-NOTE"
        setting.overdue_pickup_note_en = "REMIND-NOTE"
        setting.overdue_return_note_en = "RETURN-NOTE"
        setting.defect_note_en = "DEFECT-NOTE"
        setting.save()
        self.start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        self.end = self.start + timedelta(days=2)
        self.booking = create_reservation(
            self.user,
            [(self.resources[0], self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        self.item = self.booking.items.first()

    def _block(self):
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

        return Block(period=DateTimeTZRange(self.start, self.end))

    def _assert_both(self, marker):
        body = mail.outbox[0].body
        self.assertIn(marker, body)
        self.assertIn("Only for subject XY students.", body)

    def test_defect_notice(self):
        from lending.notifications import send_defect_notice

        mail.outbox.clear()
        send_defect_notice(self.booking, [self.item])
        self._assert_both("DEFECT-NOTE")

    def test_rescheduled(self):
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
        from lending.notifications import send_booking_rescheduled

        new = DateTimeTZRange(self.start + timedelta(days=7), self.end + timedelta(days=7))
        mail.outbox.clear()
        send_booking_rescheduled(
            self.booking, [(self.item, self.item.period, new)], self._block()
        )
        self._assert_both("RESCHEDULE-NOTE")

    def test_cancelled_closure(self):
        from lending.notifications import send_booking_cancelled_closure

        mail.outbox.clear()
        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        self._assert_both("CANCEL-NOTE")

    def test_overdue_reminder(self):
        from lending.notifications import send_overdue_pickup_reminder

        mail.outbox.clear()
        send_overdue_pickup_reminder(self.booking, [self.item])
        self._assert_both("REMIND-NOTE")

    def test_overdue_return_reminder(self):
        from lending.notifications import send_overdue_return_reminder

        mail.outbox.clear()
        send_overdue_return_reminder(self.booking, [self.item])
        self._assert_both("RETURN-NOTE")
        self.assertNotIn("REMIND-NOTE", mail.outbox[0].body)


class MailConsistencyTests(TestCase):
    """Consistent mail content (#82): pickup details, localised dates, wording."""

    def setUp(self):
        self.product, self.resources = _make_product_with_resources(2)
        self.pool = self.resources[0].resource_pool
        self.pool.address = "Building A"
        self.pool.room = "Room 1.01"
        self.pool.opening_hours = {"mon": [["09:00", "17:00"]]}
        self.pool.directions = "<p>North entrance</p>"
        self.pool.phone = "0541-1234"
        self.pool.email = "lab@uni.example"
        self.pool.save()
        self.user = User.objects.create_user(
            username="alice", email="alice@example.org", language="de"
        )
        # 1–3 May 2099 (Fri–Sun); stored upper bound is the exclusive 4 May.
        self.start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        self.end = self.start + timedelta(days=3)
        self.booking = create_reservation(
            self.user,
            [(self.resources[0], self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        self.item = self.booking.items.first()

    def _english(self):
        self.user.language = "en"
        self.user.save(update_fields=["language"])

    def _block(self):
        return Block(period=DateTimeTZRange(self.start, self.end))

    def _body(self):
        self.assertEqual(len(mail.outbox), 1)
        return mail.outbox[0].body

    def _assert_frame(self, body, greeting="Hallo"):
        self.assertTrue(body.startswith(f"{greeting} "), body)
        self.assertIn("/bookings", body)
        self.assertIn("— Ausleihbar", body)

    # --- #82.1 pool details -------------------------------------------------

    def test_rescheduled_mail_has_full_pool_block(self):
        from lending.notifications import send_booking_rescheduled

        new = DateTimeTZRange(
            self.start + timedelta(days=7), self.end + timedelta(days=7)
        )
        mail.outbox.clear()
        send_booking_rescheduled(
            self.booking, [(self.item, self.item.period, new)], self._block()
        )
        body = self._body()
        self._assert_frame(body)
        for text in ("Building A", "Room 1.01", "Öffnungszeiten:", "Mo: 09:00–17:00",
                     "North entrance", "0541-1234", "lab@uni.example"):
            self.assertIn(text, body)
        self.assertIn("Fr., 08.05.2099", body)  # the new period, localised

    def test_overdue_reminder_has_full_pool_block(self):
        from lending.notifications import send_overdue_pickup_reminder

        mail.outbox.clear()
        send_overdue_pickup_reminder(self.booking, [self.item])
        body = self._body()
        self._assert_frame(body)
        for text in ("Building A", "Mo: 09:00–17:00", "North entrance", "0541-1234"):
            self.assertIn(text, body)

    def _assert_short_block(self, body):
        self._assert_frame(body)
        for text in ("Building A", "Room 1.01", "0541-1234", "lab@uni.example"):
            self.assertIn(text, body)
        # Address + contact only: no opening hours or directions.
        self.assertNotIn("Öffnungszeiten", body)
        self.assertNotIn("North entrance", body)
        self.assertIn("Verleihteam", body)
        self.assertNotIn("Verleih-Pool", body)

    def test_defect_notice_has_address_and_contact(self):
        from lending.notifications import send_defect_notice

        mail.outbox.clear()
        send_defect_notice(self.booking, [self.item])
        body = self._body()
        self._assert_short_block(body)
        self.assertIn("Gegenstand", body)
        self.assertIn("Gegenstand", mail.outbox[0].subject)

    def test_missing_product_notice_has_address_and_contact(self):
        from lending.notifications import send_missing_product_notice

        mail.outbox.clear()
        send_missing_product_notice(self.booking, [self.item])
        self._assert_short_block(self._body())

    def test_cancelled_closure_has_address_and_contact(self):
        from lending.notifications import send_booking_cancelled_closure

        mail.outbox.clear()
        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        body = self._body()
        self._assert_short_block(body)
        self.assertIn("Fr., 01.05.2099", body)  # closure date, localised

    # --- #82.2 confirmation intro + calendar --------------------------------

    def test_confirmation_refers_to_opening_hours_below_when_set(self):
        from lending.notifications import send_confirmation_email

        mail.outbox.clear()
        send_confirmation_email(self.booking)
        body = self._body()
        self._assert_frame(body)
        self.assertIn("unten genannten Öffnungszeiten", body)
        self.assertIn("Gegenstände", body)
        self.assertNotIn("Artikel", body)
        self.assertIn("Buchungsnummer", body)
        self.assertIn("Kalender", body)  # mentions the .ics attachment

    def test_confirmation_without_opening_hours_uses_generic_sentence(self):
        from lending.notifications import send_confirmation_email

        self.pool.opening_hours = {}
        self.pool.save(update_fields=["opening_hours"])
        self._english()
        mail.outbox.clear()
        send_confirmation_email(self.booking)
        body = self._body()
        self.assertNotIn("opening hours below", body)
        self.assertIn("during the pool's opening hours", body)
        self.assertIn("calendar", body)

    # --- #82.3 localised dates + weekday labels ------------------------------

    def test_german_dates_and_weekdays(self):
        from lending.notifications import send_reservation_email

        mail.outbox.clear()
        send_reservation_email(self.booking)
        body = self._body()
        self.assertIn("Fr., 01.05.2099 → So., 03.05.2099", body)
        self.assertIn("Mo: 09:00–17:00", body)
        self.assertNotIn("May", body)

    def test_english_dates_and_weekdays(self):
        from lending.notifications import send_reservation_email

        self._english()
        mail.outbox.clear()
        send_reservation_email(self.booking)
        body = self._body()
        self._assert_frame(body, greeting="Hi")
        self.assertIn("Fri 01 May 2099 → Sun 03 May 2099", body)
        self.assertIn("Mon: 09:00–17:00", body)
        self.assertIn("Booking number:", body)

    def test_hourly_dates_include_time_localised(self):
        from lending.notifications import _format_bounds

        start = timezone.make_aware(timezone.datetime(2099, 5, 1, 14, 0))
        end = timezone.make_aware(timezone.datetime(2099, 5, 1, 16, 30))
        with translation.override("de"):
            self.assertEqual(
                _format_bounds(start, end, Product.LendingType.HOURS),
                ("Fr., 01.05.2099, 14:00", "Fr., 01.05.2099, 16:30"),
            )
        with translation.override("en"):
            self.assertEqual(
                _format_bounds(start, end, Product.LendingType.HOURS),
                ("Fri 01 May 2099, 14:00", "Fri 01 May 2099, 16:30"),
            )

    def test_ics_is_translated(self):
        from lending.ics import build_ics

        with translation.override("de"):
            ics = build_ics(self.booking)
        self.assertIn("Abholung bei", ics)
        self.assertNotIn("pickup at", ics)
        with translation.override("en"):
            ics = build_ics(self.booking)
        self.assertIn("pickup at", ics)

    def test_confirmation_ics_follows_borrower_language(self):
        from lending.notifications import send_confirmation_email

        mail.outbox.clear()
        send_confirmation_email(self.booking)  # borrower language: de
        ics = next(c for (n, c, _m) in mail.outbox[0].attachments if n.endswith(".ics"))
        self.assertIn("Abholung bei", ics)

    def test_ics_folds_long_lines_utf8_aware(self):
        from lending.ics import build_ics

        self.pool.name = "Medienausleihe Universitätsbibliothek Schloßgebäude Großraumbüro Süd"
        self.pool.address = "Größere Straße 1\nÄußerer Ring, Gebäude 53"
        self.pool.save(update_fields=["name", "address"])
        with translation.override("de"):
            ics = build_ics(self.booking)
        physical = ics.split("\r\n")
        self.assertTrue(any(line.startswith(" ") for line in physical))  # folded
        for line in physical:
            self.assertLessEqual(len(line.encode("utf-8")), 75, line)
        unfolded = ics.replace("\r\n ", "")
        self.assertIn(f"Abholung bei {self.pool.name}", unfolded)
        self.assertIn("Äußerer Ring\\, Gebäude 53", unfolded)

    def test_closure_dates_single_day_and_range(self):
        from lending.notifications import send_booking_cancelled_closure

        mail.outbox.clear()
        one_day = Block(period=DateTimeTZRange(self.start, self.start + timedelta(days=1)))
        send_booking_cancelled_closure(self.booking, [self.item], one_day)
        self.assertIn("Schließung am Fr., 01.05.2099 musste", mail.outbox[0].body)

        mail.outbox.clear()
        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        self.assertIn(
            "Schließung vom Fr., 01.05.2099 bis So., 03.05.2099 musste",
            mail.outbox[0].body,
        )

        self._english()
        mail.outbox.clear()
        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        self.assertIn(
            "closure from Fri 01 May 2099 to Sun 03 May 2099 your booking",
            mail.outbox[0].body,
        )

    def test_booking_terminology(self):
        """Confirmed bookings are "Buchung"/"booking" in subjects and texts;
        "Reservierung" stays only for the received (not yet confirmed) mail."""
        from lending.notifications import (
            send_booking_rescheduled,
            send_confirmation_email,
            send_overdue_pickup_reminder,
            send_overdue_return_reminder,
        )

        new = DateTimeTZRange(
            self.start + timedelta(days=7), self.end + timedelta(days=7)
        )
        mail.outbox.clear()
        send_confirmation_email(self.booking)
        send_booking_rescheduled(
            self.booking, [(self.item, self.item.period, new)], self._block()
        )
        send_overdue_pickup_reminder(self.booking, [self.item])
        send_overdue_return_reminder(self.booking, [self.item])
        for msg in mail.outbox:
            self.assertIn("Ausleihbar-Buchung", msg.subject)
            self.assertIn("deine Buchung", msg.body)
            self.assertNotIn("Reservierung", msg.subject + msg.body)

        self._english()
        mail.outbox.clear()
        send_confirmation_email(self.booking)
        msg = mail.outbox[0]
        self.assertIn("Ausleihbar booking", msg.subject)
        self.assertIn("your booking", msg.body)
        self.assertNotIn("reservation", msg.subject + msg.body)

    # --- #82.4 wording ----------------------------------------------------

    def test_received_mail_wording(self):
        from lending.notifications import send_reservation_email

        mail.outbox.clear()
        send_reservation_email(self.booking)
        body = self._body()
        self._assert_frame(body)
        self.assertIn("Buchungsnummer:", body)
        self.assertIn("Verleihteam", body)
        self.assertNotIn("Verleih-Team", body)
        self.assertNotIn("Reservierungsnummer", body)

    def test_english_defect_notice_says_item(self):
        from lending.notifications import send_defect_notice

        self._english()
        mail.outbox.clear()
        send_defect_notice(self.booking, [self.item])
        msg = mail.outbox[0]
        self.assertIn("item", msg.subject)
        self.assertNotIn("device", msg.subject + msg.body)
        self.assertIn("lending team", msg.body)

    @override_settings(MODELTRANSLATION_DEFAULT_LANGUAGE="en")
    def test_cancellation_notice_uses_default_language(self):
        from lending.notifications import send_cancellation_notice

        mail.outbox.clear()
        self.assertEqual(send_cancellation_notice(self.booking), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["lab@uni.example"])
        self.assertIn("are free again", msg.body)

    def test_cancellation_notice_german_wording(self):
        from lending.notifications import send_cancellation_notice

        mail.outbox.clear()
        send_cancellation_notice(self.booking)
        body = mail.outbox[0].body
        self.assertIn("Gegenstände", body)
        self.assertNotIn("Artikel", body)


class BookingHorizonTests(APITestCase):
    """A pool's max_booking_months caps how far ahead bookings are possible."""

    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.product_type = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(
            product_type=self.product_type, title="GoPro"
        )
        # Horizon of 1 month, open every day, no lead time.
        self.pool = ResourcePool.objects.create(
            name="DigiLab", pool_id="DigiLab", closed_weekdays=[],
            max_booking_months=1,
        )
        open_pool(self.pool)
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-1",
        )

    def test_within_horizon_is_available(self):
        start = timezone.now() + timedelta(days=10)
        result = availability(self.product, start, start + timedelta(days=1))
        self.assertEqual(result["available"], 1)

    def test_beyond_horizon_is_unavailable(self):
        start = timezone.now() + timedelta(days=80)  # > 1 month ahead
        result = availability(self.product, start, start + timedelta(days=1))
        self.assertEqual(result["available"], 0)

    def test_cart_rejects_booking_beyond_horizon(self):
        self.client.force_login(self.borrower)
        start = (timezone.now() + timedelta(days=80)).date().isoformat()
        end = (timezone.now() + timedelta(days=81)).date().isoformat()
        res = self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "start": start, "end": end},
            format="json",
        )
        self.assertEqual(res.status_code, 409)

    def test_calendar_marks_beyond_horizon_days_closed(self):
        from .services import availability_per_day

        far = (timezone.now() + timedelta(days=80)).date()
        days = availability_per_day(self.product, far, far + timedelta(days=1))
        self.assertTrue(days[0]["closed"])


class BlockManagementTests(APITestCase):
    """Admins manage all block days; lenders only their own pools'."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.other_pool = ResourcePool.objects.create(name="Other", pool_id="OTHER")
        make_lender(self.lender, self.pool)

    def test_admin_creates_and_lists_all_blocks(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/blocks/",
            {"start_date": "2026-08-01", "end_date": "2026-08-14",
             "reason": "Betriebsferien"},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["scope"], "system")
        listing = self.client.get("/api/manage/blocks/")
        self.assertEqual(listing.json()["count"], 1)

    def test_list_filters_upcoming_and_past(self):
        """#136: ``?when=upcoming`` (soonest first) / ``?when=past`` (latest first)."""
        today = timezone.localdate()

        def block(first, last, reason):
            start = timezone.make_aware(timezone.datetime.combine(first, timezone.datetime.min.time()))
            end = timezone.make_aware(
                timezone.datetime.combine(last + timedelta(days=1), timezone.datetime.min.time())
            )
            return Block.objects.create(period=DateTimeTZRange(start, end), reason=reason)

        block(today - timedelta(days=20), today - timedelta(days=19), "old")
        block(today - timedelta(days=3), today - timedelta(days=1), "yesterday")
        block(today - timedelta(days=1), today, "running")
        block(today + timedelta(days=5), today + timedelta(days=5), "soon")
        block(today + timedelta(days=30), today + timedelta(days=31), "later")
        self.client.force_login(self.admin)

        def reasons(query):
            return [b["reason"] for b in self.client.get(f"/api/manage/blocks/{query}").json()["results"]]

        self.assertEqual(reasons("?when=upcoming"), ["running", "soon", "later"])
        self.assertEqual(reasons("?when=past"), ["yesterday", "old"])
        self.assertEqual(len(reasons("")), 5)  # unfiltered: unchanged

    def test_block_dates_are_local_days(self):
        """#137: a one-day block reads as that local day, not the UTC day before."""
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/blocks/", {"start_date": "2026-10-31", "reason": "R"}, format="json"
        )
        self.assertEqual(created.status_code, 201)
        row = self.client.get("/api/manage/blocks/").json()["results"][0]
        self.assertEqual((row["start_date"], row["end_date"]), ("2026-10-31", "2026-10-31"))

    def test_lender_cannot_create_system_block(self):
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/blocks/", {"start_date": "2026-08-01"}, format="json"
        )
        self.assertEqual(res.status_code, 403)

    def test_lender_blocks_only_own_pool(self):
        self.client.force_login(self.lender)
        ok = self.client.post(
            "/api/manage/blocks/",
            {"start_date": "2026-08-01", "resource_pool": self.pool.id},
            format="json",
        )
        self.assertEqual(ok.status_code, 201)
        forbidden = self.client.post(
            "/api/manage/blocks/",
            {"start_date": "2026-08-01", "resource_pool": self.other_pool.id},
            format="json",
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_lender_list_scoped_to_own_pools(self):
        Block.objects.create(
            period=DateTimeTZRange(
                timezone.make_aware(timezone.datetime(2026, 8, 1)),
                timezone.make_aware(timezone.datetime(2026, 8, 2)),
            ),
            resource_pool=self.other_pool,
        )
        self.client.force_login(self.lender)
        self.assertEqual(self.client.get("/api/manage/blocks/").json()["count"], 0)

    def test_admin_deletes_block(self):
        block = Block.objects.create(
            period=DateTimeTZRange(
                timezone.make_aware(timezone.datetime(2026, 8, 1)),
                timezone.make_aware(timezone.datetime(2026, 8, 2)),
            ),
        )
        self.client.force_login(self.admin)
        res = self.client.delete(f"/api/manage/blocks/{block.id}/")
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Block.objects.filter(pk=block.id).exists())


class HolidaySettingTests(APITestCase):
    """Setting the region loads holidays across the booking horizon."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        ResourcePool.objects.create(
            name="DigiLab", pool_id="DigiLab", max_booking_months=24
        )

    def test_put_setting_loads_holidays(self):
        self.client.force_login(self.admin)
        res = self.client.put(
            "/api/manage/holiday-setting/",
            {"country": "DE", "subdivision": "NI"},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertGreater(res.json()["loaded"], 0)
        # Holidays became system-wide blocks.
        self.assertTrue(
            Block.objects.filter(reason__startswith="Holiday:").exists()
        )

    def test_requires_admin(self):
        borrower = User.objects.create_user(username="bob")
        self.client.force_login(borrower)
        self.assertEqual(
            self.client.get("/api/manage/holiday-setting/").status_code, 403
        )


class ProductStatsTests(APITestCase):
    """Per-product lending statistics for lenders (own pools) and admins."""

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        self.create_reservation = create_reservation
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")

        self.pt = ProductType.objects.create(name="Camera")
        self.pool_a = ResourcePool.objects.create(
            name="A", pool_id="A", closed_weekdays=[], max_booking_months=0
        )
        self.pool_b = ResourcePool.objects.create(
            name="B", pool_id="B", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.lender, self.pool_a)

        self.popular = Product.objects.create(product_type=self.pt, title="Popular")
        self.rare = Product.objects.create(product_type=self.pt, title="Rare")
        self.res_a = [
            Resource.objects.create(
                product=self.popular, resource_pool=self.pool_a,
                inventory_number=f"A-{i}", qr_code_id=f"QRA-{i}",
            )
            for i in range(3)
        ]
        self.res_b = Resource.objects.create(
            product=self.popular, resource_pool=self.pool_b,
            inventory_number="B-1", qr_code_id="QRB-1",
        )
        self.res_rare = Resource.objects.create(
            product=self.rare, resource_pool=self.pool_a,
            inventory_number="A-rare", qr_code_id="QRA-rare",
        )
        self.now = timezone.now()
        self.day = timedelta(days=1)

    def _book(self, resource, days_ago):
        start = self.now - self.day * days_ago
        self.create_reservation(
            self.borrower, [(resource, start, start + self.day)],
            status=Booking.Status.CONFIRMED,
        )

    def test_admin_sees_all_pools_ranked(self):
        # Popular: 3 bookings (pool A) + 1 (pool B); Rare: 1.
        self._book(self.res_a[0], 1)
        self._book(self.res_a[1], 2)
        self._book(self.res_a[2], 3)
        self._book(self.res_b, 4)
        self._book(self.res_rare, 5)

        self.client.force_login(self.admin)
        res = self.client.get("/api/manage/stats/products/")
        self.assertEqual(res.status_code, 200)
        products = res.json()["products"]
        self.assertEqual(products[0]["title"], "Popular")
        self.assertEqual(products[0]["bookings"], 4)
        self.assertEqual(products[1]["title"], "Rare")
        self.assertEqual(products[1]["bookings"], 1)
        # Admin can filter by pool.
        scoped = self.client.get(
            "/api/manage/stats/products/", {"pool": self.pool_b.id}
        ).json()["products"]
        self.assertEqual(scoped[0]["bookings"], 1)  # only pool B's booking

    def test_lender_limited_to_own_pool(self):
        self._book(self.res_a[0], 1)  # pool A (lender's)
        self._book(self.res_b, 2)  # pool B (not lender's)
        self.client.force_login(self.lender)
        body = self.client.get("/api/manage/stats/products/").json()
        popular = next(p for p in body["products"] if p["title"] == "Popular")
        self.assertEqual(popular["bookings"], 1)  # pool B excluded
        self.assertEqual([p["name"] for p in body["pools"]], ["A"])

    def test_requires_lender_or_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/stats/products/").status_code, 403
        )

    def test_trend_compares_previous_window(self):
        # Window = last 10 days; previous = the 10 days before that.
        from datetime import timedelta

        from django.utils import timezone

        now = timezone.now()
        # current: 1 booking 2 days ago; previous: 2 bookings ~12-13 days ago.
        for resource, offset in [
            (self.res_a[0], -2),
            (self.res_a[1], -12),
            (self.res_a[2], -13),
        ]:
            start = now + timedelta(days=offset)
            self.create_reservation(
                self.borrower, [(resource, start, start + timedelta(days=1))],
                status=Booking.Status.RETURNED,
            )
        self.client.force_login(self.admin)
        to = timezone.localdate().isoformat()
        frm = (timezone.localdate() - timedelta(days=9)).isoformat()
        body = self.client.get(
            "/api/manage/stats/products/", {"from": frm, "to": to}
        ).json()
        popular = next(p for p in body["products"] if p["title"] == "Popular")
        self.assertEqual(popular["bookings"], 1)
        self.assertEqual(popular["prev_bookings"], 2)
        self.assertEqual(popular["trend"], -1)


class ProductTimeseriesTests(APITestCase):
    """Per-product usage-over-time series, bucketed by day/week/month."""

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        self.create_reservation = create_reservation
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="GoPro")
        self.pool = ResourcePool.objects.create(
            name="A", pool_id="A", closed_weekdays=[], max_booking_months=0
        )
        self.resources = [
            Resource.objects.create(
                product=self.product, resource_pool=self.pool,
                inventory_number=f"A-{i}", qr_code_id=f"QRA-{i}",
            )
            for i in range(5)
        ]
        self.now = timezone.now()
        self.day = timedelta(days=1)

    def test_seeds_never_borrowed_products_in_stats(self):
        # No bookings at all -> product still appears with zero counts.
        self.client.force_login(self.admin)
        products = self.client.get("/api/manage/stats/products/").json()["products"]
        gopro = next(p for p in products if p["title"] == "GoPro")
        self.assertEqual(gopro["bookings"], 0)

    def test_weekly_series_counts_by_pickup(self):
        from datetime import timedelta

        from django.utils import timezone

        # Two bookings ~3 days ago, one ~10 days ago.
        for resource, days_ago in [
            (self.resources[0], 3),
            (self.resources[1], 3),
            (self.resources[2], 10),
        ]:
            start = timezone.now() - timedelta(days=days_ago)
            self.create_reservation(
                self.borrower, [(resource, start, start + timedelta(days=1))],
                status=Booking.Status.RETURNED,
            )
        self.client.force_login(self.admin)
        res = self.client.get(
            f"/api/manage/stats/products/{self.product.id}/timeseries/",
            {"bucket": "week"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["bucket"], "week")
        total = sum(point["bookings"] for point in body["series"])
        self.assertEqual(total, 3)
        # Continuous, zero-filled series (90-day default ≈ 13–14 weekly buckets).
        self.assertGreaterEqual(len(body["series"]), 12)

    def test_bad_bucket_rejected(self):
        self.client.force_login(self.admin)
        res = self.client.get(
            f"/api/manage/stats/products/{self.product.id}/timeseries/",
            {"bucket": "fortnight"},
        )
        self.assertEqual(res.status_code, 400)

    def test_requires_lender_or_admin(self):
        self.client.force_login(self.borrower)
        res = self.client.get(
            f"/api/manage/stats/products/{self.product.id}/timeseries/"
        )
        self.assertEqual(res.status_code, 403)


class DefectHandlingTests(APITestCase):
    """Marking a resource defective rebooks or notifies (concept §3.6)."""

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone


        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(
            username="alice", email="alice@uni.test"
        )
        self.pool = ResourcePool.objects.create(
            name="A", pool_id="A", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.lender, self.pool)
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="Cam")
        self.r1 = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="A-1", qr_code_id="QR-A-1",
        )
        self.r2 = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="A-2", qr_code_id="QR-A-2",
        )
        self.start = timezone.now() + timedelta(days=2)
        self.end = self.start + timedelta(days=1)

    def _defect(self, resource):
        self.client.force_login(self.lender)
        return self.client.post(
            f"/api/manage/resources/{resource.id}/defective/",
            {"note": "broken lens"},
            format="json",
        )

    def test_future_booking_is_rebooked_to_free_unit(self):
        booking = create_reservation(
            self.borrower, [(self.r1, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        res = self._defect(self.r1)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["rebooked"], 1)
        self.assertEqual(res.json()["unfulfilled"], 0)
        item = booking.items.get()
        self.assertEqual(item.resource_id, self.r2.id)  # moved to the free unit
        self.assertEqual(len(mail.outbox), 0)  # nothing to notify

    def test_borrower_notified_when_no_replacement(self):
        # Both units booked for the same window -> no free replacement for r1.
        create_reservation(
            self.borrower, [(self.r1, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        create_reservation(
            self.borrower, [(self.r2, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        mail.outbox.clear()
        res = self._defect(self.r1)
        self.assertEqual(res.json()["rebooked"], 0)
        self.assertEqual(res.json()["unfulfilled"], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("alice@uni.test", mail.outbox[0].to)

    def test_past_bookings_are_left_alone(self):
        from datetime import timedelta

        from django.utils import timezone

        past_start = timezone.now() - timedelta(days=5)
        booking = create_reservation(
            self.borrower, [(self.r1, past_start, past_start + timedelta(days=1))],
            status=Booking.Status.RETURNED,
        )
        res = self._defect(self.r1)
        self.assertEqual(res.json()["rebooked"], 0)
        booking.items.get().refresh_from_db()
        self.assertEqual(booking.items.get().resource_id, self.r1.id)  # untouched

    def test_review_command_emails_lender(self):
        from datetime import timedelta

        from django.core.management import call_command
        from django.utils import timezone

        self.lender.email = "len@uni.test"
        self.lender.save()
        # Make r1 defective with an old defect record.
        from lending.services import mark_resource_defective

        mark_resource_defective(self.r1, "broken")
        defect = self.r1.defects.get(resolved_at__isnull=True)
        defect.created_at = timezone.now() - timedelta(days=30)
        defect.save(update_fields=["created_at"])
        mail.outbox.clear()
        call_command("review_defects", "--days", "14")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("len@uni.test", mail.outbox[0].to)

    def test_defect_review_email_is_german_by_default(self):
        from django.utils import timezone

        from lending.notifications import send_defect_review

        self.assertFalse(hasattr(self.pool, "email_language"))  # #83
        mail.outbox.clear()
        since = timezone.now().date()
        send_defect_review("len@uni.test", self.pool, [(self.r1, since)])
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("überprüft werden", msg.subject)
        self.assertIn("außer Betrieb", msg.body)
        self.assertIn("kein Hinweis", msg.body)
        self.assertIn("diese Gegenstände", msg.body)
        self.assertIn("— Ausleihbar", msg.body)

    @override_settings(MODELTRANSLATION_DEFAULT_LANGUAGE="en")
    def test_defect_review_email_follows_default_language(self):
        from django.utils import timezone

        from lending.notifications import send_defect_review

        mail.outbox.clear()
        since = timezone.now().date()
        send_defect_review("len@uni.test", self.pool, [(self.r1, since)])
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("need review", msg.subject)
        self.assertIn("return them to service", msg.body)
        self.assertIn("no note", msg.body)
        self.assertIn("these items", msg.body)


class DefectStatsTests(APITestCase):
    """Defect statistics, scoped to the requester's pools."""

    def setUp(self):
        from django.utils import timezone

        from catalog.models import ResourceDefect

        self.ResourceDefect = ResourceDefect
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")
        self.pool_a = ResourcePool.objects.create(name="A", pool_id="A")
        self.pool_b = ResourcePool.objects.create(name="B", pool_id="B")
        make_lender(self.lender, self.pool_a)
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="Cam")

        # The defect-tracking signal opens a record when status=defective; plus
        # one past (resolved) record -> 2 incidents on A-1.
        self.ra = Resource.objects.create(
            product=self.product, resource_pool=self.pool_a, status="defective",
            inventory_number="A-1", qr_code_id="QR-A-1",
        )
        ResourceDefect.objects.create(
            resource=self.ra, note="y", resolved_at=timezone.now()
        )
        self.rb = Resource.objects.create(
            product=self.product, resource_pool=self.pool_b,
            inventory_number="B-1", qr_code_id="QR-B-1",
        )
        ResourceDefect.objects.create(
            resource=self.rb, note="z", resolved_at=timezone.now()
        )

    def test_admin_sees_all_pools(self):
        self.client.force_login(self.admin)
        body = self.client.get("/api/manage/stats/defects/").json()
        self.assertEqual(body["currently_defective"], 1)
        self.assertEqual(body["ever_defective"], 2)  # A-1 and B-1
        self.assertEqual(body["incidents"], 3)  # 2 on A-1 + 1 on B-1
        self.assertEqual(body["products"][0]["incidents"], 3)

    def test_lender_scoped_to_own_pool(self):
        self.client.force_login(self.lender)
        body = self.client.get("/api/manage/stats/defects/").json()
        self.assertEqual(body["incidents"], 2)  # only pool A
        self.assertEqual(body["ever_defective"], 1)

    def test_requires_lender_or_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/stats/defects/").status_code, 403
        )


class SetBookingTests(APITestCase):
    """Borrower set availability/booking: same-pool, scarcest, mixed units."""

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from catalog.models import ProductSet

        self.ProductSet = ProductSet
        self.borrower = User.objects.create_user(username="alice")
        pt_room = ProductType.objects.create(name="Room")
        pt_mic = ProductType.objects.create(name="Mic")
        # One pool that holds both products.
        self.pool = ResourcePool.objects.create(
            name="Studio", pool_id="STU", closed_weekdays=[], max_booking_months=0
        )
        open_pool(self.pool)
        self.other_pool = ResourcePool.objects.create(
            name="Other", pool_id="OTH", closed_weekdays=[], max_booking_months=0
        )
        open_pool(self.other_pool)
        # Hourly product (1 unit) — the scarce one.
        self.room = Product.objects.create(
            product_type=pt_room, title="Studio Room",
            lending_type="hours", max_duration=4,
        )
        Resource.objects.create(
            product=self.room, resource_pool=self.pool,
            inventory_number="STU-room-1", qr_code_id="QR-room-1",
        )
        # Daily product (2 units).
        self.mic = Product.objects.create(
            product_type=pt_mic, title="Mic", lending_type="days", max_duration=7,
        )
        for i in range(2):
            Resource.objects.create(
                product=self.mic, resource_pool=self.pool,
                inventory_number=f"STU-mic-{i}", qr_code_id=f"QR-mic-{i}",
            )
        self.set = ProductSet.objects.create(
            name="Podcast kit", resource_pool=self.pool
        )
        self.set.products.add(self.room, self.mic)

        self.start = timezone.now() + timedelta(days=2)
        self.start = self.start.replace(hour=10, minute=0, second=0, microsecond=0)
        self.end = self.start + timedelta(hours=2)

    def test_set_detail_exposes_products_pools_and_durations(self):
        res = self.client.get(f"/api/sets/{self.set.id}/")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["items"]), 2)
        self.assertEqual(body["lending_type"], "hours")  # mixed -> hourly drives
        self.assertEqual(body["max_duration"], 4)  # min(7*24, 4)
        self.assertEqual(body["pool"]["name"], "Studio")

    def test_availability_follows_scarcest_product(self):
        self.client.force_login(self.borrower)
        url = f"/api/sets/{self.set.id}/availability/"
        params = {"start": self.start.isoformat(), "end": self.end.isoformat()}
        body = self.client.get(url, params).json()
        self.assertEqual(body["available"], 1)  # room has only 1 unit
        # Occupy the room for that window -> set unavailable, room is scarcest.
        create_reservation(
            self.borrower,
            [(self.room.resources.get(), self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        body = self.client.get(url, params).json()
        self.assertEqual(body["available"], 0)
        self.assertEqual(body["scarcest"], "Studio Room")

    def test_set_without_pool_is_not_bookable(self):
        self.set.resource_pool = None
        self.set.save()
        self.client.force_login(self.borrower)
        res = self.client.get(
            f"/api/sets/{self.set.id}/availability/",
            {"start": self.start.isoformat(), "end": self.end.isoformat()},
        )
        self.assertEqual(res.status_code, 404)

    def test_add_set_to_cart_books_all_with_daily_rounding(self):
        self.client.force_login(self.borrower)
        res = self.client.post(
            "/api/cart/sets/",
            {"set": self.set.id,
             "start": self.start.isoformat(), "end": self.end.isoformat()},
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        cart = Booking.objects.get(borrower=self.borrower, status=Booking.Status.CART)
        items = {i.resource.product.title: i for i in cart.items.all()}
        self.assertEqual(set(items), {"Studio Room", "Mic"})
        # Hourly product keeps the exact 2-hour window.
        room_item = items["Studio Room"]
        self.assertEqual(
            (room_item.period.upper - room_item.period.lower).total_seconds(), 7200
        )
        # Daily product is rounded up to a whole day (24h).
        mic_item = items["Mic"]
        self.assertEqual(
            (mic_item.period.upper - mic_item.period.lower).total_seconds(), 86400
        )

    def test_product_detail_lists_its_sets(self):
        res = self.client.get(f"/api/products/{self.mic.id}/")
        self.assertEqual([s["name"] for s in res.json()["sets"]], ["Podcast kit"])

    def test_section_detail_exposes_assigned_sets(self):
        from catalog.models import Section

        section = Section.objects.create(title="Media")
        section.sets.add(self.set)
        body = self.client.get(f"/api/sections/{section.id}/").json()
        self.assertEqual([s["name"] for s in body["sets"]], ["Podcast kit"])
        self.assertEqual(body["sets"][0]["item_count"], 2)

    def test_per_day_calendar_is_min_over_products(self):
        from datetime import timedelta

        from django.utils import timezone

        from lending.services import set_availability_per_day

        start = (timezone.now() + timedelta(days=5)).date()
        days = set_availability_per_day(self.set, start, start + timedelta(days=2))
        # Room has 1 unit, Mic has 2 -> the set is capped at 1 per day.
        self.assertTrue(days and all(d["available"] == 1 for d in days))

    # --- Quantities per product (#93) ---------------------------------------

    def _set_quantity(self, product, quantity, product_set=None):
        from catalog.models import ProductSetItem

        ProductSetItem.objects.filter(
            product_set=product_set or self.set, product=product
        ).update(quantity=quantity)

    def _mic_set(self, quantity):
        from catalog.models import ProductSetItem

        mic_set = self.ProductSet.objects.create(
            name=f"Mics x{quantity}", resource_pool=self.pool
        )
        ProductSetItem.objects.create(
            product_set=mic_set, product=self.mic, quantity=quantity
        )
        return mic_set

    def test_availability_divides_by_quantity(self):
        from lending.services import set_availability

        self._set_quantity(self.mic, 2)
        result = set_availability(self.set, self.start, self.end)
        self.assertEqual(result["available"], 1)
        mic_row = next(r for r in result["products"] if r["title"] == "Mic")
        self.assertEqual(
            (mic_row["quantity"], mic_row["total"], mic_row["available"]), (2, 1, 1)
        )
        # One mic taken -> only one left, the set needs two.
        from lending.services import _set_product_period

        create_reservation(
            self.borrower,
            [(self.mic.resources.first(),
              *_set_product_period(self.mic, self.start, self.end))],
            status=Booking.Status.CONFIRMED,
        )
        result = set_availability(self.set, self.start, self.end)
        self.assertEqual(result["available"], 0)
        self.assertEqual(result["scarcest"], "Mic")

    def test_per_day_and_hourly_divide_by_quantity(self):
        from lending.services import set_availability_per_day, set_availability_per_hour

        start = (timezone.now() + timedelta(days=5)).date()
        days = set_availability_per_day(self._mic_set(2), start, start + timedelta(days=2))
        self.assertTrue(days and all((d["available"], d["total"]) == (1, 1) for d in days))
        days = set_availability_per_day(self._mic_set(3), start, start + timedelta(days=2))
        self.assertTrue(days and all((d["available"], d["total"]) == (0, 0) for d in days))

        # Hourly grid: the daily mic (2 units, quantity 2) floors the room at 1;
        # quantity 3 floors it at 0.
        self.pool.opening_hours = {
            k: [["09:00", "17:00"]]
            for k in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        }
        self.pool.save()
        self._set_quantity(self.mic, 2)
        slots = set_availability_per_hour(self.set, start)
        self.assertTrue(slots and all(s["available"] == 1 for s in slots))
        self._set_quantity(self.mic, 3)
        slots = set_availability_per_hour(self.set, start)
        self.assertTrue(slots and all(s["available"] == 0 for s in slots))

    def test_hourly_utilization_divides_by_quantity(self):
        from lending.services import (
            hourly_utilization_per_day,
            set_hourly_utilization_per_day,
        )

        self.pool.opening_hours = {
            k: [["09:00", "17:00"]]
            for k in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        }
        self.pool.save()
        Resource.objects.create(
            product=self.room, resource_pool=self.pool,
            inventory_number="STU-room-2", qr_code_id="QR-room-2",
        )
        day = (timezone.now() + timedelta(days=5)).date()
        day_start = timezone.make_aware(datetime.combine(day, time(9)))
        # One of two rooms booked 09–13 of an 8-hour day.
        create_reservation(
            self.borrower,
            [(self.room.resources.first(), day_start, day_start + timedelta(hours=4))],
            status=Booking.Status.CONFIRMED,
        )
        span = (day, day + timedelta(days=1))
        self.assertEqual(
            hourly_utilization_per_day(self.room, *span, {self.pool.id})[0]["booked_pct"], 25
        )
        # In pairs: 4 of 8 slots have no free pair.
        self.assertEqual(
            hourly_utilization_per_day(
                self.room, *span, {self.pool.id}, quantity=2
            )[0]["booked_pct"],
            50,
        )
        # Fewer units than needed: fully booked.
        self.assertEqual(
            hourly_utilization_per_day(
                self.room, *span, {self.pool.id}, quantity=3
            )[0]["booked_pct"],
            100,
        )
        self._set_quantity(self.room, 2)
        self._set_quantity(self.mic, 1)
        self.assertEqual(
            set_hourly_utilization_per_day(self.set, *span)[0]["booked_pct"], 50
        )

    def test_empty_set_error_is_translated(self):
        from lending.services import add_set_to_cart

        empty = self.ProductSet.objects.create(name="Empty", resource_pool=self.pool)
        with translation.override("de"), self.assertRaises(ValueError) as ctx:
            add_set_to_cart(self.borrower, empty, self.start, self.end)
        self.assertEqual(str(ctx.exception), "Dieses Set ist leer.")

    def test_add_set_to_cart_allocates_distinct_units_per_quantity(self):
        self._set_quantity(self.mic, 2)
        self.client.force_login(self.borrower)
        res = self.client.post(
            "/api/cart/sets/",
            {"set": self.set.id,
             "start": self.start.isoformat(), "end": self.end.isoformat()},
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.json())
        cart = Booking.objects.get(borrower=self.borrower, status=Booking.Status.CART)
        mics = [i.resource_id for i in cart.items.all() if i.resource.product_id == self.mic.id]
        self.assertEqual(len(mics), 2)
        self.assertEqual(len(set(mics)), 2)
        self.assertEqual(cart.items.count(), 3)

    def test_add_set_to_cart_is_all_or_nothing_with_quantity(self):
        from lending.services import add_set_to_cart

        self._set_quantity(self.mic, 3)
        with translation.override("de"):
            with self.assertRaises(ValueError) as ctx:
                add_set_to_cart(self.borrower, self.set, self.start, self.end)
        self.assertEqual(str(ctx.exception), "„Mic“: nur 2 von 3 verfügbar.")
        self.assertFalse(BookingItem.objects.filter(booking__borrower=self.borrower).exists())
        with translation.override("en"):
            with self.assertRaises(ValueError) as ctx:
                add_set_to_cart(self.borrower, self.set, self.start, self.end)
        self.assertEqual(str(ctx.exception), "“Mic”: only 2 of 3 available.")


class WalkinLendingTests(APITestCase):
    """Lender walk-in lending (concept §6.4): bypasses lead time, picks borrower."""

    def setUp(self):
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(
            username="alice", first_name="Alice", last_name="Borrow"
        )
        self.outsider = User.objects.create_user(username="bob")
        # A pool with a long lead time so self-service "now" bookings are blocked.
        self.pool = ResourcePool.objects.create(
            name="DeskPool", pool_id="DESK", closed_weekdays=[],
            max_booking_months=0, lead_time_hours=48,
        )
        make_lender(self.lender, self.pool)
        self.other_pool = ResourcePool.objects.create(
            name="OtherPool", pool_id="OTH", closed_weekdays=[], max_booking_months=0
        )
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(
            product_type=pt, title="GoPro", lending_type="days"
        )
        self.resource = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DESK-001", qr_code_id="QR-1",
        )
        self.start = timezone.now()
        self.end = self.start + timedelta(days=1)

    def _payload(self, **overrides):
        data = {
            "borrower": self.borrower.id,
            "pool": self.pool.id,
            "hand_out": True,
            "items": [
                {
                    "product": self.product.id,
                    "start": self.start.isoformat(),
                    "end": self.end.isoformat(),
                }
            ],
        }
        data.update(overrides)
        return data

    def test_borrower_cannot_create_walkin(self):
        self.client.force_login(self.borrower)
        res = self.client.post("/api/manage/walkin/", self._payload(), format="json")
        self.assertEqual(res.status_code, 403)

    def test_walkin_hands_out_immediately_bypassing_lead_time(self):
        self.client.force_login(self.lender)
        res = self.client.post("/api/manage/walkin/", self._payload(), format="json")
        self.assertEqual(res.status_code, 201, res.content)
        booking = Booking.objects.get(borrower=self.borrower)
        self.assertEqual(booking.status, Booking.Status.HANDED_OUT)
        item = booking.items.get()
        self.assertEqual(item.resource, self.resource)
        self.assertIsNotNone(item.handed_out_at)

    def test_walkin_stores_note(self):
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/",
            self._payload(note="  Grund: Seminar  "),
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        booking = Booking.objects.get(borrower=self.borrower)
        self.assertEqual(booking.note, "Grund: Seminar")

    def test_walkin_reserve_only_is_confirmed(self):
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/", self._payload(hand_out=False), format="json"
        )
        self.assertEqual(res.status_code, 201)
        booking = Booking.objects.get(borrower=self.borrower)
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertIsNone(booking.items.get().handed_out_at)

    def test_walkin_returns_201_when_mail_dispatch_raises(self):
        # I1: same rationale as the confirm endpoint — a mail failure must
        # not turn an otherwise successful walk-in lending into a 500.
        from unittest.mock import patch

        self.client.force_login(self.lender)
        with patch(
            "lending.views.dispatch_confirmation_mails",
            side_effect=RuntimeError("smtp down"),
        ):
            res = self.client.post(
                "/api/manage/walkin/", self._payload(hand_out=False), format="json"
            )
        self.assertEqual(res.status_code, 201, res.content)
        booking = Booking.objects.get(borrower=self.borrower)
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertIsNone(booking.confirmation_mailed_at)

    def test_walkin_rejects_pool_not_managed(self):
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/", self._payload(pool=self.other_pool.id), format="json"
        )
        self.assertEqual(res.status_code, 403)

    def test_walkin_rejects_unavailable_product(self):
        create_reservation(
            self.borrower,
            [(self.resource, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        self.client.force_login(self.lender)
        res = self.client.post("/api/manage/walkin/", self._payload(), format="json")
        self.assertEqual(res.status_code, 409)

    def test_walkin_rejects_suspended_borrower(self):
        self.borrower.blocked_permanently = True
        self.borrower.save()
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/", self._payload(), format="json",
            HTTP_ACCEPT_LANGUAGE="de",
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            res.json()["detail"], "Das Konto dieser Person ist derzeit gesperrt."
        )

    def test_context_lists_only_managed_pools(self):
        self.client.force_login(self.lender)
        body = self.client.get("/api/manage/walkin/context/").json()
        self.assertEqual([p["name"] for p in body["pools"]], ["DeskPool"])

    def test_products_lists_pool_stock(self):
        self.client.force_login(self.lender)
        body = self.client.get(
            f"/api/manage/walkin/products/?pool={self.pool.id}"
        ).json()
        self.assertEqual([p["title"] for p in body["products"]], ["GoPro"])

    def test_borrower_search_finds_by_name(self):
        self.client.force_login(self.lender)
        body = self.client.get("/api/manage/borrower-search/?q=alice").json()
        self.assertEqual([u["username"] for u in body], ["alice"])
        self.assertEqual(body[0]["full_name"], "Alice Borrow")

    def test_borrower_search_needs_three_chars_and_hides_block_status(self):
        """#160: no browsing of the whole user list, no block status in results."""
        self.client.force_login(self.lender)
        for term in ("", "al"):
            res = self.client.get(f"/api/manage/borrower-search/?q={term}")
            self.assertEqual(res.status_code, 400, term)
        body = self.client.get("/api/manage/borrower-search/?q=ali").json()
        self.assertEqual([u["username"] for u in body], ["alice"])
        self.assertNotIn("is_blocked", body[0])
        self.assertEqual(set(body[0]), {"id", "username", "full_name", "email"})

    def _resource_params(self):
        return {
            "pool": self.pool.id,
            "product": self.product.id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }

    def test_resources_endpoint_flags_conflicts(self):
        self.client.force_login(self.lender)
        body = self.client.get(
            "/api/manage/walkin/resources/", self._resource_params()
        ).json()
        self.assertEqual(
            [r["inventory_number"] for r in body["resources"]], ["DESK-001"]
        )
        self.assertFalse(body["resources"][0]["conflict"])
        # Occupy the unit for that window -> it is now flagged as a conflict.
        create_reservation(
            self.borrower,
            [(self.resource, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        body = self.client.get(
            "/api/manage/walkin/resources/", self._resource_params()
        ).json()
        self.assertTrue(body["resources"][0]["conflict"])

    def test_walkin_hands_out_chosen_resource(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DESK-002", qr_code_id="QR-2",
        )
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/",
            self._payload(
                items=[
                    {
                        "product": self.product.id,
                        "resource": self.resource.id,
                        "start": self.start.isoformat(),
                        "end": self.end.isoformat(),
                    }
                ]
            ),
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        booking = Booking.objects.get(borrower=self.borrower)
        self.assertEqual(booking.items.get().resource, self.resource)

    def test_walkin_rejects_conflicting_resource(self):
        create_reservation(
            self.borrower,
            [(self.resource, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        self.client.force_login(self.lender)
        res = self.client.post(
            "/api/manage/walkin/",
            self._payload(
                items=[
                    {
                        "product": self.product.id,
                        "resource": self.resource.id,
                        "start": self.start.isoformat(),
                        "end": self.end.isoformat(),
                    }
                ]
            ),
            format="json",
        )
        self.assertEqual(res.status_code, 409)


class QrHandoutTests(APITestCase):
    """QR device handout (concept §6.2): lookup, resolve, swap, ad-hoc, email QR."""

    def setUp(self):
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice", email="a@x.test")
        self.pool = ResourcePool.objects.create(
            name="DeskPool", pool_id="DESK", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.lender, self.pool)
        self.other_pool = ResourcePool.objects.create(
            name="Other", pool_id="OTH", closed_weekdays=[], max_booking_months=0
        )
        pt_a = ProductType.objects.create(name="Camera")
        pt_b = ProductType.objects.create(name="Mic")
        self.cam = Product.objects.create(product_type=pt_a, title="Camera", lending_type="days")
        self.mic = Product.objects.create(product_type=pt_b, title="Mic", lending_type="days")
        self.cam1 = Resource.objects.create(
            product=self.cam, resource_pool=self.pool,
            inventory_number="DESK-cam-1", qr_code_id="QR-cam-1",
        )
        self.cam2 = Resource.objects.create(
            product=self.cam, resource_pool=self.pool,
            inventory_number="DESK-cam-2", qr_code_id="QR-cam-2",
        )
        self.mic1 = Resource.objects.create(
            product=self.mic, resource_pool=self.pool,
            inventory_number="DESK-mic-1", qr_code_id="QR-mic-1",
        )
        self.start = timezone.now() + timedelta(days=1)
        self.end = self.start + timedelta(days=1)
        self.booking = create_reservation(
            self.borrower, [(self.cam1, self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )

    def test_lookup_by_code_scoped(self):
        self.client.force_login(self.lender)
        res = self.client.get(f"/api/manage/bookings/by-code/?code={self.booking.code}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["code"], self.booking.code)
        # Unknown code -> 404.
        self.assertEqual(
            self.client.get("/api/manage/bookings/by-code/?code=R-99999").status_code,
            404,
        )

    def test_lookup_requires_lender(self):
        self.client.force_login(self.borrower)
        res = self.client.get(f"/api/manage/bookings/by-code/?code={self.booking.code}")
        self.assertEqual(res.status_code, 403)

    def test_resolve_resource_by_qr(self):
        self.client.force_login(self.lender)
        body = self.client.get(
            "/api/manage/bookings/resolve-resource/?qr=QR-cam-2"
        ).json()
        self.assertEqual(body["inventory_number"], "DESK-cam-2")
        self.assertEqual(body["product"], self.cam.id)

    def test_resolve_resource_outside_pool_is_404(self):
        far = Resource.objects.create(
            product=self.cam, resource_pool=self.other_pool,
            inventory_number="OTH-cam-9", qr_code_id="QR-cam-9",
        )
        self.client.force_login(self.lender)
        self.assertEqual(
            self.client.get(
                f"/api/manage/bookings/resolve-resource/?qr={far.qr_code_id}"
            ).status_code,
            404,
        )

    def test_swap_same_product(self):
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/swap/",
            {"item_id": item.id, "resource": self.cam2.id}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        item.refresh_from_db()
        self.assertEqual(item.resource, self.cam2)

    # --- Hand-out dialog (#330/#318): options, refusal, swap on hand-out ---

    def test_handout_options_list_free_units_of_same_product(self):
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.get(f"/api/manage/bookings/{self.booking.id}/handout-options/")
        self.assertEqual(res.status_code, 200, res.content)
        (row,) = res.json()["items"]
        self.assertEqual(row["item"], item.id)
        self.assertEqual(row["current"]["id"], self.cam1.id)
        self.assertIsNone(row["current"]["problem"])
        self.assertEqual([o["id"] for o in row["options"]], [self.cam2.id])

    def test_handout_options_flag_blocked_unit_and_skip_busy_ones(self):
        self.cam1.status = Resource.Status.DEFECTIVE
        self.cam1.save(update_fields=["status"])
        # cam2 is still out with someone else (overdue, period already over).
        other = create_reservation(
            User.objects.create_user(username="bob"),
            [(self.cam2, self.start - timedelta(days=5), self.start - timedelta(days=4))],
            status=Booking.Status.CONFIRMED,
        )
        other.hand_out_items()
        self.client.force_login(self.lender)
        (row,) = self.client.get(
            f"/api/manage/bookings/{self.booking.id}/handout-options/"
        ).json()["items"]
        self.assertEqual(row["current"]["problem"], "defective")
        self.assertEqual(row["options"], [])

    def test_handout_refuses_unavailable_unit(self):
        self.cam1.status = Resource.Status.BLOCKED
        self.cam1.save(update_fields=["status"])
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/handout/",
            {"item_ids": [item.id]}, format="json",
        )
        self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual(res.json()["code"], "unit_unavailable")
        self.assertEqual(res.json()["items"], ["DESK-cam-1"])
        item.refresh_from_db()
        self.assertIsNone(item.handed_out_at)

    def test_handout_allows_unit_still_recorded_as_lent_out(self):
        # A return that was never recorded must not block the unit that is
        # physically on the desk; the dialog only warns.
        other = create_reservation(
            User.objects.create_user(username="bob"),
            [(self.cam1, self.start - timedelta(days=5), self.start - timedelta(days=4))],
            status=Booking.Status.CONFIRMED,
        )
        other.hand_out_items()
        self.client.force_login(self.lender)
        (row,) = self.client.get(
            f"/api/manage/bookings/{self.booking.id}/handout-options/"
        ).json()["items"]
        self.assertEqual(row["current"]["problem"], "lent_out")
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/handout/", {}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIsNotNone(self.booking.items.get().handed_out_at)

    def test_handout_with_swap_hands_out_the_chosen_unit(self):
        self.cam1.status = Resource.Status.DEFECTIVE
        self.cam1.save(update_fields=["status"])
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/handout/",
            {"item_ids": [item.id], "swaps": [{"item": item.id, "resource": self.cam2.id}]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        item.refresh_from_db()
        self.assertEqual(item.resource, self.cam2)
        self.assertIsNotNone(item.handed_out_at)

    def test_handout_with_invalid_swap_changes_nothing(self):
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/handout/",
            {"item_ids": [item.id], "swaps": [{"item": item.id, "resource": self.mic1.id}]},
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)
        item.refresh_from_db()
        self.assertEqual(item.resource, self.cam1)
        self.assertIsNone(item.handed_out_at)

    def test_swap_rejects_other_product(self):
        self.client.force_login(self.lender)
        item = self.booking.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/swap/",
            {"item_id": item.id, "resource": self.mic1.id}, format="json",
        )
        self.assertEqual(res.status_code, 400)

    def test_add_adhoc_item(self):
        self.client.force_login(self.lender)
        res = self.client.post(
            f"/api/manage/bookings/{self.booking.id}/add-item/",
            {"resource": self.mic1.id}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.booking.items.count(), 2)
        added = self.booking.items.get(resource=self.mic1)
        self.assertEqual(added.period.lower, self.start)

    def test_build_ics_event_per_pool(self):
        from lending.ics import build_ics

        ics = build_ics(self.booking)
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertEqual(ics.count("BEGIN:VEVENT"), 1)  # one pickup pool
        # A day booking is an all-day event (VALUE=DATE), not a timed one.
        self.assertIn("DTSTART;VALUE=DATE:", ics)
        self.assertIn("DTEND;VALUE=DATE:", ics)
        self.assertIn(self.booking.code, ics)

    def test_confirmation_email_has_qr_attachment(self):
        from django.core import mail

        pending = create_reservation(
            self.borrower, [(self.cam2, self.start, self.end)],
            status=Booking.Status.PENDING,
        )
        self.client.force_login(self.lender)
        res = self.client.post(f"/api/manage/bookings/{pending.id}/confirm/")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(mail.outbox)
        attachments = mail.outbox[-1].attachments
        mimetypes = {a[2] for a in attachments}
        # Pickup QR (PNG) and a calendar entry (.ics) are both attached.
        self.assertIn("image/png", mimetypes)
        self.assertIn("text/calendar", mimetypes)
        ics = next(a for a in attachments if a[2] == "text/calendar")
        self.assertIn("BEGIN:VEVENT", ics[1])
        self.assertIn(pending.code, ics[1])


class PickupDeeplinkTests(APITestCase):
    """Borrower booking-by-code lookup for the pickup deeplink (concept §6.2)."""

    def setUp(self):
        self.alice = User.objects.create_user(username="alice")
        self.bob = User.objects.create_user(username="bob")
        pt = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=pt, title="Camera", lending_type="days")
        pool = ResourcePool.objects.create(
            name="Pool", pool_id="P", closed_weekdays=[], max_booking_months=0
        )
        resource = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-1", qr_code_id="QR-1",
        )
        start = timezone.now() + timedelta(days=1)
        self.booking = create_reservation(
            self.alice, [(resource, start, start + timedelta(days=1))],
            status=Booking.Status.CONFIRMED,
        )

    def test_owner_can_fetch_by_code(self):
        self.client.force_login(self.alice)
        res = self.client.get(f"/api/bookings/by-code/?code={self.booking.code}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["code"], self.booking.code)

    def test_other_user_gets_404(self):
        self.client.force_login(self.bob)
        res = self.client.get(f"/api/bookings/by-code/?code={self.booking.code}")
        self.assertEqual(res.status_code, 404)

    def test_unknown_code_404(self):
        self.client.force_login(self.alice)
        self.assertEqual(
            self.client.get("/api/bookings/by-code/?code=R-99999").status_code, 404
        )

    def test_pickup_url_contains_code(self):
        from lending.qr import pickup_qr_url

        self.assertIn(f"/bookings/{self.booking.code}", pickup_qr_url(self.booking))


class EmailLanguageTests(APITestCase):
    """Notification emails are sent in the borrower's chosen language (i18n)."""

    def _booking(self, language):
        borrower = User.objects.create_user(
            username=f"u{language}", email=f"{language}@x.test", language=language
        )
        pt = ProductType.objects.create(name=f"Cam{language}")
        product = Product.objects.create(product_type=pt, title="GoPro", lending_type="days")
        pool = ResourcePool.objects.create(
            name=f"Pool{language}", pool_id=f"P{language}", closed_weekdays=[],
            max_booking_months=0,
        )
        resource = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number=f"P{language}-1", qr_code_id=f"QR{language}-1",
        )
        start = timezone.now() + timedelta(days=1)
        return create_reservation(
            borrower, [(resource, start, start + timedelta(days=1))],
            status=Booking.Status.CONFIRMED,
        )

    def test_german_confirmation_email(self):
        from django.core import mail
        from lending.notifications import send_confirmation_email

        send_confirmation_email(self._booking("de"))
        self.assertTrue(mail.outbox)
        msg = mail.outbox[-1]
        self.assertIn("bestätigt", msg.subject)        # "confirmed"
        self.assertIn("Hallo", msg.body)               # greeting

    def test_english_confirmation_email(self):
        from django.core import mail
        from lending.notifications import send_confirmation_email

        send_confirmation_email(self._booking("en"))
        msg = mail.outbox[-1]
        self.assertIn("confirmed", msg.subject)
        self.assertIn("Hi ", msg.body)


class ConfirmationDispatchTests(APITestCase):
    """When multi-pool order confirmations are mailed: full vs. held partial (#26)."""

    def setUp(self):
        import uuid
        from datetime import time
        from catalog.models import NotificationSetting

        s = NotificationSetting.load(); s.confirmation_send_time = time(17, 0); s.save()
        self.borrower = User.objects.create_user(username="alice", email="a@example.org")
        self.p1, r1 = _make_product_with_resources(1)
        self.p2, r2 = _make_product_with_resources(1, suffix="B")
        far = timezone.make_aware(datetime(2099, 5, 1, 10, 0))
        self.a = create_reservation(self.borrower, [(r1[0], far, far + timedelta(days=1))])
        self.b = create_reservation(self.borrower, [(r2[0], far, far + timedelta(days=1))])
        cid = uuid.uuid4()
        Booking.objects.filter(id__in=[self.a.id, self.b.id]).update(checkout_id=cid)
        self.a.refresh_from_db(); self.b.refresh_from_db()

    def _at(self, hour):
        return timezone.make_aware(datetime(2099, 4, 1, hour, 0))

    def _dispatch(self, booking, hour):
        from lending.confirmations import dispatch_confirmation_mails
        return dispatch_confirmation_mails(booking, now=self._at(hour))

    def test_partial_before_send_time_is_held(self):
        mail.outbox = []
        self.a.confirm()
        self.assertFalse(self._dispatch(self.a, 10))
        self.assertEqual(mail.outbox, [])

    def test_completing_the_order_sends_one_full_mail(self):
        mail.outbox = []
        self.a.confirm(); self._dispatch(self.a, 10)
        self.b.confirm("Bitte Ausweis mitbringen")
        self.assertTrue(self._dispatch(self.b, 11))
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn(self.a.code, msg.body); self.assertIn(self.b.code, msg.body)
        self.assertIn("Bitte Ausweis mitbringen", msg.body)
        self.assertEqual(sum(1 for f, *_ in msg.attachments if f.endswith(".png")), 2)
        self.a.refresh_from_db(); self.b.refresh_from_db()
        self.assertIsNotNone(self.a.confirmation_mailed_at)
        self.assertIsNotNone(self.b.confirmation_mailed_at)

    def test_send_time_flushes_partial(self):
        mail.outbox = []
        self.a.confirm(); self._dispatch(self.a, 10)
        self.assertTrue(self._dispatch(self.a, 17))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.b.code, mail.outbox[0].body)       # named as still open
        self.assertFalse(self._dispatch(self.a, 18))          # nothing left to send

    def test_confirmation_after_send_time_goes_out_now(self):
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))
        self.assertEqual(len(mail.outbox), 1)

    def test_urgent_pickup_goes_out_now(self):
        soon = self._at(12)
        self.a.items.update(period=DateTimeTZRange(soon, soon + timedelta(hours=3)))
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 10))            # pickup 12:00 < 17:00

    def test_single_pool_order_mails_immediately(self):
        Booking.objects.filter(id=self.b.id).update(checkout_id=None)
        Booking.objects.filter(id=self.a.id).update(checkout_id=None)
        self.a.refresh_from_db()
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 10))

    def test_command_flushes_at_send_time(self):
        from unittest.mock import patch
        from django.core.management import call_command

        self.a.confirm(); self._dispatch(self.a, 10)
        mail.outbox = []
        with patch("lending.confirmations.timezone.now", return_value=self._at(17)):
            call_command("send_confirmation_mails")
            call_command("send_confirmation_mails")      # idempotent
        self.assertEqual(len(mail.outbox), 1)

    # --- Race safety (review round 1): claiming parts before sending -------

    def test_second_dispatch_right_after_first_sends_nothing(self):
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))   # past send time -> immediate
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(self._dispatch(self.a, 19))  # already claimed and mailed
        self.assertEqual(len(mail.outbox), 1)

    def test_two_parts_confirmed_then_dispatched_twice_sends_one_mail(self):
        # Simulates two lenders confirming both parts at once and each
        # triggering dispatch: only one combined mail must go out.
        mail.outbox = []
        self.a.confirm(); self.b.confirm()
        self.assertTrue(self._dispatch(self.a, 11))
        self.assertFalse(self._dispatch(self.b, 11))
        self.assertEqual(len(mail.outbox), 1)

    # --- Retry on a real send failure vs. no recipient ----------------------

    def test_failed_send_releases_the_claim_for_a_later_retry(self):
        from unittest.mock import patch

        mail.outbox = []
        self.a.confirm()
        with patch("lending.confirmations.send_confirmation_email", return_value=False):
            self.assertFalse(self._dispatch(self.a, 19))  # past send time, but send fails
        self.assertEqual(mail.outbox, [])
        self.a.refresh_from_db()
        self.assertIsNone(self.a.confirmation_mailed_at)  # claim released, not stuck
        # A later dispatch (e.g. the next command run) retries and succeeds.
        self.assertTrue(self._dispatch(self.a, 19))
        self.assertEqual(len(mail.outbox), 1)
        self.a.refresh_from_db()
        self.assertIsNotNone(self.a.confirmation_mailed_at)

    def test_missing_recipient_is_settled_without_retry(self):
        self.borrower.email = ""
        self.borrower.save(update_fields=["email"])
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))  # nothing to send, but settled
        self.assertEqual(mail.outbox, [])
        self.a.refresh_from_db()
        self.assertIsNotNone(self.a.confirmation_mailed_at)
        self.assertFalse(self._dispatch(self.a, 19))  # not re-checked on a later run

    # --- Mail content gaps -----------------------------------------------

    def test_partial_confirmation_subject_and_marker_in_english(self):
        self.borrower.language = "en"
        self.borrower.save(update_fields=["language"])
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))  # past send time -> partial now
        msg = mail.outbox[0]
        self.assertIn("partial confirmation", msg.subject.lower())
        self.assertIn(self.a.code, msg.subject)
        self.assertIn("PARTIAL CONFIRMATION", msg.body)
        self.assertIn(f"Still awaiting confirmation: {self.b.resource_pool.name}", msg.body)
        self.assertIn(self.b.code, msg.body)

    def test_partial_confirmation_marker_in_german(self):
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))
        msg = mail.outbox[0]
        self.assertIn("Teilbestätigung", msg.subject)
        self.assertIn("TEILBESTÄTIGUNG", msg.body)

    def test_partial_mail_has_only_the_confirmed_parts_attachments(self):
        mail.outbox = []
        self.a.confirm()
        self.assertTrue(self._dispatch(self.a, 19))
        names = [f for f, *_ in mail.outbox[0].attachments]
        self.assertEqual(len(names), 2)
        self.assertTrue(any(n.startswith(f"pickup-{self.a.code}") for n in names))
        self.assertTrue(any(n.startswith(f"booking-{self.a.code}") for n in names))
        self.assertFalse(any(self.b.code in n for n in names))

    def test_cancelled_open_part_makes_held_part_a_full_mail(self):
        from unittest.mock import patch
        from django.core.management import call_command

        mail.outbox = []
        self.a.confirm()
        self.assertFalse(self._dispatch(self.a, 10))  # held: b is still open
        self.b.cancel()
        with patch("lending.confirmations.timezone.now", return_value=self._at(10)):
            call_command("send_confirmation_mails")
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("PARTIAL CONFIRMATION", mail.outbox[0].body)
        self.assertIn(self.a.code, mail.outbox[0].body)

    def test_command_holds_before_send_time_when_nothing_urgent(self):
        from unittest.mock import patch
        from django.core.management import call_command

        mail.outbox = []
        self.a.confirm()
        with patch("lending.confirmations.timezone.now", return_value=self._at(10)):
            call_command("send_confirmation_mails")
        self.assertEqual(mail.outbox, [])
        self.a.refresh_from_db()
        self.assertIsNone(self.a.confirmation_mailed_at)

    # --- I1: one failing order must not stop the rest of the run -----------

    def test_command_continues_after_one_order_fails(self):
        from unittest.mock import patch
        from django.core.management import call_command
        from lending.notifications import send_confirmation_email as real_send

        # Two further, independent (single-pool, so immediately mailable)
        # orders — one whose send is made to fail, one that should succeed
        # regardless.
        p3, r3 = _make_product_with_resources(1, suffix="C")
        p4, r4 = _make_product_with_resources(1, suffix="D")
        far = timezone.make_aware(datetime(2099, 5, 1, 10, 0))
        fail_borrower = User.objects.create_user(
            username="failer", email="fail@example.org"
        )
        ok_borrower = User.objects.create_user(username="oker", email="ok@example.org")
        failing = create_reservation(fail_borrower, [(r3[0], far, far + timedelta(days=1))])
        ok = create_reservation(ok_borrower, [(r4[0], far, far + timedelta(days=1))])
        failing.confirm()
        ok.confirm()

        def maybe_raise(parts, **kwargs):
            first = parts[0] if isinstance(parts, list) else parts
            if first.borrower_id == fail_borrower.id:
                raise RuntimeError("smtp down")
            return real_send(parts, **kwargs)

        mail.outbox = []
        with patch(
            "lending.confirmations.send_confirmation_email", side_effect=maybe_raise
        ):
            call_command("send_confirmation_mails")  # must not raise / exit non-zero

        self.assertEqual(len(mail.outbox), 1)
        failing.refresh_from_db()
        ok.refresh_from_db()
        # The failing order's part stays unmailed — retried on a later run.
        self.assertIsNone(failing.confirmation_mailed_at)
        self.assertIsNotNone(ok.confirmation_mailed_at)


class CartHoldSettingTests(APITestCase):
    """The cart-hold timeout is configurable and drives add_to_cart."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        self.product, self.resources = _make_product_with_resources(1)
        self.start = timezone.now() + timedelta(days=1)
        self.end = self.start + timedelta(days=2)

    def test_default_is_30_minutes(self):
        from .models import CartSetting

        self.assertEqual(CartSetting.load().hold_minutes, 30)

    def test_add_to_cart_uses_configured_hold(self):
        from .models import CartSetting
        from .services import add_to_cart

        CartSetting.objects.update_or_create(pk=1, defaults={"hold_minutes": 5})
        before = timezone.now()
        cart = add_to_cart(self.borrower, self.product, self.start, self.end)
        delta = (cart.expires_at - before).total_seconds()
        # ~5 minutes (allow a small execution window).
        self.assertGreater(delta, 4 * 60)
        self.assertLess(delta, 6 * 60)

    def test_get_and_put_setting(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get("/api/manage/cart-setting/").json()["hold_minutes"], 30
        )
        res = self.client.put(
            "/api/manage/cart-setting/", {"hold_minutes": 45}, format="json"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["hold_minutes"], 45)

    def test_rejects_zero(self):
        self.client.force_login(self.admin)
        res = self.client.put(
            "/api/manage/cart-setting/", {"hold_minutes": 0}, format="json"
        )
        self.assertEqual(res.status_code, 400)

    def test_requires_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/cart-setting/").status_code, 403
        )

    def test_release_command_frees_expired_cart(self):
        from django.core.management import call_command
        from .services import add_to_cart

        cart = add_to_cart(self.borrower, self.product, self.start, self.end)
        cart.expires_at = timezone.now() - timedelta(minutes=1)
        cart.save(update_fields=["expires_at"])
        call_command("release_cart_holds")
        cart.refresh_from_db()
        self.assertEqual(cart.status, Booking.Status.CANCELLED)
        self.assertFalse(
            BookingItem.objects.filter(booking=cart, is_active=True).exists()
        )


class BlockRescheduleTests(APITestCase):
    """Creating a closure (Block) reschedules or cancels colliding bookings and
    notifies the borrowers (concept §3.5)."""

    def setUp(self):

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(
            username="alice", email="alice@uni.test"
        )
        # Pool open every weekday so only a block closes a day.
        self.pool = ResourcePool.objects.create(
            name="A", pool_id="A", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.admin, self.pool)
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="Cam")
        self.r1 = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="A-1", qr_code_id="QR-A-1",
        )
        self.r2 = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="A-2", qr_code_id="QR-A-2",
        )

    def _day(self, d):
        return timezone.make_aware(timezone.datetime(2099, 6, d))

    def _booking(self, resource, d_start, d_end, status=Booking.Status.CONFIRMED):
        return create_reservation(
            self.borrower, [(resource, self._day(d_start), self._day(d_end))],
            status=status,
        )

    def _block(self, d_start, d_end=None):
        period = DateTimeTZRange(self._day(d_start), self._day((d_end or d_start) + 1))
        block = Block.objects.create(
            period=period, resource_pool=self.pool, reason="Closure"
        )
        mail.outbox.clear()
        return apply_block_to_bookings(block)

    def _upper_day(self, item):
        item.refresh_from_db()
        return timezone.localtime(item.period.upper - timedelta(microseconds=1)).day

    def _lower_day(self, item):
        item.refresh_from_db()
        return timezone.localtime(item.period.lower).day

    def test_blocked_return_day_shifts_return(self):
        # Booking covers 1–2 June; block the 2nd → return moves to the 3rd.
        booking = self._booking(self.r1, 1, 3)  # [01, 03) = days 1,2
        item = booking.items.get()
        summary = self._block(2)
        self.assertEqual(summary, {"rescheduled": 1, "cancelled": 0})
        self.assertEqual(self._lower_day(item), 1)
        self.assertEqual(self._upper_day(item), 3)  # last booked day = 3rd
        self.assertEqual(len(mail.outbox), 1)
        # Borrower has no language set -> institution default (German).
        self.assertIn("umgebucht", mail.outbox[0].subject.lower())

    def test_blocked_pickup_day_shifts_pickup(self):
        # Booking covers 1–2 June; block the 1st → pickup moves to the 2nd.
        booking = self._booking(self.r1, 1, 3)
        item = booking.items.get()
        summary = self._block(1)
        self.assertEqual(summary["rescheduled"], 1)
        self.assertEqual(self._lower_day(item), 2)
        self.assertEqual(self._upper_day(item), 2)

    def test_whole_day_booking_cancelled(self):
        booking = self._booking(self.r1, 1, 2)  # single day, the 1st
        summary = self._block(1)
        self.assertEqual(summary, {"rescheduled": 0, "cancelled": 1})
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertEqual(len(mail.outbox), 1)
        # Borrower has no language set -> institution default (German).
        self.assertIn("storniert", mail.outbox[0].subject.lower())

    def test_hourly_booking_cancelled(self):
        pt = ProductType.objects.create(name="Beamer")
        hourly = Product.objects.create(
            product_type=pt, title="Beamer", lending_type=Product.LendingType.HOURS
        )
        res = Resource.objects.create(
            product=hourly, resource_pool=self.pool,
            inventory_number="AV-1", qr_code_id="QR-AV-1",
        )
        start = timezone.make_aware(timezone.datetime(2099, 6, 1, 9, 0))
        end = timezone.make_aware(timezone.datetime(2099, 6, 1, 12, 0))
        booking = create_reservation(
            self.borrower, [(res, start, end)], status=Booking.Status.CONFIRMED
        )
        summary = self._block(1)
        self.assertEqual(summary["cancelled"], 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    def test_mid_loan_closure_leaves_booking_unchanged(self):
        booking = self._booking(self.r1, 1, 4)  # days 1,2,3
        item = booking.items.get()
        summary = self._block(2)  # middle day
        self.assertEqual(summary, {"rescheduled": 0, "cancelled": 0})
        self.assertEqual(self._lower_day(item), 1)
        self.assertEqual(self._upper_day(item), 3)

    def test_collision_moves_to_another_unit(self):
        booking = self._booking(self.r1, 1, 3)   # r1 days 1,2
        self._booking(self.r1, 3, 4)             # r1 occupied on the 3rd
        item = booking.items.get()
        summary = self._block(2)                 # return shifts to the 3rd → r1 clash
        self.assertEqual(summary["rescheduled"], 1)
        item.refresh_from_db()
        self.assertEqual(item.resource_id, self.r2.id)  # moved to the free unit
        self.assertEqual(self._upper_day(item), 3)

    def test_collision_without_free_unit_cancels(self):
        pt = ProductType.objects.create(name="Solo")
        solo = Product.objects.create(product_type=pt, title="Solo")
        s1 = Resource.objects.create(
            product=solo, resource_pool=self.pool,
            inventory_number="S-1", qr_code_id="QR-S-1",
        )
        booking = create_reservation(
            self.borrower, [(s1, self._day(1), self._day(3))],
            status=Booking.Status.CONFIRMED,
        )
        create_reservation(
            self.borrower, [(s1, self._day(3), self._day(4))],
            status=Booking.Status.CONFIRMED,
        )
        summary = self._block(2)  # return→3rd clashes with the only unit
        self.assertEqual(summary["cancelled"], 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    def test_create_block_via_api_returns_summary(self):
        booking = self._booking(self.r1, 1, 2)  # single day → will cancel
        self.client.force_login(self.admin)
        res = self.client.post(
            "/api/manage/blocks/",
            {"start_date": "2099-06-01", "resource_pool": self.pool.id},
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["adjusted"], {"rescheduled": 0, "cancelled": 1})
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)


class CapacityStatsTests(APITestCase):
    """Deployment-wide counts vs. the optional creation caps."""

    def setUp(self):
        from catalog.models import Product, ProductType, Resource, ResourcePool

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera")
        pool = ResourcePool.objects.create(name="Lab", pool_id="lab")
        product = Product.objects.create(product_type=pt, title="A7")
        Product.objects.create(product_type=pt, title="GoPro")
        Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="L-1", qr_code_id="qr-1",
        )

    def test_counts_and_unlimited_by_default(self):
        self.client.force_login(self.admin)
        body = self.client.get("/api/manage/stats/capacity/").json()
        self.assertEqual(body["products"]["count"], 2)
        self.assertEqual(body["resources"]["count"], 1)
        self.assertEqual(body["users"]["count"], 2)  # admin + borrower
        self.assertIsNone(body["products"]["max"])
        self.assertIsNone(body["resources"]["max"])
        self.assertIsNone(body["users"]["max"])

    @override_settings(MAX_PRODUCTS=10, MAX_RESOURCES=50)
    def test_reports_configured_caps(self):
        self.client.force_login(self.admin)
        body = self.client.get("/api/manage/stats/capacity/").json()
        self.assertEqual(body["products"]["max"], 10)
        self.assertEqual(body["resources"]["max"], 50)

    def test_anonymized_users_not_counted(self):
        from django.utils import timezone

        ghost = User.objects.create_user(username="ghost")
        ghost.anonymized_at = timezone.now()
        ghost.save(update_fields=["anonymized_at"])
        self.client.force_login(self.admin)
        body = self.client.get("/api/manage/stats/capacity/").json()
        self.assertEqual(body["users"]["count"], 2)  # ghost excluded

    def test_borrower_denied(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/stats/capacity/").status_code, 403
        )


class AllocationOrderTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.start = timezone.now() + timedelta(days=3)
        self.end = self.start + timedelta(days=1)

    def test_best_condition_is_allocated_first(self):
        product, resources = _make_product_with_resources(2)
        low, high = resources
        low.condition_rating = 2
        low.save(update_fields=["condition_rating"])
        high.condition_rating = 5
        high.save(update_fields=["condition_rating"])
        picked = available_resources(product, self.start, self.end).first()
        self.assertEqual(picked.id, high.id)

    def test_same_rating_picks_longest_idle(self):
        product, resources = _make_product_with_resources(2)
        r_recent, r_old = resources
        # r_recent was returned yesterday; r_old two weeks ago -> r_old first.
        for res, days_ago in ((r_recent, 1), (r_old, 14)):
            past = timezone.now() - timedelta(days=days_ago + 1)
            booking = create_reservation(
                self.borrower, [(res, past, past + timedelta(days=1))],
            )
            item = booking.items.first()
            item.returned_at = timezone.now() - timedelta(days=days_ago)
            item.is_active = False
            item.save(update_fields=["returned_at", "is_active"])
        picked = available_resources(product, self.start, self.end).first()
        self.assertEqual(picked.id, r_old.id)

    def test_min_gap_excludes_too_close_neighbour(self):
        product, resources = _make_product_with_resources(1)
        product.min_gap = 1  # 1 day (lending_type defaults to days)
        product.save(update_fields=["min_gap"])
        res = resources[0]
        # Existing booking ends at self.start; a new booking starting the same
        # day violates the 1-day gap.
        prev_start = self.start - timedelta(days=2)
        create_reservation(self.borrower, [(res, prev_start, self.start)])
        self.assertEqual(available_resources(product, self.start, self.end).count(), 0)

    def test_exact_gap_is_available(self):
        product, resources = _make_product_with_resources(1)
        product.min_gap = 1
        product.save(update_fields=["min_gap"])
        res = resources[0]
        prev_start = self.start - timedelta(days=3)
        prev_end = self.start - timedelta(days=1)  # exactly 1 day before start
        create_reservation(self.borrower, [(res, prev_start, prev_end)])
        self.assertEqual(available_resources(product, self.start, self.end).count(), 1)


class CalendarGapTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")

    def test_gap_marks_neighbouring_day_unavailable(self):
        product, resources = _make_product_with_resources(1)
        product.min_gap = 1
        product.save(update_fields=["min_gap"])
        # Book the single unit for a 2-day slot.
        day0 = timezone.localdate() + timedelta(days=5)
        start = timezone.make_aware(datetime.combine(day0, time.min))
        end = start + timedelta(days=2)
        create_reservation(self.borrower, [(resources[0], start, end)])
        # Ask for the day immediately after the booking's return: still blocked
        # by the 1-day gap.
        days = availability_per_day(product, day0, day0 + timedelta(days=4))
        by_date = {d["date"]: d["available"] for d in days}
        gap_day = (day0 + timedelta(days=2)).isoformat()  # first day after return
        self.assertEqual(by_date[gap_day], 0)
        clear_day = (day0 + timedelta(days=3)).isoformat()  # gap satisfied
        self.assertEqual(by_date[clear_day], 1)

    def test_gap_blocks_day_when_window_starts_after_return(self):
        # The calendar window starts exactly on the booking's return day, so the
        # booking's raw period lies entirely *before* the queried window. The
        # gap must still block day D — this only works if the DB fetch window is
        # widened by the gap so the near-boundary booking is returned at all.
        product, resources = _make_product_with_resources(1)
        product.min_gap = 1
        product.save(update_fields=["min_gap"])
        day_d = timezone.localdate() + timedelta(days=10)
        start = timezone.make_aware(datetime.combine(day_d - timedelta(days=2), time.min))
        end = timezone.make_aware(datetime.combine(day_d, time.min))
        create_reservation(self.borrower, [(resources[0], start, end)])
        days = availability_per_day(product, day_d, day_d + timedelta(days=3))
        by_date = {d["date"]: d["available"] for d in days}
        self.assertEqual(by_date[day_d.isoformat()], 0)  # blocked by 1-day gap
        self.assertEqual(by_date[(day_d + timedelta(days=1)).isoformat()], 1)  # gap ok


class ListAvailabilityGapTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")

    def test_gap_excludes_resource_in_list_count(self):
        product, resources = _make_product_with_resources(1)
        product.min_gap = 1  # 1 day (days lending_type)
        product.save(update_fields=["min_gap"])
        day = timezone.localdate() + timedelta(days=10)
        # Booking ends at midnight of `day`; a same-day pickup violates the gap.
        start = timezone.make_aware(datetime.combine(day - timedelta(days=2), time.min))
        end = timezone.make_aware(datetime.combine(day, time.min))
        create_reservation(self.borrower, [(resources[0], start, end)])

        blocked = availability_on_date([product.id], day)
        self.assertEqual(blocked[product.id]["available"], 0)
        clear = availability_on_date([product.id], day + timedelta(days=1))
        self.assertEqual(clear[product.id]["available"], 1)

    def test_no_gap_is_unchanged(self):
        product, resources = _make_product_with_resources(1)  # min_gap defaults to 0
        day = timezone.localdate() + timedelta(days=10)
        start = timezone.make_aware(datetime.combine(day - timedelta(days=2), time.min))
        end = timezone.make_aware(datetime.combine(day, time.min))
        create_reservation(self.borrower, [(resources[0], start, end)])
        # No gap: the day immediately after the booking's return is free.
        result = availability_on_date([product.id], day)
        self.assertEqual(result[product.id]["available"], 1)

    def test_gap_is_per_product_not_global(self):
        # Two independent products scored in one call: A has a 1-day gap, B has
        # none. Both have a booking ending exactly at `day`. A's own gap blocks
        # the same-day pickup (0), but B has no gap so it stays free (1). A buggy
        # global-max_gap implementation would inherit A's 1-day gap and wrongly
        # mark B occupied too — this locks in the per-product scoping.
        product_a, res_a = _make_product_with_resources(1)
        product_a.min_gap = 1
        product_a.save(update_fields=["min_gap"])
        product_b, res_b = _make_product_with_resources(1, "B")  # min_gap == 0

        day = timezone.localdate() + timedelta(days=10)
        start = timezone.make_aware(datetime.combine(day - timedelta(days=2), time.min))
        end = timezone.make_aware(datetime.combine(day, time.min))
        create_reservation(self.borrower, [(res_a[0], start, end)])
        create_reservation(self.borrower, [(res_b[0], start, end)])

        result = availability_on_date([product_a.id, product_b.id], day)
        self.assertEqual(result[product_a.id]["available"], 0)  # 1-day gap blocks
        self.assertEqual(result[product_b.id]["available"], 1)  # no gap → free


class MissingProductNoticeTests(TestCase):
    def setUp(self):
        self.borrower = User.objects.create_user(username="alice", email="a@x.test")
        self.holder = User.objects.create_user(username="bob", email="b@x.test")

    def _overdue_holder(self, product, resource):
        """A prior booking that is handed out and not returned.

        Its own booked period has already elapsed (that's what makes it
        overdue) — the resource is still physically out even though the
        system's booking calendar considers the slot free again. This must
        not overlap the upcoming booking's period: two active items on the
        same resource can never overlap (the no-overlap exclusion
        constraint), just like in production the next reservation is only
        ever booked for a period starting after the previous one's end.
        """
        start = timezone.now() - timedelta(days=2)
        end = timezone.now() - timedelta(hours=1)
        booking = create_reservation(
            self.holder, [(resource, start, end)], status=Booking.Status.CONFIRMED,
        )
        item = booking.items.first()
        item.handed_out_at = start
        item.save(update_fields=["handed_out_at"])
        return booking

    def _upcoming(self, product, resource):
        """An upcoming, not-yet-collected booking for the same unit, within lead."""
        start = timezone.now() + timedelta(hours=2)
        end = start + timedelta(days=1)
        return create_reservation(
            self.borrower, [(resource, start, end)], status=Booking.Status.CONFIRMED,
        )

    def test_notifies_when_no_alternative(self):
        product, resources = _make_product_with_resources(1)
        product.missing_notice_lead = 1  # 1 day lead (days lending_type)
        product.save(update_fields=["missing_notice_lead"])
        res = resources[0]
        self._overdue_holder(product, res)
        upcoming = self._upcoming(product, res)
        result = notify_missing_products()
        self.assertEqual(result["notified"], 1)
        self.assertEqual(result["rebooked"], 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("a@x.test", mail.outbox[0].to)
        item = upcoming.items.first()
        item.refresh_from_db()
        self.assertIsNotNone(item.missing_notified_at)
        # Booking is not cancelled.
        upcoming.refresh_from_db()
        self.assertEqual(upcoming.status, Booking.Status.CONFIRMED)

    def test_idempotent_second_run_is_silent(self):
        product, resources = _make_product_with_resources(1)
        product.missing_notice_lead = 1
        product.save(update_fields=["missing_notice_lead"])
        res = resources[0]
        self._overdue_holder(product, res)
        self._upcoming(product, res)
        notify_missing_products()
        mail.outbox.clear()
        result = notify_missing_products()
        self.assertEqual(result["notified"], 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_rebooks_to_free_alternative_without_mail(self):
        product, resources = _make_product_with_resources(2)
        product.missing_notice_lead = 1
        product.save(update_fields=["missing_notice_lead"])
        busy, spare = resources
        self._overdue_holder(product, busy)
        upcoming = self._upcoming(product, busy)
        result = notify_missing_products()
        self.assertEqual(result["rebooked"], 1)
        self.assertEqual(result["notified"], 0)
        self.assertEqual(len(mail.outbox), 0)
        item = upcoming.items.first()
        item.refresh_from_db()
        self.assertEqual(item.resource_id, spare.id)

    def test_lead_zero_never_notifies(self):
        product, resources = _make_product_with_resources(1)
        # missing_notice_lead stays 0
        res = resources[0]
        self._overdue_holder(product, res)
        self._upcoming(product, res)
        result = notify_missing_products()
        self.assertEqual(result["notified"], 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_on_time_holder_does_not_notify(self):
        """A holder still within their booked period (due back before the next
        pickup) is on time, not overdue — no notice, no rebooking."""
        product, resources = _make_product_with_resources(1)
        product.missing_notice_lead = 5  # wide enough that now is within lead
        product.save(update_fields=["missing_notice_lead"])
        res = resources[0]
        # Holder is out but due in 2 days — before the upcoming pickup.
        holder_start = timezone.now() - timedelta(days=1)
        holder_end = timezone.now() + timedelta(days=2)
        holder = create_reservation(
            self.holder, [(res, holder_start, holder_end)],
            status=Booking.Status.CONFIRMED,
        )
        hitem = holder.items.first()
        hitem.handed_out_at = holder_start
        hitem.save(update_fields=["handed_out_at"])
        # Upcoming pickup starts after the holder is due back (non-overlapping).
        up_start = timezone.now() + timedelta(days=2, hours=1)
        up_end = up_start + timedelta(days=1)
        upcoming = create_reservation(
            self.borrower, [(res, up_start, up_end)],
            status=Booking.Status.CONFIRMED,
        )
        result = notify_missing_products()
        self.assertEqual(result["notified"], 0)
        self.assertEqual(result["rebooked"], 0)
        self.assertEqual(len(mail.outbox), 0)
        item = upcoming.items.first()
        item.refresh_from_db()
        self.assertIsNone(item.missing_notified_at)


class DeskScopingTests(APITestCase):
    """A lender may only see/act on reservations of pools they manage (#26)."""

    def setUp(self):
        self.borrower = User.objects.create_user(username="alice")
        self.lender_a = User.objects.create_user(username="lena")
        self.admin = User.objects.create_user(username="boss", is_staff=True, is_superuser=True)
        self.p1, r1 = _make_product_with_resources(2)
        self.p2, r2 = _make_product_with_resources(1, suffix="B")
        self.pool_a, self.pool_b = r1[0].resource_pool, r2[0].resource_pool
        make_lender(self.lender_a, self.pool_a)
        start = timezone.now() + timedelta(days=2)
        self.part_a = create_reservation(self.borrower, [(r1[0], start, start + timedelta(days=1))])
        self.part_b = create_reservation(self.borrower, [(r2[0], start, start + timedelta(days=1))])
        self.r_a_spare, self.r_b = r1[1], r2[0]

    def test_lender_sees_only_own_pool(self):
        self.client.force_login(self.lender_a)
        ids = [b["id"] for b in self.client.get("/api/manage/bookings/").data["results"]]
        self.assertEqual(ids, [self.part_a.id])

    def test_lender_cannot_act_on_other_pool(self):
        self.client.force_login(self.lender_a)
        for action in ("confirm", "cancel"):
            res = self.client.post(f"/api/manage/bookings/{self.part_b.id}/{action}/", {}, format="json")
            self.assertEqual(res.status_code, 404, action)

    def test_admin_can_act_on_both(self):
        self.client.force_login(self.admin)
        res = self.client.post(f"/api/manage/bookings/{self.part_b.id}/confirm/", {}, format="json")
        self.assertEqual(res.status_code, 200)

    def test_add_item_rejects_other_pool(self):
        self.part_a.confirm()
        self.client.force_login(self.admin)
        res = self.client.post(f"/api/manage/bookings/{self.part_a.id}/add-item/",
                               {"resource": self.r_b.id}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_swap_rejects_other_pool(self):
        # A unit of the same product (p1) but sitting in pool_b -> rejected,
        # even though product + availability would otherwise allow it.
        self.part_a.confirm()
        cross_pool_resource = Resource.objects.create(
            product=self.p1,
            resource_pool=self.pool_b,
            inventory_number="cross-pool-1",
            qr_code_id="QR-cross-pool-1",
        )
        self.client.force_login(self.admin)
        item = self.part_a.items.get()
        res = self.client.post(
            f"/api/manage/bookings/{self.part_a.id}/swap/",
            {"item_id": item.id, "resource": cross_pool_resource.id}, format="json",
        )
        self.assertEqual(res.status_code, 400)


class SplitMigrationTests(TestCase):
    """`lending.splitting.split_multi_pool_bookings` (#26 data migration)."""

    def test_split_keeps_code_and_strike_and_rolls_up_status(self):
        from accounts.models import Strike
        from lending.splitting import split_multi_pool_bookings
        borrower = User.objects.create_user(username="alice")
        lender = User.objects.create_user(username="lena")
        _, r1 = _make_product_with_resources(1)
        _, r2 = _make_product_with_resources(1, suffix="B")
        r1[0].resource_pool.position = 1; r1[0].resource_pool.save(update_fields=["position"])
        r2[0].resource_pool.position = 2; r2[0].resource_pool.save(update_fields=["position"])
        start = timezone.now() + timedelta(days=1)
        b = create_reservation(borrower, [(r1[0], start, start + timedelta(days=1)),
                                          (r2[0], start, start + timedelta(days=1))])
        b.confirm()
        b.items.filter(resource=r1[0]).update(handed_out_at=timezone.now())
        Booking.objects.filter(id=b.id).update(status=Booking.Status.HANDED_OUT, resource_pool=None)
        Strike.objects.create(user=borrower, reason="late", issued_by=lender, booking=b,
                              expires_at=timezone.now() + timedelta(days=30))
        code = b.code

        created = split_multi_pool_bookings(Booking, BookingItem, ResourcePool)

        self.assertEqual(created, 1)
        b.refresh_from_db()
        self.assertEqual(b.code, code)
        self.assertEqual(b.resource_pool_id, r1[0].resource_pool_id)
        self.assertEqual(b.status, Booking.Status.HANDED_OUT)
        self.assertEqual(b.strikes.count(), 1)
        other = Booking.objects.exclude(id=b.id).exclude(status="cart").get(borrower=borrower)
        self.assertEqual(other.resource_pool_id, r2[0].resource_pool_id)
        self.assertEqual(other.status, Booking.Status.CONFIRMED)   # nothing out in pool B
        self.assertNotEqual(other.code, code)
        self.assertEqual(other.checkout_id, b.checkout_id)
        self.assertIsNotNone(other.confirmation_mailed_at)          # no resend

    def test_single_pool_booking_gets_pool_set_and_carts_untouched(self):
        from lending.splitting import split_multi_pool_bookings
        borrower = User.objects.create_user(username="bob")
        _, r1 = _make_product_with_resources(1)
        start = timezone.now() + timedelta(days=1)

        pending = create_reservation(borrower, [(r1[0], start, start + timedelta(days=1))])
        Booking.objects.filter(id=pending.id).update(resource_pool=None)

        confirmed = create_reservation(
            borrower, [(r1[0], start + timedelta(days=10), start + timedelta(days=11))]
        )
        confirmed.confirm()
        Booking.objects.filter(id=confirmed.id).update(resource_pool=None)

        cart = create_reservation(
            borrower, [(r1[0], start + timedelta(days=20), start + timedelta(days=21))],
            status=Booking.Status.CART,
        )
        Booking.objects.filter(id=cart.id).update(resource_pool=None)

        created = split_multi_pool_bookings(Booking, BookingItem, ResourcePool)

        self.assertEqual(created, 0)

        pending.refresh_from_db()
        self.assertEqual(pending.resource_pool_id, r1[0].resource_pool_id)
        self.assertIsNone(pending.confirmed_at)   # pending stays unconfirmed

        confirmed.refresh_from_db()
        self.assertEqual(confirmed.resource_pool_id, r1[0].resource_pool_id)
        self.assertIsNotNone(confirmed.confirmed_at)
        self.assertEqual(confirmed.confirmed_at, confirmed.updated_at)
        self.assertEqual(confirmed.confirmation_mailed_at, confirmed.updated_at)

        cart.refresh_from_db()
        self.assertIsNone(cart.resource_pool_id)   # carts left untouched


class BorrowerBookingPoolTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice")
        _, res = _make_product_with_resources(1)
        self.resource = res[0]
        self.pool = self.resource.resource_pool
        self.pool.address = "Seminarstr. 20\n49074 Osnabrück"
        self.pool.room = "1.01"
        self.pool.accent_color = "sky"
        self.pool.opening_hours = {"mon": [["09:00", "17:00"]]}
        self.pool.closed_weekdays = [5, 6]
        self.pool.save()
        start = timezone.now() + timedelta(days=2)
        self.booking = create_reservation(self.user, [(self.resource, start, start + timedelta(days=1))])
        self.client.force_login(self.user)

    def _mine(self):
        data = self.client.get("/api/bookings/").data
        rows = data["results"] if isinstance(data, dict) else data
        return next(b for b in rows if b["id"] == self.booking.id)

    def test_list_carries_pool_details(self):
        pool = self._mine()["pool"]
        self.assertEqual(pool["id"], self.pool.id)
        self.assertEqual(pool["room"], "1.01")
        self.assertIn("Osnabrück", pool["address"])
        self.assertEqual(pool["accent_color"], "sky")
        self.assertEqual(pool["opening_hours"], {"mon": [["09:00", "17:00"]]})
        self.assertEqual(pool["closed_weekdays"], [5, 6])

    def test_detail_by_code_carries_pool(self):
        res = self.client.get("/api/bookings/by-code/", {"code": self.booking.code})
        self.assertEqual(res.data["pool"]["id"], self.pool.id)

    def test_legacy_booking_without_pool_falls_back_to_item_pool(self):
        Booking.objects.filter(id=self.booking.id).update(resource_pool=None)
        self.assertEqual(self._mine()["pool"]["id"], self.pool.id)

    def test_list_query_count_does_not_grow_per_booking(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get("/api/bookings/")
            return len(ctx)

        one = count()
        start = timezone.now() + timedelta(days=10)
        for i in range(3):
            day = start + timedelta(days=i * 2)
            create_reservation(self.user, [(self.resource, day, day + timedelta(days=1))])
        self.assertEqual(count(), one)

    def test_cart_has_no_pool(self):
        Booking.objects.filter(id=self.booking.id).update(status=Booking.Status.CART)
        from lending.serializers import BookingSerializer
        self.booking.refresh_from_db()
        self.assertIsNone(BookingSerializer(self.booking).data["pool"])

    def test_booking_without_pool_and_items_has_null_pool(self):
        Booking.objects.filter(id=self.booking.id).update(resource_pool=None)
        BookingItem.objects.filter(booking=self.booking).delete()
        self.assertIsNone(self._mine()["pool"])


class AdminPoolScopeTests(APITestCase):
    """"My pools" default scope for admins assigned as lenders (view filter).

    Pools A/B are active, C is inactive. The scoped admin manages A and C; the
    plain admin manages nothing; the lender manages A.
    """

    def setUp(self):
        self.borrower = User.objects.create_user(username="scope-borrower")
        self.scoped_admin = User.objects.create_user(
            username="scoped-admin", is_staff=True, is_superuser=True
        )
        self.plain_admin = User.objects.create_user(
            username="plain-admin", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="scope-lender")
        pt = ProductType.objects.create(name="ScopeType")
        self.product = Product.objects.create(product_type=pt, title="Scope cam")
        self.pool_a = ResourcePool.objects.create(
            name="Scope A", pool_id="SA", closed_weekdays=[], max_booking_months=0
        )
        self.pool_b = ResourcePool.objects.create(
            name="Scope B", pool_id="SB", closed_weekdays=[], max_booking_months=0
        )
        self.pool_c = ResourcePool.objects.create(
            name="Scope C", pool_id="SC", closed_weekdays=[], max_booking_months=0,
            is_active=False,
        )
        for pool in (self.pool_a, self.pool_c):
            make_lender(self.scoped_admin, pool)
        make_lender(self.lender, self.pool_a)

        def res(pool, n):
            return Resource.objects.create(
                product=self.product, resource_pool=pool,
                inventory_number=f"{pool.pool_id}-{n}", qr_code_id=f"QR-{pool.pool_id}-{n}",
            )

        self.res_a1, self.res_a2 = res(self.pool_a, 1), res(self.pool_a, 2)
        self.res_b1, self.res_b2 = res(self.pool_b, 1), res(self.pool_b, 2)
        now = timezone.now()
        later = now + timedelta(days=10)
        self.pending_a = create_reservation(
            self.borrower, [(self.res_a1, later, later + timedelta(days=1))]
        )
        self.pending_b = create_reservation(
            self.borrower, [(self.res_b1, later, later + timedelta(days=1))]
        )
        # Confirmed, starting now → today's pickups.
        self.confirmed_a = create_reservation(
            self.borrower, [(self.res_a2, now, now + timedelta(days=2))],
            status=Booking.Status.CONFIRMED,
        )
        self.confirmed_b = create_reservation(
            self.borrower, [(self.res_b2, now, now + timedelta(days=2))],
            status=Booking.Status.CONFIRMED,
        )

    ALL = {"HTTP_X_POOL_SCOPE": "all"}

    def _get(self, user, url, params=None, **headers):
        self.client.force_login(user)
        response = self.client.get(url, params or {}, **headers)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def _booking_ids(self, user, params=None, **headers):
        body = self._get(user, "/api/manage/bookings/", params, **headers)
        return {b["id"] for b in body["results"]}

    # --- scope helper ---------------------------------------------------

    def _request(self, user, **meta):
        from rest_framework.test import APIRequestFactory

        request = APIRequestFactory().get("/", **meta)
        request.user = user
        return request

    def test_helper_three_user_kinds(self):
        from .scope import lending_scope_pool_ids

        a, b = self.pool_a.id, self.pool_b.id
        self.assertEqual(lending_scope_pool_ids(self._request(self.scoped_admin)), {a})
        self.assertEqual(
            lending_scope_pool_ids(self._request(self.scoped_admin, **self.ALL)), {a, b}
        )
        self.assertEqual(lending_scope_pool_ids(self._request(self.plain_admin)), {a, b})
        # The header never widens a lender's view.
        self.assertEqual(lending_scope_pool_ids(self._request(self.lender, **self.ALL)), {a})

    def test_admin_with_only_inactive_memberships_is_unscoped(self):
        from .scope import admin_scope_pool_ids

        self.pool_a.lender_group.members.remove(self.scoped_admin)
        self.assertIsNone(admin_scope_pool_ids(self._request(self.scoped_admin)))
        self.assertEqual(
            self._booking_ids(self.scoped_admin),
            {self.pending_a.id, self.pending_b.id, self.confirmed_a.id, self.confirmed_b.id},
        )

    # --- bookings list / count ------------------------------------------

    def test_bookings_list_scoped(self):
        mine = {self.pending_a.id, self.confirmed_a.id}
        every = mine | {self.pending_b.id, self.confirmed_b.id}
        self.assertEqual(self._booking_ids(self.scoped_admin), mine)
        self.assertEqual(self._booking_ids(self.scoped_admin, **self.ALL), every)
        self.assertEqual(self._booking_ids(self.plain_admin), every)
        self.assertEqual(self._booking_ids(self.lender, **self.ALL), mine)

    def test_explicit_pool_filter_still_reaches_other_pool(self):
        ids = self._booking_ids(self.scoped_admin, {"pool": self.pool_b.id})
        self.assertEqual(ids, {self.pending_b.id, self.confirmed_b.id})
        day = self._get(
            self.scoped_admin, "/api/manage/bookings/day/", {"pool": self.pool_b.id}
        )
        self.assertEqual([b["id"] for b in day["to_confirm"]], [self.pending_b.id])
        # Lenders stay forbidden from other pools, header or not.
        self.client.force_login(self.lender)
        res = self.client.get(
            "/api/manage/bookings/day/", {"pool": self.pool_b.id}, **self.ALL
        )
        self.assertEqual(res.status_code, 403)

    def test_day_lists_and_stats_scoped(self):
        url = "/api/manage/bookings/day/"
        day = self._get(self.scoped_admin, url)
        self.assertEqual([b["id"] for b in day["to_confirm"]], [self.pending_a.id])
        self.assertEqual([b["id"] for b in day["pickups"]], [self.confirmed_a.id])
        self.assertEqual(day["stats"]["to_confirm"], 1)
        self.assertEqual(day["stats"]["pickups"]["open"], 1)
        wide = self._get(self.scoped_admin, url, **self.ALL)
        self.assertEqual(wide["stats"]["to_confirm"], 2)
        self.assertEqual(wide["stats"]["pickups"]["open"], 2)
        self.assertEqual(self._get(self.plain_admin, url)["stats"]["to_confirm"], 2)
        self.assertEqual(
            self._get(self.lender, url, **self.ALL)["stats"]["to_confirm"], 1
        )

    def test_day_overdue_bucket_scoped(self):
        long_ago = timezone.now() - timedelta(days=5)
        res_a3 = Resource.objects.create(
            product=self.product, resource_pool=self.pool_a,
            inventory_number="SA-3", qr_code_id="QR-SA-3",
        )
        res_b3 = Resource.objects.create(
            product=self.product, resource_pool=self.pool_b,
            inventory_number="SB-3", qr_code_id="QR-SB-3",
        )
        overdue_a = create_reservation(
            self.borrower, [(res_a3, long_ago, long_ago + timedelta(days=1))],
            status=Booking.Status.CONFIRMED,
        )
        overdue_b = create_reservation(
            self.borrower, [(res_b3, long_ago, long_ago + timedelta(days=1))],
            status=Booking.Status.CONFIRMED,
        )
        url = "/api/manage/bookings/day/"

        def overdue(user, **headers):
            body = self._get(user, url, **headers)
            return {b["id"] for b in body["overdue"]}, body["stats"]["overdue"]

        self.assertEqual(overdue(self.scoped_admin), ({overdue_a.id}, 1))
        self.assertEqual(
            overdue(self.scoped_admin, **self.ALL), ({overdue_a.id, overdue_b.id}, 2)
        )
        self.assertEqual(overdue(self.plain_admin), ({overdue_a.id, overdue_b.id}, 2))
        self.assertEqual(overdue(self.lender, **self.ALL), ({overdue_a.id}, 1))

    def test_invalid_pool_param(self):
        # Day view: an unparsable ?pool= is a 400. The all-bookings list ignores
        # it and falls back to the scope (it never widens the view).
        self.client.force_login(self.scoped_admin)
        res = self.client.get("/api/manage/bookings/day/", {"pool": "abc"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            self._booking_ids(self.scoped_admin, {"pool": "abc"}),
            {self.pending_a.id, self.confirmed_a.id},
        )

    def test_calendar_scoped(self):
        today = timezone.localdate()
        params = {
            "from": today.isoformat(),
            "to": (today + timedelta(days=1)).isoformat(),
        }
        url = "/api/manage/bookings/calendar/"

        def pickups(user, **headers):
            days = self._get(user, url, params, **headers)["days"]
            return days[0]["pickups"] if days else 0

        self.assertEqual(pickups(self.scoped_admin), 1)
        self.assertEqual(pickups(self.scoped_admin, **self.ALL), 2)
        self.assertEqual(pickups(self.plain_admin), 2)
        self.assertEqual(pickups(self.lender, **self.ALL), 1)

    def test_scoped_admin_can_still_act_on_other_pool(self):
        self.client.force_login(self.scoped_admin)
        base = "/api/manage/bookings"
        self.assertEqual(
            self.client.get(f"{base}/{self.pending_b.id}/").status_code, 200
        )
        res = self.client.post(f"{base}/{self.pending_b.id}/confirm/")
        self.assertEqual(res.status_code, 200, res.content)
        res = self.client.post(f"{base}/{self.confirmed_b.id}/handout/")
        self.assertEqual(res.status_code, 200, res.content)
        res = self.client.get(f"{base}/by-code/", {"code": self.pending_b.code})
        self.assertEqual(res.status_code, 200)
        res = self.client.get(f"{base}/scan/", {"value": self.res_b1.qr_code_id})
        self.assertEqual(res.status_code, 200)
        res = self.client.get(
            "/api/manage/walkin/products/", {"pool": self.pool_b.id}
        )
        self.assertEqual(res.status_code, 200)

    # --- walk-in / stats ------------------------------------------------

    def test_walkin_context_scoped(self):
        url = "/api/manage/walkin/context/"

        def names(user, **headers):
            return [p["name"] for p in self._get(user, url, **headers)["pools"]]

        self.assertEqual(names(self.scoped_admin), ["Scope A"])
        self.assertEqual(names(self.scoped_admin, **self.ALL), ["Scope A", "Scope B"])
        self.assertEqual(names(self.plain_admin), ["Scope A", "Scope B"])
        self.assertEqual(names(self.lender, **self.ALL), ["Scope A"])

    def test_product_stats_scoped(self):
        url = "/api/manage/stats/products/"

        def pool_names(user, params=None, **headers):
            return [p["name"] for p in self._get(user, url, params, **headers)["pools"]]

        self.assertEqual(pool_names(self.scoped_admin), ["Scope A"])
        # Support view / plain admin: unchanged (every pool, incl. inactive).
        every = ["Scope A", "Scope B", "Scope C"]
        self.assertEqual(pool_names(self.scoped_admin, **self.ALL), every)
        self.assertEqual(pool_names(self.plain_admin), every)
        self.assertEqual(pool_names(self.lender, **self.ALL), ["Scope A"])

        def bookings(user, params=None, **headers):
            products = self._get(user, url, params, **headers)["products"]
            return {p["title"]: p["bookings"] for p in products}["Scope cam"]

        # Today's confirmed reservation in A (and B) fall in the default window.
        self.assertEqual(bookings(self.scoped_admin), 1)
        self.assertEqual(bookings(self.scoped_admin, **self.ALL), 2)
        self.assertEqual(bookings(self.plain_admin), 2)
        # Explicit pool filter to another pool still counts that pool.
        self.assertEqual(bookings(self.scoped_admin, {"pool": self.pool_b.id}), 1)

    def test_defect_stats_scoped(self):
        url = "/api/manage/stats/defects/"
        self.assertEqual(self._get(self.scoped_admin, url)["resources_total"], 2)
        self.assertEqual(
            self._get(self.scoped_admin, url, **self.ALL)["resources_total"], 4
        )
        self.assertEqual(
            self._get(self.scoped_admin, url, {"pool": self.pool_b.id})["resources_total"],
            2,
        )
        self.assertEqual(self._get(self.plain_admin, url)["resources_total"], 4)
        self.assertEqual(self._get(self.lender, url, **self.ALL)["resources_total"], 2)


class ManageBookingListOrderingTests(APITestCase):
    URL = "/api/manage/bookings/"

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        _, self.resources = _make_product_with_resources(6)
        self.base = timezone.make_aware(datetime(2030, 6, 10, 9, 0))
        self.client.force_login(self.admin)

    def _book(self, idx, start_day, days=1, user=None):
        start = self.base + timedelta(days=start_day)
        return create_reservation(
            user or self.borrower,
            [(self.resources[idx], start, start + timedelta(days=days))],
        )

    def _ids(self, **params):
        res = self.client.get(self.URL, params)
        self.assertEqual(res.status_code, 200, res.data)
        return [b["id"] for b in res.data["results"]]

    def test_default_orders_by_lending_start_desc(self):
        late = self._book(0, 10)
        early = self._book(1, 1)
        mid = self._book(2, 5)
        self.assertEqual(self._ids(), [late.id, mid.id, early.id])
        self.assertEqual(self._ids(ordering="start"), [late.id, mid.id, early.id])

    def test_ordering_created(self):
        late = self._book(0, 10)
        early = self._book(1, 1)
        self.assertEqual(self._ids(ordering="created"), [early.id, late.id])

    def test_start_uses_earliest_item_and_no_duplicates(self):
        start = self.base + timedelta(days=2)
        multi = create_reservation(
            self.borrower,
            [
                (self.resources[0], start + timedelta(days=5), start + timedelta(days=6)),
                (self.resources[1], start, start + timedelta(days=1)),
            ],
        )
        other = self._book(2, 4)
        ids = self._ids()
        self.assertEqual(ids, [other.id, multi.id])
        self.assertEqual(self._ids(search="GoPro"), [other.id, multi.id])

    def test_itemless_booking_sorts_last(self):
        late = self._book(0, 10)
        early = self._book(1, 1)
        empty = Booking.objects.create(
            borrower=self.borrower,
            status=Booking.Status.PENDING,
            resource_pool=self.resources[0].resource_pool,
        )
        self.assertEqual(self._ids(), [late.id, early.id, empty.id])

    def test_lender_search_distinct_and_ordered(self):
        lender = User.objects.create_user(username="lena")
        make_lender(lender, self.resources[0].resource_pool)
        start = self.base + timedelta(days=2)
        multi = create_reservation(
            self.borrower,
            [
                (self.resources[0], start + timedelta(days=5), start + timedelta(days=6)),
                (self.resources[1], start, start + timedelta(days=1)),
            ],
        )
        other = self._book(2, 4)
        self.client.force_login(lender)
        expected = [other.id, multi.id]
        self.assertEqual(self._ids(search="GoPro"), expected)
        self.assertEqual(self._ids(search="alice"), expected)

    def test_unknown_ordering_400(self):
        self.assertEqual(self.client.get(self.URL, {"ordering": "x"}).status_code, 400)

    def test_invalid_dates_400(self):
        for params in (
            {"from": "nope"},
            {"to": "2030-13-45"},
            {"from": "2030-06-20", "to": "2030-06-10"},
        ):
            self.assertEqual(self.client.get(self.URL, params).status_code, 400, params)

    def test_period_overlap_edges(self):
        # Range: 2030-06-20 .. 2030-06-22 (inclusive).
        before = self._book(0, 0)  # 06-10 -> 06-11, outside
        into = self._book(1, 9, days=2)  # 06-19 09:00 -> 06-21, ends inside
        spans = self._book(2, 5, days=20)  # spans the whole range
        inside = self._book(3, 11)  # 06-21
        last_day = self._book(4, 12)  # 06-22 09:00, inclusive end day
        after = self._book(5, 13)  # 06-23, outside
        got = set(self._ids(**{"from": "2030-06-20", "to": "2030-06-22"}))
        self.assertEqual(got, {into.id, spans.id, inside.id, last_day.id})
        # Only from: everything not ending before.
        got = set(self._ids(**{"from": "2030-06-23"}))
        self.assertEqual(got, {spans.id, last_day.id, after.id})
        # Only to: everything starting on/before.
        got = set(self._ids(**{"to": "2030-06-10"}))
        self.assertEqual(got, {before.id})

    def test_period_ends_exactly_at_from_midnight_excluded(self):
        end_at_midnight = create_reservation(
            self.borrower,
            [
                (
                    self.resources[0],
                    timezone.make_aware(datetime(2030, 6, 19, 9, 0)),
                    timezone.make_aware(datetime(2030, 6, 20, 0, 0)),
                )
            ],
        )
        self.assertNotIn(end_at_midnight.id, self._ids(**{"from": "2030-06-20"}))

    def test_combined_with_status_and_search(self):
        bob = User.objects.create_user(username="bob")
        a = self._book(0, 11)
        b = self._book(1, 11, user=bob)
        c = self._book(2, 30)
        b.status = Booking.Status.CONFIRMED
        b.save(update_fields=["status"])
        window = {"from": "2030-06-20", "to": "2030-06-22"}
        self.assertEqual(set(self._ids(**window)), {a.id, b.id})
        self.assertEqual(self._ids(status="confirmed", **window), [b.id])
        self.assertEqual(self._ids(search="bob", **window), [b.id])
        self.assertNotIn(c.id, self._ids(**window))

    def test_pool_scope_respected(self):
        own = self._book(0, 11)
        other_pool = ResourcePool.objects.create(name="Other", pool_id="Other")
        make_lender(self.admin, self.resources[0].resource_pool)
        outsider = Resource.objects.create(
            product=self.resources[0].product,
            resource_pool=other_pool,
            inventory_number="X-1",
            qr_code_id="QR-X1",
        )
        start = self.base + timedelta(days=12)
        hidden = Booking.objects.create(
            borrower=self.borrower, status=Booking.Status.PENDING,
            resource_pool=other_pool,
        )
        BookingItem.objects.create(
            booking=hidden, resource=outsider,
            period=DateTimeTZRange(start, start + timedelta(days=1)),
        )
        self.assertEqual(self._ids(), [own.id])
        res = self.client.get(self.URL, HTTP_X_POOL_SCOPE="all")
        self.assertEqual({b["id"] for b in res.data["results"]}, {own.id, hidden.id})


# --------------------------------------------------------------------------- #
# Lending-duration inheritance & enforcement (#109)
# --------------------------------------------------------------------------- #

def _aware(y, m, d, h=0, minute=0):
    return timezone.make_aware(datetime(y, m, d, h, minute))


class DurationResolutionTests(TestCase):
    """device → product → pool default → no limit, per unit (#109)."""

    def setUp(self):
        from .durations import effective_limits  # noqa: F401 (import check)

        self.pt = ProductType.objects.create(name="DurCam")
        self.pool = ResourcePool.objects.create(
            name="DurPool", pool_id="DurPool", closed_weekdays=[],
            max_booking_months=0,
        )

    def _resource(self, lending_type="days", product_kwargs=None, **kwargs):
        product = Product.objects.create(
            product_type=self.pt, title=f"P{Product.objects.count()}",
            lending_type=lending_type, **(product_kwargs or {}),
        )
        n = Resource.objects.count()
        return Resource.objects.create(
            product=product, resource_pool=self.pool,
            inventory_number=f"DUR-{n}", qr_code_id=f"QR-DUR-{n}", **kwargs,
        )

    def test_resource_value_wins(self):
        from .durations import effective_limits, effective_limits_detail

        self.pool.default_min_days, self.pool.default_max_days = 1, 14
        self.pool.save()
        r = self._resource(
            product_kwargs={"min_duration": 2, "max_duration": 7},
            min_duration=3, max_duration=10,
        )
        self.assertEqual(effective_limits(r), (3, 10))
        detail = effective_limits_detail(r)
        self.assertEqual(detail["min"], (3, "resource"))
        self.assertEqual(detail["max"], (10, "resource"))
        # What would apply without the device's own value.
        self.assertEqual(detail["inherited_min"], (2, "product"))
        self.assertEqual(detail["inherited_max"], (7, "product"))

    def test_product_value_when_resource_unset(self):
        from .durations import effective_limits_detail

        self.pool.default_max_days = 14
        self.pool.save()
        r = self._resource(product_kwargs={"max_duration": 7})
        detail = effective_limits_detail(r)
        self.assertEqual(detail["max"], (7, "product"))
        self.assertEqual(detail["min"], (None, "none"))

    def test_pool_default_days(self):
        from .durations import effective_limits_detail

        self.pool.default_min_days, self.pool.default_max_days = 2, 14
        self.pool.default_min_hours, self.pool.default_max_hours = 1, 4
        self.pool.save()
        r = self._resource("days")
        detail = effective_limits_detail(r)
        self.assertEqual(detail["min"], (2, "pool"))
        self.assertEqual(detail["max"], (14, "pool"))

    def test_pool_default_hours_for_hourly_product(self):
        from .durations import effective_limits

        self.pool.default_min_days, self.pool.default_max_days = 2, 14
        self.pool.default_min_hours, self.pool.default_max_hours = 1, 4
        self.pool.save()
        self.assertEqual(effective_limits(self._resource("hours")), (1, 4))

    def test_resource_and_product_values_in_hours(self):
        from .durations import effective_limits

        self.pool.default_max_hours = 4
        self.pool.save()
        r = self._resource("hours", product_kwargs={"min_duration": 2}, max_duration=6)
        self.assertEqual(effective_limits(r), (2, 6))

    def test_no_limit_anywhere(self):
        from .durations import effective_limits, effective_limits_detail

        r = self._resource()
        self.assertEqual(effective_limits(r), (None, None))
        self.assertEqual(effective_limits_detail(r)["max"], (None, "none"))

    def test_bulk_limits_use_constant_queries(self):
        from .durations import limits_for_resources

        self.pool.default_max_days = 5
        self.pool.save()
        first = self._resource()
        for i in range(10):
            Resource.objects.create(
                product=first.product, resource_pool=self.pool,
                inventory_number=f"BULK-{i}", qr_code_id=f"QR-BULK-{i}",
                max_duration=(i or None),
            )
        with self.assertNumQueries(2):
            limits = limits_for_resources(
                first.product, Resource.objects.filter(product=first.product)
            )
        self.assertEqual(limits[first.id], (self.pool.id, None, 5))
        self.assertEqual(len(limits), 11)


class PeriodLengthTests(TestCase):
    """The server counts a span like the calendars do (#109)."""

    def test_days_are_start_inclusive_calendar_days(self):
        from .durations import period_length

        # A date-only selection 1st..3rd arrives as [1st 00:00, 4th 00:00).
        self.assertEqual(
            period_length("days", _aware(2099, 5, 1), _aware(2099, 5, 4)), 3
        )
        # A single day.
        self.assertEqual(
            period_length("days", _aware(2099, 5, 1), _aware(2099, 5, 2)), 1
        )
        # A datetime span counts every local calendar day it touches.
        self.assertEqual(
            period_length("days", _aware(2099, 5, 1, 15), _aware(2099, 5, 2, 9)), 2
        )

    def test_hours_are_whole_started_hours(self):
        from .durations import period_length

        self.assertEqual(
            period_length("hours", _aware(2099, 5, 1, 10), _aware(2099, 5, 1, 13)), 3
        )
        self.assertEqual(
            period_length("hours", _aware(2099, 5, 1, 10), _aware(2099, 5, 1, 10, 30)), 1
        )

    def test_hours_follow_wall_clock_slots_on_dst_fall_back(self):
        from .durations import period_length

        # 25 Oct 2026, Europe/Berlin: 03:00 CEST → 02:00 CET. Six hours elapse
        # between 00:00 and 05:00, but the hourly grid shows five slots.
        start, end = _aware(2026, 10, 25, 0), _aware(2026, 10, 25, 5)
        from datetime import timezone as dt_timezone

        utc = dt_timezone.utc
        self.assertEqual(end.astimezone(utc) - start.astimezone(utc), timedelta(hours=6))
        self.assertEqual(period_length("hours", start, end), 5)
        # Same result for UTC / fixed-offset bounds as the API parses them.
        self.assertEqual(
            period_length("hours", start.astimezone(utc), end.astimezone(utc)), 5
        )
        # A daily span over that day is still one day.
        self.assertEqual(
            period_length("days", start, _aware(2026, 10, 26)), 1
        )

    def test_range_text(self):
        from .durations import format_range

        self.assertEqual(format_range(1, 7, "days"), "1–7 days")
        self.assertEqual(format_range(2, None, "days"), "at least 2 days")
        self.assertEqual(format_range(None, 1, "days"), "at most 1 day")
        self.assertEqual(format_range(None, 4, "hours"), "at most 4 hours")
        self.assertEqual(format_range(3, 3, "hours"), "3 hours")
        self.assertEqual(format_range(None, None, "days"), "no limit")


class CartDurationEnforcementTests(APITestCase):
    """The cart only allocates units whose effective limits admit the length."""

    def setUp(self):
        self.user = User.objects.create_user(username="durpat")
        self.product, self.pool1, self.pool2, self.r1, self.r2 = _two_pool_product()
        self.client.force_login(self.user)

    def _add(self, start, end, **extra):
        return self.client.post(
            "/api/cart/items/",
            {"product": self.product.id, "start": start, "end": end, **extra},
            format="json",
        )

    def test_picks_a_unit_whose_pool_allows_the_length(self):
        # PoolOne is preferred by allocation order (lower id) but allows 3 days.
        self.pool1.default_max_days = 3
        self.pool1.save()
        res = self._add("2099-05-01", "2099-05-05")  # 5 days
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.data["items"][0]["pool_id"], self.pool2.id)

    def test_allocation_order_kept_when_both_fit(self):
        self.pool1.default_max_days = 7
        self.pool1.save()
        res = self._add("2099-05-01", "2099-05-05")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.data["items"][0]["pool_id"], self.pool1.id)

    def test_refused_with_clear_message_when_no_free_unit_fits(self):
        self.product.max_duration = 3
        self.product.save()
        res = self._add("2099-05-01", "2099-05-05")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.data["detail"],
            "Lending duration for “Multi-pool camera”: at most 3 days "
            "(selected: 5 days).",
        )
        self.assertFalse(BookingItem.objects.exists())

    def test_message_lists_pools_when_their_ranges_differ(self):
        self.pool1.default_max_days = 3
        self.pool1.save()
        self.r2.min_duration, self.r2.max_duration = 2, 4
        self.r2.save()
        res = self._add("2099-05-01", "2099-05-05")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.data["detail"],
            "Lending duration for “Multi-pool camera”: PoolOne at most 3 days, "
            "PoolTwo 2–4 days (selected: 5 days).",
        )

    def test_minimum_is_enforced(self):
        self.product.min_duration = 2
        self.product.save()
        res = self._add("2099-05-01", "2099-05-01")
        self.assertEqual(res.status_code, 409)
        self.assertIn("at least 2 days (selected: 1 day)", res.data["detail"])
        self.assertEqual(self._add("2099-05-01", "2099-05-02").status_code, 201)

    def test_unavailable_message_unchanged_when_nothing_is_free(self):
        self.product.max_duration = 3
        self.product.save()
        self.r1.status = self.r2.status = Resource.Status.DEFECTIVE
        self.r1.save()
        self.r2.save()
        res = self._add("2099-05-01", "2099-05-05")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.data["detail"], "This product is not available in the selected period."
        )

    def test_hourly_limit_from_pool_hours_default(self):
        self.product.lending_type = Product.LendingType.HOURS
        self.product.save()
        for pool in (self.pool1, self.pool2):
            pool.default_max_hours = 2
            pool.default_max_days = 30  # ignored for an hourly product
            pool.save()
        res = self._add("2099-05-01T10:00:00", "2099-05-01T13:00:00")
        self.assertEqual(res.status_code, 409)
        self.assertIn("at most 2 hours (selected: 3 hours)", res.data["detail"])
        ok = self._add("2099-05-01T10:00:00", "2099-05-01T12:00:00")
        self.assertEqual(ok.status_code, 201, ok.content)

    def test_plus_one_on_cart_line_is_checked_too(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool1,
            inventory_number="PoolOne-002", qr_code_id="QR-PoolOne-002",
        )
        res = self._add("2099-05-01", "2099-05-05")
        item_id = res.data["items"][0]["id"]
        # Limits change after the line was added; the "+1" re-checks them.
        self.product.max_duration = 3
        self.product.save()
        plus = self.client.post(f"/api/cart/items/{item_id}/", format="json")
        self.assertEqual(plus.status_code, 409)
        self.assertIn("at most 3 days", plus.data["detail"])

    def test_range_availability_counts_only_fitting_units(self):
        self.pool1.default_max_days = 3
        self.pool1.save()
        res = self.client.get(
            f"/api/products/{self.product.id}/availability/",
            {"start": "2099-05-01", "end": "2099-05-05"},
        )
        self.assertEqual(res.data, {**res.data, "total": 2, "available": 1})
        pools = self.client.get(
            f"/api/products/{self.product.id}/availability/pools/",
            {"start": "2099-05-01", "end": "2099-05-05"},
        ).data["pools"]
        by_id = {p["pool_id"]: p["available"] for p in pools}
        self.assertEqual(by_id, {self.pool1.id: 0, self.pool2.id: 1})

    def test_existing_items_are_untouched_by_new_limits(self):
        res = self._add("2099-05-01", "2099-05-05")
        self.assertEqual(res.status_code, 201)
        self.product.max_duration = 1
        self.product.save()
        cart = self.client.get("/api/cart/").data["cart"]
        self.assertEqual(len(cart["items"]), 1)
        submit = self.client.post("/api/cart/submit/", {}, format="json")
        self.assertEqual(submit.status_code, 201, submit.content)

    def test_hourly_calendar_gets_effective_limits_of_scoped_pools(self):
        self.product.lending_type = Product.LendingType.HOURS
        self.product.save()
        self.pool1.default_min_hours, self.pool1.default_max_hours = 2, 3
        self.pool1.save()
        self.pool2.default_max_hours = 6
        self.pool2.save()
        url = f"/api/products/{self.product.id}/availability/hours/"
        both = self.client.get(url, {"date": "2099-05-01"}).data
        # Widest frame across the bookable pools.
        self.assertEqual((both["min_hours"], both["max_hours"]), (None, 6))
        one = self.client.get(url, {"date": "2099-05-01", "pool": self.pool1.id}).data
        self.assertEqual((one["min_hours"], one["max_hours"]), (2, 3))


class SetDurationTests(APITestCase):
    """Sets: the most restricted product drives; the cart checks each product."""

    def setUp(self):
        from catalog.models import ProductSet

        self.user = User.objects.create_user(username="setdur")
        self.client.force_login(self.user)
        self.pool = ResourcePool.objects.create(
            name="SetPool", pool_id="SETP", closed_weekdays=[], max_booking_months=0,
            default_max_days=3,
        )
        open_pool(self.pool)
        pt = ProductType.objects.create(name="SetDurType")
        self.cam = Product.objects.create(
            product_type=pt, title="SetCam", lending_type="days", max_duration=5,
        )
        self.tripod = Product.objects.create(
            product_type=pt, title="SetTripod", lending_type="days",
        )
        for i, product in enumerate((self.cam, self.tripod)):
            Resource.objects.create(
                product=product, resource_pool=self.pool,
                inventory_number=f"SETP-{i}", qr_code_id=f"QR-SETP-{i}",
            )
        self.set = ProductSet.objects.create(name="DurKit", resource_pool=self.pool)
        self.set.products.add(self.cam, self.tripod)

    def test_set_detail_uses_effective_limits(self):
        data = self.client.get(f"/api/sets/{self.set.id}/").data
        # SetCam 5 (own) vs SetTripod 3 (pool default) → 3.
        self.assertEqual(data["max_duration"], 3)
        self.assertEqual(data["effective_max_duration"], 3)
        self.assertIsNone(data["effective_min_duration"])

    def test_set_add_to_cart_refuses_too_long(self):
        res = self.client.post(
            "/api/cart/sets/",
            {"set": self.set.id, "start": "2099-05-01", "end": "2099-05-04"},
            format="json",
        )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.data["detail"],
            "Lending duration for “SetTripod”: at most 3 days (selected: 4 days).",
        )
        self.assertFalse(BookingItem.objects.exists())

    def test_set_hourly_view_uses_effective_limits(self):
        self.pool.default_max_hours = 2
        self.pool.save()
        room = Product.objects.create(
            product_type=self.cam.product_type, title="SetRoom", lending_type="hours",
        )
        Resource.objects.create(
            product=room, resource_pool=self.pool,
            inventory_number="SETP-room", qr_code_id="QR-SETP-room",
        )
        self.set.products.add(room)
        data = self.client.get(
            f"/api/sets/{self.set.id}/availability/hours/", {"date": "2099-05-01"}
        ).data
        # Room 2 h (pool) is tighter than the daily products (3 days = 72 h).
        self.assertEqual(data["max_hours"], 2)


class WalkinDurationTests(APITestCase):
    """Walk-in: limits never block; a period outside them is flagged (#87)."""

    def setUp(self):
        self.lender = User.objects.create_user(username="durlen")
        self.borrower = User.objects.create_user(username="durbor")
        self.pool = ResourcePool.objects.create(
            name="DurDesk", pool_id="DURDESK", closed_weekdays=[],
            max_booking_months=0, default_max_days=2,
        )
        make_lender(self.lender, self.pool)
        pt = ProductType.objects.create(name="DurWalkType")
        self.product = Product.objects.create(
            product_type=pt, title="DurGoPro", lending_type="days",
        )
        self.resource = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DURDESK-1", qr_code_id="QR-DURDESK-1",
        )
        self.client.force_login(self.lender)
        self.today = timezone.localdate()

    def _post(self, days, **extra):
        end = self.today + timedelta(days=days - 1)
        item = {
            "product": self.product.id,
            "start": self.today.isoformat(),
            "end": end.isoformat(),
        }
        item.update(extra.pop("item", {}))
        payload = {
            "borrower": self.borrower.id, "pool": self.pool.id,
            "hand_out": True, "items": [item], **extra,
        }
        return self.client.post("/api/manage/walkin/", payload, format="json")

    def test_within_limit_is_not_flagged(self):
        res = self._post(2)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertFalse(res.data["duration_override"])
        self.assertFalse(Booking.objects.get().duration_override)

    def test_exceeding_limit_succeeds_and_is_flagged(self):
        res = self._post(4)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertNotIn("duration_limit_exceeded", res.data)
        self.assertTrue(res.data["duration_override"])
        self.assertTrue(Booking.objects.get().duration_override)

    def test_override_hands_out_the_unit_with_the_largest_max(self):
        self.resource.max_duration = 1
        self.resource.save()
        wider = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DURDESK-3", qr_code_id="QR-DURDESK-3", max_duration=3,
            condition_rating=1,  # worse condition: allocation order would skip it
        )
        res = self._post(5)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(Booking.objects.get().items.get().resource, wider)

    def test_override_prefers_an_unlimited_unit(self):
        self.pool.default_max_days = None
        self.pool.save()
        self.product.max_duration = 2
        self.product.save()
        self.resource.max_duration = 3
        self.resource.save()
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DURDESK-4", qr_code_id="QR-DURDESK-4", min_duration=9,
            condition_rating=1,
        )
        # 5 days: DURDESK-1 max 3, DURDESK-4 min 9 (max from product: 2).
        res = self._post(5)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(Booking.objects.get().items.get().resource, self.resource)

    def _hourly_post(self, hours, **extra):
        self.product.lending_type = Product.LendingType.HOURS
        self.product.save()
        self.pool.default_max_hours = 3
        self.pool.save()
        start = timezone.make_aware(
            datetime.combine(self.today + timedelta(days=1), time(10, 0))
        )
        end = start + timedelta(hours=hours)
        payload = {
            "borrower": self.borrower.id, "pool": self.pool.id, "hand_out": False,
            "items": [{
                "product": self.product.id,
                "start": start.isoformat(), "end": end.isoformat(),
            }],
            **extra,
        }
        return self.client.post("/api/manage/walkin/", payload, format="json")

    def test_hourly_walkin_with_datetimes_within_max(self):
        res = self._hourly_post(3)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertFalse(res.data["duration_override"])
        item = Booking.objects.get().items.get()
        self.assertEqual(item.period.upper - item.period.lower, timedelta(hours=3))

    def test_hourly_walkin_with_datetimes_over_max(self):
        res = self._hourly_post(4)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.data["duration_override"])

    def test_override_proceeds_and_is_recorded(self):
        res = self._post(4)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.data["duration_override"])
        booking = Booking.objects.get()
        self.assertTrue(booking.duration_override)
        self.assertEqual(booking.items.get().resource, self.resource)

    def test_chosen_unit_with_own_limit_is_flagged(self):
        self.resource.max_duration = 1
        self.resource.save()
        res = self._post(2, item={"resource": self.resource.id})
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(Booking.objects.get().duration_override)

    def test_auto_pick_prefers_a_fitting_unit(self):
        roomy = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DURDESK-2", qr_code_id="QR-DURDESK-2", max_duration=10,
        )
        res = self._post(4)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertFalse(res.data["duration_override"])
        self.assertEqual(Booking.objects.get().items.get().resource, roomy)

    def test_walkin_products_expose_limits(self):
        data = self.client.get(
            "/api/manage/walkin/products/", {"pool": self.pool.id}
        ).data["products"]
        self.assertEqual(data[0]["effective_min_duration"], None)
        self.assertEqual(data[0]["effective_max_duration"], 2)

    def test_walkin_resources_expose_limits(self):
        self.resource.min_duration = 1
        self.resource.save()
        data = self.client.get(
            "/api/manage/walkin/resources/",
            {
                "pool": self.pool.id, "product": self.product.id,
                "start": self.today.isoformat(), "end": self.today.isoformat(),
            },
        ).data["resources"]
        self.assertEqual(
            (data[0]["effective_min_duration"], data[0]["effective_max_duration"]),
            (1, 2),
        )


class DurationMessageTranslationTests(APITestCase):
    """Duration and availability refusals are localized (#109)."""

    def test_units_singular_and_plural_in_german(self):
        from django.utils import translation

        from .durations import format_range

        with translation.override("de"):
            self.assertEqual(format_range(None, 1, "days"), "höchstens 1 Tag")
            self.assertEqual(format_range(None, 3, "days"), "höchstens 3 Tage")
            self.assertEqual(format_range(2, None, "hours"), "mindestens 2 Stunden")
            self.assertEqual(format_range(1, 1, "hours"), "1 Stunde")
            self.assertEqual(format_range(1, 7, "days"), "1–7 Tage")
            self.assertEqual(format_range(None, None, "days"), "keine Begrenzung")

    def test_limit_message_in_german(self):
        from django.utils import translation

        from .durations import limit_message

        product, _p1, _p2, _r1, _r2 = _two_pool_product()
        with translation.override("de"):
            text = limit_message(
                product, [{"pool_name": "PoolOne", "min": None, "max": 3}], 1
            )
        self.assertEqual(
            text,
            "Ausleihdauer für „Multi-pool camera“: höchstens 3 Tage (gewählt: 1 Tag).",
        )

    def test_not_available_in_german(self):
        user = User.objects.create_user(username="i18npat")
        product, _p1, _p2, r1, r2 = _two_pool_product()
        r1.status = r2.status = Resource.Status.DEFECTIVE
        r1.save()
        r2.save()
        self.client.force_login(user)
        res = self.client.post(
            "/api/cart/items/",
            {"product": product.id, "start": "2099-05-01", "end": "2099-05-02"},
            format="json", HTTP_ACCEPT_LANGUAGE="de",
        )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.data["detail"], "Dieses Produkt ist im gewählten Zeitraum nicht verfügbar."
        )


class RebookPrefersFittingUnitTests(TestCase):
    """System rebookings prefer a replacement whose limits fit, never refuse (#109)."""

    def setUp(self):
        self.borrower = User.objects.create_user(username="rebookfit")
        self.pool = ResourcePool.objects.create(
            name="FitPool", pool_id="FITPOOL", closed_weekdays=[], max_booking_months=0,
        )
        pt = ProductType.objects.create(name="FitType")
        self.product = Product.objects.create(product_type=pt, title="FitCam")
        self.broken = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="FIT-1", qr_code_id="QR-FIT-1",
        )
        # Lower id than ``fitting`` → first in plain order, but too short.
        self.short = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="FIT-2", qr_code_id="QR-FIT-2", max_duration=1,
        )
        self.fitting = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="FIT-3", qr_code_id="QR-FIT-3",
        )
        start = timezone.now() + timedelta(days=10)
        self.booking = Booking.objects.create(
            borrower=self.borrower, status=Booking.Status.CONFIRMED,
            resource_pool=self.pool,
        )
        self.item = BookingItem.objects.create(
            booking=self.booking, resource=self.broken,
            period=DateTimeTZRange(start, start + timedelta(days=3)),
        )

    def test_defect_rebook_prefers_fitting_unit(self):
        from .services import mark_resource_defective

        mark_resource_defective(self.broken, "broken")
        self.item.refresh_from_db()
        self.assertEqual(self.item.resource, self.fitting)

    def test_defect_rebook_never_refuses(self):
        from .services import mark_resource_defective

        self.fitting.delete()
        result = mark_resource_defective(self.broken, "broken")
        self.item.refresh_from_db()
        self.assertEqual(result["rebooked"], 1)
        self.assertEqual(self.item.resource, self.short)

    def test_missing_rebook_prefers_fitting_unit(self):
        from .services import _rebook_missing_item

        self.assertTrue(_rebook_missing_item(self.item))
        self.item.refresh_from_db()
        self.assertEqual(self.item.resource, self.fitting)


class WalkinRequiredNoteTests(APITestCase):
    def setUp(self):
        self.lender = User.objects.create_user(username="notelen")
        self.borrower = User.objects.create_user(username="notebor")
        self.pool = ResourcePool.objects.create(
            name="NoteDesk", pool_id="NOTEDESK", closed_weekdays=[],
            max_booking_months=0, require_booking_note=True,
        )
        make_lender(self.lender, self.pool)
        pt = ProductType.objects.create(name="NoteType")
        self.product = Product.objects.create(
            product_type=pt, title="NoteCam", lending_type="days"
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="NOTE-1", qr_code_id="QR-NOTE-1",
        )
        self.client.force_login(self.lender)

    def _post(self, **extra):
        today = timezone.localdate()
        payload = {
            "borrower": self.borrower.id, "pool": self.pool.id, "hand_out": True,
            "items": [{
                "product": self.product.id, "start": today.isoformat(),
                "end": today.isoformat(),
            }],
            **extra,
        }
        return self.client.post("/api/manage/walkin/", payload, format="json")

    def test_missing_note_rejected(self):
        for extra in ({}, {"note": "   "}):
            res = self._post(**extra)
            self.assertEqual(res.status_code, 400)
            self.assertTrue(res.data["note_required"])
            self.assertEqual(res.data["detail"], "A note is required for this pool.")
        self.assertFalse(Booking.objects.exists())

    def test_note_accepted(self):
        res = self._post(note="For the seminar")
        self.assertEqual(res.status_code, 201, res.content)

    def test_pool_without_setting_needs_no_note(self):
        self.pool.require_booking_note = False
        self.pool.save()
        self.assertEqual(self._post().status_code, 201)

    def test_context_exposes_setting(self):
        pools = self.client.get("/api/manage/walkin/context/").json()["pools"]
        self.assertTrue(pools[0]["require_booking_note"])


class WalkinProductGroupsTests(APITestCase):
    def setUp(self):
        from catalog.models import Category, Section

        self.lender = User.objects.create_user(username="grplen")
        self.pool = ResourcePool.objects.create(
            name="GrpDesk", pool_id="GRPDESK", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.lender, self.pool)
        self.pt = ProductType.objects.create(name="GrpType")
        self.cam = Category.objects.create(name="Kameras")
        self.video = Category.objects.create(name="Video", parent=self.cam)
        self.audio = Category.objects.create(name="Audio")
        self.loose = Category.objects.create(name="Lose")
        self.s1 = Section.objects.create(title="Medien", position=0)
        self.s1.categories.add(self.cam, self.audio)
        self.s1.category_order = [self.audio.id, self.cam.id]
        self.s1.save()
        self.s2 = Section.objects.create(title="Technik", position=1)
        self.s2.categories.add(self.audio)
        self.client.force_login(self.lender)

    def _product(self, title, *cats):
        p = Product.objects.create(product_type=self.pt, title=title)
        p.categories.set(cats)
        Resource.objects.create(
            product=p, resource_pool=self.pool,
            inventory_number=f"GRP-{title}", qr_code_id=f"QR-GRP-{title}",
        )
        return p

    def _groups(self):
        res = self.client.get(
            "/api/manage/walkin/products/", {"pool": self.pool.id}
        )
        return {r["title"]: r["groups"] for r in res.json()["products"]}

    def test_groups(self):
        self._product("A", self.cam)
        self._product("B", self.video)
        self._product("C", self.cam, self.audio)
        self._product("D", self.audio)
        self._product("E", self.loose)
        self._product("F")
        g = self._groups()
        self.assertEqual(g["A"][0]["key"], f"{self.s1.id}:{self.cam.id}")
        self.assertEqual(g["A"][0]["label"], "Medien › Kameras")
        self.assertEqual(g["B"][0]["label"], "Medien › Kameras › Video")
        self.assertEqual(
            [x["label"] for x in g["C"]],
            ["Medien › Audio", "Medien › Kameras", "Technik › Audio"],
        )
        self.assertEqual(
            [x["label"] for x in g["D"]], ["Medien › Audio", "Technik › Audio"]
        )
        self.assertEqual(g["E"][0]["label"], "Lose")
        self.assertEqual(g["E"][0]["key"], f"-:{self.loose.id}")
        self.assertEqual(g["F"], [])
        for rows in g.values():
            for x in rows:
                self.assertTrue(all(isinstance(i, int) for i in x["order"]))

    def test_trashed_category_excluded(self):
        self._product("A", self.cam)
        type(self.cam).objects.filter(pk=self.cam.pk).update(
            deleted_at=timezone.now()
        )
        self.assertEqual(self._groups()["A"], [])


class WalkinPeriodIssuesTests(APITestCase):
    """Closed days and opening hours at the walk-in desk (#87): reported by the
    resources endpoint, enforced for reservations, ignored for hand-outs."""

    def setUp(self):
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")
        # Closed on Sundays; open Mon–Sat 09–12 and 13–17 (lunch break).
        hours = [["09:00", "12:00"], ["13:00", "17:00"]]
        self.pool = ResourcePool.objects.create(
            name="DeskPool", pool_id="DESK", closed_weekdays=[6],
            max_booking_months=0,
            opening_hours={k: hours for k in ["mon", "tue", "wed", "thu", "fri", "sat"]},
        )
        make_lender(self.lender, self.pool)
        pt = ProductType.objects.create(name="Camera")
        self.daily = Product.objects.create(
            product_type=pt, title="Camera", lending_type="days"
        )
        self.hourly = Product.objects.create(
            product_type=pt, title="Room", lending_type="hours"
        )
        Resource.objects.create(
            product=self.daily, resource_pool=self.pool,
            inventory_number="DESK-001", qr_code_id="QR-1",
        )
        Resource.objects.create(
            product=self.hourly, resource_pool=self.pool,
            inventory_number="DESK-002", qr_code_id="QR-2",
        )
        today = timezone.localdate()
        # A Monday at least a week ahead; the Sunday before it is closed.
        self.monday = today + timedelta(days=7 + (7 - today.weekday()) % 7)
        self.sunday = self.monday - timedelta(days=1)
        self.client.force_login(self.lender)

    def _at(self, day, hh, mm=0):
        return timezone.make_aware(datetime.combine(day, time(hh, mm))).isoformat()

    def _issues(self, product, start, end):
        res = self.client.get(
            "/api/manage/walkin/resources/",
            {"pool": self.pool.id, "product": product.id, "start": start, "end": end},
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn("resources", res.json())
        return res.json()["issues"]

    def _create(self, product, start, end, hand_out):
        return self.client.post(
            "/api/manage/walkin/",
            {
                "borrower": self.borrower.id, "pool": self.pool.id,
                "hand_out": hand_out,
                "items": [{"product": product.id, "start": start, "end": end}],
            },
            format="json",
        )

    def test_context_exposes_opening_hours(self):
        pools = self.client.get("/api/manage/walkin/context/").json()["pools"]
        self.assertEqual(pools[0]["opening_hours"]["mon"][0], ["09:00", "12:00"])

    def test_open_days_have_no_issues(self):
        tue = self.monday + timedelta(days=1)
        self.assertEqual(
            self._issues(self.daily, self.monday.isoformat(), tue.isoformat()), []
        )

    def test_pickup_on_closed_weekday(self):
        self.assertEqual(
            self._issues(self.daily, self.sunday.isoformat(), self.monday.isoformat()),
            ["pickup_closed"],
        )

    def test_return_on_closed_weekday(self):
        saturday = self.sunday - timedelta(days=1)
        self.assertEqual(
            self._issues(self.daily, saturday.isoformat(), self.sunday.isoformat()),
            ["return_closed"],
        )

    def test_pool_block_closes_the_pickup_day(self):
        start = timezone.make_aware(datetime.combine(self.monday, time.min))
        Block.objects.create(
            resource_pool=self.pool,
            period=DateTimeTZRange(start, start + timedelta(days=1)),
        )
        tue = self.monday + timedelta(days=1)
        self.assertEqual(
            self._issues(self.daily, self.monday.isoformat(), tue.isoformat()),
            ["pickup_closed"],
        )

    def test_hourly_within_opening_hours(self):
        self.assertEqual(
            self._issues(self.hourly, self._at(self.monday, 9), self._at(self.monday, 12)),
            [],
        )

    def test_hourly_in_lunch_break_is_outside_opening_hours(self):
        self.assertEqual(
            self._issues(self.hourly, self._at(self.monday, 12), self._at(self.monday, 14)),
            ["outside_opening_hours"],
        )

    def test_hourly_end_after_closing_is_outside_opening_hours(self):
        self.assertEqual(
            self._issues(self.hourly, self._at(self.monday, 16), self._at(self.monday, 18)),
            ["outside_opening_hours"],
        )

    def test_daily_product_ignores_opening_hours(self):
        tue = self.monday + timedelta(days=1)
        self.assertNotIn(
            "outside_opening_hours",
            self._issues(self.daily, self._at(self.monday, 7), self._at(tue, 20)),
        )

    def test_reservation_on_closed_day_is_refused(self):
        res = self._create(
            self.daily, self.sunday.isoformat(), self.monday.isoformat(), hand_out=False
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(Booking.objects.exists())

    def test_reservation_outside_opening_hours_is_refused(self):
        res = self._create(
            self.hourly, self._at(self.monday, 12), self._at(self.monday, 14),
            hand_out=False,
        )
        self.assertEqual(res.status_code, 400, res.content)

    def test_reservation_on_open_days_is_created(self):
        res = self._create(
            self.hourly, self._at(self.monday, 9), self._at(self.monday, 11),
            hand_out=False,
        )
        self.assertEqual(res.status_code, 201, res.content)

    def test_hand_out_returning_on_closed_day_is_allowed(self):
        today = timezone.localdate()
        days_to_sunday = (6 - today.weekday()) % 7 or 7
        res = self._create(
            self.daily, today.isoformat(),
            (today + timedelta(days=days_to_sunday)).isoformat(), hand_out=True,
        )
        self.assertEqual(res.status_code, 201, res.content)

    def test_refusal_is_translated(self):
        from django.utils import translation

        from .services import WalkinPeriodError, create_walkin_booking

        start = timezone.make_aware(datetime.combine(self.sunday, time.min))
        with translation.override("de"):
            with self.assertRaises(WalkinPeriodError) as ctx:
                create_walkin_booking(
                    self.borrower, self.pool.id,
                    [(self.daily, start, start + timedelta(days=1), None)],
                    hand_out=False,
                )
        self.assertIn("Abholtag", str(ctx.exception))


class AdminNotePlacementTests(TestCase):
    """Admin notes sit where the reader needs them (PO feedback on #81–#83):
    closure reasons right after the greeting, the other notes before the
    contact paragraph — or before the bookings link where there is none."""

    def setUp(self):
        from catalog.models import NotificationSetting

        self.product, self.resources = _make_product_with_resources(2)
        self.pool = self.resources[0].resource_pool
        self.pool.address = "Building A"
        self.pool.phone = "0541-1234"
        self.pool.save()
        self.user = User.objects.create_user(
            username="alice", first_name="Alice", email="alice@example.org",
            language="en",
        )
        setting = NotificationSetting.load()
        setting.rescheduled_note_en = "RESCHEDULE-NOTE"
        setting.cancellation_note_en = "CANCEL-NOTE"
        setting.overdue_pickup_note_en = "REMIND-NOTE"
        setting.overdue_return_note_en = "RETURN-NOTE"
        setting.defect_note_en = "DEFECT-NOTE"
        setting.save()
        self.start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        self.end = self.start + timedelta(days=2)
        self.booking = create_reservation(
            self.user,
            [(self.resources[0], self.start, self.end)],
            status=Booking.Status.CONFIRMED,
        )
        self.item = self.booking.items.first()
        mail.outbox.clear()

    def _block(self):
        return Block(period=DateTimeTZRange(self.start, self.end))

    def _body(self):
        self.assertEqual(len(mail.outbox), 1)
        return mail.outbox[0].body

    def _assert_order(self, body, *parts):
        positions = [body.index(p) for p in parts]
        self.assertEqual(positions, sorted(positions), body)

    def test_rescheduled_reason_follows_greeting(self):
        from lending.notifications import send_booking_rescheduled

        new = DateTimeTZRange(
            self.start + timedelta(days=7), self.end + timedelta(days=7)
        )
        send_booking_rescheduled(
            self.booking, [(self.item, self.item.period, new)], self._block()
        )
        body = self._body()
        self.assertTrue(body.startswith("Hi Alice,\n\nRESCHEDULE-NOTE\n\nbecause of"), body)

    def test_cancellation_reason_follows_greeting(self):
        from lending.notifications import send_booking_cancelled_closure

        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        body = self._body()
        self.assertTrue(body.startswith("Hi Alice,\n\nCANCEL-NOTE\n\nbecause of"), body)

    def test_defect_note_before_contact_paragraph(self):
        from lending.notifications import send_defect_notice

        send_defect_notice(self.booking, [self.item])
        body = self._body()
        self._assert_order(
            body, "has become unavailable", "DigiLab-000", "DEFECT-NOTE",
            "Please contact the lending team to arrange", "Building A",
            "View your bookings",
        )
        self.assertIn("\n\nDEFECT-NOTE\n\nPlease contact", body)

    def test_missing_note_before_contact_paragraph(self):
        from lending.notifications import send_missing_product_notice

        send_missing_product_notice(self.booking, [self.item])
        body = self._body()
        self._assert_order(
            body, "may not be available", "DEFECT-NOTE",
            "Please contact the lending team before you come by", "Building A",
        )

    def test_reminder_note_before_bookings_link(self):
        from lending.notifications import send_overdue_pickup_reminder

        send_overdue_pickup_reminder(self.booking, [self.item])
        body = self._body()
        self._assert_order(
            body, "not been picked up yet", "0541-1234", "REMIND-NOTE",
            "View your bookings",
        )
        self.assertIn("\n\nREMIND-NOTE\n\nView your bookings", body)

    def test_empty_notes_leave_no_gaps(self):
        from catalog.models import NotificationSetting
        from lending.notifications import (
            send_booking_cancelled_closure,
            send_defect_notice,
            send_overdue_pickup_reminder,
            send_overdue_return_reminder,
        )

        setting = NotificationSetting.load()
        for f in (
            "rescheduled_note", "cancellation_note", "overdue_pickup_note",
            "overdue_return_note", "defect_note",
        ):
            setattr(setting, f"{f}_en", "")
            setattr(setting, f"{f}_de", "")
        setting.save()
        send_defect_notice(self.booking, [self.item])
        send_overdue_pickup_reminder(self.booking, [self.item])
        send_overdue_return_reminder(self.booking, [self.item])
        send_booking_cancelled_closure(self.booking, [self.item], self._block())
        for msg in mail.outbox:
            self.assertNotIn("\n\n\n", msg.body)
            self.assertNotIn("NOTE", msg.body)


class PickupReminderTests(TestCase):
    """Automatic pickup reminder one day before the pickup."""

    def setUp(self):
        from catalog.models import NotificationSetting

        self.product, self.resources = _make_product_with_resources(3)
        self.pool = self.resources[0].resource_pool
        self.pool.address = "Building A\n49074 Osnabrück"
        self.pool.room = "Room 1.01"
        self.pool.opening_hours = {"fri": [["09:00", "17:00"]]}
        self.pool.directions = "<p>North entrance</p>"
        self.pool.phone = "0541-1234"
        self.pool.email = "lab@uni.example"
        self.pool.email_note_de = "Nur für Studierende des Fachs XY."
        self.pool.save()
        self.user = User.objects.create_user(
            username="alice", first_name="Alice", email="alice@example.org",
            language="de",
        )
        setting = NotificationSetting.load()
        setting.pickup_reminder_note_de = "PICKUP-NOTE"
        setting.pickup_reminder_note_en = "PICKUP-NOTE-EN"
        setting.save()
        # Pickup Fri 1 May 2099; "now" is the day before, mid-morning.
        self.start = timezone.make_aware(timezone.datetime(2099, 5, 1))
        self.now = timezone.make_aware(timezone.datetime(2099, 4, 30, 10, 0))
        self.booking = self._book(self.resources[0], self.start)
        mail.outbox.clear()

    def _book(self, resource, start, status=Booking.Status.CONFIRMED, user=None):
        return self._mailed(create_reservation(
            user or self.user,
            [(resource, start, start + timedelta(days=2))],
            status=status,
        ))

    def _mailed(self, booking):
        """Mark the confirmation mail as sent (a reminder never precedes it)."""
        booking.confirmation_mailed_at = self.now - timedelta(days=3)
        booking.save(update_fields=["confirmation_mailed_at"])
        return booking

    def _run(self, now=None):
        from lending.services import send_pickup_reminders

        return send_pickup_reminders(now=now or self.now)

    def test_sends_full_pickup_details_in_german(self):
        self.assertEqual(self._run(), 1)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["alice@example.org"])
        self.assertEqual(
            msg.subject, f"Ausleihbar-Buchung {self.booking.code} — Abholung morgen"
        )
        body = msg.body
        self.assertTrue(body.startswith("Hallo Alice,\n\n"), body)
        self.assertIn(
            f"deine Buchung {self.booking.code} kann morgen abgeholt werden:", body
        )
        for text in (
            "Abholung bei DigiLab · Room 1.01", "GoPro (DigiLab-000)",
            "Fr., 01.05.2099 → Sa., 02.05.2099", "Adresse:", "49074 Osnabrück",
            "Öffnungszeiten:", "Fr: 09:00–17:00", "Wegbeschreibung:",
            "North entrance", "Kontakt: 0541-1234 / lab@uni.example",
            "Nur für Studierende des Fachs XY.", "/bookings", "— Ausleihbar",
        ):
            self.assertIn(text, body)
        positions = [
            body.index(p) for p in (
                "kann morgen", "Öffnungszeiten:", "Nur für Studierende",
                "PICKUP-NOTE", "Deine Buchungen ansehen",
            )
        ]
        self.assertEqual(positions, sorted(positions), body)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.pickup_reminded_at, self.now)

    def test_english_borrower(self):
        self.user.language = "en"
        self.user.save(update_fields=["language"])
        self._run()
        msg = mail.outbox[0]
        self.assertEqual(
            msg.subject, f"Ausleihbar booking {self.booking.code} — pickup tomorrow"
        )
        self.assertIn(f"your booking {self.booking.code} can be picked up tomorrow:", msg.body)
        self.assertIn("Opening hours:", msg.body)
        self.assertIn("PICKUP-NOTE-EN", msg.body)

    def test_sent_only_once(self):
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._run(self.now + timedelta(hours=1)), 0)
        self.assertEqual(len(mail.outbox), 1)

    def test_only_when_pickup_is_tomorrow(self):
        self.assertEqual(self._run(self.now - timedelta(days=1)), 0)  # in two days
        self.assertEqual(self._run(self.now + timedelta(days=1)), 0)  # today
        self.assertEqual(len(mail.outbox), 0)
        # Late in the evening before still counts as "tomorrow".
        late = timezone.make_aware(timezone.datetime(2099, 4, 30, 23, 30))
        self.assertEqual(self._run(late), 1)

    def test_only_confirmed_bookings(self):
        self.booking.status = Booking.Status.PENDING
        self.booking.save(update_fields=["status"])
        self.assertEqual(self._run(), 0)
        self.booking.status = Booking.Status.CANCELLED
        self.booking.save(update_fields=["status"])
        self.assertEqual(self._run(), 0)

    def test_not_for_handed_out_items(self):
        self.booking.items.update(handed_out_at=self.now)
        self.assertEqual(self._run(), 0)

    def test_earliest_active_pickup_decides(self):
        # A booking with an earlier, still-open item: its pickup is today
        # (overdue tomorrow), not tomorrow — no reminder.
        booking = self._mailed(create_reservation(
            self.user,
            [
                (self.resources[1], self.now - timedelta(hours=1), self.start),
                (self.resources[2], self.start, self.start + timedelta(days=1)),
            ],
            status=Booking.Status.CONFIRMED,
        ))
        self.assertEqual(self._run(), 1)  # only self.booking
        booking.refresh_from_db()
        self.assertIsNone(booking.pickup_reminded_at)
        # Once the earlier item is inactive, the remaining one decides.
        booking.items.filter(resource=self.resources[1]).update(is_active=False)
        self.assertEqual(self._run(), 1)
        self.assertEqual(len(mail.outbox), 2)

    def test_hourly_pickup_tomorrow(self):
        start = timezone.make_aware(timezone.datetime(2099, 5, 1, 14, 0))
        self._mailed(create_reservation(
            self.user,
            [(self.resources[1], start, start + timedelta(hours=2))],
            status=Booking.Status.CONFIRMED,
        ))
        self.assertEqual(self._run(), 2)

    def test_disabled_setting(self):
        from catalog.models import NotificationSetting

        setting = NotificationSetting.load()
        setting.pickup_reminder_enabled = False
        setting.save()
        self.assertEqual(self._run(), 0)
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.pickup_reminded_at)

    def test_skips_inactive_anonymized_and_mailless_users(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertEqual(self._run(), 0)
        self.user.is_active = True
        self.user.anonymized_at = self.now
        self.user.save(update_fields=["is_active", "anonymized_at"])
        self.assertEqual(self._run(), 0)
        self.user.anonymized_at = None
        self.user.email = ""
        self.user.save(update_fields=["anonymized_at", "email"])
        self.assertEqual(self._run(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_blocked_borrower_still_reminded(self):
        self.user.blocked_permanently = True
        self.user.save(update_fields=["blocked_permanently"])
        self.assertEqual(self._run(), 1)

    def test_rescheduling_rearms_the_reminder(self):
        from lending.services import apply_block_to_bookings

        self._run()
        self.booking.refresh_from_db()
        self.assertIsNotNone(self.booking.pickup_reminded_at)
        # A closure on the pickup day moves the pickup to the next day.
        block = Block.objects.create(
            period=DateTimeTZRange(self.start, self.start + timedelta(days=1))
        )
        apply_block_to_bookings(block)
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.pickup_reminded_at)

    def test_management_command(self):
        from django.core.management import call_command
        from io import StringIO

        from catalog.models import NotificationSetting

        setting = NotificationSetting.load()
        setting.pickup_reminder_send_time = time(0, 0)  # any time of day
        setting.save()
        tomorrow = timezone.localdate() + timedelta(days=1)
        start = timezone.make_aware(datetime.combine(tomorrow, time.min))
        booking = self._book(self.resources[1], start)
        out = StringIO()
        call_command("send_pickup_reminders", stdout=out)
        self.assertIn("1", out.getvalue())
        self.assertEqual([m.to for m in mail.outbox], [["alice@example.org"]])
        self.assertIn(booking.code, mail.outbox[0].subject)

    def test_not_before_the_send_time(self):
        from catalog.models import NotificationSetting

        early = timezone.make_aware(timezone.datetime(2099, 4, 30, 8, 59))
        self.assertEqual(self._run(early), 0)  # default send time 09:00
        nine = timezone.make_aware(timezone.datetime(2099, 4, 30, 9, 0))
        self.assertEqual(self._run(nine), 1)
        setting = NotificationSetting.load()
        self.assertEqual(setting.pickup_reminder_send_time, time(9, 0))

    def test_custom_send_time(self):
        from catalog.models import NotificationSetting

        setting = NotificationSetting.load()
        setting.pickup_reminder_send_time = time(18, 0)
        setting.save()
        self.assertEqual(self._run(), 0)  # 10:00
        self.assertEqual(self._run(self.now + timedelta(hours=8)), 1)

    def test_never_before_the_confirmation_mail(self):
        self.booking.confirmation_mailed_at = None
        self.booking.save(update_fields=["confirmation_mailed_at"])
        self.assertEqual(self._run(), 0)
        # Once the (held) confirmation went out, a later hourly run catches up.
        self._mailed(self.booking)
        self.assertEqual(self._run(self.now + timedelta(hours=1)), 1)

    def test_each_appointment_is_reminded(self):
        # Two appointments in one booking: 1 May and 3 May.
        later = self.start + timedelta(days=2)
        booking = self._mailed(create_reservation(
            self.user,
            [
                (self.resources[1], self.start, self.start + timedelta(days=1)),
                (self.resources[2], later, later + timedelta(days=1)),
            ],
            status=Booking.Status.CONFIRMED,
        ))
        self.assertEqual(self._run(), 2)
        first = [m for m in mail.outbox if booking.code in m.subject][0]
        self.assertIn("DigiLab-001", first.body)
        self.assertNotIn("DigiLab-002", first.body)  # only tomorrow's items
        booking.items.filter(resource=self.resources[1]).update(handed_out_at=self.now)
        mail.outbox.clear()
        # The day before the second appointment: reminded again.
        self.assertEqual(self._run(self.now + timedelta(days=2)), 1)
        self.assertIn(booking.code, mail.outbox[0].subject)
        self.assertIn("DigiLab-002", mail.outbox[0].body)
        # …but only once that day.
        self.assertEqual(self._run(self.now + timedelta(days=2, hours=1)), 0)

    def test_failed_send_restores_previous_reminder(self):
        earlier = self.now - timedelta(days=5)
        Booking.objects.filter(pk=self.booking.pk).update(pickup_reminded_at=earlier)
        with mock.patch("lending.notifications._send", return_value=False):
            self.assertEqual(self._run(), 0)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.pickup_reminded_at, earlier)


class StatsOverviewTests(APITestCase):
    """Overview stats (#96): users, late returns, durations, per pool."""

    URL = "/api/manage/stats/overview/"

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.alice = User.objects.create_user(username="alice")
        self.bob = User.objects.create_user(username="bob")
        self.carol = User.objects.create_user(username="carol")

        pt = ProductType.objects.create(name="Camera")
        self.pool_a = ResourcePool.objects.create(
            name="A", pool_id="A", closed_weekdays=[], max_booking_months=0,
            accent_color="#aa0000",
        )
        self.pool_b = ResourcePool.objects.create(
            name="B", pool_id="B", closed_weekdays=[], max_booking_months=0
        )
        make_lender(self.lender, self.pool_a)
        self.daily = Product.objects.create(
            product_type=pt, title="Cam", lending_type=Product.LendingType.DAYS
        )
        self.hourly = Product.objects.create(
            product_type=pt, title="Room", lending_type=Product.LendingType.HOURS
        )
        self._n = 0
        self.today = timezone.localdate()

    def _res(self, product, pool):
        self._n += 1
        return Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number=f"R-{self._n}", qr_code_id=f"QR-{self._n}",
        )

    @staticmethod
    def _midnight(day):
        return timezone.make_aware(datetime.combine(day, time.min))

    def _loan(self, borrower, start, end, handed_out=None, returned=None,
              pool=None, product=None, status=Booking.Status.RETURNED):
        resource = self._res(product or self.daily, pool or self.pool_a)
        booking = create_reservation(borrower, [(resource, start, end)], status=status)
        item = booking.items.get()
        BookingItem.objects.filter(pk=item.pk).update(
            handed_out_at=handed_out, returned_at=returned,
            is_active=returned is None and handed_out is not None,
        )
        return item

    def _day_loan(self, borrower, days_ago, length=1, return_offset=None, **kw):
        """A daily loan starting ``days_ago`` for ``length`` days; returned
        ``return_offset`` (timedelta) after the booked end (None = not back)."""
        first = self.today - timedelta(days=days_ago)
        start = self._midnight(first)
        end = self._midnight(first + timedelta(days=length))
        returned = end + return_offset if return_offset is not None else None
        return self._loan(borrower, start, end, handed_out=start + timedelta(hours=9),
                          returned=returned, **kw)

    def _get(self, user, **params):
        self.client.force_login(user)
        return self.client.get(self.URL, params)

    def test_users_in_period_vs_total_incl_anonymized(self):
        back = -timedelta(hours=2)  # returned on the last booked day
        self._day_loan(self.alice, 5, return_offset=back)
        self._day_loan(self.alice, 6, return_offset=back)  # same user twice
        self._day_loan(self.bob, 200, return_offset=back)  # outside the period
        self._day_loan(self.carol, 3, return_offset=back)
        self.carol.anonymized_at = timezone.now()
        self.carol.save(update_fields=["anonymized_at"])
        # Booked but never handed out: not a loan, not a user.
        dave = User.objects.create_user(username="dave")
        start = self._midnight(self.today - timedelta(days=4))
        self._loan(dave, start, start + timedelta(days=1),
                   status=Booking.Status.CONFIRMED)

        res = self._get(self.admin, **{
            "from": (self.today - timedelta(days=29)).isoformat(),
            "to": self.today.isoformat(),
        })
        self.assertEqual(res.status_code, 200)
        totals = res.json()["totals"]
        self.assertEqual(totals["loans"], 3)
        self.assertEqual(totals["users_in_period"], 2)  # alice + anonymized carol
        self.assertEqual(totals["users_total"], 3)  # + bob (earlier)
        self.assertEqual(totals["returned"], 3)
        self.assertEqual(totals["late_returns"], 0)
        self.assertEqual(totals["late_share"], 0.0)

    def test_late_vs_on_time_and_averages(self):
        # Day item returned on its last booked day (before midnight): on time.
        self._day_loan(self.alice, 10, length=2, return_offset=-timedelta(hours=1))
        # Returned the next day, 1 day + 12 h after the booked end: late.
        self._day_loan(self.alice, 10, length=2,
                       return_offset=timedelta(days=1, hours=12))
        # Returned 2 days late.
        self._day_loan(self.bob, 10, length=1, return_offset=timedelta(days=2))
        # Hourly: booked 10:00-12:00, handed out 10:00, back 15:00 (3 h late).
        day = self.today - timedelta(days=3)
        s = self._midnight(day) + timedelta(hours=10)
        self._loan(self.alice, s, s + timedelta(hours=2), handed_out=s,
                   returned=s + timedelta(hours=5), product=self.hourly)
        # Hourly on time: 1 h loan returned at the end.
        s2 = s + timedelta(days=1)
        self._loan(self.bob, s2, s2 + timedelta(hours=1), handed_out=s2,
                   returned=s2 + timedelta(hours=1), product=self.hourly)

        totals = self._get(self.admin, **{
            "from": (self.today - timedelta(days=30)).isoformat(),
            "to": self.today.isoformat(),
        }).json()["totals"]
        self.assertEqual(totals["loans"], 5)
        self.assertEqual(totals["returned"], 5)
        self.assertEqual(totals["late_returns"], 3)
        self.assertEqual(totals["late_share"], 0.6)
        self.assertEqual(totals["avg_delay_days"], 1.8)  # (1.5 + 2) / 2 = 1.75
        self.assertEqual(totals["avg_delay_hours"], 3.0)
        # Daily durations from 09:00 handout: 2d-10h, 3d+12h-9h, 3d-9h.
        expected = round(((2 * 24 - 10) + (3 * 24 + 3) + (3 * 24 - 9)) / 3 / 24, 1)
        self.assertEqual(totals["avg_duration_days"], expected)
        self.assertEqual(totals["avg_duration_hours"], 3.0)  # (5 + 1) / 2
        self.assertEqual(totals["overdue_now"], 0)

    def test_empty_period_gives_nulls(self):
        totals = self._get(self.admin).json()["totals"]
        self.assertEqual(totals["loans"], 0)
        self.assertIsNone(totals["late_share"])
        self.assertIsNone(totals["avg_delay_days"])
        self.assertIsNone(totals["avg_duration_hours"])

    def test_overdue_now_independent_of_period(self):
        # Out and past its end long before the period: still overdue now.
        self._day_loan(self.alice, 400, status=Booking.Status.HANDED_OUT)
        # Out, end today at midnight tomorrow: not overdue yet.
        self._day_loan(self.bob, 0, status=Booking.Status.HANDED_OUT)
        totals = self._get(self.admin, **{
            "from": (self.today - timedelta(days=5)).isoformat(),
            "to": self.today.isoformat(),
        }).json()["totals"]
        self.assertEqual(totals["overdue_now"], 1)
        self.assertEqual(totals["loans"], 1)

    def test_overdue_now_uses_end_of_last_local_day(self):
        now = self._midnight(self.today) + timedelta(hours=15)
        # Hourly, due earlier today (09:00-11:00): not overdue until tomorrow.
        s = self._midnight(self.today) + timedelta(hours=9)
        self._loan(self.alice, s, s + timedelta(hours=2), handed_out=s,
                   product=self.hourly, status=Booking.Status.HANDED_OUT)
        # Hourly, due yesterday: overdue.
        y = s - timedelta(days=1)
        self._loan(self.bob, y, y + timedelta(hours=2), handed_out=y,
                   product=self.hourly, status=Booking.Status.HANDED_OUT)
        # Day item whose last booked day was yesterday (ends today 00:00): overdue.
        self._day_loan(self.carol, 1, status=Booking.Status.HANDED_OUT)
        start, end = now - timedelta(days=30), now + timedelta(days=1)
        totals = stats_overview([self.pool_a.id], start, end, now=now)["totals"]
        self.assertEqual(totals["overdue_now"], 2)

    def test_pools_ordered_by_position_then_name(self):
        ResourcePool.objects.filter(pk=self.pool_b.pk).update(position=0)
        ResourcePool.objects.filter(pk=self.pool_a.pk).update(position=1)
        names = [p["name"] for p in self._get(self.admin).json()["pools"]]
        self.assertEqual(names, ["B", "A"])

    def test_per_pool_rows_and_lender_scope(self):
        back = -timedelta(hours=1)
        self._day_loan(self.alice, 2, return_offset=back, pool=self.pool_a)
        self._day_loan(self.alice, 3, return_offset=timedelta(days=1), pool=self.pool_b)
        self._day_loan(self.bob, 4, return_offset=back, pool=self.pool_b)

        body = self._get(self.admin).json()
        self.assertEqual(body["totals"]["loans"], 3)
        self.assertEqual(body["totals"]["users_in_period"], 2)
        pools = {p["name"]: p for p in body["pools"]}
        self.assertEqual(set(pools), {"A", "B"})
        self.assertEqual(pools["A"]["accent_color"], "#aa0000")
        self.assertEqual(pools["A"]["id"], self.pool_a.id)
        self.assertEqual(pools["A"]["loans"], 1)
        self.assertEqual(pools["B"]["loans"], 2)
        self.assertEqual(pools["B"]["users_in_period"], 2)
        self.assertEqual(pools["B"]["late_returns"], 1)
        self.assertEqual(pools["B"]["late_share"], 0.5)
        self.assertEqual(pools["A"]["late_share"], 0.0)

        # Admin narrowing via ?pool.
        narrowed = self._get(self.admin, pool=self.pool_b.id).json()
        self.assertEqual(narrowed["totals"]["loans"], 2)
        self.assertEqual([p["name"] for p in narrowed["pools"]], ["B"])

        # Lender sees only their own pool.
        mine = self._get(self.lender).json()
        self.assertEqual(mine["totals"]["loans"], 1)
        self.assertEqual(mine["totals"]["users_total"], 1)
        self.assertEqual([p["name"] for p in mine["pools"]], ["A"])

    def test_pool_without_loans_listed_with_zeros(self):
        body = self._get(self.admin).json()
        self.assertEqual(len(body["pools"]), 2)
        for row in body["pools"]:
            self.assertEqual(row["loans"], 0)
            self.assertEqual(row["users_total"], 0)
            self.assertIsNone(row["late_share"])

    def test_requires_lender_or_admin(self):
        self.assertEqual(self._get(self.alice).status_code, 403)

    def test_range_validation(self):
        bad = self._get(self.admin, **{"from": "2026-05-02", "to": "2026-05-01"})
        self.assertEqual(bad.status_code, 400)
        too_long = self._get(self.admin, **{"from": "2020-01-01", "to": "2026-01-02"})
        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(too_long.json()["detail"], "Range too large (max 5 years).")
        ok = self._get(self.admin, **{"from": "2021-01-02", "to": "2026-01-01"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["from"], "2021-01-02")

    def test_existing_stats_reject_ranges_over_5_years(self):
        self.client.force_login(self.admin)
        params = {"from": "2010-01-01", "to": "2026-01-01"}
        self.assertEqual(
            self.client.get("/api/manage/stats/products/", params).status_code, 400
        )
        params = {"from": "2022-01-01", "to": "2026-01-01"}
        self.assertEqual(
            self.client.get("/api/manage/stats/products/", params).status_code, 200
        )

    def test_invalid_params_give_400_not_500(self):
        self.client.force_login(self.admin)
        cases = [
            {"from": "2026-02-30", "to": "2026-03-10"},  # impossible date
            {"to": "2026-02-30"},
            {"to": "0001-01-10"},  # default from = to - 90 days underflows
            {"from": "9999-12-01", "to": "9999-12-31"},  # end-of-range overflow
            {"from": "9996-01-01", "to": "9999-12-31"},  # add_months past year 9999
            {"pool": "abc"},
            {"pool": "1.5"},
        ]
        urls = [
            self.URL,
            "/api/manage/stats/products/",
            "/api/manage/stats/defects/",
            f"/api/manage/stats/products/{self.daily.id}/timeseries/",
        ]
        for url in urls:
            for params in cases:
                if url.endswith("/defects/") and "pool" not in params:
                    continue  # no date window there
                with self.subTest(url=url, params=params):
                    self.assertEqual(self.client.get(url, params).status_code, 400)

    def test_inactive_pools_keep_history_but_no_empty_rows(self):
        self._day_loan(self.alice, 2, return_offset=-timedelta(hours=1), pool=self.pool_b)
        ResourcePool.objects.filter(pk=self.pool_b.pk).update(is_active=False)
        # Inactive pool with loans in the period: counted and listed.
        body = self._get(self.admin).json()
        self.assertEqual(body["totals"]["loans"], 1)
        self.assertIn("B", [p["name"] for p in body["pools"]])
        # Inactive pool without loans in the period: no comparison row.
        old = self._get(self.admin, **{"from": "2020-01-01", "to": "2020-01-31"}).json()
        self.assertNotIn("B", [p["name"] for p in old["pools"]])
        # Explicitly selected: shown.
        chosen = self._get(self.admin, pool=self.pool_b.id).json()
        self.assertEqual([p["name"] for p in chosen["pools"]], ["B"])
        self.assertEqual(chosen["totals"]["loans"], 1)


class SelfServiceFixture(APITestCase):
    """Shared units/bookings for the #116 on-site tests."""

    def setUp(self):
        from accounts.testing import make_lender

        self.borrower = User.objects.create_user(username="alice")
        self.lender = User.objects.create_user(username="len")
        self.pool = ResourcePool.objects.create(
            name="Lab", pool_id="LAB", closed_weekdays=[], max_booking_months=0,
        )
        make_lender(self.lender, self.pool)
        pt = ProductType.objects.create(name="Room")
        self.loan = Product.objects.create(product_type=pt, title="Camera")
        self.onsite = Product.objects.create(
            product_type=pt, title="Workstation",
            use_type=Product.UseType.ONSITE, requires_handout=False,
        )
        self.onsite_desk = Product.objects.create(
            product_type=pt, title="Microscope",
            use_type=Product.UseType.ONSITE, requires_handout=True,
        )
        self.res = {}
        for i, product in enumerate([self.loan, self.onsite, self.onsite_desk]):
            self.res[product.id] = [
                Resource.objects.create(
                    product=product, resource_pool=self.pool,
                    inventory_number=f"LAB-{i}{n}", qr_code_id=f"QR-LAB-{i}{n}",
                )
                for n in range(3)
            ]
        self.now = timezone.now()
        self.past = (self.now - timedelta(days=3), self.now - timedelta(days=1))
        self.future = (self.now + timedelta(days=1), self.now + timedelta(days=3))

    def _booking(self, entries, status=Booking.Status.CONFIRMED):
        """entries: [(product, (start, end)), ...] — a distinct unit each."""
        used = self.__dict__.setdefault("_used", {})
        items = []
        for product, (start, end) in entries:
            n = used.get(product.id, 0)
            used[product.id] = n + 1
            items.append((self.res[product.id][n], start, end))
        return create_reservation(self.borrower, items, status=status)

    def _item(self, booking, product):
        return booking.items.get(resource__product=product)


class SelfServiceItemTests(SelfServiceFixture):
    """#116: on-site items without desk hand-out are never handed out; once
    their period has ended they are closed automatically as used."""

    # --- model ------------------------------------------------------------

    def test_is_self_service_property(self):
        booking = self._booking([(self.loan, self.future), (self.onsite, self.future)])
        self.assertFalse(self._item(booking, self.loan).is_self_service)
        self.assertTrue(self._item(booking, self.onsite).is_self_service)

    def test_hand_out_skips_self_service_items(self):
        booking = self._booking([(self.loan, self.future), (self.onsite, self.future)])
        booking.hand_out_items()
        booking.refresh_from_db()
        self.assertIsNotNone(self._item(booking, self.loan).handed_out_at)
        self.assertIsNone(self._item(booking, self.onsite).handed_out_at)
        self.assertEqual(booking.status, Booking.Status.HANDED_OUT)
        # Returning the loan item doesn't close the booking while the
        # self-service item is still open: nothing is out → CONFIRMED.
        booking.return_items()
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_hand_out_with_explicit_self_service_id_hands_out_nothing(self):
        booking = self._booking([(self.onsite, self.future)])
        item = booking.items.get()
        booking.hand_out_items(item_ids=[item.id])
        item.refresh_from_db()
        self.assertIsNone(item.handed_out_at)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    # --- complete_self_service_items ----------------------------------------

    def test_ended_self_service_item_is_closed(self):
        from .services import complete_self_service_items

        booking = self._booking([(self.onsite, self.past)])
        self.assertEqual(complete_self_service_items(self.now), 1)
        item = booking.items.get()
        self.assertEqual(item.handed_out_at, self.past[0])
        self.assertEqual(item.returned_at, self.past[1])
        self.assertFalse(item.is_active)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        # Idempotent.
        self.assertEqual(complete_self_service_items(self.now), 0)

    def test_complete_leaves_other_items_alone(self):
        from .services import complete_self_service_items

        running = (self.now - timedelta(days=1), self.now + timedelta(days=1))
        ongoing = self._booking([(self.onsite, running)])
        open_ended = self._booking([(self.onsite, (self.past[0], None))])
        pending = self._booking([(self.onsite, self.past)], status=Booking.Status.PENDING)
        desk = self._booking([(self.onsite_desk, self.past)])
        self.assertEqual(complete_self_service_items(self.now), 0)
        for booking in (ongoing, open_ended, pending, desk):
            item = booking.items.get()
            self.assertTrue(item.is_active)
            self.assertIsNone(item.handed_out_at)
            self.assertIsNone(item.returned_at)

    def test_complete_dry_run_changes_nothing(self):
        from .services import complete_self_service_items

        booking = self._booking([(self.onsite, self.past)])
        self.assertEqual(complete_self_service_items(self.now, dry_run=True), 1)
        item = booking.items.get()
        self.assertTrue(item.is_active)
        self.assertIsNone(item.handed_out_at)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    # --- cancel_uncollected_bookings ----------------------------------------

    def test_pure_self_service_booking_is_not_cancelled(self):
        booking = self._booking([(self.onsite, self.past)])
        self.assertEqual(cancel_uncollected_bookings(), 0)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertTrue(booking.items.get().is_active)

    def test_mixed_booking_drops_uncollected_loan_and_closes_self_service(self):
        from .services import complete_self_service_items

        booking = self._booking([(self.loan, self.past), (self.onsite, self.past)])
        self.assertEqual(cancel_uncollected_bookings(dry_run=True), 1)
        self.assertTrue(self._item(booking, self.loan).is_active)
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertNotEqual(booking.status, Booking.Status.CANCELLED)
        loan_item = self._item(booking, self.loan)
        self.assertFalse(loan_item.is_active)
        self.assertIsNone(loan_item.handed_out_at)
        self.assertTrue(self._item(booking, self.onsite).is_active)
        self.assertEqual(complete_self_service_items(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        # Nothing left to do on the next run.
        self.assertEqual(cancel_uncollected_bookings(), 0)

    def test_already_closed_self_service_keeps_booking_alive(self):
        # The self-service part ended (and was closed) on an earlier night;
        # the uncollected loan item ends later → the booking is no no-show.
        from .services import complete_self_service_items

        early = (self.now - timedelta(days=5), self.now - timedelta(days=4))
        booking = self._booking([(self.loan, self.past), (self.onsite, early)])
        self.assertEqual(complete_self_service_items(self.now - timedelta(days=2)), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        loan_item = self._item(booking, self.loan)
        self.assertFalse(loan_item.is_active)
        self.assertIsNone(loan_item.handed_out_at)

    def test_loan_booking_with_returned_item_drops_only_uncollected(self):
        # One loan item returned, the other never collected: a real lending,
        # so only the uncollected item is dropped and the booking is RETURNED.
        booking = self._booking([(self.loan, self.past), (self.loan, self.past)])
        returned, missed = booking.items.order_by("id")
        BookingItem.objects.filter(pk=returned.pk).update(
            handed_out_at=self.past[0], returned_at=self.past[1], is_active=False
        )
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        missed.refresh_from_db()
        self.assertFalse(missed.is_active)
        self.assertIsNone(missed.handed_out_at)

    def test_pure_loan_no_show_still_cancelled(self):
        booking = self._booking([(self.loan, self.past)])
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    def test_pending_self_service_booking_is_cancelled(self):
        booking = self._booking([(self.onsite, self.past)], status=Booking.Status.PENDING)
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertFalse(booking.items.get().is_active)

    # --- overdue_items ------------------------------------------------------

    def test_overdue_pickups_skip_self_service_and_dropped_items(self):
        from .services import overdue_items

        booking = self._booking([
            (self.loan, self.past), (self.loan, self.past), (self.onsite, self.past),
        ])
        dropped = booking.items.filter(resource__product=self.loan).first()
        BookingItem.objects.filter(pk=dropped.pk).update(is_active=False)
        pickups, returns = overdue_items(booking, today=timezone.localdate())
        self.assertEqual(len(pickups), 1)
        self.assertEqual(pickups[0].resource.product, self.loan)
        self.assertNotEqual(pickups[0].pk, dropped.pk)
        self.assertEqual(returns, [])

    # --- borrower cancel ----------------------------------------------------

    def test_borrower_cannot_cancel_started_self_service_booking(self):
        running = (self.now - timedelta(hours=1), self.now + timedelta(days=1))
        booking = self._booking([(self.onsite, running)])
        self.client.force_login(self.borrower)
        res = self.client.delete(f"/api/bookings/{booking.id}/")
        self.assertEqual(res.status_code, 400)
        self.assertIn("detail", res.data)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_borrower_cannot_cancel_after_self_service_closed_as_used(self):
        # Self-service part ended and was closed on an earlier night; the
        # loan item hasn't started yet → the use is recorded, no cancel.
        from .services import complete_self_service_items

        booking = self._booking([(self.onsite, self.past), (self.loan, self.future)])
        self.assertEqual(complete_self_service_items(self.now), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.client.force_login(self.borrower)
        res = self.client.delete(f"/api/bookings/{booking.id}/")
        self.assertEqual(res.status_code, 400)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertTrue(self._item(booking, self.loan).is_active)

    def test_borrower_can_cancel_self_service_booking_before_start(self):
        booking = self._booking([(self.onsite, self.future)])
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.delete(f"/api/bookings/{booking.id}/").status_code, 204)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    # --- walk-in ------------------------------------------------------------

    def _walkin(self, products):
        start = timezone.now()
        end = start + timedelta(days=1)
        self.client.force_login(self.lender)
        res = self.client.post("/api/manage/walkin/", {
            "borrower": self.borrower.id,
            "pool": self.pool.id,
            "hand_out": True,
            "items": [
                {"product": p.id, "start": start.isoformat(), "end": end.isoformat()}
                for p in products
            ],
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return Booking.objects.get(borrower=self.borrower)

    def test_walkin_hand_out_of_self_service_only_stays_confirmed(self):
        booking = self._walkin([self.onsite])
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertIsNone(booking.items.get().handed_out_at)

    def test_walkin_hand_out_mixed_hands_out_only_loan(self):
        booking = self._walkin([self.loan, self.onsite])
        self.assertEqual(booking.status, Booking.Status.HANDED_OUT)
        self.assertIsNotNone(self._item(booking, self.loan).handed_out_at)
        self.assertIsNone(self._item(booking, self.onsite).handed_out_at)

    # --- command ------------------------------------------------------------

    def test_command_closes_ended_self_service_items(self):
        from io import StringIO

        from django.core.management import call_command

        booking = self._booking([(self.onsite, self.past)])
        out = StringIO()
        call_command("expire_uncollected_bookings", "--dry-run", stdout=out)
        self.assertTrue(booking.items.get().is_active)
        self.assertIn("1 on-site item", out.getvalue())
        out = StringIO()
        call_command("expire_uncollected_bookings", stdout=out)
        self.assertIn("1 on-site item", out.getvalue())
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        self.assertFalse(booking.items.get().is_active)


class OnsiteBookingApiTests(SelfServiceFixture):
    """#116: on-site flags in the booking APIs and the desk day overview."""

    def setUp(self):
        super().setUp()
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        start = timezone.make_aware(datetime.combine(self.tomorrow, time(10, 0)))
        self.day_one = (start, start + timedelta(hours=4))
        self.multi = (start, start + timedelta(days=3))

    def _day(self, day):
        self.client.force_login(self.lender)
        return self.client.get("/api/manage/bookings/day/", {"date": day.isoformat()}).json()

    def test_borrower_items_and_groups_carry_flags(self):
        self._booking([(self.loan, self.future), (self.onsite, self.future)])
        self.client.force_login(self.borrower)
        results = self.client.get("/api/bookings/").json()["results"]
        items = {i["product_title"]: i for i in results[0]["items"]}
        self.assertEqual(items["Camera"]["use_type"], "loan")
        self.assertFalse(items["Camera"]["self_service"])
        self.assertEqual(items["Workstation"]["use_type"], "onsite")
        self.assertTrue(items["Workstation"]["self_service"])
        grouped = {
            i["product_title"]: i
            for g in results[0]["groups"] for p in g["periods"] for i in p["items"]
        }
        self.assertEqual(grouped["Camera"]["use_type"], "loan")
        self.assertFalse(grouped["Camera"]["self_service"])
        self.assertEqual(grouped["Workstation"]["use_type"], "onsite")
        self.assertTrue(grouped["Workstation"]["self_service"])

    def test_day_self_service_only_booking_is_onsite_not_pickup(self):
        booking = self._booking([(self.onsite, self.day_one)])
        data = self._day(self.tomorrow)
        self.assertEqual(data["pickups"], [])
        self.assertEqual([b["id"] for b in data["onsite"]], [booking.id])
        self.assertEqual(data["stats"]["onsite"], 1)
        self.assertEqual(data["stats"]["pickups"], {"open": 0, "done": 0})

    def test_day_multi_day_period_stays_onsite_and_never_overdue(self):
        booking = self._booking([(self.onsite, self.multi)])
        later = self.tomorrow + timedelta(days=2)
        data = self._day(later)
        self.assertEqual([b["id"] for b in data["onsite"]], [booking.id])
        self.assertEqual(data["overdue"], [])
        data = self._day(self.tomorrow + timedelta(days=5))
        self.assertEqual(data["onsite"], [])
        self.assertEqual(data["overdue"], [])

    def test_day_past_self_service_not_overdue(self):
        booking = self._booking([(self.onsite, self.past)])  # not yet closed
        day = timezone.localdate()
        data = self._day(day)
        self.assertEqual(data["overdue"], [])
        past_day = timezone.localtime(self.past[0]).date()
        self.assertEqual([b["id"] for b in self._day(past_day)["onsite"]], [booking.id])

    def test_day_closed_self_service_still_onsite_and_not_done(self):
        from .services import complete_self_service_items

        booking = self._booking([(self.onsite, self.past)])
        complete_self_service_items(self.now)
        past_day = timezone.localtime(self.past[0]).date()
        data = self._day(past_day)
        self.assertEqual([b["id"] for b in data["onsite"]], [booking.id])
        self.assertEqual(data["stats"]["pickups"], {"open": 0, "done": 0})
        self.assertEqual(data["stats"]["returns"], {"open": 0, "done": 0})

    def test_day_mixed_booking_in_pickups_and_onsite(self):
        booking = self._booking([(self.loan, self.day_one), (self.onsite, self.day_one)])
        data = self._day(self.tomorrow)
        self.assertEqual([b["id"] for b in data["pickups"]], [booking.id])
        self.assertEqual([b["id"] for b in data["onsite"]], [booking.id])

    def test_calendar_ignores_self_service_only_booking(self):
        self._booking([(self.onsite, self.day_one)])
        self.client.force_login(self.lender)
        response = self.client.get("/api/manage/bookings/calendar/", {
            "from": self.tomorrow.isoformat(),
            "to": (self.tomorrow + timedelta(days=3)).isoformat(),
        }).json()
        self.assertTrue(all(
            d["pickups"] == 0 and d["returns"] == 0 for d in response["days"]
        ))

    # --- dropped items (never-collected desk items next to used ones) -------

    def _ids(self, data, key):
        return [b["id"] for b in data[key]]

    def test_day_returned_mixed_booking_dropped_loan_not_pickup_or_overdue(self):
        from .services import complete_self_service_items

        booking = self._booking([(self.loan, self.past), (self.onsite, self.past)])
        self.assertEqual(cancel_uncollected_bookings(), 1)
        complete_self_service_items(self.now)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)
        start_day = timezone.localtime(self.past[0]).date()
        for day in (start_day, start_day + timedelta(days=1)):
            data = self._day(day)
            self.assertNotIn(booking.id, self._ids(data, "pickups"), day)
            self.assertNotIn(booking.id, self._ids(data, "overdue"), day)
            self.assertNotIn(booking.id, self._ids(data, "returns"), day)
            self.assertEqual(self._ids(data, "onsite"), [booking.id])

    def test_day_confirmed_partial_drop_not_overdue(self):
        running = (self.now - timedelta(days=1), self.now + timedelta(days=1))
        booking = self._booking([(self.loan, self.past), (self.onsite, running)])
        self.assertEqual(cancel_uncollected_bookings(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertTrue(self._item(booking, self.loan).is_dropped)
        data = self._day(timezone.localdate())
        self.assertNotIn(booking.id, self._ids(data, "overdue"))
        self.assertNotIn(booking.id, self._ids(data, "pickups"))
        self.assertEqual(self._ids(data, "onsite"), [booking.id])

    def test_calendar_no_pickup_dot_for_dropped_item(self):
        future_loan = (self.now + timedelta(days=1), self.now + timedelta(days=2))
        booking = self._booking([(self.loan, future_loan), (self.onsite, self.future)])
        BookingItem.objects.filter(
            pk=self._item(booking, self.loan).pk
        ).update(is_active=False)
        self.client.force_login(self.lender)
        start = timezone.localdate()
        response = self.client.get("/api/manage/bookings/calendar/", {
            "from": start.isoformat(),
            "to": (start + timedelta(days=5)).isoformat(),
        }).json()
        self.assertTrue(all(
            d["pickups"] == 0 and d["returns"] == 0 for d in response["days"]
        ), response["days"])

    def test_is_dropped_property_and_serializer_flag(self):
        booking = self._booking([(self.loan, self.future), (self.onsite, self.future)])
        loan_item = self._item(booking, self.loan)
        self.assertFalse(loan_item.is_dropped)
        BookingItem.objects.filter(pk=loan_item.pk).update(is_active=False)
        loan_item.refresh_from_db()
        self.assertTrue(loan_item.is_dropped)
        # Returned items (inactive but handed out) aren't dropped.
        loan_item.handed_out_at = self.now
        self.assertFalse(loan_item.is_dropped)
        self.client.force_login(self.borrower)
        result = self.client.get("/api/bookings/").json()["results"][0]
        items = {i["product_title"]: i for i in result["items"]}
        self.assertTrue(items["Camera"]["dropped"])
        self.assertFalse(items["Workstation"]["dropped"])
        grouped = {
            i["product_title"]: i
            for g in result["groups"] for p in g["periods"] for i in p["items"]
        }
        self.assertTrue(grouped["Camera"]["dropped"])
        self.assertFalse(grouped["Workstation"]["dropped"])
        # A cancelled booking's items aren't flagged one by one.
        booking.cancel()
        result = self.client.get("/api/bookings/").json()["results"][0]
        self.assertFalse(any(i["dropped"] for i in result["items"]))
        self.assertFalse(any(
            i["dropped"] for g in result["groups"] for p in g["periods"] for i in p["items"]
        ))

    def test_scan_self_service_unit_during_slot_is_idle(self):
        running = (self.now - timedelta(hours=1), self.now + timedelta(hours=3))
        booking = self._booking([(self.onsite, running)])
        qr = booking.items.get().resource.qr_code_id
        self.client.force_login(self.lender)
        res = self.client.get("/api/manage/bookings/scan/", {"value": qr})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["mode"], "idle")
        self.assertIsNone(res.data["booking"])

    def test_scan_booking_code_flags_self_service_and_dropped(self):
        running = (self.now - timedelta(hours=1), self.now + timedelta(hours=3))
        booking = self._booking([
            (self.loan, running), (self.loan, running), (self.onsite, running),
        ])
        dropped = booking.items.filter(resource__product=self.loan).first()
        BookingItem.objects.filter(pk=dropped.pk).update(is_active=False)
        self.client.force_login(self.lender)
        res = self.client.get("/api/manage/bookings/scan/", {"value": booking.code})
        self.assertEqual(res.data["mode"], "handout")
        items = {i["id"]: i for i in res.data["booking"]["items"]}
        self.assertTrue(items[dropped.id]["dropped"])
        self.assertTrue(items[self._item(booking, self.onsite).id]["self_service"])

    def test_walkin_products_carry_flags(self):
        self.client.force_login(self.lender)
        rows = self.client.get(
            "/api/manage/walkin/products/", {"pool": self.pool.id}
        ).json()["products"]
        by_title = {r["title"]: r for r in rows}
        self.assertEqual(by_title["Camera"]["use_type"], "loan")
        self.assertFalse(by_title["Camera"]["self_service"])
        self.assertEqual(by_title["Workstation"]["use_type"], "onsite")
        self.assertTrue(by_title["Workstation"]["self_service"])
        self.assertFalse(by_title["Microscope"]["self_service"])


class OnsiteMailWordingTests(SelfServiceFixture):
    """#116: mails and calendar entries speak of on-site use, not pickup."""

    def setUp(self):
        super().setUp()
        self.borrower.email = "alice@example.org"
        self.borrower.save(update_fields=["email"])
        mail.outbox = []

    def _confirmation(self, entries):
        from lending.notifications import send_confirmation_email

        booking = self._booking(entries)
        send_confirmation_email(booking)
        return booking, mail.outbox[-1]

    def test_confirmation_all_onsite_desk(self):
        _b, msg = self._confirmation([(self.onsite_desk, self.future)])
        self.assertIn("Nutzung vor Ort bei", msg.body)
        self.assertIn(
            "Du kannst die Gegenstände im gebuchten Zeitraum vor Ort nutzen", msg.body
        )
        self.assertIn("Zeige beim Eintreffen deine Buchungsnummer", msg.body)
        self.assertIn("an der Verleihtheke", msg.body)
        self.assertNotIn("Abholung bei", msg.body)

    def test_confirmation_all_self_service_has_no_desk_hint(self):
        _b, msg = self._confirmation([(self.onsite, self.future)])
        self.assertIn(
            "Der angehängte Kalendereintrag (.ics) trägt den gebuchten Zeitraum "
            "in deinen Kalender ein.",
            msg.body,
        )
        self.assertNotIn("Zeige beim Eintreffen", msg.body)
        self.assertNotIn("Abholung bei", msg.body)

    def test_confirmation_mixed_keeps_pickup_wording(self):
        _b, msg = self._confirmation(
            [(self.loan, self.future), (self.onsite, self.future)]
        )
        self.assertIn("Abholung bei", msg.body)
        self.assertIn("Bitte hole", msg.body)
        self.assertIn("Workstation (LAB-10) — Nutzung vor Ort", msg.body)
        self.assertIn("Nutzung: ", msg.body)

    def test_pickup_reminder_all_onsite(self):
        from lending.notifications import send_pickup_reminder

        booking = self._booking([(self.onsite_desk, self.future)])
        send_pickup_reminder(booking, list(booking.items.all()))
        msg = mail.outbox[-1]
        self.assertIn("— Nutzung beginnt morgen", msg.subject)
        self.assertIn("deine Nutzung vor Ort zur Buchung", msg.body)

    def test_pickup_reminder_loan_unchanged(self):
        from lending.notifications import send_pickup_reminder

        booking = self._booking([(self.loan, self.future)])
        send_pickup_reminder(booking, list(booking.items.all()))
        self.assertIn("Abholung morgen", mail.outbox[-1].subject)

    def test_ics_summary_all_onsite(self):
        from lending.ics import build_ics

        booking = self._booking([(self.onsite, self.future)])
        with translation.override("de"):
            ics = build_ics(booking)
        self.assertIn("— Nutzung vor Ort bei Lab", ics.replace("\r\n ", ""))

    def test_ics_summary_loan_unchanged(self):
        from lending.ics import build_ics

        booking = self._booking([(self.loan, self.future)])
        with translation.override("de"):
            ics = build_ics(booking)
        self.assertIn("Abholung bei Lab", ics.replace("\r\n ", ""))


class BorrowerOverdueTests(SelfServiceFixture):
    """#133: borrowers see overdue returns and missed pickups (desk rule)."""

    def test_overdue_flag_and_endpoint(self):
        out = self._booking([(self.loan, self.past)])
        out.hand_out_items()
        missed = self._booking([(self.loan, self.past)])  # never picked up
        self._booking([(self.loan, self.future)])  # fine
        self._booking([(self.onsite, self.past)])  # self-service: never overdue
        self.client.force_login(self.borrower)

        rows = {b["code"]: b["overdue"] for b in self.client.get("/api/bookings/").data["results"]}
        last_day = timezone.localtime(self.past[1] - timedelta(microseconds=1)).date()
        start_day = timezone.localtime(self.past[0]).date()
        self.assertEqual(
            rows[out.code], {"returns": 1, "pickups": 0, "since": last_day.isoformat()}
        )
        self.assertEqual(
            rows[missed.code], {"returns": 0, "pickups": 1, "since": start_day.isoformat()}
        )
        self.assertEqual(sum(1 for v in rows.values() if v), 2)

        overdue = self.client.get("/api/bookings/overdue/").data
        self.assertEqual({b["code"] for b in overdue}, {out.code, missed.code})

    def test_overdue_endpoint_only_own(self):
        out = self._booking([(self.loan, self.past)])
        out.hand_out_items()
        self.client.force_login(self.lender)
        self.assertEqual(self.client.get("/api/bookings/overdue/").data, [])


class EndSelfServiceUseTests(SelfServiceFixture):
    """#167: a running self-service use can be ended early (per item) by the
    borrower or the lending team; the nightly close stays unchanged."""

    def setUp(self):
        super().setUp()
        self.running = (self.now - timedelta(hours=1), self.now + timedelta(days=2))

    def _end(self, booking, item, **extra):
        self.client.force_login(self.borrower)
        return self.client.post(
            f"/api/bookings/{booking.id}/end-use/", {"item": item.id},
            format="json", **extra,
        )

    def _desk_end(self, booking, item_ids, user=None):
        self.client.force_login(user or self.lender)
        return self.client.post(
            f"/api/manage/bookings/{booking.id}/end-use/", {"item_ids": item_ids},
            format="json",
        )

    # --- service -----------------------------------------------------------

    def test_service_closes_running_item(self):
        from .services import end_self_service_use

        booking = self._booking([(self.onsite, self.running)])
        item = booking.items.get()
        end_self_service_use(item, now=self.now)
        item.refresh_from_db()
        self.assertEqual(item.handed_out_at, self.running[0])
        self.assertEqual(item.returned_at, self.now)
        self.assertFalse(item.is_active)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RETURNED)

    def test_service_rejects_not_endable_items(self):
        from .services import end_self_service_use

        before = self._booking([(self.onsite, self.future)])
        with self.assertRaisesMessage(ValueError, "not_started"):
            end_self_service_use(before.items.get(), now=self.now)
        loan = self._booking([(self.loan, self.running)])
        desk = self._booking([(self.onsite_desk, self.running)])
        pending = self._booking([(self.onsite, self.running)], status=Booking.Status.PENDING)
        for booking in (loan, desk, pending):
            with self.assertRaisesMessage(ValueError, "not_endable"):
                end_self_service_use(booking.items.get(), now=self.now)
            item = booking.items.get()
            self.assertTrue(item.is_active)
            self.assertIsNone(item.returned_at)
        closed = self._booking([(self.onsite, self.running)])
        end_self_service_use(closed.items.get(), now=self.now)
        with self.assertRaisesMessage(ValueError, "not_endable"):
            end_self_service_use(closed.items.get(), now=self.now)

    def test_nightly_job_skips_manually_ended_item(self):
        from .services import complete_self_service_items, end_self_service_use

        booking = self._booking([(self.onsite, self.running)])
        end_self_service_use(booking.items.get(), now=self.now)
        later = self.running[1] + timedelta(hours=1)
        self.assertEqual(complete_self_service_items(later), 0)
        item = booking.items.get()
        self.assertEqual(item.returned_at, self.now)
        self.assertEqual(item.handed_out_at, self.running[0])

    # --- serializer --------------------------------------------------------

    def test_can_end_use_flag(self):
        running = self._booking([(self.onsite, self.running), (self.loan, self.running)])
        upcoming = self._booking([(self.onsite, self.future)])
        desk = self._booking([(self.onsite_desk, self.running)])
        self.client.force_login(self.borrower)
        rows = {b["id"]: b for b in self.client.get("/api/bookings/").json()["results"]}
        flags = {i["product_title"]: i["can_end_use"] for i in rows[running.id]["items"]}
        self.assertEqual(flags, {"Workstation": True, "Camera": False})
        self.assertFalse(rows[upcoming.id]["items"][0]["can_end_use"])
        self.assertFalse(rows[desk.id]["items"][0]["can_end_use"])
        # Lenders see the same flag.
        self.client.force_login(self.lender)
        data = self.client.get(f"/api/manage/bookings/{running.id}/").json()
        flags = {i["product_title"]: i["can_end_use"] for i in data["items"]}
        self.assertEqual(flags, {"Workstation": True, "Camera": False})

    # --- borrower endpoint ---------------------------------------------------

    def test_borrower_ends_own_running_use(self):
        booking = self._booking([(self.onsite, self.running)])
        item = booking.items.get()
        response = self._end(booking, item)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], booking.id)
        self.assertEqual(data["status"], Booking.Status.RETURNED)
        self.assertFalse(data["items"][0]["can_end_use"])
        self.assertIsNotNone(data["items"][0]["returned_at"])

    def test_rest_of_period_is_free_again(self):
        from .services import available_resources

        booking = self._booking([(self.onsite, self.running)])
        item = booking.items.get()
        rest = (self.now + timedelta(hours=1), self.running[1])
        free = lambda: set(  # noqa: E731
            available_resources(self.onsite, *rest, ignore_planning=True)
            .values_list("id", flat=True)
        )
        self.assertNotIn(item.resource_id, free())
        self.assertEqual(self._end(booking, item).status_code, 200)
        self.assertIn(item.resource_id, free())

    def test_borrower_cannot_end_foreign_booking(self):
        other = User.objects.create_user(username="bob")
        booking = self._booking([(self.onsite, self.running)])
        self.client.force_login(other)
        response = self.client.post(
            f"/api/bookings/{booking.id}/end-use/", {"item": booking.items.get().id},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(booking.items.get().is_active)

    def test_borrower_unknown_item_is_404(self):
        booking = self._booking([(self.onsite, self.running)])
        foreign = self._booking([(self.onsite, self.running)])
        self.client.force_login(self.borrower)
        response = self.client.post(
            f"/api/bookings/{booking.id}/end-use/", {"item": foreign.items.get().id},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_borrower_errors(self):
        upcoming = self._booking([(self.onsite, self.future)])
        response = self._end(upcoming, upcoming.items.get())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "This use hasn't started yet."})
        for product in (self.loan, self.onsite_desk):
            booking = self._booking([(product, self.running)])
            response = self._end(booking, booking.items.get())
            self.assertEqual(response.status_code, 400)
            self.assertEqual(
                response.json(), {"detail": "This item can't be ended this way."}
            )

    def test_borrower_errors_in_german(self):
        upcoming = self._booking([(self.onsite, self.future)])
        response = self._end(upcoming, upcoming.items.get(), HTTP_ACCEPT_LANGUAGE="de")
        self.assertEqual(
            response.json()["detail"], "Diese Nutzung hat noch nicht begonnen."
        )
        loan = self._booking([(self.loan, self.running)])
        response = self._end(loan, loan.items.get(), HTTP_ACCEPT_LANGUAGE="de")
        self.assertEqual(
            response.json()["detail"], "Dieser Gegenstand lässt sich so nicht beenden."
        )

    def test_borrower_malformed_item_is_400(self):
        booking = self._booking([(self.onsite, self.running)])
        self.client.force_login(self.borrower)
        url = f"/api/bookings/{booking.id}/end-use/"
        for body in ({"item": "abc"}, {"item": [1]}, {"item": {"a": 1}}, {}, {"item": None}):
            response = self.client.post(url, body, format="json")
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.json(), {"detail": "Provide an 'item' id."})
        self.assertTrue(booking.items.get().is_active)

    def test_ended_period_is_not_endable(self):
        booking = self._booking([(self.onsite, self.past)])  # nightly not run yet
        item = booking.items.get()
        response = self._end(booking, item)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "This item can't be ended this way."})
        item.refresh_from_db()
        self.assertTrue(item.is_active)
        self.assertIsNone(item.returned_at)
        self.client.force_login(self.borrower)
        data = self.client.get(f"/api/bookings/{booking.id}/").json()
        self.assertFalse(data["items"][0]["can_end_use"])

    def test_bookings_collection_still_has_no_create(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.post("/api/bookings/", {}).status_code, 405)

    # --- desk endpoint -------------------------------------------------------

    def test_lender_ends_items_of_own_pool(self):
        booking = self._booking([(self.onsite, self.running), (self.onsite, self.running)])
        ids = list(booking.items.values_list("id", flat=True))
        response = self._desk_end(booking, ids)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], Booking.Status.RETURNED)
        self.assertIn("borrower", data)
        self.assertFalse(booking.items.filter(is_active=True).exists())

    def test_lender_of_other_pool_gets_404(self):
        other_pool = ResourcePool.objects.create(name="Other", pool_id="OTH")
        stranger = User.objects.create_user(username="stranger")
        make_lender(stranger, other_pool)
        booking = self._booking([(self.onsite, self.running)])
        response = self._desk_end(booking, [booking.items.get().id], user=stranger)
        self.assertEqual(response.status_code, 404)
        self.assertTrue(booking.items.get().is_active)

    def test_desk_is_all_or_nothing(self):
        booking = self._booking([(self.onsite, self.running), (self.loan, self.running)])
        ids = list(booking.items.values_list("id", flat=True))
        response = self._desk_end(booking, ids)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(booking.items.filter(is_active=True).count(), 2)
        # Unknown id → 400 too, nothing closed.
        onsite = self._item(booking, self.onsite)
        response = self._desk_end(booking, [onsite.id, 999999])
        self.assertEqual(response.status_code, 400)
        self.assertTrue(booking.items.get(id=onsite.id).is_active)
        # Missing/empty list → 400.
        self.assertEqual(self._desk_end(booking, []).status_code, 400)
        # Only the endable one → 200; the loan item stays.
        response = self._desk_end(booking, [onsite.id])
        self.assertEqual(response.status_code, 200)
        self.assertFalse(booking.items.get(id=onsite.id).is_active)
        self.assertTrue(self._item(booking, self.loan).is_active)


class OverdueReminderTests(TestCase):
    """Separate, configurable missed-pickup / missed-return reminders, the
    per-product setting and the pool notice after the last one (#221)."""

    def setUp(self):
        from catalog.models import NotificationSetting

        self.product, self.resources = _make_product_with_resources(4)
        self.pool = self.resources[0].resource_pool
        self.user = User.objects.create_user(
            username="alice", first_name="Alice", last_name="Doe",
            email="alice@example.org", language="en",
        )
        self.setting = NotificationSetting.load()
        # Booked Fri 1 – Sat 2 May 2099 (last booked day: 2 May).
        self.start = timezone.make_aware(datetime(2099, 5, 1))
        self.end = self.start + timedelta(days=2)
        mail.outbox.clear()

    def _at(self, day):
        """The daily run at 06:30 local time on ``day`` May 2099."""
        return timezone.make_aware(datetime(2099, 5, day, 6, 30))

    def _run(self, day):
        from lending.services import send_overdue_reminders

        return send_overdue_reminders(now=self._at(day))

    def _book(self, *rows):
        """``rows``: (resource, start, end, handed_out)."""
        booking = create_reservation(
            self.user, [(r, s, e) for r, s, e, _out in rows],
            status=Booking.Status.CONFIRMED,
        )
        out = [r.id for r, _s, _e, handed in rows if handed]
        if out:
            BookingItem.objects.filter(booking=booking, resource_id__in=out).update(
                handed_out_at=self.start
            )
            Booking.objects.filter(pk=booking.pk).update(
                status=Booking.Status.HANDED_OUT
            )
        return booking

    def _out(self, resource=None):
        return self._book((resource or self.resources[0], self.start, self.end, True))

    def _pending_pickup(self, resource=None):
        return self._book((resource or self.resources[0], self.start, self.end, False))

    def _hourly_resource(self, mode="auto"):
        ptype = ProductType.objects.create(name="Laser")
        product = Product.objects.create(
            product_type=ptype, title="Laser cutter",
            lending_type=Product.LendingType.HOURS, overdue_reminders=mode,
        )
        return Resource.objects.create(
            product=product, resource_pool=self.pool,
            inventory_number="LC-1", qr_code_id="QR-LC-1",
        )

    def _item(self, booking, resource=None):
        return BookingItem.objects.get(
            booking=booking, resource=resource or self.resources[0]
        )

    def _borrower_mails(self):
        return [m for m in mail.outbox if m.to == ["alice@example.org"]]

    def _configure(self, **fields):
        for key, value in fields.items():
            setattr(self.setting, key, value)
        self.setting.save()

    def test_pickup_reminder_once_next_day_by_default(self):
        booking = self._pending_pickup()
        self.assertEqual(self._run(1)["pickup"], 0)  # pickup day itself
        self.assertEqual(self._run(2)["pickup"], 1)
        msg = mail.outbox[0]
        self.assertIn("pickup overdue", msg.subject)
        self.assertIn(booking.code, msg.subject)
        self.assertIn("DigiLab-000", msg.body)
        for day in (3, 4, 10):
            self._run(day)
        self.assertEqual(len(mail.outbox), 1)
        item = self._item(booking)
        self.assertEqual(item.overdue_pickup_reminders, 1)
        self.assertEqual(item.overdue_return_reminders, 0)
        reminder = booking.reminders.get()
        self.assertEqual((reminder.overdue_pickups, reminder.overdue_returns), (1, 0))

    def test_return_reminders_daily_up_to_three(self):
        booking = self._out()
        self.assertEqual(self._run(2)["return"], 0)  # last booked day
        for day in (3, 4, 5):
            self.assertEqual(self._run(day)["return"], 1, day)
            self._run(day)  # a second run the same day sends nothing
        for day in (6, 7, 20):
            self._run(day)
        mails = self._borrower_mails()
        self.assertEqual(len(mails), 3)
        self.assertTrue(all("return overdue" in m.subject for m in mails))
        self.assertIn("have not been returned yet", mails[0].body)
        self.assertEqual(self._item(booking).overdue_return_reminders, 3)
        self.assertEqual(
            list(booking.reminders.values_list("overdue_returns", flat=True)), [1, 1, 1]
        )

    def test_interval_respected(self):
        self._configure(overdue_return_interval_days=2, overdue_return_count=3)
        self._out()
        sent = [self._run(day)["return"] for day in range(3, 10)]
        self.assertEqual(sent, [1, 0, 1, 0, 1, 0, 0])

    def test_disabled_kinds_send_nothing(self):
        booking = self._book(
            (self.resources[0], self.start, self.end, True),
            (self.resources[1], self.start, self.end, False),
        )
        self._configure(overdue_pickup_enabled=False, overdue_return_enabled=False)
        for day in (3, 4):
            self.assertEqual(self._run(day), {"pickup": 0, "return": 0, "pool": 0})
        self.assertEqual(mail.outbox, [])
        # Return reminders on again: continue from the counter, pickup stays off.
        self._configure(overdue_return_enabled=True)
        self.assertEqual(self._run(5)["return"], 1)
        BookingItem.objects.filter(pk=self._item(booking).pk).update(
            overdue_return_reminders=2
        )
        self._configure(overdue_return_enabled=False)
        self._run(6)
        self._configure(overdue_return_enabled=True)
        self.assertEqual(self._run(7)["return"], 1)
        self.assertEqual(self._run(8)["return"], 0)  # 3 of 3
        self.assertEqual(len(mail.outbox), 2)

    def test_hourly_auto_product_skipped_always_product_reminded(self):
        resource = self._hourly_resource()
        at = timezone.make_aware(datetime(2099, 5, 1, 10))
        booking = self._book((resource, at, at + timedelta(hours=2), True))
        self._run(2)
        self._run(3)
        self.assertEqual(mail.outbox, [])
        resource.product.overdue_reminders = Product.OverdueReminders.ALWAYS
        resource.product.save()
        self.assertEqual(self._run(4)["return"], 1)
        self.assertIn("LC-1", mail.outbox[0].body)
        self.assertEqual(self._item(booking, resource).overdue_return_reminders, 1)

    def test_never_product_skipped(self):
        self.product.overdue_reminders = Product.OverdueReminders.NEVER
        self.product.save()
        self.pool.email = "lab@uni.example"
        self.pool.save()
        self._out()
        self._pending_pickup(self.resources[1])
        for day in range(2, 12):
            self._run(day)
        self.assertEqual(mail.outbox, [])

    def test_mixed_booking_lists_only_qualifying_items(self):
        hourly = self._hourly_resource()
        self._book(
            (self.resources[0], self.start, self.end, True),
            (hourly, self.start + timedelta(hours=10),
             self.start + timedelta(hours=12), True),
        )
        self.assertEqual(self._run(3)["return"], 1)
        body = mail.outbox[0].body
        self.assertIn("DigiLab-000", body)
        self.assertNotIn("LC-1", body)
        self.assertNotIn("Laser cutter", body)

    def test_pickup_and_return_separate_mails(self):
        later = self.start + timedelta(days=4)  # Tue 5 May
        booking = self._book(
            (self.resources[0], self.start, self.end, True),
            (self.resources[1], later, later + timedelta(days=1), False),
        )
        self.assertEqual(self._run(6), {"pickup": 1, "return": 1, "pool": 0})
        pickup = next(m for m in mail.outbox if "pickup overdue" in m.subject)
        ret = next(m for m in mail.outbox if "return overdue" in m.subject)
        self.assertIn("DigiLab-001", pickup.body)
        self.assertNotIn("DigiLab-000", pickup.body)
        self.assertIn("DigiLab-000", ret.body)
        self.assertNotIn("DigiLab-001", ret.body)
        out, waiting = self._item(booking), self._item(booking, self.resources[1])
        self.assertEqual((out.overdue_pickup_reminders, out.overdue_return_reminders), (0, 1))
        self.assertEqual(
            (waiting.overdue_pickup_reminders, waiting.overdue_return_reminders), (1, 0)
        )
        self.assertEqual(self._run(7), {"pickup": 0, "return": 1, "pool": 0})

    def test_pool_notice_once_after_last_reminder_and_interval(self):
        self.pool.email = "lab@uni.example"
        self.pool.save()
        booking = self._out()
        for day in (3, 4, 5):
            self.assertEqual(self._run(day), {"pickup": 0, "return": 1, "pool": 0})
        self.assertEqual(self._run(6), {"pickup": 0, "return": 0, "pool": 1})
        notice = mail.outbox[-1]
        self.assertEqual(notice.to, ["lab@uni.example"])
        self.assertIn(booking.code, notice.subject)
        self.assertIn("Rückgabe überfällig", notice.subject)  # default language
        for text in ("DigiLab-000", "GoPro", "Alice Doe", "alice@example.org",
                     "3-mal", "überfällig seit"):
            self.assertIn(text, notice.body)
        self.assertIsNotNone(self._item(booking).overdue_pool_notified_at)
        for day in (7, 8, 30):
            self.assertEqual(self._run(day)["pool"], 0)
        self.assertEqual(len(mail.outbox), 4)

    def test_pool_notice_waits_for_interval(self):
        self.pool.email = "lab@uni.example"
        self.pool.save()
        self._configure(overdue_return_count=1, overdue_return_interval_days=3)
        self._out()
        self.assertEqual(self._run(3)["return"], 1)
        self.assertEqual([self._run(d)["pool"] for d in (4, 5, 6)], [0, 0, 1])

    def test_pool_notice_respects_switch_and_missing_email(self):
        self._configure(overdue_return_count=1)
        self.pool.email = "lab@uni.example"
        self.pool.notify_on_overdue_return = False
        self.pool.save()
        booking = self._out()
        self._run(3)
        self.assertEqual(self._run(4)["pool"], 0)
        self.pool.notify_on_overdue_return = True
        self.pool.email = ""
        self.pool.save()
        self.assertEqual(self._run(5)["pool"], 0)
        self.assertIsNone(self._item(booking).overdue_pool_notified_at)
        self.assertEqual(len(mail.outbox), 1)  # the borrower reminder only
        # Disabled return reminders suppress the notice too.
        self.pool.email = "lab@uni.example"
        self.pool.save()
        self._configure(overdue_return_enabled=False)
        self.assertEqual(self._run(6)["pool"], 0)
        self._configure(overdue_return_enabled=True)
        self.assertEqual(self._run(7)["pool"], 1)

    def test_no_pool_notice_when_returned(self):
        self._configure(overdue_return_count=1)
        self.pool.email = "lab@uni.example"
        self.pool.save()
        booking = self._out()
        self._run(3)
        BookingItem.objects.filter(booking=booking).update(
            returned_at=self._at(4)
        )
        self.assertEqual(self._run(5), {"pickup": 0, "return": 0, "pool": 0})
        self.assertEqual(len(mail.outbox), 1)

    def test_failed_mail_is_not_counted(self):
        """A genuine send failure (address present) gives the claim back."""
        booking = self._out()
        with mock.patch("lending.notifications.send_user_mail", return_value=False):
            self.assertEqual(self._run(3)["return"], 0)
        item = self._item(booking)
        self.assertEqual(item.overdue_return_reminders, 0)
        self.assertIsNone(item.overdue_return_reminded_at)
        self.assertEqual(self._run(3)["return"], 1)  # retried

    def test_borrower_without_email_is_counted_and_pool_told(self):
        self.user.email = ""
        self.user.save(update_fields=["email"])
        self.pool.email = "lab@uni.example"
        self.pool.save()
        booking = self._out()
        for day in (3, 4, 5):
            self.assertEqual(self._run(day), {"pickup": 0, "return": 0, "pool": 0})
        item = self._item(booking)
        self.assertEqual(item.overdue_return_reminders, 3)
        self.assertEqual(item.overdue_return_reminded_at, self._at(5))
        self.assertEqual(booking.reminders.count(), 0)  # nothing was mailed
        self.assertEqual(self._run(6)["pool"], 1)
        self.assertIn("keine E-Mail-Adresse", mail.outbox[0].body)
        self.assertEqual(len(mail.outbox), 1)

    def test_claim_skips_item_returned_meanwhile(self):
        from lending.services import _send_counted_overdue

        booking = self._out()
        stale = self._item(booking)  # read while still out
        BookingItem.objects.filter(pk=stale.pk).update(returned_at=self._at(3))
        self.assertFalse(
            _send_counted_overdue(booking, "return", [stale], self._at(3), self.setting)
        )
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._item(booking).overdue_return_reminders, 0)

    def test_claim_skips_item_picked_up_meanwhile(self):
        from lending.services import _send_counted_overdue

        booking = self._pending_pickup()
        stale = self._item(booking)
        BookingItem.objects.filter(pk=stale.pk).update(handed_out_at=self._at(2))
        self.assertFalse(
            _send_counted_overdue(booking, "pickup", [stale], self._at(2), self.setting)
        )
        self.assertEqual(mail.outbox, [])

    def test_later_item_gets_own_reminders_before_pool_notice(self):
        """Item A exhausts its return reminders and is returned; item B of
        the same booking goes overdue later → B gets its own borrower
        reminders first, the pool only after B's own count."""
        self.pool.email = "lab@uni.example"
        self.pool.save()
        later = self.start + timedelta(days=10)  # 11 May – 12 May
        booking = self._book(
            (self.resources[0], self.start, self.end, True),
            (self.resources[1], later, later + timedelta(days=2), True),
        )
        for day in (3, 4, 5):
            self.assertEqual(self._run(day)["return"], 1)
        BookingItem.objects.filter(pk=self._item(booking).pk).update(
            returned_at=self._at(5)
        )
        for day in range(6, 13):  # B is not overdue before 13 May
            self.assertEqual(self._run(day), {"pickup": 0, "return": 0, "pool": 0}, day)
        for day in (13, 14, 15):
            self.assertEqual(self._run(day), {"pickup": 0, "return": 1, "pool": 0}, day)
            self.assertIn("DigiLab-001", mail.outbox[-1].body)
            self.assertNotIn("DigiLab-000", mail.outbox[-1].body)
        self.assertEqual(self._run(16), {"pickup": 0, "return": 0, "pool": 1})
        notice = mail.outbox[-1]
        self.assertEqual(notice.to, ["lab@uni.example"])
        self.assertIn("DigiLab-001", notice.body)
        self.assertNotIn("DigiLab-000", notice.body)
        self.assertEqual(self._run(17)["pool"], 0)

    def test_new_overdue_item_joins_running_schedule_separately(self):
        """Two items overdue on different days in one booking: each is
        listed only while it is due itself."""
        self._configure(overdue_return_count=2, overdue_return_interval_days=2)
        later = self.start + timedelta(days=2)  # 3–4 May, overdue from 5 May
        booking = self._book(
            (self.resources[0], self.start, self.end, True),
            (self.resources[1], later, later + timedelta(days=2), True),
        )
        self._run(3)  # A (1st)
        self._run(4)  # nothing: A not due, B not overdue
        self._run(5)  # A (2nd) + B (1st) in one mail
        self._run(6)
        self._run(7)  # B (2nd)
        bodies = [m.body for m in self._borrower_mails()]
        self.assertEqual(len(bodies), 3)
        self.assertIn("DigiLab-000", bodies[0])
        self.assertNotIn("DigiLab-001", bodies[0])
        self.assertIn("DigiLab-000", bodies[1])
        self.assertIn("DigiLab-001", bodies[1])
        self.assertNotIn("DigiLab-000", bodies[2])
        self.assertEqual(self._item(booking).overdue_return_reminders, 2)
        self.assertEqual(
            self._item(booking, self.resources[1]).overdue_return_reminders, 2
        )

    def test_manual_remind_is_not_counted(self):
        from lending.services import remind_overdue_now

        self.product.overdue_reminders = Product.OverdueReminders.NEVER
        self.product.save()
        self._configure(overdue_return_enabled=False)
        booking = self._out()
        self.assertEqual(remind_overdue_now(booking, now=self._at(3)), 1)
        self.assertIn("return overdue", mail.outbox[0].subject)
        item = self._item(booking)
        self.assertEqual(item.overdue_return_reminders, 0)
        self.assertEqual(item.overdue_return_reminded_at, self._at(3))
        self.assertEqual(booking.reminders.count(), 1)

    def test_manual_remind_delays_next_automatic(self):
        from lending.services import remind_overdue_now

        self._configure(overdue_return_interval_days=2)
        booking = self._out()
        remind_overdue_now(booking, now=self._at(3))
        self.assertEqual([self._run(d)["return"] for d in (3, 4, 5)], [0, 0, 1])
        item = self._item(booking)
        self.assertEqual(item.overdue_return_reminders, 1)  # manual not counted

    def test_command_reports_counts(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("send_overdue_reminders", stdout=out)
        self.assertIn("0 pickup reminder(s), 0 return reminder(s), 0 pool notice(s)",
                      out.getvalue())


class OverdueReminderMigrationTests(TransactionTestCase):
    """#221: catalog 0070 copies ``reminder_note`` into both new notes and
    lending 0017 copies ``overdue_reminded_at`` onto the booking's currently
    overdue items (counter 1 for their kind); both are reversible."""

    BEFORE = [("catalog", "0069_category_constraint_names"),
              ("lending", "0016_pickup_reminder")]
    AFTER = [("catalog", "0070_overdue_reminders"),
             ("lending", "0017_overdue_reminders")]

    def _executor(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection)

    def _migrate(self, targets):
        import contextlib
        import io

        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(targets)

    def _apps(self, targets):
        return self._executor().loader.project_state(targets).apps

    def tearDown(self):
        executor = self._executor()
        self._migrate(executor.loader.graph.leaf_nodes())

    def test_migration_copies_note_and_reminded_at(self):
        self._migrate(self.BEFORE)
        apps = self._apps(self.BEFORE)
        Setting = apps.get_model("catalog", "NotificationSetting")
        OldBooking = apps.get_model("lending", "Booking")
        Setting.objects.create(
            pk=1, reminder_note="Alt", reminder_note_de="Alt", reminder_note_en="Old"
        )
        # accounts is not rolled back: the historical state only knows an
        # older user model, so create the user with the current one.
        user_id = User.objects.create_user(username="mig-alice").pk
        PT = apps.get_model("catalog", "ProductType")
        OldProduct = apps.get_model("catalog", "Product")
        Pool = apps.get_model("catalog", "ResourcePool")
        OldResource = apps.get_model("catalog", "Resource")
        OldItem = apps.get_model("lending", "BookingItem")
        pt = PT.objects.create(name="Mig-PT", name_de="Mig-PT")
        product = OldProduct.objects.create(
            product_type=pt, title="Mig-Cam", title_de="Mig-Cam"
        )
        pool = Pool.objects.create(name="Mig-Pool", name_de="Mig-Pool", pool_id="mig")
        res = [
            OldResource.objects.create(
                product=product, resource_pool=pool,
                inventory_number=f"MIG-{i}", qr_code_id=f"QR-MIG-{i}",
            )
            for i in range(5)
        ]
        now = timezone.now()
        stamp = now - timedelta(days=1)
        past = DateTimeTZRange(now - timedelta(days=10), now - timedelta(days=5))
        future = DateTimeTZRange(now + timedelta(days=5), now + timedelta(days=7))
        reminded = OldBooking.objects.create(
            borrower_id=user_id, status="handed_out", overdue_reminded_at=stamp
        ).pk
        out = OldItem.objects.create(
            booking_id=reminded, resource=res[0], period=past, handed_out_at=past.lower
        ).pk
        waiting = OldItem.objects.create(booking_id=reminded, resource=res[1], period=past).pk
        upcoming = OldItem.objects.create(
            booking_id=reminded, resource=res[2], period=future
        ).pk
        back = OldItem.objects.create(
            booking_id=reminded, resource=res[3], period=past, is_active=False,
            handed_out_at=past.lower, returned_at=past.upper,
        ).pk
        # Went overdue (today) after the booking's last reminder (yesterday):
        # it gets its own reminders, so it stays at 0.
        today_start = timezone.make_aware(
            datetime.combine(timezone.localdate(), time.min)
        )
        late_period = DateTimeTZRange(today_start - timedelta(days=2), today_start)
        late = OldItem.objects.create(
            booking_id=reminded, resource=res[4], period=late_period,
            handed_out_at=late_period.lower,
        ).pk
        fresh = OldBooking.objects.create(borrower_id=user_id, status="confirmed").pk
        fresh_item = OldItem.objects.create(
            booking_id=fresh, resource=res[2],
            period=DateTimeTZRange(now - timedelta(days=30), now - timedelta(days=28)),
        ).pk

        self._migrate(self.AFTER)
        apps = self._apps(self.AFTER)
        setting = apps.get_model("catalog", "NotificationSetting").objects.get(pk=1)
        for kind in ("pickup", "return"):
            self.assertEqual(getattr(setting, f"overdue_{kind}_note"), "Alt")
            self.assertEqual(getattr(setting, f"overdue_{kind}_note_de"), "Alt")
            self.assertEqual(getattr(setting, f"overdue_{kind}_note_en"), "Old")
        Item = apps.get_model("lending", "BookingItem")

        def state(pk):
            i = Item.objects.get(pk=pk)
            return (
                i.overdue_pickup_reminders, i.overdue_pickup_reminded_at,
                i.overdue_return_reminders, i.overdue_return_reminded_at,
                i.overdue_pool_notified_at,
            )

        self.assertEqual(state(out), (0, None, 1, stamp, None))
        self.assertEqual(state(waiting), (1, stamp, 0, None, None))
        for pk in (upcoming, back, late, fresh_item):  # not (yet) reminded
            self.assertEqual(state(pk), (0, None, 0, None, None))

        # Backwards (best effort): the note and the timestamp come back.
        self._migrate(self.BEFORE)
        apps = self._apps(self.BEFORE)
        setting = apps.get_model("catalog", "NotificationSetting").objects.get(pk=1)
        self.assertEqual(setting.reminder_note_en, "Old")
        self.assertEqual(
            apps.get_model("lending", "Booking").objects.get(pk=reminded).overdue_reminded_at,
            stamp,
        )
