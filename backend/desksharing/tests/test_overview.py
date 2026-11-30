# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AccessGroup
from desksharing import hours, overview
from desksharing import privacy
from desksharing.models import Absence, Building, Floor, Place, Reservation, Room
from desksharing.tests.test_booking import API, setup_department
from desksharing.tests.test_hours import next_weekday
from desksharing.tests.test_rights import make_pool

User = get_user_model()


class OverviewBase(TestCase):
    def setUp(self):
        setup_department(self)
        self.day = next_weekday(1)
        patcher = mock.patch("desksharing.notify.notify")
        patcher.start()
        self.addCleanup(patcher.stop)

    def at(self, hour, minute=0, day=None):
        d = day or self.day
        return datetime(d.year, d.month, d.day, hour, minute, tzinfo=hours.TZ)

    def reserve(self, place, holder, start=9, end=12, **kw):
        return Reservation.objects.create(
            place=place, holder=holder, booked_by=holder,
            period=hours.local_range(self.day, start, end), **kw,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client


class OverviewTests(OverviewBase):
    def test_overview_members_only(self):
        outsider = User.objects.create_user("outsider", password="x")
        other_dept = AccessGroup.objects.create(name="Dept B")
        make_pool("PoolB", other_dept)
        other_dept.members.add(outsider)
        q = {"pool": self.pool.pk, "day": self.day.isoformat()}
        self.assertEqual(self.client_for(outsider).get(f"{API}/overview/", q).status_code, 404)
        self.assertEqual(APIClient().get(f"{API}/overview/", q).status_code, 403)
        self.assertEqual(self.client_for(self.member).get(f"{API}/overview/", q).status_code, 200)
        # Department admins are members, too.
        self.assertEqual(self.client_for(self.lender).get(f"{API}/overview/", q).status_code, 200)
        self.assertEqual(
            self.client_for(self.member).get(f"{API}/overview/", {"pool": "x"}).status_code, 400
        )
        # Free-now: nothing for outsiders either.
        r = self.client_for(outsider).get(f"{API}/free-now/", {"pool": self.pool.pk})
        self.assertEqual(r.json(), [])

    def test_department_day_states(self):
        self.reserve(self.d1, self.member, 9, 11, checked_in_at=self.at(9, 5))
        self.reserve(self.d2, self.other, 10, 12, potentially_free_at=self.at(11))
        self.reserve(self.m1, self.other, 14, 16, comment="Retro")
        data = overview.department_day(self.pool, self.day, viewer=self.member)
        self.assertEqual(data["open_hours"], [6, 20])
        [floor] = data["floors"]
        self.assertIn("plan", floor)
        self.assertIn("scale_px_per_m", floor)  # sizes the plan symbols
        places = {p["id"]: p for p in floor["places"]}
        d1 = {h["hour"]: h for h in places[self.d1.pk]["hours"]}
        self.assertEqual(d1[9]["state"], "checked_in")
        self.assertEqual(d1[9]["holder"], "Max")
        self.assertTrue(d1[9]["mine"])
        self.assertEqual(d1[11]["state"], "free")
        d2 = {h["hour"]: h for h in places[self.d2.pk]["hours"]}
        self.assertEqual(d2[10]["state"], "potentially_free")
        self.assertEqual(d2[10]["holder"], "Ola")
        self.assertFalse(d2[10]["mine"])
        [timeline] = data["meeting_rooms"]
        self.assertEqual(timeline["id"], self.m1.pk)
        [entry] = timeline["reservations"]
        self.assertEqual(
            (entry["start_hour"], entry["end_hour"], entry["holder"], entry["comment"]),
            (14, 16, "Ola", "Retro"),
        )
        # Desk comments are not part of the overview.
        self.assertNotIn("comment", d1[9])

    def test_meeting_rooms_carry_floor_and_bookable(self):
        [timeline] = overview.department_day(self.pool, self.day, viewer=self.member)["meeting_rooms"]
        self.assertEqual(timeline["floor_id"], self.floor.pk)
        self.assertTrue(timeline["bookable"])
        restricted = AccessGroup.objects.create(name="Board")
        self.m1.access_groups.add(restricted)
        [timeline] = overview.department_day(self.pool, self.day, viewer=self.member)["meeting_rooms"]
        self.assertFalse(timeline["bookable"])
        places = {
            p["id"]: p
            for p in overview.department_day(self.pool, self.day, viewer=self.member)["floors"][0]["places"]
        }
        self.assertFalse(places[self.m1.pk]["bookable"])
        self.assertTrue(places[self.d1.pk]["bookable"])
        # Department admins may book every place of their department.
        [timeline] = overview.department_day(self.pool, self.day, viewer=self.lender)["meeting_rooms"]
        self.assertTrue(timeline["bookable"])

    def test_last_floor_is_the_floor_of_the_latest_own_booking(self):
        from desksharing.models import Floor, Room

        upper = Floor.objects.create(building=Building.objects.get_or_create(code="B1")[0], name="OG")
        room = Room.objects.create(floor=upper, pool=self.pool, name="R2")
        up = Place.objects.create(room=room, name="U1")
        data = lambda: overview.department_day(self.pool, self.day, viewer=self.member)  # noqa: E731
        self.assertIsNone(data()["last_floor_id"])
        self.reserve(up, self.member, 9, 10)
        self.assertEqual(data()["last_floor_id"], upper.pk)
        self.reserve(self.d1, self.member, 11, 12)
        self.assertEqual(data()["last_floor_id"], self.floor.pk)
        # Bookings made by someone else for the viewer do not count.
        Reservation.objects.create(
            place=up, holder=self.member, booked_by=self.lender,
            period=hours.local_range(self.day, 13, 14),
        )
        self.assertEqual(data()["last_floor_id"], self.floor.pk)
        # An inactive floor is skipped.
        self.floor.is_active = False
        self.floor.save()
        self.assertEqual(data()["last_floor_id"], upper.pk)

    def test_overview_closed_hours_and_fixed_places(self):
        self.d3.fixed_owner = self.other
        self.d3.save()
        data = overview.department_day(self.pool, self.day, viewer=self.member)
        d3 = next(p for p in data["floors"][0]["places"] if p["id"] == self.d3.pk)
        self.assertTrue(d3["fixed"])
        self.assertTrue(all(h["state"] == "booked" and h["holder"] == "Ola" for h in d3["hours"]))
        Absence.objects.create(user=self.other, start_date=self.day, end_date=self.day)
        data = overview.department_day(self.pool, self.day, viewer=self.member)
        d3 = next(p for p in data["floors"][0]["places"] if p["id"] == self.d3.pk)
        self.assertTrue(all(h["state"] == "free" for h in d3["hours"]))
        # A weekend day is closed.
        sunday = next_weekday(6)
        data = overview.department_day(self.pool, sunday, viewer=self.member)
        self.assertIsNone(data["open_hours"])
        self.assertEqual(data["floors"][0]["places"][0]["hours"], [])

    def test_room_neighbours(self):
        mine = self.reserve(self.d1, self.member, 9, 12)
        self.reserve(self.d2, self.other, 11, 13)
        self.reserve(self.d3, self.lender, 12, 14)  # no overlap
        self.reserve(self.m1, self.lender, 9, 12)  # other room
        self.assertEqual(overview.room_neighbours_bulk([mine], viewer=self.member), {mine.pk: ["Ola"]})

    def test_room_neighbours_bulk(self):
        from desksharing.models import Room

        room2 = Room.objects.create(floor=self.floor, pool=self.pool, name="R2")
        e1 = Place.objects.create(room=room2, name="E1")
        e2 = Place.objects.create(room=room2, name="E2")
        hidden = User.objects.create_user("hid", password="x", first_name="Hilde")
        privacy.set_hide_name(hidden, True)
        a = self.reserve(self.d1, self.member, 9, 12)
        b = self.reserve(e1, self.member, 9, 12)
        self.reserve(self.d2, self.other, 10, 11)
        self.reserve(self.d3, self.lender, 11, 13)
        self.reserve(e2, hidden, 8, 10, holder_hidden=True)
        rows = [a, b]
        bulk = overview.room_neighbours_bulk(rows, viewer=self.member)
        self.assertEqual(bulk[a.pk], ["Lea", "Ola"])
        self.assertEqual(bulk[b.pk], [None])

    def test_room_neighbours_bulk_meeting_room_empty(self):
        mine = self.reserve(self.m1, self.member, 9, 12)
        other_m = Place.objects.create(room=self.m1.room, name="M2", kind=Place.Kind.MEETING_ROOM, capacity=4)
        self.reserve(other_m, self.other, 9, 12)
        self.assertEqual(overview.room_neighbours_bulk([mine], viewer=self.member), {mine.pk: []})

    def test_mine_includes_neighbours(self):
        hidden = User.objects.create_user("hid", password="x", first_name="Hilde")
        privacy.set_hide_name(hidden, True)
        self.reserve(self.d1, self.member, 9, 12)
        self.reserve(self.d2, self.other, 9, 12)
        self.reserve(self.d3, hidden, 9, 12, holder_hidden=True)
        client = self.client_for(self.member)

        def counted():
            with CaptureQueriesContext(connection) as ctx:
                r = client.get(f"{API}/reservations/mine/")
            self.assertEqual(r.status_code, 200)
            return r.json(), len(ctx)

        counted()  # warm the per-user rights cache (department memberships)
        rows, one = counted()
        self.assertEqual(rows[0]["neighbours"], ["Ola", None])
        for h in (13, 14):
            self.reserve(self.d1, self.member, h, h + 1)
        rows, three = counted()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all("neighbours" in row for row in rows))
        self.assertEqual(one, three)

    def test_free_now(self):
        now = self.at(10, 30)
        self.reserve(self.d1, self.other, 10, 11)
        self.reserve(self.d2, self.other, 13, 15)
        rows = overview.free_now(self.pool, viewer=self.member, now=now)
        by_id = {r["id"]: r for r in rows}
        self.assertNotIn(self.d1.pk, by_id)
        self.assertEqual(by_id[self.d2.pk]["free_until"], self.at(13).isoformat())
        self.assertEqual(by_id[self.d3.pk]["free_until"], self.at(20).isoformat())
        self.assertIn(self.m1.pk, by_id)
        rows = overview.free_now(self.pool, viewer=self.member, kind="desk", now=now)
        self.assertNotIn(self.m1.pk, {r["id"] for r in rows})
        # Outside the business hours nothing is free.
        self.assertEqual(overview.free_now(self.pool, viewer=self.member, now=self.at(21)), [])

    def test_free_now_has_room_id(self):
        rows = overview.free_now(self.pool, viewer=self.member, now=self.at(10, 30))
        self.assertTrue(rows)
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id[self.d2.pk]["room_id"], self.d2.room_id)

    def test_free_now_api(self):
        r = self.client_for(self.member).get(
            f"{API}/free-now/", {"pool": self.pool.pk, "kind": "desk"}
        )
        self.assertEqual(r.status_code, 200)
        self.assertIsInstance(r.json(), list)
        r = self.client_for(self.member).get(f"{API}/free-now/", {"pool": self.pool.pk,
                                                                  "kind": "x"})
        self.assertEqual(r.status_code, 400)


