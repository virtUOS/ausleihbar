# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import TestCase
from rest_framework.test import APIClient

from accounts import roles
from accounts.models import AccessGroup
from catalog.models import Product, ProductType, Resource
from desksharing import booking, displays, hours
from desksharing.models import DeskSettings, Display
from desksharing.tests.test_booking import setup_department
from desksharing.tests.test_rights import make_pool, new_pool

User = get_user_model()
BASE = "/api/desks/manage/displays/"
NOW = datetime(2027, 3, 2, 9, 0, tzinfo=hours.TZ)


def secret(n=0):
    return f"{n:02x}" * 32


class BoardAdminTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.group = AccessGroup.objects.create(name="Staff")
        self.app_admin = User.objects.create_user("root", password="x", is_staff=True)
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()
        caches["throttle"].clear()
        self.api = APIClient()
        self.api.force_authenticate(self.app_admin)
        self.dept_api = APIClient()
        self.dept_api.force_authenticate(self.lender)

    def pending(self, kind=Display.Kind.BOARD, n=1, code="ABCD2345"):
        return Display.objects.create(
            kind=kind, panel="" if kind == Display.Kind.BOARD else "5.79",
            secret_hash=displays.hash_secret(secret(n)), pairing_code=code,
            pairing_expires_at=NOW + timedelta(minutes=5),
        )

    def body(self, **extra):
        return {"code": "ABCD2345", "name": "Foyer", "kind": "board",
                "pools": [self.pool.pk], "groups": [self.group.pk], "theme": "dark", **extra}

    def paired_board(self):
        board = self.pending()
        board.paired_at = NOW
        board.pairing_code = ""
        board.save()
        board.board_pools.set([self.pool])
        board.board_groups.set([self.group])
        return board

    def make_unit(self, pool, number="U-1", selfservice=True, **kw):
        ptype, _ = ProductType.objects.get_or_create(name="T")
        product = Product.objects.create(
            product_type=ptype, title="Laser " + number,
            use_type="onsite" if selfservice else "loan",
            requires_handout=not selfservice,
        )
        return Resource.objects.create(
            product=product, resource_pool=pool, inventory_number=number,
            qr_code_id="QR-" + number, **kw,
        )

    def lending_pool(self, name="Lab"):
        pool = new_pool(name)
        self.make_unit(pool, number=name + "-1")
        return pool

    def test_claim_board(self):
        d = self.pending()
        r = self.api.post(BASE + "claim/", self.body(), format="json")
        self.assertEqual(r.status_code, 200, r.content)
        d.refresh_from_db()
        self.assertEqual((d.paired_at, d.pairing_code, d.board_theme, d.name),
                         (NOW, "", "dark", "Foyer"))
        self.assertEqual(list(d.board_pools.all()), [self.pool])
        self.assertEqual(list(d.board_groups.all()), [self.group])
        body = r.json()
        self.assertEqual(body["kind"], "board")
        self.assertEqual(body["theme"], "dark")
        self.assertEqual(body["pools"], [{"id": self.pool.pk, "name": self.pool.name}])
        self.assertEqual(body["groups"], [{"id": self.group.pk, "name": "Staff"}])

    def test_claim_kind_mismatch(self):
        board = self.pending()
        r = self.api.post(BASE + "claim/", {"code": "ABCD2345", "room": self.room.pk},
                          format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "wrong_kind"))
        board.refresh_from_db()
        self.assertIsNone(board.paired_at)
        board.delete()
        self.pending(Display.Kind.DOOR, n=2)
        r = self.api.post(BASE + "claim/", self.body(), format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "wrong_kind"))

    def test_claim_rejects_system_all_group(self):
        d = self.pending()
        r = self.api.post(BASE + "claim/",
                          self.body(groups=[roles.all_users_group().pk]), format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_groups"))
        for bad in ([], [99999], "x"):
            r = self.api.post(BASE + "claim/", self.body(groups=bad), format="json")
            self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_groups"))
        d.refresh_from_db()
        self.assertIsNone(d.paired_at)

    def test_claim_rejects_non_desk_pool(self):
        self.pending()
        self.pool.desk_settings.enabled = False
        self.pool.desk_settings.save()
        for pools in ([self.pool.pk], [], [99999]):
            r = self.api.post(BASE + "claim/", self.body(pools=pools), format="json")
            self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))
        self.pool.desk_settings.enabled = True
        self.pool.desk_settings.save()
        r = self.api.post(BASE + "claim/", self.body(theme="neon"), format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_theme"))

    def test_patch_board_config(self):
        board = self.paired_board()
        other = AccessGroup.objects.create(name="Other")
        r = self.api.patch(f"{BASE}{board.pk}/", {
            "name": "Hall", "groups": [other.pk], "theme": "light"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        board.refresh_from_db()
        self.assertEqual((board.name, board.board_theme), ("Hall", "light"))
        self.assertEqual(list(board.board_groups.all()), [other])
        self.assertEqual(list(board.board_pools.all()), [self.pool])
        r = self.api.patch(f"{BASE}{board.pk}/", {"pools": [99999]}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))
        r = self.api.patch(f"{BASE}{board.pk}/", {"theme": "x"}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_theme"))

    def test_patch_board_room_rejected(self):
        board = self.paired_board()
        for key in ("room", "resource"):
            r = self.api.patch(f"{BASE}{board.pk}/", {key: self.room.pk}, format="json")
            self.assertEqual((r.status_code, r.json()["code"]), (400, "wrong_kind"))
        board.refresh_from_db()
        self.assertIsNone(board.room_id)

    def test_list_includes_board_with_kind(self):
        board = self.paired_board()
        self.pending(n=3, code="ZZZZ2345")  # unclaimed: not listed
        door = Display.objects.create(
            panel="5.79", secret_hash=displays.hash_secret(secret(2)), room=self.room,
            name="Door", paired_at=NOW)
        rows = {r["id"]: r for r in self.api.get(BASE).json()}
        self.assertEqual(set(rows), {board.pk, door.pk})
        self.assertEqual(rows[board.pk]["kind"], "board")
        self.assertEqual(rows[door.pk]["kind"], "door")
        self.assertEqual((rows[door.pk]["pools"], rows[door.pk]["groups"]), ([], []))
        ids = [r["id"] for r in self.api.get(BASE, {"pool": self.pool.pk}).json()]
        self.assertIn(board.pk, ids)
        self.assertEqual(self.api.get(BASE, {"pool": 99999}).json(), [])

    def test_board_preview_json(self):
        board = self.paired_board()
        r = self.api.get(f"{BASE}{board.pk}/board/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["state"], "board")
        self.assertEqual(r.json()["people"], [])
        self.assertEqual(self.api.get(f"{BASE}{board.pk}/preview.png").status_code, 404)
        door = Display.objects.create(
            panel="5.79", secret_hash=displays.hash_secret(secret(2)), room=self.room,
            paired_at=NOW)
        self.assertEqual(self.api.get(f"{BASE}{door.pk}/board/").status_code, 404)

    def test_board_preview_names_members_only(self):
        board = self.paired_board()
        dept = AccessGroup.objects.get(name="Dept A")
        insider = User.objects.create_user("in", password="x", last_name="Insider")
        outsider = User.objects.create_user("out", password="x", last_name="Outsider")
        dept.members.add(insider, outsider)
        self.group.members.add(insider)
        place = self.room.places.first()
        for user, p in ((insider, place), (outsider, self.room.places.last())):
            booking.book(actor=user, holder=user, places=[p], day=NOW.date(),
                         start_hour=9, end_hour=12)
        r = self.api.get(f"{BASE}{board.pk}/board/")
        self.assertEqual([p["name"] for p in r.json()["people"]], ["Insider"])

    def test_edit_board_with_disabled_department(self):
        other_pool = make_pool("PoolB", self.group)
        board = self.paired_board()
        board.board_pools.set([self.pool, other_pool])
        DeskSettings.objects.filter(pool=other_pool).update(enabled=False)
        r = self.api.patch(f"{BASE}{board.pk}/", {"name": "Neu"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["pools"], [{"id": self.pool.pk, "name": self.pool.name}])
        # What the edit form sends back (enabled pools only) is accepted.
        r = self.api.patch(f"{BASE}{board.pk}/", {"pools": [p["id"] for p in r.json()["pools"]]},
                           format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.api.get(f"{BASE}{board.pk}/board/").json()["pools"],
                         [self.pool.name])

    def test_board_options(self):
        roles.all_users_group()
        AccessGroup.objects.create(name="Aaa")
        r = self.api.get(BASE + "board-options/")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn({"id": self.pool.pk, "name": self.pool.name}, body["pools"])
        names = [g["name"] for g in body["groups"]]
        self.assertEqual(names, sorted(names))
        self.assertIn("Aaa", names)
        self.assertNotIn(roles.all_users_group().pk, [g["id"] for g in body["groups"]])

    def test_department_admin_forbidden(self):
        board = self.paired_board()
        self.pending(n=5, code="QQQQ2345")
        for call in (
            self.dept_api.post(BASE + "claim/", self.body(code="QQQQ2345"), format="json"),
            self.dept_api.patch(f"{BASE}{board.pk}/", {"name": "x"}, format="json"),
            self.dept_api.get(f"{BASE}{board.pk}/board/"),
            self.dept_api.get(BASE + "board-options/"),
        ):
            self.assertEqual(call.status_code, 403)

    def test_claim_item_board(self):
        lp = self.lending_pool()
        d = self.pending()
        r = self.api.post(BASE + "claim/", {
            "code": "ABCD2345", "kind": "board", "content": "items",
            "pools": [lp.pk], "theme": "dark"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(body["content"], "items")
        self.assertEqual(body["pools"], [{"id": lp.pk, "name": lp.name}])
        self.assertEqual(body["groups"], [])
        d.refresh_from_db()
        self.assertEqual(d.board_content, "items")

    def test_claim_item_board_rejects_inactive_pool(self):
        lp = self.lending_pool()
        lp.is_active = False
        lp.save()
        self.pending()
        r = self.api.post(BASE + "claim/", {
            "code": "ABCD2345", "kind": "board", "content": "items",
            "pools": [lp.pk]}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))

    def test_staff_board_still_requires_desk_department(self):
        lp = self.lending_pool()
        self.pending()
        r = self.api.post(BASE + "claim/", self.body(pools=[lp.pk]), format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))

    def test_switch_staff_to_items_needs_pools(self):
        lp = self.lending_pool()
        board = self.paired_board()
        board.last_etag = "old"
        board.save()
        r = self.api.patch(f"{BASE}{board.pk}/", {"content": "items"}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))
        r = self.api.patch(f"{BASE}{board.pk}/", {
            "content": "items", "pools": [lp.pk]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        board.refresh_from_db()
        self.assertEqual(board.board_content, "items")
        self.assertEqual(board.board_groups.count(), 0)
        self.assertEqual(list(board.board_pools.all()), [lp])
        self.assertEqual(board.last_etag, "")

    def test_switch_items_to_staff_needs_groups(self):
        lp = self.lending_pool()
        board = self.paired_board()
        board.board_content = Display.BoardContent.ITEMS
        board.save()
        board.board_groups.clear()
        board.board_pools.set([lp])
        r = self.api.patch(f"{BASE}{board.pk}/", {
            "content": "staff", "pools": [self.pool.pk]}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_groups"))
        board.refresh_from_db()
        self.assertEqual(board.board_content, "items")
        r = self.api.patch(f"{BASE}{board.pk}/", {
            "content": "staff", "pools": [self.pool.pk], "groups": [self.group.pk]},
            format="json")
        self.assertEqual(r.status_code, 200, r.content)
        board.refresh_from_db()
        self.assertEqual(board.board_content, "staff")
        self.assertEqual(list(board.board_groups.all()), [self.group])

    def test_patch_item_board_pools_only_validates_lending_pools(self):
        lp = self.lending_pool()
        board = self.paired_board()
        board.board_content = Display.BoardContent.ITEMS
        board.save()
        board.board_groups.clear()
        board.board_pools.set([lp])
        other = self.lending_pool("Other")
        r = self.api.patch(f"{BASE}{board.pk}/", {"pools": [other.pk]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(list(board.board_pools.all()), [other])
        other.is_active = False
        other.save()
        r = self.api.patch(f"{BASE}{board.pk}/", {"pools": [other.pk]}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_pools"))

    def test_invalid_content(self):
        self.pending()
        r = self.api.post(BASE + "claim/", self.body(content="x"), format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_content"))
        Display.objects.all().delete()
        board = self.paired_board()
        r = self.api.patch(f"{BASE}{board.pk}/", {"content": "x"}, format="json")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_content"))

    def test_board_options_lists_lending_pools(self):
        listed = self.lending_pool("Zed")
        first = self.lending_pool("Abc")
        loan_only = new_pool("Loans")
        self.make_unit(loan_only, "L-1", selfservice=False)
        retired = new_pool("Retired")
        self.make_unit(retired, "R-1", status=Resource.Status.RETIRED)
        inactive = self.lending_pool("Off")
        inactive.is_active = False
        inactive.save()
        r = self.api.get(BASE + "board-options/")
        self.assertEqual(r.json()["lending_pools"], [
            {"id": first.pk, "name": "Abc"}, {"id": listed.pk, "name": "Zed"}])
