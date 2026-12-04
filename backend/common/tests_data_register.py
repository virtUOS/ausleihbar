# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Tests for the personal-data register and its public endpoint."""
from django.test import TestCase

from accounts.models import RetentionSetting
from catalog.models import ResourcePool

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