class RoomPopularityTests(OverviewBase):
    def setUp(self):
        super().setUp()
        from desksharing.models import Room

        self.room2 = Room.objects.create(floor=self.floor, pool=self.pool, name="A-Room")
        self.e1 = Place.objects.create(room=self.room2, name="E1")
        self.now = self.at(18)

    def booked(self, place, days_ago, start, end, **kw):
        day = self.day - timedelta(days=days_ago)
        Reservation.objects.create(
            place=place, holder=self.member, booked_by=self.member,
            period=hours.local_range(day, start, end), **kw,
        )

    def test_order_by_booked_hours_per_place(self):
        # R1 has three places (D1–D3), A-Room one: 6 h on E1 beats 9 h on R1.
        self.booked(self.e1, 3, 9, 15)
        self.booked(self.d1, 3, 9, 18)
        order = overview.room_popularity(self.pool, now=self.now)
        self.assertEqual(order[:2], [self.room2.pk, self.room.pk])

    def test_fixed_places_and_cancelled_do_not_count(self):
        self.d1.fixed_owner = self.other
        self.d1.save()
        self.booked(self.d1, 3, 9, 18)  # fixed desk: ignored
        self.booked(self.d2, 3, 9, 10, status=Reservation.Status.CANCELLED)
        self.booked(self.e1, 3, 9, 10)
        order = overview.room_popularity(self.pool, now=self.now)
        self.assertEqual(order[0], self.room2.pk)

    def test_old_bookings_do_not_count(self):
        self.booked(self.d1, overview.POPULARITY_DAYS + 5, 9, 18)
        self.booked(self.e1, 3, 9, 10)
        self.assertEqual(overview.room_popularity(self.pool, now=self.now)[0], self.room2.pk)

    def test_endpoint_members_only_and_order_only(self):
        q = {"pool": self.pool.pk}
        r = self.client_for(self.member).get(f"{API}/room-popularity/", q)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()), {"order"})
        outsider = User.objects.create_user("outsider2", password="x")
        self.assertEqual(self.client_for(outsider).get(f"{API}/room-popularity/", q).status_code, 404)


