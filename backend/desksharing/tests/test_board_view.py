# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts import roles
from accounts.models import AccessGroup
from desksharing import board_view, booking, hours, privacy
from desksharing.models import (
    Absence, DeskProfile, DeskSettings, Display, PersonalStatus, Place, Reservation,
)
from desksharing.tests.test_booking import setup_department
from desksharing.tests.test_rights import make_pool
from lending.models import Block

User = get_user_model()
DAY = date(2027, 3, 2)  # a Tuesday


def at(hour, minute=0):
    return datetime(2027, 3, 2, hour, minute, tzinfo=hours.TZ)


class BoardViewTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.now = at(10)
        self.staff = AccessGroup.objects.create(name="Staff")
        self.staff.members.add(self.member, self.other)
        self.member.last_name, self.other.last_name = "Engel", "Berger"
        self.member.save()
        self.other.save()
        self.board = self.make_board(self.staff)

    def make_board(self, *groups, pools=None):
        board = Display.objects.create(
            kind=Display.Kind.BOARD, name="Flur", secret_hash=f"{Display.objects.count():064d}"
        )
        board.board_pools.set([self.pool] if pools is None else pools)
        board.board_groups.set(groups)
        return board

    def book(self, place, start, end, holder=None, **kw):
        holder = holder or self.member
        return booking.book(
            actor=holder, holder=holder, places=[place], day=DAY, start_hour=start,
            end_hour=end, **kw,
        )

    def view(self, board=None):
        return board_view.build_board_view(board or self.board, self.now)

    def names(self, board=None):
        return [p["name"] for p in self.view(board)["people"]]

    def test_members_listed_with_place_and_status(self):
        self.book(self.d1, 9, 12)
        until = self.now + timedelta(hours=1)
        PersonalStatus.objects.create(user=self.member, text="Gleich zurück", until=until)
        view = self.view()
        self.assertEqual(view["state"], "board")
        self.assertEqual(view["pools"], ["PoolA"])
        [row] = view["people"]
        self.assertEqual(row["name"], "Engel, Max")
        self.assertEqual(row["place"], "D1")
        self.assertIsNone(row["from"])
        self.assertEqual(row["status"], "Gleich zurück")
        self.assertEqual(row["status_until"], until.isoformat())

    def test_status_only_for_running_place(self):
        self.now = at(8)
        self.book(self.d1, 13, 15)
        PersonalStatus.objects.create(
            user=self.member, text="Homeoffice", until=at(9))
        [row] = self.view()["people"]
        self.assertEqual(row["from"], at(13).isoformat())
        self.assertIsNone(row["status"])
        self.assertIsNone(row["status_until"])

    def test_disabled_department_excluded_from_header(self):
        other_pool = make_pool("PoolB", self.group)
        board = self.make_board(self.staff, pools=[self.pool, other_pool])
        self.assertEqual(self.view(board)["pools"], ["PoolA", "PoolB"])
        DeskSettings.objects.filter(pool=other_pool).update(enabled=False)
        self.assertEqual(self.view(board)["pools"], ["PoolA"])

    def test_no_status_means_nulls(self):
        self.book(self.d1, 9, 12)
        [row] = self.view()["people"]
        self.assertIsNone(row["status"])
        self.assertIsNone(row["status_until"])

    def test_non_member_not_listed(self):
        outsider = User.objects.create_user("out", password="x")
        self.group.members.add(outsider)
        self.book(self.d1, 9, 12, holder=outsider)
        self.assertEqual(self.names(), [])

    def test_claim_member_listed(self):
        claimed = User.objects.create_user("cl", password="x", last_name="Claim")
        claimed.claims = {"dept": ["x"]}
        claimed.save()
        self.group.members.add(claimed)
        grp = AccessGroup.objects.create(name="Claims", claim_key="dept", claim_values=["x"])
        self.book(self.d1, 9, 12, holder=claimed)
        self.assertEqual(self.names(self.make_board(grp)), ["Claim"])

    def test_hidden_people_never_listed(self):
        self.book(self.d1, 9, 12)
        DeskProfile.objects.create(user=self.member, hide_name=True)
        self.d2.fixed_owner = self.other
        self.d2.save()
        DeskProfile.objects.create(user=self.other, hide_name=True)
        self.assertEqual(self.names(), [])

    def test_fixed_owner_listed_unless_absent(self):
        self.d2.fixed_owner = self.other
        self.d2.save()
        [row] = self.view()["people"]
        self.assertEqual((row["name"], row["place"], row["from"]), ("Berger, Ola", "D2", None))
        Absence.objects.create(user=self.other, start_date=DAY, end_date=DAY)
        self.assertEqual(self.names(), [])

    def test_ended_and_released_not_listed(self):
        self.book(self.d1, 8, 9)
        [res] = self.book(self.d2, 12, 14, holder=self.other)
        Reservation.objects.filter(pk=res.pk).update(status=Reservation.Status.RELEASED)
        self.assertEqual(self.names(), [])

    def test_one_row_per_person_next_place(self):
        self.now = at(11)
        self.book(self.d1, 8, 10)
        self.book(self.d2, 13, 15)
        [row] = self.view()["people"]
        self.assertEqual(row["place"], "D2")
        self.assertEqual(row["from"], at(13).isoformat())

    def test_running_beats_later(self):
        self.book(self.d1, 9, 11)
        self.book(self.d2, 13, 15)
        [row] = self.view()["people"]
        self.assertEqual((row["place"], row["from"]), ("D1", None))

    def test_other_pool_not_listed(self):
        other_pool = make_pool("PoolB", self.group)
        self.book(self.d2, 9, 12)
        self.book(self.d3, 9, 12, holder=self.other)
        Place.objects.filter(pk=self.d3.pk).update(pool=other_pool)
        self.assertEqual(self.names(), ["Engel, Max"])

    def test_sort_and_letters(self):
        names = [("Özdemir", "A"), ("Ober", "B"), ("albers", "C"), ("1abc", "D")]
        for i, (last, first) in enumerate(names):
            u = User.objects.create_user(f"s{i}", password="x", first_name=first, last_name=last)
            self.staff.members.add(u)
            self.group.members.add(u)
            place = Place.objects.create(room=self.room, name=f"X{i}")
            self.book(place, 9, 12, holder=u)
        zed = User.objects.create_user("zed", password="x", first_name="Zed")
        self.staff.members.add(zed)
        self.group.members.add(zed)
        self.book(Place.objects.create(room=self.room, name="XZ"), 9, 12, holder=zed)
        # Drop the two fixture members (Berger, Engel) from the board.
        self.staff.members.remove(self.member, self.other)
        people = self.view()["people"]
        self.assertEqual(
            [(p["name"], p["letter"]) for p in people],
            [("albers, C", "A"), ("Ober, B", "O"), ("Özdemir, A", "O"), ("Zed", "Z"),
             ("1abc, D", "#")],
        )

    def test_slot_text_option_c(self):
        outsider = User.objects.create_user("out", password="x", first_name="Olli")
        self.group.members.add(outsider)
        hidden = User.objects.create_user("hid", password="x", first_name="Hans")
        self.group.members.add(hidden)
        self.staff.members.add(hidden)
        self.book(self.m1, 9, 10, holder=outsider, comment="Jour fixe")
        self.book(self.m1, 10, 11, holder=self.member)
        self.book(self.m1, 11, 12, holder=outsider)
        self.book(self.m1, 12, 13, holder=hidden)
        # Opt-out after booking: member_ids, not the snapshot, must exclude them.
        DeskProfile.objects.create(user=hidden, hide_name=True)
        Reservation.objects.create(
            place=self.m1, pool=self.pool, holder=None, display=self.door_display(),
            period=hours.local_range(DAY, 13, 14),
        )
        [room] = self.view()["rooms"]
        self.assertEqual((room["name"], room["capacity"]), ("M1", 8))
        self.assertEqual(
            [s["text"] for s in room["slots"]],
            ["Jour fixe", "Max Engel", "belegt", "belegt", "Spontan belegt"],
        )

    def door_display(self):
        return Display.objects.create(
            kind=Display.Kind.DOOR, panel="2.1", room=self.m1.room, secret_hash="d" * 64
        )

    def test_board_slot_text_requires_member_ids(self):
        with self.assertRaises(TypeError):
            privacy.board_slot_text(Reservation())

    def test_fixed_owner_not_listed_on_closed_days(self):
        self.d2.fixed_owner = self.other
        self.d2.save()
        s = DeskSettings.for_pool(self.pool)
        s.business_hours = {k: v for k, v in s.business_hours.items() if k != str(DAY.weekday())}
        s.save()
        self.assertEqual(self.names(), [])
        s.business_hours[str(DAY.weekday())] = [6, 20]
        s.save()
        self.assertEqual(len(self.names()), 1)
        Block.objects.create(period=hours.local_range(DAY, 0, 24))
        self.assertEqual(self.names(), [])

    def test_disabled_department_contributes_nothing(self):
        self.book(self.d1, 9, 12)
        self.d2.fixed_owner = self.other
        self.d2.save()
        self.book(self.m1, 9, 10)
        self.assertEqual(len(self.view()["people"]), 2)
        s = DeskSettings.for_pool(self.pool)
        s.enabled = False
        s.save()
        view = self.view()
        self.assertEqual((view["people"], view["rooms"]), ([], []))

    def test_hours_fallback_when_closed_today(self):
        s = DeskSettings.for_pool(self.pool)
        s.business_hours = {}
        s.save()
        self.assertEqual(self.view()["hours"], [8, 18])

    def test_system_all_group_adds_nobody(self):
        board = self.make_board(roles.all_users_group())
        self.book(self.d1, 9, 12)
        self.assertEqual(self.view(board)["people"], [])
        self.assertEqual(privacy.board_member_ids(board), set())

    def test_hours_span_pools(self):
        pool_b = make_pool("PoolB", self.group)
        for pool, span in ((self.pool, [8, 16]), (pool_b, [9, 18])):
            s = DeskSettings.for_pool(pool)
            s.business_hours = {str(d): span for d in range(7)}
            s.save()
        board = self.make_board(self.staff, pools=[self.pool, pool_b])
        self.assertEqual(self.view(board)["hours"], [8, 18])
        self.assertEqual(self.view(self.make_board(self.staff, pools=[]))["hours"], [8, 18])
