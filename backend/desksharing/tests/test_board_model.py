# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from desksharing import displays
from desksharing.models import Display
from desksharing.tests.test_booking import setup_department
from desksharing.tests.test_item_view import make_item_fixture


class BoardModelTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.now = timezone.now()

    def make(self, n=1, **kw):
        kw.setdefault("secret_hash", f"{n:064d}")
        return Display.objects.create(**kw)

    def test_board_is_paired_by_paired_at(self):
        board = self.make(kind=Display.Kind.BOARD)
        self.assertFalse(board.is_paired)
        board.paired_at = self.now
        self.assertTrue(board.is_paired)

    def test_board_cannot_have_room(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(kind=Display.Kind.BOARD, room=self.room)

    def test_board_cannot_have_panel(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(kind=Display.Kind.BOARD, panel="2.1")

    def test_door_still_single_target(self):
        make_item_fixture(self)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(kind=Display.Kind.DOOR, room=self.room, resource=self.resource)

    def test_ensure_pending_board(self):
        row = displays.ensure_pending("a" * 64, "", self.now, kind="board")
        self.assertEqual(row.kind, "board")
        self.assertEqual(row.panel, "")
        self.assertEqual(len(row.pairing_code), 8)
        self.assertIn(row.pk, displays._pending(self.now).values_list("pk", flat=True))

    def test_ensure_pending_door_still_validates_panel(self):
        self.assertIsNone(displays.ensure_pending("a" * 64, "", self.now))
        self.assertIsNotNone(displays.ensure_pending("b" * 64, "2.1", self.now))

    def test_cleanup_drops_stale_unclaimed_board(self):
        old = self.now - timedelta(days=2)
        stale = self.make(1, kind=Display.Kind.BOARD, last_seen_at=old)
        claimed = self.make(2, kind=Display.Kind.BOARD, last_seen_at=old, paired_at=old)
        displays._cleanup(self.now)
        self.assertFalse(Display.objects.filter(pk=stale.pk).exists())
        self.assertTrue(Display.objects.filter(pk=claimed.pk).exists())