class HoursEndpointTests(OverviewBase):
    def test_hours_open_closed_and_members_only(self):
        q = {"pool": self.pool.pk, "day": self.day.isoformat()}
        r = self.client_for(self.member).get(f"{API}/hours/", q)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual((body["open"], body["closed"]), ([6, 20], []))
        self.assertIsNone(body["min_hour"])
        self.assertIsInstance(body["closed_weekdays"], list)
        self.assertEqual(body["max_day"] is None, not self.pool.max_booking_months)
        self.assertEqual(
            self.client_for(self.member).get(f"{API}/hours/", {"pool": self.pool.pk}).status_code,
            400,
        )
        outsider = User.objects.create_user("hours_out", password="x")
        self.assertEqual(self.client_for(outsider).get(f"{API}/hours/", q).status_code, 404)
        self.assertEqual(APIClient().get(f"{API}/hours/", q).status_code, 403)
        # Closed weekday: no open interval.
        from desksharing.models import DeskSettings

        s = DeskSettings.objects.get(pool=self.pool)
        s.business_hours = {**(s.business_hours or {}), str(self.day.weekday()): None}
        s.save()
        r = self.client_for(self.member).get(f"{API}/hours/", q)
        body = r.json()
        self.assertEqual((body["open"], body["closed"]), (None, []))
        self.assertIn(self.day.weekday(), body["closed_weekdays"])
        # Today: the current Berlin hour is the first bookable one.
        today = timezone.localtime(timezone.now(), hours.TZ)
        r = self.client_for(self.member).get(
            f"{API}/hours/", {"pool": self.pool.pk, "day": today.date().isoformat()}
        )
        self.assertEqual(r.json()["min_hour"], today.hour)


