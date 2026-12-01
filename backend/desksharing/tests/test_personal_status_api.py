# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import date, datetime, timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from desksharing import booking, hours
from desksharing.models import DeskSettings, PersonalStatus, default_status_presets
from desksharing.tests.test_booking import setup_department
from desksharing.tests.test_rights import make_pool

User = get_user_model()
DAY = date(2027, 3, 2)


def at(hour, minute=0):
    return datetime(2027, 3, 2, hour, minute, tzinfo=hours.TZ)


class StatusApiTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.now = at(10)
        patcher = mock.patch("django.utils.timezone.now", return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = APIClient()
        self.client.force_authenticate(self.member)

    def book(self, holder=None, place=None):
        holder = holder or self.member
        return booking.book(
            actor=holder, holder=holder, places=[place or self.d1], day=DAY,
            start_hour=11, end_hour=17,
        )

    def iso(self, dt):
        return dt.isoformat()

    def test_get_status_shape(self):
        self.book()
        data = self.client.get("/api/desks/status/").json()
        self.assertTrue(data["may_set"])
        self.assertEqual(data["presets"], default_status_presets())
        self.assertEqual(data["own"], [])
        self.assertIsNone(data["current"])

    def test_put_status_and_remember(self):
        self.book()
        res = self.client.put(
            "/api/desks/status/",
            {"text": "Bei Prof. X", "until": self.iso(at(11)), "remember": True},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data["own"], ["Bei Prof. X"])
        self.assertEqual(data["current"]["text"], "Bei Prof. X")
        self.assertTrue(PersonalStatus.objects.filter(user=self.member).exists())

    def test_put_status_refused_without_booking(self):
        res = self.client.put(
            "/api/desks/status/", {"text": "Kurz weg", "until": self.iso(at(11))}, format="json"
        )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["code"], "not_eligible")
        self.assertEqual(res.json()["detail"], "You have no booking today.")

    def test_put_until_tomorrow_refused(self):
        self.book()
        res = self.client.put(
            "/api/desks/status/",
            {"text": "Kurz weg", "until": self.iso(at(11) + timedelta(days=1))},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["code"], "invalid_until")

    def test_put_until_naive_or_garbage_refused(self):
        self.book()
        for until in ("2027-03-02T11:00:00", "garbage", None, 5):
            res = self.client.put(
                "/api/desks/status/", {"text": "Kurz weg", "until": until}, format="json"
            )
            self.assertEqual(res.status_code, 400, until)
            self.assertEqual(res.json()["code"], "invalid_until")

    def test_put_invalid_text(self):
        self.book()
        res = self.client.put(
            "/api/desks/status/", {"text": "x" * 31, "until": self.iso(at(11))}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["code"], "invalid_text")

    def test_delete_status(self):
        self.book()
        self.client.put(
            "/api/desks/status/", {"text": "Kurz weg", "until": self.iso(at(11))}, format="json"
        )
        self.assertEqual(self.client.delete("/api/desks/status/").status_code, 204)
        self.assertFalse(PersonalStatus.objects.exists())

    def test_put_own(self):
        res = self.client.put(
            "/api/desks/status/own/", {"texts": [" A ", "B", "A"]}, format="json"
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"own": ["A", "B"]})
        for bad in ([f"t{i}" for i in range(6)], ["x" * 31], "text", [1]):
            res = self.client.put("/api/desks/status/own/", {"texts": bad}, format="json")
            self.assertEqual(res.status_code, 400, bad)

    def test_admin_clear_own_department_ok_other_404(self):
        self.book()
        self.client.put(
            "/api/desks/status/", {"text": "Kurz weg", "until": self.iso(at(11))}, format="json"
        )
        group_b = type(self.group).objects.create(name="Dept B")
        pool_b = make_pool("PoolB", group_b)
        DeskSettings.objects.get_or_create(pool=pool_b, defaults={"enabled": True})
        lender_b = User.objects.create_user("lender_b", password="x")
        pool_b.lender_group.members.add(lender_b)
        other = APIClient()
        other.force_authenticate(lender_b)
        self.assertEqual(other.delete(f"/api/desks/manage/status/{self.member.pk}/").status_code, 404)
        self.assertTrue(PersonalStatus.objects.exists())
        admin = APIClient()
        admin.force_authenticate(self.lender)
        self.assertEqual(admin.delete(f"/api/desks/manage/status/{self.member.pk}/").status_code, 204)
        self.assertFalse(PersonalStatus.objects.exists())

    def test_settings_presets_validation(self):
        DeskSettings.objects.update_or_create(
            pool=self.pool, defaults={"enabled": True}
        )
        admin = APIClient()
        admin.force_authenticate(self.lender)
        url = f"/api/desks/manage/settings/{self.pool.pk}/"
        res = admin.put(url, {"status_presets": ["x" * 31]}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        res = admin.put(url, {"status_presets": [" A ", "A", "B"]}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["status_presets"], ["A", "B"])
        res = admin.put(url, {"status_presets": [f"t{i}" for i in range(21)]}, format="json")
        self.assertEqual(res.status_code, 400)
        for bad in ("a\tb", "a\u2028b"):
            res = admin.put(url, {"status_presets": ["ok", bad]}, format="json")
            self.assertEqual(res.status_code, 400, bad)

    def test_put_status_refuses_control_chars(self):
        self.book()
        for bad in ("a\tb", "a\u2029b", "a\x1bb"):
            res = self.client.put(
                "/api/desks/status/", {"text": bad, "until": self.iso(at(11))}, format="json"
            )
            self.assertEqual(res.status_code, 400, bad)
            self.assertEqual(res.json()["code"], "invalid_text")
        self.assertFalse(PersonalStatus.objects.exists())

    def test_admin_clear_opted_out_person_404(self):
        """An opted-out person's status is never shown, so there is nothing to
        remove: the same 404 as outside the department, status untouched (no
        oracle for "Person (verborgen)" rows)."""
        from desksharing import privacy
        from desksharing.models import Reservation

        privacy.set_hide_name(self.member, True)
        Reservation.objects.create(
            place=self.d1, holder=self.member, booked_by=self.member,
            period=hours.local_range(DAY, 9, 12), holder_hidden=True,
        )
        PersonalStatus.objects.create(user=self.member, text="Kurz weg", until=at(11))
        admin = APIClient()
        admin.force_authenticate(self.lender)
        res = admin.delete(f"/api/desks/manage/status/{self.member.pk}/")
        self.assertEqual(res.status_code, 404)
        self.assertTrue(PersonalStatus.objects.filter(user=self.member).exists())
        # Opting back in makes it removable again.
        privacy.set_hide_name(self.member, False)
        res = admin.delete(f"/api/desks/manage/status/{self.member.pk}/")
        self.assertEqual(res.status_code, 204)
        self.assertFalse(PersonalStatus.objects.filter(user=self.member).exists())

    def test_eligibility_computed_once_per_request(self):
        from desksharing import personal_status

        self.book()
        with mock.patch.object(
            personal_status, "eligible_pool_ids", wraps=personal_status.eligible_pool_ids
        ) as spy:
            self.assertEqual(self.client.get("/api/desks/status/").status_code, 200)
            self.assertEqual(spy.call_count, 1)
            spy.reset_mock()
            res = self.client.put(
                "/api/desks/status/",
                {"text": "Kurz weg", "until": self.iso(at(11)), "remember": True},
                format="json",
            )
            self.assertEqual(res.status_code, 200, res.content)
            self.assertEqual(res.json()["current"]["text"], "Kurz weg")
            self.assertEqual(spy.call_count, 1)

    def test_tick_purges_expired(self):
        PersonalStatus.objects.create(user=self.member, text="x", until=at(11))
        with mock.patch("django.utils.timezone.now", return_value=at(12)):
            call_command("desks_tick", stdout=StringIO())
        self.assertFalse(PersonalStatus.objects.exists())


class StatusGoneWithUseTests(TestCase):
    """The status rides on the current use of a place: once the holder
    checks out or the reservation is released as a no-show, it disappears
    at once from the overview, the door sign and the admin's day list."""

    def setUp(self):
        setup_department(self)
        self.now = at(9, 10)
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        notify = mock.patch("desksharing.notify.notify")
        notify.start()
        self.addCleanup(notify.stop)

    def book(self, place, holder):
        shown, self.now = self.now, at(5)  # booked beforehand
        try:
            [res] = booking.book(
                actor=holder, holder=holder, places=[place], day=DAY,
                start_hour=9, end_hour=12,
            )
        finally:
            self.now = shown
        return res

    def shown(self, res):
        """The status as the overview, the door tile and the admin list
        show it for the place of ``res``."""
        from desksharing import overview
        from desksharing.door_view import build_door_view
        from desksharing.models import Reservation
        from desksharing.serializers import ManageReservationSerializer

        data = overview.department_day(self.pool, DAY, viewer=self.other, now=self.now)
        place_now = next(
            p for f in data["floors"] for p in f["places"] if p["id"] == res.place_id
        )["now"]
        tile = next(
            t for t in build_door_view(self.room, panel="5.79", now=self.now).desks
            if t.place_id == res.place_id
        )
        [row] = ManageReservationSerializer(
            [Reservation.objects.get(pk=res.pk)], many=True,
            context={"viewer": self.lender, "now": self.now},
        ).data
        return place_now["status"], tile.status, row["holder_status"]

    def test_gone_after_holder_check_out(self):
        from desksharing import checkin

        res = self.book(self.d1, self.member)
        checkin.check_in(res, user=self.member, now=self.now)
        PersonalStatus.objects.create(user=self.member, text="In der Mensa", until=at(11))
        self.assertEqual(self.shown(res), ("In der Mensa",) * 3)
        self.now = at(10, 20)
        client = APIClient()
        client.force_authenticate(self.member)
        self.assertEqual(
            client.delete(f"/api/desks/reservations/{res.pk}/", {}, format="json").status_code, 204
        )
        self.assertEqual(self.shown(res), (None, None, None))

    def test_gone_after_no_show_release(self):
        from desksharing import checkin, release
        from desksharing.models import Reservation

        res = self.book(self.d1, self.member)
        mine = self.book(self.d2, self.other)
        checkin.check_in(mine, user=self.other, now=self.now)
        PersonalStatus.objects.create(user=self.member, text="Gleich zurück", until=at(11))
        self.assertEqual(self.shown(res), ("Gleich zurück",) * 3)
        self.now = at(9, 15)
        self.assertEqual(release.tick(self.now).released, 1)
        res.refresh_from_db()
        self.assertEqual(res.status, Reservation.Status.RELEASED)
        self.assertEqual(self.shown(res), (None, None, None))
