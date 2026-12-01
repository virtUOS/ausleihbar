# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import AccessGroup
from desksharing import booking, hours, personal_status as ps
from desksharing.models import (
    Absence,
    DeskProfile,
    DeskSettings,
    PersonalStatus,
    Place,
    Reservation,
    Room,
    default_status_presets,
)
from desksharing.tests.test_booking import setup_department
from desksharing.tests.test_rights import make_pool

User = get_user_model()
DAY = date(2027, 3, 2)  # a Tuesday


def at(hour, minute=0):
    return datetime(2027, 3, 2, hour, minute, tzinfo=hours.TZ)


class PersonalStatusTests(TestCase):
    def setUp(self):
        setup_department(self)
        self.now = at(10)

    def book(self, place, start, end, holder=None):
        holder = holder or self.member
        return booking.book(
            actor=holder, holder=holder, places=[place], day=DAY,
            start_hour=start, end_hour=end,
        )

    def test_clean_text_rules(self):
        self.assertEqual(ps.clean_text("  In der Mensa "), "In der Mensa")
        for bad in (
            "x" * 31, "", "   ", "a\nb", "a\rb", 5,
            # Any control or line/paragraph separator, not only \n and \r.
            "a\tb", "a\vb", "a\x00b", "a\x1bb", "a\u2028b", "a\u2029b", "a\x85b",
        ):
            with self.assertRaises(ValueError):
                ps.clean_text(bad)

    def test_own_texts_and_presets_refuse_control_chars(self):
        with self.assertRaises(ValueError):
            ps.set_own(self.member, ["ok", "tab\there"])
        with self.assertRaises(ValueError):
            ps.remember(self.member, "line\u2028break")

    def test_not_eligible_without_booking_today(self):
        with self.assertRaises(ValueError) as cm:
            ps.set_status(self.member, "Gleich zurück", self.now + timedelta(hours=1), self.now)
        self.assertEqual(str(cm.exception), "not_eligible")
        # A booking on another day does not count.
        booking.book(
            actor=self.member, holder=self.member, places=[self.d1],
            day=DAY + timedelta(days=1), start_hour=9, end_hour=11,
        )
        self.assertFalse(ps.is_eligible(self.member, self.now))

    def test_eligible_with_booking_later_today(self):
        self.book(self.d1, 14, 16)
        self.assertTrue(ps.is_eligible(self.member, self.now))
        ps.set_status(self.member, "Gleich zurück", self.now + timedelta(hours=1), self.now)
        self.assertFalse(ps.is_eligible(self.member, at(16)))

    def test_eligible_fixed_owner_not_absent(self):
        self.d1.fixed_owner = self.member
        self.d1.save()
        self.assertTrue(ps.is_eligible(self.member, self.now))
        self.assertEqual(ps.eligible_pool_ids(self.member, self.now), [self.pool.pk])

    def test_fixed_owner_fully_absent_not_eligible(self):
        self.d1.fixed_owner = self.member
        self.d1.save()
        Absence.objects.create(user=self.member, start_date=DAY, end_date=DAY)
        self.assertFalse(ps.is_eligible(self.member, self.now))

    def test_fixed_owner_in_disabled_department_not_eligible(self):
        self.d1.fixed_owner = self.member
        self.d1.save()
        DeskSettings.objects.filter(pool=self.pool).update(enabled=False)
        self.assertFalse(ps.is_eligible(self.member, self.now))

    def test_until_bounds(self):
        self.book(self.d1, 9, 12)
        for bad in (self.now, ps.end_of_day(self.now) + timedelta(minutes=1)):
            with self.assertRaises(ValueError) as cm:
                ps.set_status(self.member, "Unterwegs", bad, self.now)
            self.assertEqual(str(cm.exception), "invalid_until")
        end = ps.end_of_day(self.now)
        self.assertEqual(end, at(0) + timedelta(days=1))
        ps.set_status(self.member, "Unterwegs", end, self.now)

    def test_new_status_replaces_old(self):
        self.book(self.d1, 9, 12)
        until = self.now + timedelta(hours=1)
        ps.set_status(self.member, "Mittagspause", until, self.now)
        ps.set_status(self.member, "In der Mensa", until, self.now)
        self.assertEqual(PersonalStatus.objects.filter(user=self.member).count(), 1)
        self.assertEqual(PersonalStatus.objects.get(user=self.member).text, "In der Mensa")

    def test_current_hidden_after_checkout(self):
        [res] = self.book(self.d1, 9, 12)
        ps.set_status(self.member, "Gleich zurück", self.now + timedelta(hours=1), self.now)
        current = ps.current_for(self.member, self.now)
        self.assertEqual(current["text"], "Gleich zurück")
        self.assertEqual(current["shown_text"], "Gleich zurück")
        from unittest import mock

        with mock.patch("django.utils.timezone.now", return_value=self.now):
            booking.cancel(res, actor=self.member)
        self.assertIsNone(ps.current_for(self.member, self.now))

    def test_current_none_when_expired(self):
        self.book(self.d1, 9, 12)
        ps.set_status(self.member, "Gleich zurück", self.now + timedelta(hours=1), self.now)
        self.assertIsNone(ps.current_for(self.member, at(11, 30)))

    def test_meeting_suffix(self):
        meeting = Room.objects.get(name="M")
        place = Place.objects.create(
            room=meeting, name="15/101", kind=Place.Kind.MEETING_ROOM, capacity=4
        )
        self.book(place, 9, 12)
        until = self.now + timedelta(hours=1)
        ps.set_status(self.member, ps.MEETING_TEXT, until, self.now)
        self.assertEqual(
            ps.shown_texts([self.member.pk], self.now)[self.member.pk],
            "Im Besprechungsraum 15/101",
        )
        ps.set_status(self.member, "Mittagspause", until, self.now)
        self.assertEqual(ps.shown_texts([self.member.pk], self.now)[self.member.pk], "Mittagspause")

    def test_meeting_text_without_meeting_reservation_unchanged(self):
        self.book(self.d1, 9, 12)
        ps.set_status(self.member, ps.MEETING_TEXT, self.now + timedelta(hours=1), self.now)
        self.assertEqual(ps.shown_texts([self.member.pk], self.now)[self.member.pk], ps.MEETING_TEXT)

    def test_presets_union_two_departments(self):
        group_b = AccessGroup.objects.create(name="Dept B")
        pool_b = make_pool("PoolB", group_b)
        group_b.members.add(self.member)
        floor_b = self.floor
        room_b = Room.objects.create(floor=floor_b, pool=pool_b, name="RB")
        place_b = Place.objects.create(room=room_b, name="B1")
        DeskSettings.objects.filter(pool=self.pool).update(
            status_presets=["Gleich zurück", "Im Labor"]
        )
        DeskSettings.objects.filter(pool=pool_b).update(
            status_presets=["Gleich zurück", "In der Werkstatt"]
        )
        self.book(self.d1, 9, 12)  # running
        self.book(place_b, 14, 16)  # later today
        self.assertEqual(
            ps.eligible_pool_ids(self.member, self.now), [self.pool.pk, pool_b.pk]
        )
        self.assertEqual(
            ps.presets_for(self.member, self.now),
            ["Gleich zurück", "Im Labor", "In der Werkstatt"],
        )

    def test_remember_keeps_five_newest_first(self):
        for n in range(1, 7):
            own = ps.remember(self.member, f"Text {n}")
        self.assertEqual(own, [f"Text {n}" for n in (6, 5, 4, 3, 2)])
        self.assertEqual(ps.remember(self.member, "Text 3")[0], "Text 3")
        self.assertEqual(len(DeskProfile.objects.get(user=self.member).own_statuses), 5)

    def test_set_own_cleans_and_dedupes(self):
        own = ps.set_own(self.member, [" A ", "A", "B", "C", "D", "E", "F"])
        self.assertEqual(own, ["A", "B", "C", "D", "E"])
        with self.assertRaises(ValueError):
            ps.set_own(self.member, ["a\nb"])

    def test_clear_status(self):
        self.book(self.d1, 9, 12)
        ps.set_status(self.member, "Unterwegs", self.now + timedelta(hours=1), self.now)
        ps.clear_status(self.member)
        self.assertFalse(PersonalStatus.objects.exists())

    def test_purge_expired(self):
        PersonalStatus.objects.create(user=self.member, text="a", until=self.now)
        PersonalStatus.objects.create(
            user=self.other, text="b", until=self.now + timedelta(minutes=1)
        )
        self.assertEqual(ps.purge_expired(self.now), 1)
        self.assertEqual(list(PersonalStatus.objects.values_list("user", flat=True)), [self.other.pk])

    def test_default_presets_on_new_settings(self):
        pool = make_pool("Fresh")
        DeskSettings.objects.filter(pool=pool).delete()
        settings_ = DeskSettings.objects.create(pool=pool)
        self.assertEqual(settings_.status_presets, default_status_presets())
        self.assertEqual(len(default_status_presets()), 6)


