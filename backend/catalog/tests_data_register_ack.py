# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import RetentionSetting, StrikeSetting
from accounts.testing import make_lender
from catalog.models import DataRegisterAck, ResourcePool
from common.data_register import active_entries
from desksharing.models import Display, Floor, Room

User = get_user_model()

ROOM_SIGNS = "Türschilder an Räumen"
ACCOUNT = "Konto"


class DataRegisterAckTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_authenticate(self.admin)
        self.status_url = reverse("data-register-status")
        self.ack_url = reverse("data-register-acknowledge")

    def ack(self, fingerprint=None):
        if fingerprint is None:
            fingerprint = self.client.get(self.status_url).json()["fingerprint"]
        return self.client.post(self.ack_url, {"fingerprint": fingerprint}, format="json")

    def test_fresh_install_changed(self):
        data = self.client.get(self.status_url).json()
        self.assertTrue(data["changed"])
        self.assertEqual(
            sorted(data["added"]), sorted(e["category"] for e in active_entries())
        )
        self.assertEqual(data["removed"], [])
        self.assertIsNone(data["acknowledged_at"])

    def test_acknowledge_clears_and_is_idempotent(self):
        for _ in range(2):
            res = self.ack()
            self.assertEqual(res.status_code, 200)
            self.assertFalse(res.json()["changed"])
        self.assertFalse(self.client.get(self.status_url).json()["changed"])
        ack = DataRegisterAck.objects.get(pk=1)
        self.assertEqual(ack.acknowledged_by, self.admin)
        self.assertIsNotNone(ack.acknowledged_at)
        self.assertEqual(DataRegisterAck.objects.count(), 1)

    def test_reports_added_removed_updated(self):
        self.ack()
        floor = Floor.objects.create(name="F")
        room = Room.objects.create(floor=floor, name="R")
        display = Display.objects.create(room=room, panel="2.1", secret_hash="x" * 64)
        data = self.client.get(self.status_url).json()
        self.assertEqual(data["added"], [ROOM_SIGNS])
        self.assertEqual(data["removed"], [])

        self.ack()
        display.room = None
        display.save()
        data = self.client.get(self.status_url).json()
        self.assertEqual(data["removed"], [ROOM_SIGNS])
        self.assertEqual(data["added"], [])

        self.ack()
        # The days only appear in the text while the policy is enabled.
        setting = RetentionSetting.load()
        setting.enabled = True
        setting.retention_days = 100
        setting.save()
        data = self.client.get(self.status_url).json()
        self.assertIn(ACCOUNT, data["updated"])
        self.assertEqual(data["added"], [])
        self.assertEqual(data["removed"], [])
        self.assertEqual(len(data["updated"]), len(set(data["updated"])))
        self.assertTrue(data["changed"])

    def test_non_admin_forbidden(self):
        pool = ResourcePool.objects.create(name="P", pool_id="p")
        lender = User.objects.create_user(username="len")
        make_lender(lender, pool)
        for user in (lender, None):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(self.status_url).status_code, 403)
            self.assertEqual(self.client.post(self.ack_url, {}, format="json").status_code, 403)
        self.assertFalse(DataRegisterAck.objects.exists())

    def test_stale_fingerprint_conflicts_and_stores_nothing(self):
        res = self.ack(fingerprint="stale")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["code"], "register_changed")
        self.assertTrue(res.json()["status"]["changed"])
        self.assertFalse(DataRegisterAck.objects.exists())
        res = self.client.post(self.ack_url, {}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertFalse(DataRegisterAck.objects.exists())

    def test_matching_fingerprint_acknowledges(self):
        fp = self.client.get(self.status_url).json()["fingerprint"]
        self.assertEqual(self.ack(fp).status_code, 200)
        self.assertTrue(DataRegisterAck.objects.filter(pk=1).exists())

    def test_public_register_creates_no_settings_rows(self):
        RetentionSetting.objects.all().delete()
        StrikeSetting.objects.all().delete()
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(reverse("data-register")).status_code, 200)
        self.assertFalse(RetentionSetting.objects.exists())
        self.assertFalse(StrikeSetting.objects.exists())