class PoolFeaturesEndpointTests(OverviewBase):
    def test_features_members_only(self):
        from desksharing.models import Feature

        monitor = Feature.objects.create(name="Monitor", description="27 inch, USB-C")
        self.d1.features.add(monitor)
        self.d2.features.add(monitor)  # listed once
        Feature.objects.create(name="Unused")
        retired = Feature.objects.create(name="Retired only")
        self.d3.features.add(retired)
        self.d3.is_active = False
        self.d3.save()
        elsewhere = Feature.objects.create(name="Other department")
        pool_b = make_pool("PoolB", AccessGroup.objects.create(name="Dept B"))
        room_b = Room.objects.create(floor=self.floor, pool=pool_b, name="RB")
        Place.objects.create(room=room_b, name="DB").features.add(elsewhere)
        r = self.client_for(self.member).get(f"{API}/features/", {"pool": self.pool.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([f["name"] for f in r.json()], ["Monitor"])
        self.assertEqual(r.json()[0]["description"], "27 inch, USB-C")
        outsider = User.objects.create_user("feat_out", password="x")
        self.assertEqual(
            self.client_for(outsider).get(f"{API}/features/", {"pool": self.pool.pk}).status_code,
            404,
        )


class PlaceStatusTests(OverviewBase):
    def test_place_status_states(self):
        res = self.reserve(self.d1, self.member, 9, 11)
        self.reserve(self.d1, self.other, 14, 15)
        st = overview.place_status(self.d1, at=self.at(8), anonymous=False)
        self.assertEqual(st["state"], "free")
        self.assertEqual(st["until"], self.at(9).isoformat())
        self.assertEqual(st["next"], {"start": self.at(9).isoformat(),
                                      "end": self.at(11).isoformat()})
        st = overview.place_status(self.d1, at=self.at(10), anonymous=False)
        self.assertEqual((st["state"], st["holder"]), ("booked", "Max"))
        self.assertEqual(st["until"], self.at(11).isoformat())
        self.assertEqual(st["next"]["start"], self.at(14).isoformat())
        Reservation.objects.filter(pk=res.pk).update(potentially_free_at=self.at(10))
        self.assertEqual(
            overview.place_status(self.d1, at=self.at(10), anonymous=False)["state"],
            "potentially_free",
        )
        Reservation.objects.filter(pk=res.pk).update(checked_in_at=self.at(9))
        self.assertEqual(
            overview.place_status(self.d1, at=self.at(10), anonymous=False)["state"],
            "checked_in",
        )
        st = overview.place_status(self.d1, at=self.at(21), anonymous=False)
        self.assertEqual((st["state"], st["holder"]), ("closed", None))
        self.d2.is_active = False
        self.d2.save()
        self.assertEqual(
            overview.place_status(self.d2, at=self.at(10), anonymous=False)["state"], "closed"
        )

    def test_place_status_anonymous_for_lending_style_call(self):
        self.reserve(self.d1, self.member, 9, 11)
        self.reserve(self.m1, self.member, 9, 11, comment="Planning")
        for place in (self.d1, self.m1):
            st = overview.place_status(place, at=self.at(10), anonymous=True)
            self.assertEqual(st["state"], "booked")
            self.assertIsNone(st["holder"])
            self.assertNotIn("Max", str(st))
        self.d3.fixed_owner = self.member
        self.d3.save()
        st = overview.place_status(self.d3, at=self.at(10), anonymous=True)
        self.assertEqual((st["state"], st["holder"]), ("booked", None))
        self.assertEqual(
            overview.place_status(self.d3, at=self.at(10), anonymous=False)["holder"], "Max"
        )

    def test_overview_now_for_today(self):
        data = overview.department_day(
            self.pool, self.day, viewer=self.member, now=self.at(10)
        )
        place = data["floors"][0]["places"][0]
        self.assertEqual(place["now"]["state"], "free")
        data = overview.department_day(
            self.pool, self.day, viewer=self.member, now=self.at(10) - timedelta(days=1)
        )
        self.assertIsNone(data["floors"][0]["places"][0]["now"])


class OverviewPastDayTests(OverviewBase):
    def test_past_days_only_for_department_admins(self):
        past = timezone.localdate() - timedelta(days=1)
        q = {"pool": self.pool.pk, "day": past.isoformat()}
        r = self.client_for(self.member).get(f"{API}/overview/", q)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client_for(self.lender).get(f"{API}/overview/", q).status_code, 200)
        today = {"pool": self.pool.pk, "day": timezone.localdate().isoformat()}
        self.assertEqual(self.client_for(self.member).get(f"{API}/overview/", today).status_code, 200)


class QueryCountTests(OverviewBase):
    """The number of queries must not grow with the number of places."""

    def add_places(self, n):
        owners = [User.objects.create_user(f"owner{i}_{n}", password="x") for i in range(n)]
        self.group.members.add(*owners)
        for i, owner in enumerate(owners):
            hidden = Place.objects.create(room=self.room, name=f"F{n}-{i}", fixed_owner=owner)
            privacy.set_hide_name(owner, i % 2 == 0)
            Absence.objects.create(user=owner, start_date=self.day, end_date=self.day) if i % 3 == 0 else None
            free = Place.objects.create(room=self.room, name=f"P{n}-{i}")
            Reservation.objects.create(
                place=free, holder=owner, booked_by=owner,
                period=hours.local_range(self.day, 9, 11),
            )
            del hidden

    def count(self, fn):
        with CaptureQueriesContext(connection) as ctx:
            fn()
        return len(ctx.captured_queries)

    def measure(self):
        member = User.objects.get(pk=self.member.pk)  # fresh rights cache
        return (
            self.count(lambda: overview.department_day(
                self.pool, self.day, viewer=member, now=self.at(10))),
            self.count(lambda: overview.free_now(self.pool, viewer=member, now=self.at(10))),
        )

    def test_queries_do_not_grow_with_places(self):
        self.add_places(3)
        small = self.measure()
        self.add_places(10)
        large = self.measure()
        self.assertEqual(small, large)


class GuestViewTests(OverviewBase):
    """Guests (members of a place's access group, not of the department) see
    and book only those places."""

    def setUp(self):
        super().setUp()
        from desksharing.models import Feature

        self.guest = User.objects.create_user("guest", password="x")
        self.gg = AccessGroup.objects.create(name="Guests")
        self.gg.members.add(self.guest)
        self.floor2 = Floor.objects.create(building=self.floor.building, name="OG")
        self.room2 = Room.objects.create(floor=self.floor2, pool=self.pool, name="R2")
        self.gplace = Place.objects.create(room=self.room2, name="G1")
        self.gplace.access_groups.set([self.gg])
        self.feat = Feature.objects.create(name="Dock")
        self.gplace.features.add(self.feat)
        self.d1.features.add(Feature.objects.create(name="Monitor"))
        self.client = self.client_for(self.guest)
        self.q = {"pool": self.pool.pk}

    def test_whoami_lists_pool(self):
        from django.test import Client

        web = Client()
        web.force_login(self.guest)
        data = web.get("/api/whoami/").json()
        self.assertEqual(data["desk_pool_ids"], [self.pool.pk])
        self.assertEqual([p["id"] for p in data["desk_pools"]], [self.pool.pk])

    def test_overview_only_guest_place(self):
        r = self.client.get(f"{API}/overview/", {**self.q, "day": self.day.isoformat()})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual([f["id"] for f in data["floors"]], [self.floor2.pk])
        self.assertEqual([p["id"] for p in data["floors"][0]["places"]], [self.gplace.pk])
        self.assertEqual([r_["id"] for r_ in data["floors"][0]["rooms"]], [self.room2.pk])
        self.assertEqual(data["meeting_rooms"], [])

    def test_member_still_sees_everything(self):
        r = self.client_for(self.member).get(
            f"{API}/overview/", {**self.q, "day": self.day.isoformat()}
        )
        names = {p["name"] for f in r.json()["floors"] for p in f["places"]}
        self.assertEqual(names, {"D1", "D2", "D3", "M1", "G1"})

    def test_floors_features_popularity(self):
        r = self.client.get(f"{API}/floors/", self.q)
        self.assertEqual([f["id"] for f in r.json()["floors"]], [self.floor2.pk])
        self.assertIsNone(r.json()["last_floor_id"])
        r = self.client.get(f"{API}/features/", self.q)
        self.assertEqual([f["name"] for f in r.json()], ["Dock"])
        r = self.client.get(f"{API}/room-popularity/", self.q)
        self.assertEqual(r.json()["order"], [self.room2.pk])

    def test_free_now_and_availability_only_guest_place(self):
        with mock.patch("django.utils.timezone.now", return_value=self.at(9, 30)):
            r = self.client.get(f"{API}/free-now/", self.q)
        self.assertEqual([p["id"] for p in r.json()], [self.gplace.pk])
        r = self.client.get(f"{API}/availability/", {
            **self.q, "kind": "desk", "start_hour": 9, "end_hour": 10,
            "days": self.day.isoformat(),
        })
        self.assertEqual([p["id"] for p in r.json()], [self.gplace.pk])

    def test_place_days_only_guest_place(self):
        q = {"from": self.day.isoformat(), "to": self.day.isoformat()}
        self.assertEqual(self.client.get(f"{API}/places/{self.gplace.pk}/days/", q).status_code, 200)
        self.assertEqual(self.client.get(f"{API}/places/{self.d1.pk}/days/", q).status_code, 404)

    def test_guest_books_only_own_place(self):
        body = {"day": self.day.isoformat(), "start_hour": 9, "end_hour": 10}
        r = self.client.post(f"{API}/reservations/", {**body, "place_ids": [self.d1.pk]}, format="json")
        self.assertGreaterEqual(r.status_code, 400)
        r = self.client.post(f"{API}/reservations/", {**body, "place_ids": [self.gplace.pk]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)

    def test_outsider_without_group_still_404(self):
        nobody = User.objects.create_user("nobody", password="x")
        self.assertEqual(self.client_for(nobody).get(f"{API}/floors/", self.q).status_code, 404)

    def test_assistant_cannot_book_for_guest(self):
        body = {
            "day": self.day.isoformat(), "start_hour": 9, "end_hour": 10,
            "place_ids": [self.gplace.pk], "holder_id": self.guest.pk,
        }
        r = self.client_for(self.lender).post(f"{API}/reservations/", body, format="json")
        self.assertGreaterEqual(r.status_code, 400)
        self.assertFalse(Reservation.objects.filter(holder=self.guest).exists())

    def test_guest_sees_no_room_neighbours(self):
        neighbour = Place.objects.create(room=self.room2, name="G2")
        mine = self.reserve(self.gplace, self.guest)
        self.reserve(neighbour, self.member)
        self.assertEqual(overview.room_neighbours_bulk([mine], viewer=self.guest), {mine.pk: []})
        r = self.client.get(f"{API}/reservations/mine/")
        self.assertEqual(r.json()[0]["neighbours"], [])


class PersonalStatusShownTests(OverviewBase):
    """The voluntary status rides next to the holder's name in ``now``,
    with exactly the name rules of ``privacy``."""

    def set_status(self, user, text, until_hour=13):
        from desksharing.models import PersonalStatus

        return PersonalStatus.objects.update_or_create(
            user=user, defaults={"text": text, "until": self.at(until_hour)}
        )[0]

    def now_of(self, place, viewer, at=None):
        data = overview.department_day(self.pool, self.day, viewer=viewer, now=at or self.at(10))
        return next(p for f in data["floors"] for p in f["places"] if p["id"] == place.pk)["now"]

    def test_now_status_text_for_colleague(self):
        self.reserve(self.d1, self.member, 9, 12)
        self.reserve(self.d2, self.other, 9, 12)
        self.set_status(self.member, "In der Mensa")
        now = self.now_of(self.d1, self.other)
        self.assertEqual((now["holder"], now["status"]), ("Max", "In der Mensa"))
        self.assertIsNone(self.now_of(self.d2, self.member)["status"])
        # Expired: gone.
        self.set_status(self.member, "In der Mensa", until_hour=10)
        self.assertIsNone(self.now_of(self.d1, self.other)["status"])
        # Public place status (displays) carries it, too.
        self.set_status(self.member, "Gleich zurück")
        st = overview.place_status(self.d1, at=self.at(10), anonymous=False)
        self.assertEqual(st["status"], "Gleich zurück")
        self.assertIsNone(overview.place_status(self.d1, at=self.at(10), anonymous=True)["status"])
        # Free place: no status, even if the person has one.
        self.assertIsNone(self.now_of(self.d3, self.other)["status"])
        # Meeting room preset gets the room's name.
        self.reserve(self.m1, self.other, 9, 12)
        self.set_status(self.other, "Im Besprechungsraum")
        self.assertEqual(self.now_of(self.m1, self.member)["status"], "Im Besprechungsraum M1")

    def test_now_status_hidden_for_opt_out_even_admin(self):
        privacy.set_hide_name(self.member, True)
        self.reserve(self.d1, self.member, 9, 12, holder_hidden=True)
        self.set_status(self.member, "In der Mensa")
        for viewer in (self.lender, self.other):
            now = self.now_of(self.d1, viewer)
            self.assertEqual((now["holder"], now["status"]), (None, None))
        self.assertIsNone(overview.place_status(self.d1, at=self.at(10), anonymous=False)["status"])

    def test_meeting_room_status_hidden_for_opt_out(self):
        from desksharing.serializers import ManageReservationSerializer

        privacy.set_hide_name(self.member, True)
        res = self.reserve(self.m1, self.member, 9, 12)
        self.set_status(self.member, "Gleich zurück")
        for viewer in (self.other, self.lender):
            now = self.now_of(self.m1, viewer)
            # Meeting room names stay visible, the status never.
            self.assertEqual((now["holder"], now["status"]), ("Max", None))
        st = overview.place_status(self.m1, at=self.at(10), anonymous=False)
        self.assertEqual((st["holder"], st["status"]), ("Max", None))
        self.assertEqual(self.now_of(self.m1, self.member)["status"], "Gleich zurück")

        def admin_status(viewer):
            [row] = ManageReservationSerializer(
                [res], many=True, context={"viewer": viewer, "now": self.at(10)}
            ).data
            return row["holder_status"]
        self.assertIsNone(admin_status(self.lender))
        self.assertEqual(admin_status(self.member), "Gleich zurück")

    def test_now_status_hidden_for_guest(self):
        from accounts.roles import all_users_group

        self.d1.access_groups.set([all_users_group()])
        self.reserve(self.d1, self.member, 9, 12)
        self.set_status(self.member, "In der Mensa")
        outsider = User.objects.create_user("zoe", password="x", first_name="Zoe")
        now = self.now_of(self.d1, outsider)
        self.assertEqual(now["state"], "booked")
        self.assertEqual((now["holder"], now["status"]), (None, None))

    def test_now_status_self_sees_own_opt_out(self):
        privacy.set_hide_name(self.member, True)
        self.reserve(self.d1, self.member, 9, 12, holder_hidden=True)
        self.set_status(self.member, "In der Mensa")
        now = self.now_of(self.d1, self.member)
        self.assertEqual((now["holder"], now["status"]), ("Max", "In der Mensa"))

    def test_fixed_owner_status_shown(self):
        self.d3.fixed_owner = self.other
        self.d3.save()
        self.set_status(self.other, "Im Homeoffice")
        now = self.now_of(self.d3, self.member)
        self.assertEqual((now["state"], now["holder"], now["status"]),
                         ("booked", "Ola", "Im Homeoffice"))
        privacy.set_hide_name(self.other, True)
        self.assertEqual(self.now_of(self.d3, self.lender)["status"], None)
        self.assertEqual(self.now_of(self.d3, self.other)["status"], "Im Homeoffice")
        privacy.set_hide_name(self.other, False)
        # Absent all day: the place is free, no status.
        Absence.objects.create(user=self.other, start_date=self.day, end_date=self.day)
        self.assertIsNone(self.now_of(self.d3, self.member)["status"])
