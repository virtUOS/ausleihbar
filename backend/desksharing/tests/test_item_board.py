# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Item board: the payload of a kiosk board with content "items"."""
import json
from datetime import datetime
from unittest import mock

from django.core.cache import cache, caches
from django.test import TestCase

from catalog.models import Product, Resource
from desksharing import displays
from desksharing.hours import TZ
from desksharing.item_board_view import build_item_board_view
from desksharing.item_view import build_item_view
from desksharing.models import Display
from desksharing.tests.test_item_view import add_item, at, make_item_fixture
from lending import opening

BOARD = "/api/displays/board/"
SECRET = "01" * 32


class ItemBoardTests(TestCase):
    def setUp(self):
        make_item_fixture(self)
        self.now = at(12)
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()
        caches["throttle"].clear()
        self.second = Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="WS-0043",
            qr_code_id="QR-WS-0043",
        )
        loan = Product.objects.create(
            product_type=self.product.product_type, title="Beamer",
            lending_type=Product.LendingType.HOURS,
        )
        Resource.objects.create(
            product=loan, resource_pool=self.pool, inventory_number="B-1", qr_code_id="QR-B-1",
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="WS-0001",
            qr_code_id="QR-WS-0001", status=Resource.Status.RETIRED,
        )
        self.board = Display.objects.create(
            kind=Display.Kind.BOARD, board_content=Display.BoardContent.ITEMS,
            secret_hash=displays.hash_secret(SECRET), paired_at=self.now, name="Werkstatt",
        )
        self.board.board_pools.set([self.pool])

    def payload(self, now=None):
        return build_item_board_view(self.board, now or self.now)

    def test_lists_only_self_service_units(self):
        ids = [i["id"] for i in self.payload()["items"]]
        self.assertEqual(ids, [self.resource.pk, self.second.pk])
        self.assertEqual(self.payload()["pools"], ["Werkstatt"])

    def test_states_match_item_sign(self):
        add_item(self, at(11), at(13), checked_in_at=at(11, 2))
        items = {i["id"]: i for i in self.payload()["items"]}
        running = items[self.resource.pk]
        self.assertEqual(running["state"], "in_use")
        self.assertEqual(running["state"], build_item_view(self.resource, now=self.now).state)
        self.test_resource = self.resource
        self.resource = self.second
        add_item(self, at(14), at(15))
        self.resource = self.test_resource
        free = {i["id"]: i for i in self.payload()["items"]}[self.second.pk]
        self.assertEqual(free["state"], "free")
        self.assertEqual(free["free_until"], at(14).isoformat())

    def test_slots_include_past_today_and_codes(self):
        past = add_item(self, at(8), at(9), checked_in_at=at(8, 1))
        add_item(self, at(10), at(11), released_at=at(10, 40), is_active=False)
        future = add_item(self, at(14), at(15))
        slots = self.payload()["items"][0]["slots"]
        self.assertEqual(
            [(s["code"], s["past"]) for s in slots],
            [(past.booking.code, True), (future.booking.code, False)],
        )

    def test_expired_ended_slot_is_not_listed(self):
        # Ended without check-in, not yet released by cron: counts as released.
        add_item(self, at(8), at(9), checkin_required=True)
        kept = add_item(self, at(9), at(10), checkin_required=True, checked_in_at=at(9, 1))
        slots = self.payload()["items"][0]["slots"]
        self.assertEqual([(s["code"], s["past"]) for s in slots], [(kept.booking.code, True)])

    def test_use_ended_early_stays_as_past_slot(self):
        # Checked out at 11:30 of an 11-13 slot: closed as used, inactive.
        early = add_item(
            self, at(11), at(13), checked_in_at=at(11, 1), handed_out_at=at(11, 1),
            returned_at=at(11, 30), is_active=False,
        )
        slots = self.payload()["items"][0]["slots"]
        self.assertEqual(
            [(s["code"], s["past"], s["end"]) for s in slots],
            [(early.booking.code, True, at(11, 30).isoformat())],
        )

    def test_trashed_product_not_listed(self):
        Product.all_objects.filter(pk=self.product.pk).update(deleted_at=self.now)
        self.assertEqual(self.payload()["items"], [])

    def test_no_person_data(self):
        add_item(self, at(8), at(9))
        add_item(self, at(14), at(15))
        text = json.dumps(self.payload())
        for secret in ("zzz", "Zzzunique", "Borrower", "zzzunique@example.org", "Zzzunique note"):
            self.assertNotIn(secret, text)

    def test_closed_day(self):
        saturday = at(12, day=6)
        self.pool.closed_weekdays = [5]
        self.pool.save()
        payload = self.payload(saturday)
        self.assertEqual({i["state"] for i in payload["items"]}, {"closed"})
        self.assertEqual(payload["hours"], [8, 18])

    def test_hours_follow_opening_ranges(self):
        self.pool.opening_hours = {k: [["07:30", "16:15"]] for k in opening.WEEKDAY_KEYS}
        self.pool.save()
        self.assertEqual(self.payload()["hours"], [7, 17])

    def test_empty_and_inactive_pool(self):
        self.pool.is_active = False
        self.pool.save()
        payload = self.payload()
        self.assertEqual(payload["pools"], [])
        self.assertEqual(payload["items"], [])

    def test_kiosk_endpoint_serves_items(self):
        r = self.client.get(BOARD, HTTP_AUTHORIZATION=f"Bearer {SECRET}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["content"], "items")
        again = self.client.get(
            BOARD, HTTP_AUTHORIZATION=f"Bearer {SECRET}", HTTP_IF_NONE_MATCH=r["ETag"]
        )
        self.assertEqual(again.status_code, 304)

    def test_staff_payload_has_content(self):
        from desksharing.board_view import build_board_view

        self.board.board_content = Display.BoardContent.STAFF
        self.assertEqual(build_board_view(self.board, self.now)["content"], "staff")