class PersonalStatusAdminTests(TestCase):
    def setUp(self):
        setup_department(self)
        until = at(23)
        PersonalStatus.objects.create(user=self.member, text="Mittagspause", until=until)
        PersonalStatus.objects.create(user=self.other, text="In der Mensa", until=until)
        DeskProfile.objects.create(user=self.member, hide_name=True)

    def test_hidden_user_masked_and_not_searchable(self):
        from django.contrib import admin as django_admin
        from django.test import RequestFactory

        from desksharing.admin import HIDDEN_LABEL, PersonalStatusAdmin

        model_admin = PersonalStatusAdmin(PersonalStatus, django_admin.site)
        request = RequestFactory().get("/")
        rows = {s.user_id: s for s in model_admin.get_queryset(request)}
        self.assertEqual(model_admin.user_display(rows[self.member.pk]), HIDDEN_LABEL)
        self.assertEqual(model_admin.user_display(rows[self.other.pk]), str(self.other))
        qs = model_admin.get_queryset(request)
        found, _ = model_admin.get_search_results(request, qs, "member")
        self.assertEqual(list(found), [])
        found, _ = model_admin.get_search_results(request, qs, "other")
        self.assertEqual([s.user_id for s in found], [self.other.pk])
        found, _ = model_admin.get_search_results(request, qs, "")
        self.assertEqual(len(found), 2)
