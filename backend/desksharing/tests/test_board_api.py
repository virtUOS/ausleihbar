# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import datetime
from unittest import mock

from django.core.cache import cache, caches
from django.test import TestCase
from django.utils.dateparse import parse_datetime

from accounts.models import AccessGroup
from desksharing import displays, hours
from desksharing.models import Display
from desksharing.tests.test_booking import setup_department

BOARD = "/api/displays/board/"
FRAME = "/api/displays/frame/"
EVENT = "/api/displays/event/"


def secret(n=0):
    return f"{n:02x}" * 32


class BoardApiTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.now = datetime(2027, 3, 2, 9, tzinfo=hours.TZ)
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()
        caches["throttle"].clear()

    def get(self, sec=1, **extra):
        return self.client.get(BOARD, HTTP_AUTHORIZATION=f"Bearer {secret(sec)}", **extra)

    def claim(self, sec=1):
        board = Display.objects.get(secret_hash=displays.hash_secret(secret(sec)))
        board.paired_at = self.now
        board.save()
        group = AccessGroup.objects.create(name="Staff")
        board.board_pools.set([self.pool])
        board.board_groups.set([group])
        return board

    def test_unknown_secret_gets_pairing_code(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"], "no-store")
        body = r.json()
        self.assertEqual(body["state"], "pairing")
        self.assertEqual(len(body["code"]), 8)
        d = Display.objects.get()
        self.assertEqual(d.kind, Display.Kind.BOARD)
        self.assertEqual(d.panel, "")
        self.assertEqual(parse_datetime(body["expires_at"]), d.pairing_expires_at)

    def test_claimed_board_gets_view(self):
        self.get()
        self.claim()
        r = self.get()
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["state"], "board")
        self.assertIn("people", body)

    def test_etag_304(self):
        self.get()
        self.claim()
        first = self.get()
        etag = first["ETag"]
        self.assertTrue(etag.startswith('"'))
        self.now = self.now.replace(minute=5)  # only `now` changes
        second = self.get(HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(second.status_code, 304)
        self.assertEqual(second["ETag"], etag)
        self.assertEqual(second["Cache-Control"], "no-store")
        self.assertEqual(self.get(HTTP_IF_NONE_MATCH='"other"').status_code, 200)

    def test_wrong_kind_rejected_unchanged(self):
        door = Display.objects.create(
            panel="5.79", secret_hash=displays.hash_secret(secret(2)),
            room=self.room, paired_at=self.now,
        )
        self.assertEqual(self.get(2).status_code, 409)
        self.assertEqual(self.get(2).json(), {"detail": "wrong_kind"})
        self.get()
        board = Display.objects.get(secret_hash=displays.hash_secret(secret(1)))
        auth = {"HTTP_AUTHORIZATION": f"Bearer {secret(1)}"}
        r = self.client.get(FRAME, HTTP_X_PANEL="2.1", **auth)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json(), {"detail": "wrong_kind"})
        before = Display.objects.values_list("last_seen_at", flat=True).get(pk=board.pk)
        self.now = self.now.replace(minute=30)
        r = self.client.post(
            EVENT, {"button": "a"}, content_type="application/json", **auth
        )
        self.assertEqual(r.status_code, 409)
        board.refresh_from_db()
        self.assertEqual(board.panel, "")
        self.assertEqual(board.last_seen_at, before)
        door.refresh_from_db()
        self.assertEqual(door.kind, Display.Kind.DOOR)

    def test_auth_errors(self):
        self.assertEqual(self.client.get(BOARD).status_code, 401)
        r = self.client.get(BOARD, HTTP_AUTHORIZATION="Bearer nothex")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "invalid_secret"))

    def test_revoked_board_gets_new_code(self):
        old = self.get().json()["code"]
        Display.objects.all().delete()
        body = self.get().json()
        self.assertEqual(body["state"], "pairing")
        self.assertNotEqual(body["code"], old)

    def test_unpaired_throttled(self):
        statuses = [self.get().status_code for _ in range(13)]
        self.assertEqual(statuses[:12], [200] * 12)
        r = self.get()
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json(), {"detail": "rate_limited"})
