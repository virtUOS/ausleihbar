# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts import roles
from accounts.models import AccessGroup
from accounts.transfer_groups import GroupResolver, group_key
from catalog.models import ResourcePool
from catalog.transfer import ImportError_
from lti.models import LtiCourseLink, LtiPlatform


def _course_group(pool, ctx="c1"):
    link = LtiCourseLink.objects.create(
        platform=LtiPlatform.objects.create(
            name="LMS",
            issuer="https://lms.example.org",
            client_id="c",
            auth_login_url="https://lms.example.org/a",
            auth_token_url="https://lms.example.org/t",
        ),
        context_id=ctx,
        pool=pool,
    )
    group = AccessGroup.objects.filter(system_course=link).first()
    if group is None:
        group = AccessGroup.objects.create(name=f"Course {ctx}", system_course=link)
    return group


class GroupKeyTests(TestCase):
    _course_group = staticmethod(_course_group)

    def test_key_kinds(self):
        pool = ResourcePool.objects.create(name="P", pool_id="p-1")
        plain = AccessGroup.objects.create(name="Team")
        course = self._course_group(pool)
        self.assertEqual(group_key(plain), {"name": "Team", "kind": "plain"})
        all_g = roles.all_users_group()
        self.assertEqual(group_key(all_g), {"name": all_g.name, "kind": "all"})
        adm = roles.admin_group()
        self.assertEqual(group_key(adm), {"name": adm.name, "kind": "admin"})
        lender = AccessGroup.objects.get(system_pool=pool)
        self.assertEqual(
            group_key(lender),
            {"name": lender.name, "kind": "pool", "pool_id": "p-1"},
        )
        self.assertIsNone(group_key(course))


class GroupResolverTests(TestCase):
    def setUp(self):
        self.summary = {}
        self.counts = []
        self.resolver = GroupResolver(
            self.summary, lambda *a: self.counts.append(a)
        )

    def test_resolve_creates_missing_plain_group_empty(self):
        key = {"name": "Neu", "kind": "plain"}
        g = self.resolver.resolve(key)
        self.assertEqual(self.resolver.resolve(key).pk, g.pk)
        self.assertFalse(g.members.exists())
        self.assertEqual((g.claim_key, g.claim_values), ("", []))
        self.assertFalse(g.is_admin)
        self.assertEqual(self.summary["access_groups_created"], ["Neu"])
        self.assertEqual(self.counts, [("created", "access_groups")])

    def test_resolve_matches_existing_plain_group_unchanged(self):
        user = get_user_model().objects.create(username="u")
        g = AccessGroup.objects.create(name="Team", description="keep")
        g.members.add(user)
        got = self.resolver.resolve({"name": "Team", "kind": "plain"})
        self.assertEqual(got.pk, g.pk)
        got.refresh_from_db()
        self.assertEqual(got.description, "keep")
        self.assertEqual(list(got.members.all()), [user])
        self.assertNotIn("access_groups_created", self.summary)

    def test_resolve_rejects_name_clash_with_admin_or_lender_group(self):
        AccessGroup.objects.create(name="A", is_admin=True)
        with self.assertRaises(ImportError_) as cm:
            self.resolver.resolve({"name": "A", "kind": "plain"})
        self.assertIn("A", str(cm.exception))
        pool = ResourcePool.objects.create(name="P", pool_id="p-1")
        lg = AccessGroup.objects.create(name="L")
        lg.lender_pools.add(pool)
        with self.assertRaises(ImportError_):
            self.resolver.resolve({"name": "L", "kind": "plain"})
        # system groups clash as well
        with self.assertRaises(ImportError_):
            self.resolver.resolve({"name": roles.all_users_group().name, "kind": "plain"})
        course = _course_group(pool)
        with self.assertRaises(ImportError_):
            self.resolver.resolve({"name": course.name, "kind": "plain"})

    def test_resolve_pool_kind_uses_target_pool_group(self):
        pool = ResourcePool.objects.create(name="P", pool_id="p-1")
        got = self.resolver.resolve(
            {"name": "Verleiher Old", "kind": "pool", "pool_id": "p-1"}
        )
        self.assertEqual(got.system_pool_id, pool.pk)
        self.assertNotIn("access_groups_created", self.summary)
        with self.assertRaises(ImportError_):
            self.resolver.resolve({"name": "x", "kind": "pool", "pool_id": "nope"})

    def test_resolve_all_and_admin_kinds(self):
        self.assertTrue(self.resolver.resolve({"name": "x", "kind": "all"}).system_all)
        self.assertTrue(
            self.resolver.resolve({"name": "y", "kind": "admin"}).system_admin
        )
        self.assertNotIn("access_groups_created", self.summary)

    def test_resolve_rejects_blank_plain_name(self):
        for name in ("", "   "):
            with self.assertRaises(ImportError_):
                self.resolver.resolve({"name": name, "kind": "plain"})
        with self.assertRaises(ImportError_):
            self.resolver.resolve({"kind": "plain"})
        self.assertFalse(AccessGroup.objects.filter(name__regex=r"^\s*$").exists())
