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

    def test_tick_purges_expired(self):
        PersonalStatus.objects.create(user=self.member, text="x", until=at(11))
        with mock.patch("django.utils.timezone.now", return_value=at(12)):
            call_command("desks_tick", stdout=StringIO())
        self.assertFalse(PersonalStatus.objects.exists())
