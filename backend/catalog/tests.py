# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Tests for the catalog app."""
import contextlib
import io
import json
import shutil
import tempfile
import zipfile
from datetime import timedelta
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db.models.functions import Upper
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from rest_framework.test import APITestCase, APITransactionTestCase

from accounts.models import AccessGroup, Strike
from accounts.testing import make_lender
from catalog.inventory import default_qr_code_id
from catalog.pdf_extract import PdfTextError, extract_pdf_text
from .models import (
    Category,
    DataRegisterAck,
    Page,
    Product,
    ProductSet,
    ProductType,
    Resource,
    ResourceDefect,
    ResourcePool,
    Section,
    TrashSetting,
    WelcomeSetting,
)
from accounts.testing import close_pool, open_pool

User = get_user_model()


class ResourceModelTests(TestCase):
    def test_resource_string_representation(self):
        product_type = ProductType.objects.create(name="Laptop")
        product = Product.objects.create(product_type=product_type, title="MacBook Pro")
        pool = ResourcePool.objects.create(name="Main Library", pool_id="LIB")
        resource = Resource.objects.create(
            product=product,
            resource_pool=pool,
            inventory_number="LIB-001",
            qr_code_id="QR-001",
        )
        self.assertEqual(str(resource), "LIB-001 (MacBook Pro)")
        self.assertEqual(resource.status, Resource.Status.AVAILABLE)

    def test_new_fields_have_backward_compatible_defaults(self):
        pt = ProductType.objects.create(name="Cam-defaults")
        product = Product.objects.create(product_type=pt, title="GoPro-defaults")
        pool = ResourcePool.objects.create(name="P-def", pool_id="P-def")
        resource = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-def-001", qr_code_id="QR-def-001",
        )
        self.assertEqual(product.min_gap, 0)
        self.assertEqual(product.missing_notice_lead, 0)
        self.assertEqual(resource.condition_rating, 5)
        self.assertEqual(resource.condition_note, "")


class CatalogApiTests(APITestCase):
    def setUp(self):
        self.product_type = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "resolution", "label": "Resolution", "type": "short_text",
                 "visible": True, "required": False, "default": ""},
                {"key": "note", "label": "Note", "type": "long_text",
                 "visible": False, "required": False, "default": ""},
            ],
        )
        self.product = Product.objects.create(
            product_type=self.product_type,
            title="Sony Alpha 7",
            attributes={"resolution": "33 MP", "note": "secret"},
        )
        from catalog.models import Category

        self.section = Section.objects.create(title="Recording Technology")
        self.category = Category.objects.create(name="Cameras")
        self.section.categories.add(self.category)
        self.product.categories.add(self.category)
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        open_pool(self.pool)
        Resource.objects.create(
            product=self.product,
            resource_pool=self.pool,
            inventory_number="DigiLab-001",
            qr_code_id="QR-DigiLab-001",
        )

    def _product(self, product_type, title, lending_type="days"):
        """A product with one unit in the open pool, so the shop lists it."""
        product = Product.objects.create(
            product_type=product_type, title=title, lending_type=lending_type
        )
        n = Resource.objects.count() + 1
        Resource.objects.create(
            product=product, resource_pool=self.pool,
            inventory_number=f"DigiLab-X{n}", qr_code_id=f"QR-DigiLab-X{n}",
        )
        return product

    def test_section_list(self):
        response = self.client.get("/api/sections/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["title"], "Recording Technology")
        self.assertEqual(response.data["results"][0]["category_count"], 1)
        self.assertEqual(response.data["results"][0]["product_count"], 1)

    def test_product_type_and_section_filters(self):
        from catalog.models import Category

        other_type = ProductType.objects.create(name="Tripod")
        tripod = self._product(other_type, "Manfrotto")
        other_section = Section.objects.create(title="Accessories")
        tripods = Category.objects.create(name="Tripods")
        other_section.categories.add(tripods)
        tripod.categories.add(tripods)

        by_type = self.client.get("/api/products/", {"product_type": other_type.id})
        self.assertEqual([p["id"] for p in by_type.data["results"]], [tripod.id])
        by_section = self.client.get("/api/products/", {"section": self.section.id})
        self.assertEqual([p["id"] for p in by_section.data["results"]], [self.product.id])
        by_other = self.client.get("/api/products/", {"section": other_section.id})
        self.assertEqual([p["id"] for p in by_other.data["results"]], [tripod.id])
        bad = self.client.get("/api/products/", {"product_type": "abc"})
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(bad.data["count"], 0)

    def test_product_detail_never_exposes_device_scope_attributes(self):
        self.product_type.attribute_schema = self.product_type.attribute_schema + [
            {"key": "tag", "label": "Tag", "type": "short_text", "scope": "device",
             "visible": True, "required": False, "default": ""},
        ]
        self.product_type.save()
        self.product.attributes = {**self.product.attributes, "tag": "leak"}
        self.product.save()
        response = self.client.get(f"/api/products/{self.product.id}/")
        keys = [attr["key"] for attr in response.data["visible_attributes"]]
        self.assertNotIn("tag", keys)

    def test_product_detail_exposes_only_visible_attributes_and_pools(self):
        response = self.client.get(f"/api/products/{self.product.id}/")
        self.assertEqual(response.status_code, 200)
        keys = [attr["key"] for attr in response.data["visible_attributes"]]
        self.assertIn("resolution", keys)
        self.assertNotIn("note", keys)  # not visible
        self.assertEqual(response.data["pools"][0]["name"], "DigiLab")

    def test_use_type_exposed_in_detail_and_list(self):
        self.product.use_type = "onsite"
        self.product.requires_handout = False
        self.product.save()
        detail = self.client.get(f"/api/products/{self.product.id}/")
        self.assertEqual(detail.data["use_type"], "onsite")
        self.assertIs(detail.data["requires_handout"], False)
        listing = self.client.get("/api/products/")
        self.assertEqual(listing.data["results"][0]["use_type"], "onsite")

    def test_product_search(self):
        response = self.client.get("/api/products/", {"search": "sony"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)


class ContentTranslationTests(APITestCase):
    """Catalog content is served in the request language with German fallback
    (issue #6 — django-modeltranslation + ActiveLanguageMiddleware)."""

    def setUp(self):
        # `title` is translated both ways; `description` only has German, so it
        # exercises the fallback when the active language has no value.
        self.section = Section.objects.create(
            title_de="Aufnahmetechnik",
            title_en="Recording Technology",
            description_de="Kameras und Zubehör",
        )

    def _section(self, **params):
        results = self.client.get("/api/sections/", params).data["results"]
        return next(s for s in results if s["id"] == self.section.id)

    def test_lang_query_param_selects_translation(self):
        self.assertEqual(self._section(lang="de")["title"], "Aufnahmetechnik")
        self.assertEqual(self._section(lang="en")["title"], "Recording Technology")

    def test_accept_language_header_selects_translation(self):
        results = self.client.get(
            "/api/sections/", HTTP_ACCEPT_LANGUAGE="en"
        ).data["results"]
        section = next(s for s in results if s["id"] == self.section.id)
        self.assertEqual(section["title"], "Recording Technology")

    def test_untranslated_field_falls_back_to_german(self):
        # No English description was entered → fall back to the German value.
        self.assertEqual(self._section(lang="en")["description"], "Kameras und Zubehör")

    def test_unknown_lang_falls_back_without_error(self):
        # An unsupported ?lang is ignored (Accept-Language / default decide).
        response = self.client.get("/api/sections/", {"lang": "fr"})
        self.assertEqual(response.status_code, 200)


class TranslateApiTests(APITestCase):
    """Optional machine-translation pre-fill endpoint (issue #6 Phase 4)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )

    def _post(self):
        return self.client.post(
            "/api/manage/translate/",
            {"text": "Hallo", "source": "de", "target": "en"},
            format="json",
        )

    def test_anonymous_is_forbidden(self):
        self.assertIn(self._post().status_code, (401, 403))

    @override_settings(CONTENT_TRANSLATION_PROVIDER="none", LIBRETRANSLATE_URL="")
    def test_disabled_by_default_returns_503(self):
        self.client.force_login(self.admin)
        self.assertEqual(self._post().status_code, 503)

    @override_settings(
        CONTENT_TRANSLATION_PROVIDER="libretranslate",
        LIBRETRANSLATE_URL="http://libretranslate.local",
    )
    def test_translates_via_provider(self):
        self.client.force_login(self.admin)
        fake = MagicMock()
        fake.read.return_value = b'{"translatedText": "Hello"}'
        fake.__enter__.return_value = fake
        with patch(
            "basicbar_integrations.translation_service.request.urlopen", return_value=fake
        ) as urlopen:
            response = self._post()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["translated"], "Hello")
        self.assertTrue(urlopen.called)

    @override_settings(
        CONTENT_TRANSLATION_PROVIDER="libretranslate",
        LIBRETRANSLATE_URL="http://libretranslate.local",
    )
    def test_upstream_failure_returns_502(self):
        self.client.force_login(self.admin)
        with patch(
            "basicbar_integrations.translation_service.request.urlopen",
            side_effect=URLError("boom"),
        ):
            self.assertEqual(self._post().status_code, 502)


class ManageTranslationEditingTests(APITestCase):
    """Admin can edit each language explicitly via the manage API (issue #6,
    Phase 2). The canonical (German) column is kept in sync and required."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)

    def test_create_with_per_language_fields(self):
        resp = self.client.post(
            "/api/manage/sections/",
            {"title_de": "Kameras", "title_en": "Cameras"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        sec = Section.objects.get(id=resp.data["id"])
        self.assertEqual(sec.title_de, "Kameras")
        self.assertEqual(sec.title_en, "Cameras")
        # Each language reads back its own value through the descriptor.
        with translation.override("de"):
            self.assertEqual(sec.title, "Kameras")
        with translation.override("en"):
            self.assertEqual(sec.title, "Cameras")

    def test_legacy_bare_field_still_accepted(self):
        resp = self.client.post(
            "/api/manage/sections/", {"title": "Camcorders"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_english_only_create_rejected(self):
        resp = self.client.post(
            "/api/manage/sections/", {"title_en": "Cameras"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("title_de", resp.data)

    def test_blank_translation_stored_as_null_without_collision(self):
        a = self.client.post(
            "/api/manage/sections/",
            {"title_de": "A", "title_en": ""},
            format="json",
        )
        b = self.client.post(
            "/api/manage/sections/",
            {"title_de": "B", "title_en": ""},
            format="json",
        )
        self.assertEqual((a.status_code, b.status_code), (201, 201), (a.data, b.data))
        self.assertIsNone(Section.objects.get(id=a.data["id"]).title_en)

    def test_update_one_language_leaves_the_other(self):
        sec = Section.objects.create(title_de="Alt", title_en="Old")
        resp = self.client.patch(
            f"/api/manage/sections/{sec.id}/", {"title_en": "New"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        sec.refresh_from_db()
        self.assertEqual(sec.title_en, "New")
        self.assertEqual(sec.title_de, "Alt")

    def test_clearing_canonical_on_update_is_a_clean_400(self):
        # Emptying the required canonical language must be rejected with a
        # validation error, not blow up as an IntegrityError (NOT NULL).
        sec = Section.objects.create(title_de="Alt", title_en="Old")
        resp = self.client.patch(
            f"/api/manage/sections/{sec.id}/", {"title_de": ""}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("title_de", resp.data)
        sec.refresh_from_db()
        self.assertEqual(sec.title_de, "Alt")  # unchanged


class ManagePoolApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        make_lender(self.lender, self.pool)

    def _payload(self, **overrides):
        data = {
            "name": "Media Lab",
            "pool_id": "MediaLab",
            "address": "Building B\nMain Street 1",
            "room": "B1.01",
            "opening_hours": {"mon": [["09:00", "17:00"]]},
            "closed_weekdays": [5, 6],
            "lead_time_hours": 24,
        }
        data.update(overrides)
        return data

    def test_borrower_and_lender_cannot_manage_pools(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/pools/").status_code, 403)
        self.client.force_login(self.lender)  # lenders manage bookings, not catalog
        self.assertEqual(
            self.client.post("/api/manage/pools/", self._payload(), format="json").status_code,
            403,
        )

    def test_new_pool_defaults_to_all_users_group(self):
        from accounts import roles

        self.client.force_login(self.admin)
        res = self.client.post("/api/manage/pools/", self._payload(), format="json")
        self.assertEqual(res.status_code, 201, res.content)
        body = res.json()
        group = roles.all_users_group()
        self.assertEqual(body["access_groups"], [{"id": group.id, "name": group.name}])
        self.assertFalse(body["is_restricted"])

    def test_new_pool_with_empty_groups_is_closed(self):
        self.client.force_login(self.admin)
        res = self.client.post(
            "/api/manage/pools/", self._payload(access_group_ids=[]), format="json"
        )
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()["access_groups"], [])
        self.assertTrue(res.json()["is_restricted"])

    def test_update_keeps_groups_unless_ids_sent(self):
        from accounts.testing import open_pool

        open_pool(self.pool)
        self.client.force_login(self.admin)
        url = f"/api/manage/pools/{self.pool.id}/"
        res = self.client.patch(url, {"lead_time_hours": 5}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["is_restricted"])
        self.assertEqual(len(res.json()["access_groups"]), 1)
        res = self.client.put(
            url, self._payload(pool_id="DigiLab", name="DigiLab"), format="json"
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["is_restricted"])
        res = self.client.patch(url, {"access_group_ids": []}, format="json")
        self.assertEqual(res.json()["access_groups"], [])
        self.assertTrue(res.json()["is_restricted"])

    def test_pool_lists_its_access_groups(self):
        from accounts.models import AccessGroup

        group = AccessGroup.objects.create(name="IGB")
        group.pools.add(self.pool)
        self.client.force_login(self.admin)
        detail = self.client.get(f"/api/manage/pools/{self.pool.id}/").data
        self.assertEqual(detail["access_groups"], [{"id": group.id, "name": "IGB"}])
        # A pool without any group reports an empty list (ORM-created: it is
        # closed, not open — only "Alle Angemeldeten" opens a pool).
        other = ResourcePool.objects.create(name="Open", pool_id="open")
        body = self.client.get(f"/api/manage/pools/{other.id}/").data
        self.assertEqual(body["access_groups"], [])

    def test_access_groups_edited_with_the_pool(self):
        """#138: the pool form assigns access groups in place."""
        from accounts.models import AccessGroup

        igb = AccessGroup.objects.create(name="IGB")
        staff = AccessGroup.objects.create(name="Staff")
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/pools/",
            self._payload(access_group_ids=[igb.id]),
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["access_groups"], [{"id": igb.id, "name": "IGB"}])
        self.assertNotIn("access_group_ids", created.data)
        url = f"/api/manage/pools/{created.data['id']}/"
        # Replace, then clear.
        replaced = self.client.patch(url, {"access_group_ids": [staff.id]}, format="json")
        self.assertEqual(replaced.data["access_groups"], [{"id": staff.id, "name": "Staff"}])
        # Omitting the field leaves the assignment alone.
        self.client.patch(url, {"room": "X"}, format="json")
        pool = ResourcePool.objects.get(pk=created.data["id"])
        self.assertEqual(list(pool.access_groups.values_list("id", flat=True)), [staff.id])
        cleared = self.client.patch(url, {"access_group_ids": []}, format="json")
        self.assertEqual(cleared.data["access_groups"], [])

    def test_unknown_access_group_rejected(self):
        self.client.force_login(self.admin)
        response = self.client.patch(
            f"/api/manage/pools/{self.pool.id}/", {"access_group_ids": [99999]}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("access_group_ids", response.data)

    def test_lender_cannot_assign_access_groups(self):
        from accounts.models import AccessGroup

        group = AccessGroup.objects.create(name="IGB")
        self.client.force_login(self.lender)
        response = self.client.patch(
            f"/api/manage/pools/{self.pool.id}/", {"access_group_ids": [group.id]}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.pool.access_groups.exists())

    def test_admin_crud_flow(self):
        self.client.force_login(self.admin)
        created = self.client.post("/api/manage/pools/", self._payload(), format="json")
        self.assertEqual(created.status_code, 201)
        pool_id = created.data["id"]
        self.assertEqual(created.data["resource_count"], 0)

        listing = self.client.get("/api/manage/pools/")
        self.assertEqual(listing.data["count"], 2)  # DigiLab + Media Lab

        patched = self.client.patch(
            f"/api/manage/pools/{pool_id}/", {"room": "C2.05"}, format="json"
        )
        self.assertEqual(patched.data["room"], "C2.05")

        self.assertEqual(
            self.client.delete(f"/api/manage/pools/{pool_id}/").status_code, 204
        )

    def test_cannot_delete_pool_with_resources(self):
        product_type = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=product_type, title="GoPro")
        Resource.objects.create(
            product=product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-001",
        )
        self.client.force_login(self.admin)
        response = self.client.delete(f"/api/manage/pools/{self.pool.id}/")
        self.assertEqual(response.status_code, 400)

    def test_invalid_opening_hours_rejected(self):
        self.client.force_login(self.admin)
        bad = self._payload(pool_id="Bad", name="Bad", opening_hours={"mon": [["17:00", "09:00"]]})
        response = self.client.post("/api/manage/pools/", bad, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("opening_hours", response.data)

    def test_invalid_closed_weekday_rejected(self):
        self.client.force_login(self.admin)
        bad = self._payload(pool_id="Bad2", name="Bad2", closed_weekdays=[7])
        response = self.client.post("/api/manage/pools/", bad, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("closed_weekdays", response.data)


class PoolLendersApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.alice = User.objects.create_user(
            username="alice", first_name="Alice", last_name="Zed", email="a@x.de"
        )
        self.bob = User.objects.create_user(
            username="bob", first_name="Bob", last_name="Adams", email="b@x.de"
        )
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.other = ResourcePool.objects.create(name="Other", pool_id="Other")
        make_lender(self.lender, self.pool)
        self.url = f"/api/manage/pools/{self.pool.id}/lenders/"

    def test_admin_get_lists_lenders_ordered(self):
        make_lender(self.alice, self.pool)
        make_lender(self.bob, self.pool)
        make_lender(self.alice, self.other)
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [u["username"] for u in response.data], ["len", "bob", "alice"]
        )
        self.assertEqual(
            set(response.data[2]),
            {"id", "username", "first_name", "last_name", "email"},
        )

    def test_lender_of_pool_forbidden(self):
        self.client.force_login(self.lender)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(
            self.client.put(self.url, {"user_ids": []}, format="json").status_code,
            403,
        )

    def test_anonymous_denied(self):
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
        self.assertIn(
            self.client.put(self.url, {"user_ids": []}, format="json").status_code,
            (401, 403),
        )

    def test_put_adds_and_removes_leaving_others_untouched(self):
        make_lender(self.alice, self.other)
        self.client.force_login(self.admin)
        response = self.client.put(
            self.url, {"user_ids": [self.alice.id, self.bob.id]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {u["id"] for u in response.data}, {self.alice.id, self.bob.id}
        )
        self.assertEqual(
            set(self.pool.lender_group.members.values_list("id", flat=True)),
            {self.alice.id, self.bob.id},
        )
        self.assertTrue(
            self.other.lender_group.members.filter(pk=self.alice.pk).exists()
        )

    def test_put_empty_removes_all(self):
        self.client.force_login(self.admin)
        response = self.client.put(self.url, {"user_ids": []}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])

    def test_put_duplicates_collapse(self):
        self.client.force_login(self.admin)
        response = self.client.put(
            self.url, {"user_ids": [self.bob.id, self.bob.id]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([u["id"] for u in response.data], [self.bob.id])

    def test_unknown_id_rejected_without_changes(self):
        self.client.force_login(self.admin)
        response = self.client.put(
            self.url, {"user_ids": [self.bob.id, 999999]}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("999999", response.data["detail"])
        self.assertEqual(
            self.pool.lender_group.members.count(), 1
        )

    def test_inactive_user_rejected(self):
        self.bob.is_active = False
        self.bob.save()
        self.client.force_login(self.admin)
        response = self.client.put(self.url, {"user_ids": [self.bob.id]}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.bob.id), response.data["detail"])

    def test_existing_inactive_lender_kept_while_adding_another(self):
        self.lender.is_active = False
        self.lender.save()
        self.client.force_login(self.admin)
        response = self.client.put(
            self.url, {"user_ids": [self.lender.id, self.bob.id]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {u["id"] for u in response.data}, {self.lender.id, self.bob.id}
        )

    def test_admin_account_can_be_added(self):
        self.client.force_login(self.admin)
        response = self.client.put(
            self.url, {"user_ids": [self.admin.id]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([u["id"] for u in response.data], [self.admin.id])

    def test_huge_id_rejected(self):
        self.client.force_login(self.admin)
        response = self.client.put(self.url, {"user_ids": [2**40]}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_invalid_body_rejected(self):
        self.client.force_login(self.admin)
        response = self.client.put(self.url, {"user_ids": "x"}, format="json")
        self.assertEqual(response.status_code, 400)


class PoolFieldsTests(APITestCase):
    """position (shop ordering, #6) and accent_color (#16) on ResourcePool."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )

    def test_shop_pools_ordered_by_position(self):
        a = ResourcePool.objects.create(name="A", pool_id="A", position=2, is_active=True)
        open_pool(a)
        b = ResourcePool.objects.create(name="B", pool_id="B", position=1, is_active=True)
        open_pool(b)
        # Both are open pools (they carry "Alle Angemeldeten") — visible to everyone.
        names = [p["name"] for p in self.client.get("/api/pools/").json()]
        self.assertLess(names.index("B"), names.index("A"))  # position 1 before 2

    def test_resourcepool_has_no_email_language(self):
        # #83: pool contact mails use the instance default language instead.
        pool = ResourcePool.objects.create(name="X", pool_id="x")
        open_pool(pool)
        self.assertFalse(hasattr(pool, "email_language"))
        self.client.force_login(self.admin)
        res = self.client.get(f"/api/manage/pools/{pool.id}/")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("email_language", res.json())

    def test_accent_color_round_trips_via_manage(self):
        self.client.force_login(self.admin)
        pool = ResourcePool.objects.create(name="C", pool_id="C")
        open_pool(pool)
        resp = self.client.patch(
            f"/api/manage/pools/{pool.id}/", {"accent_color": "sky"}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pool.refresh_from_db()
        self.assertEqual(pool.accent_color, "sky")

    def test_pool_reorder(self):
        self.client.force_login(self.admin)
        p1 = ResourcePool.objects.create(name="P1", pool_id="P1", position=0)
        open_pool(p1)
        p2 = ResourcePool.objects.create(name="P2", pool_id="P2", position=1)
        open_pool(p2)
        resp = self.client.post(
            "/api/manage/pools/reorder/", {"order": [p2.id, p1.id]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        p1.refresh_from_db(); p2.refresh_from_db()
        self.assertEqual((p2.position, p1.position), (0, 1))


class ManageProductTypeApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")

    def _payload(self, **overrides):
        data = {
            "name": "Camera",
            "description": "",
            "attribute_schema": [
                {"key": "resolution", "label": "Resolution", "type": "short_text",
                 "visible": True, "required": True, "default": ""},
            ],
        }
        data.update(overrides)
        return data

    def test_borrower_cannot_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/product-types/").status_code, 403)

    def _role_statuses(self, user):
        """Status codes of every product-type endpoint for ``user``."""
        pt = ProductType.objects.create(name="Tripod")
        base = "/api/manage/product-types/"
        self.client.force_login(user)
        statuses = {
            "list": self.client.get(base).status_code,
            "retrieve": self.client.get(f"{base}{pt.id}/").status_code,
            "create": self.client.post(base, self._payload(), format="json").status_code,
            "update": self.client.patch(
                f"{base}{pt.id}/", {"description": "x"}, format="json"
            ).status_code,
            "attribute_usage": self.client.get(
                f"{base}{pt.id}/attribute-usage/"
            ).status_code,
            "destroy": self.client.delete(f"{base}{pt.id}/").status_code,
        }
        self.client.logout()
        return statuses

    def test_lender_can_read_but_not_write(self):
        """Lenders need the type list for the product form's type select (#20)."""
        lender = User.objects.create_user(username="lena")
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="DL")
        make_lender(lender, pool)
        statuses = self._role_statuses(lender)
        self.assertEqual((statuses.pop("list"), statuses.pop("retrieve")), (200, 200))
        self.assertEqual(set(statuses.values()), {403}, statuses)
        self.client.force_login(lender)
        suggest = self.client.post(
            "/api/manage/product-types/suggest-attributes/", {"name": "x"}, format="json"
        )
        self.assertEqual(suggest.status_code, 403)

    def test_borrower_gets_403_everywhere(self):
        statuses = self._role_statuses(self.borrower)
        self.assertEqual(set(statuses.values()), {403}, statuses)

    def test_admin_can_do_everything(self):
        statuses = self._role_statuses(self.admin)
        self.assertEqual(
            statuses,
            {
                "list": 200, "retrieve": 200, "create": 201, "update": 200,
                "attribute_usage": 200, "destroy": 204,
            },
        )

    def test_duplicate_name_has_clear_message(self):
        self.client.force_login(self.admin)
        self.client.post("/api/manage/product-types/", self._payload(), format="json")
        dup = self.client.post(
            "/api/manage/product-types/", self._payload(), format="json"
        )
        self.assertEqual(dup.status_code, 400)
        flat = str(dup.data)
        # Clear, translatable message — not the internal "name de" column.
        self.assertIn("An entry with this name already exists.", flat)
        self.assertNotIn("name de", flat)

    def test_admin_crud_flow(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/product-types/", self._payload(), format="json"
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["product_count"], 0)
        self.assertEqual(created.data["attribute_schema"][0]["key"], "resolution")
        pt_id = created.data["id"]

        patched = self.client.patch(
            f"/api/manage/product-types/{pt_id}/",
            {"description": "DSLRs and mirrorless"},
            format="json",
        )
        self.assertEqual(patched.data["description"], "DSLRs and mirrorless")
        self.assertEqual(
            self.client.delete(f"/api/manage/product-types/{pt_id}/").status_code, 204
        )

    def test_cannot_delete_type_with_products(self):
        pt = ProductType.objects.create(name="Laptop")
        Product.objects.create(product_type=pt, title="MacBook")
        self.client.force_login(self.admin)
        response = self.client.delete(f"/api/manage/product-types/{pt.id}/")
        self.assertEqual(response.status_code, 400)

    def test_invalid_attribute_type_rejected(self):
        self.client.force_login(self.admin)
        bad = self._payload(attribute_schema=[
            {"key": "x", "label": "X", "type": "bogus"},
        ])
        response = self.client.post("/api/manage/product-types/", bad, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("attribute_schema", response.data)

    def test_duplicate_attribute_key_rejected(self):
        self.client.force_login(self.admin)
        bad = self._payload(attribute_schema=[
            {"key": "a", "label": "A", "type": "number"},
            {"key": "a", "label": "A2", "type": "number"},
        ])
        response = self.client.post("/api/manage/product-types/", bad, format="json")
        self.assertEqual(response.status_code, 400)

    def _post_schema(self, schema):
        self.client.force_login(self.admin)
        return self.client.post(
            "/api/manage/product-types/",
            self._payload(attribute_schema=schema), format="json",
        )

    def test_scope_defaults_to_product_and_validates(self):
        ok = self._post_schema([
            {"key": "a", "type": "number"},
            {"key": "b", "type": "number", "scope": "device"},
        ])
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(
            [x["scope"] for x in ok.data["attribute_schema"]], ["product", "device"]
        )
        bad = self._post_schema([{"key": "a", "type": "number", "scope": "x"}])
        self.assertEqual(bad.status_code, 400)

    def test_device_scope_rejects_non_fillable_types(self):
        for attr_type in ("image", "media", "pdf"):
            response = self._post_schema(
                [{"key": "a", "type": attr_type, "scope": "device"}]
            )
            self.assertEqual(response.status_code, 400, attr_type)

    def test_device_scope_rejects_fixed_device_field_keys(self):
        for key in ("serial_number", "storage_location"):
            response = self._post_schema(
                [{"key": key, "type": "short_text", "scope": "device"}]
            )
            self.assertEqual(response.status_code, 400, key)
            ok = self._post_schema(
                [{"key": key, "type": "short_text", "scope": "product"}]
            )
            self.assertEqual(ok.status_code, 201, key)
            ProductType.objects.all().delete()

    def test_device_scope_is_never_visible(self):
        response = self._post_schema(
            [{"key": "a", "type": "number", "scope": "device", "visible": True}]
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.data["attribute_schema"][0]["visible"])

    def test_schema_is_normalised(self):
        self.client.force_login(self.admin)
        # Missing visible/required/default get sensible defaults; a string label
        # is normalised to a per-language dict (issue #6 Phase 3).
        payload = self._payload(
            attribute_schema=[{"key": "weight", "type": "number", "label": "Weight"}]
        )
        created = self.client.post(
            "/api/manage/product-types/", payload, format="json"
        )
        attr = created.data["attribute_schema"][0]
        self.assertEqual(attr["label"], {"de": "Weight", "en": ""})
        self.assertTrue(attr["visible"])
        self.assertFalse(attr["required"])

    def test_attribute_label_is_translatable(self):
        self.client.force_login(self.admin)
        # A per-language label round-trips and the borrower view resolves it to
        # the request language, falling back to the canonical value.
        pt = self.client.post(
            "/api/manage/product-types/",
            self._payload(
                attribute_schema=[
                    {
                        "key": "maker",
                        "type": "short_text",
                        "label": {"de": "Hersteller", "en": "Manufacturer"},
                        "visible": True,
                    }
                ]
            ),
            format="json",
        )
        self.assertEqual(pt.status_code, 201, pt.data)
        self.assertEqual(
            pt.data["attribute_schema"][0]["label"],
            {"de": "Hersteller", "en": "Manufacturer"},
        )
        product = Product.objects.create(
            product_type=ProductType.objects.get(id=pt.data["id"]),
            title_de="Kamera",
        )
        pool = ResourcePool.objects.create(name="Lab", pool_id="Lab")
        Resource.objects.create(
            product=product,
            resource_pool=pool,
            inventory_number="Lab-001",
            qr_code_id="QR-Lab-001",
        )
        en = self.client.get(f"/api/products/{product.id}/?lang=en")
        self.assertEqual(en.data["visible_attributes"][0]["label"], "Manufacturer")
        de = self.client.get(f"/api/products/{product.id}/?lang=de")
        self.assertEqual(de.data["visible_attributes"][0]["label"], "Hersteller")


_AI_ON = dict(
    AI_PROVIDER="litellm", AI_BASE_URL="https://x/v1", AI_API_KEY="k", AI_MODEL="qwen-3.5"
)


class SuggestAttributesTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="suggadmin", is_staff=True, is_superuser=True
        )
        self.url = "/api/manage/product-types/suggest-attributes/"

    @override_settings(AI_PROVIDER="none")
    def test_503_when_disabled(self):
        self.client.force_login(self.admin)
        res = self.client.post(self.url, {"description": "Camera"}, format="json")
        self.assertEqual(res.status_code, 503)

    @override_settings(**_AI_ON)
    def test_400_when_description_missing(self):
        self.client.force_login(self.admin)
        res = self.client.post(self.url, {"description": "  "}, format="json")
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_400_when_description_too_long(self):
        self.client.force_login(self.admin)
        res = self.client.post(self.url, {"description": "x" * 2001}, format="json")
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_normalises_dedups_and_caps(self):
        self.client.force_login(self.admin)
        raw = {"attributes": (
            [{"key": "resolution", "label": {"de": "Auflösung", "en": "Resolution"},
              "type": "short_text"}]
            + [{"key": "bogus", "type": "nope"}]          # invalid type -> dropped
            + [{"key": "hersteller", "type": "short_text"}]  # duplicate of existing
            + [{"key": f"a{i}", "type": "number"} for i in range(15)]  # push over 12
        )}
        with patch("catalog.views.ai.chat_json", return_value=raw):
            res = self.client.post(
                self.url,
                {"description": "Camera", "existing_keys": ["hersteller"]},
                format="json",
            )
        self.assertEqual(res.status_code, 200)
        keys = [a["key"] for a in res.json()["attributes"]]
        self.assertNotIn("bogus", keys)          # invalid dropped
        self.assertNotIn("hersteller", keys)     # existing deduped
        self.assertLessEqual(len(keys), 12)      # capped
        self.assertEqual(res.json()["attributes"][0]["label"], {"de": "Auflösung", "en": "Resolution"})

    @override_settings(**_AI_ON)
    def test_generates_from_name_and_hints(self):
        self.client.force_login(self.admin)
        raw = {"attributes": [{"key": "resolution", "type": "short_text"}]}
        with patch("catalog.views.ai.chat_json", return_value=raw) as chat:
            res = self.client.post(
                self.url,
                {"name": "Videokamera", "hints": "mit Zubehör"},
                format="json",
            )
        self.assertEqual(res.status_code, 200)
        self.assertIn("resolution", [a["key"] for a in res.json()["attributes"]])
        _system, user = chat.call_args.args
        self.assertIn("Videokamera", user)
        self.assertIn("mit Zubehör", user)

    @override_settings(**_AI_ON)
    def test_502_on_ai_error(self):
        from basicbar_integrations.ai import AIError
        self.client.force_login(self.admin)
        with patch("catalog.views.ai.chat_json", side_effect=AIError("boom")):
            res = self.client.post(self.url, {"description": "Camera"}, format="json")
        self.assertEqual(res.status_code, 502)

    @override_settings(**_AI_ON)
    def test_null_attributes_returns_empty_list(self):
        self.client.force_login(self.admin)
        with patch("catalog.views.ai.chat_json", return_value={"attributes": None}):
            res = self.client.post(self.url, {"description": "Camera"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["attributes"], [])

    @override_settings(**_AI_ON)
    def test_non_list_attributes_returns_empty_list(self):
        self.client.force_login(self.admin)
        with patch("catalog.views.ai.chat_json", return_value={"attributes": "oops"}):
            res = self.client.post(self.url, {"description": "Camera"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["attributes"], [])

    @override_settings(**_AI_ON)
    def test_non_list_existing_keys_does_not_crash(self):
        self.client.force_login(self.admin)
        raw = {"attributes": [{"key": "resolution", "type": "short_text"}]}
        with patch("catalog.views.ai.chat_json", return_value=raw):
            res = self.client.post(
                self.url,
                {"description": "Camera", "existing_keys": 123},
                format="json",
            )
        self.assertEqual(res.status_code, 200)
        keys = [a["key"] for a in res.json()["attributes"]]
        self.assertIn("resolution", keys)

    @override_settings(**_AI_ON)
    def test_reserved_builtin_keys_are_dropped(self):
        self.client.force_login(self.admin)
        raw = {"attributes": [
            {"key": "inventory_number", "type": "short_text"},  # built-in unit field
            {"key": "serial_number", "type": "short_text"},     # built-in unit field
            {"key": "resolution", "type": "short_text"},        # a real attribute
        ]}
        with patch("catalog.views.ai.chat_json", return_value=raw):
            res = self.client.post(self.url, {"description": "Camera"}, format="json")
        self.assertEqual(res.status_code, 200)
        keys = [a["key"] for a in res.json()["attributes"]]
        self.assertNotIn("inventory_number", keys)
        self.assertNotIn("serial_number", keys)
        self.assertIn("resolution", keys)


class ProductUseTypeModelTests(TestCase):
    def setUp(self):
        self.ptype = ProductType.objects.create(name="Room")

    def _make(self, **kw):
        return Product.objects.create(product_type=self.ptype, title="X", **kw)

    def test_defaults(self):
        p = self._make()
        self.assertEqual(p.use_type, "loan")
        self.assertIs(p.requires_handout, True)
        self.assertIs(p.is_self_service, False)

    def test_is_self_service_only_for_onsite_without_handout(self):
        self.assertIs(
            self._make(use_type="onsite", requires_handout=False).is_self_service, True
        )
        self.assertIs(
            self._make(use_type="onsite", requires_handout=True).is_self_service, False
        )
        self.assertIs(
            self._make(use_type="loan", requires_handout=False).is_self_service, False
        )


class ManageProductApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        self.product_type = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "resolution", "label": "Resolution", "type": "short_text",
                 "visible": True, "required": True, "default": ""},
                {"key": "sensor", "label": "Sensor", "type": "short_text",
                 "visible": True, "required": False, "default": "APS-C"},
            ],
        )

    def _payload(self, **overrides):
        data = {
            "title": "Sony Alpha 7",
            "product_type": self.product_type.id,
            "lending_type": "days",
            "attributes": {"resolution": "33 MP"},
        }
        data.update(overrides)
        return data

    def test_device_scope_attribute_is_dropped_and_not_required(self):
        self.product_type.attribute_schema = self.product_type.attribute_schema + [
            {"key": "tag", "label": "Tag", "type": "short_text", "scope": "device",
             "visible": False, "required": True, "default": ""},
        ]
        self.product_type.save()
        self.client.force_login(self.admin)
        response = self.client.post(
            "/api/manage/products/",
            self._payload(attributes={"resolution": "33 MP", "tag": "x"}),
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        stored = Product.objects.get(pk=response.data["id"]).attributes
        self.assertNotIn("tag", stored)
        self.assertIn("resolution", stored)

    def test_use_type_create_and_patch(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/products/",
            self._payload(use_type="onsite", requires_handout=False),
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["use_type"], "onsite")
        self.assertIs(created.data["requires_handout"], False)
        product = Product.objects.get(pk=created.data["id"])
        self.assertEqual(product.use_type, "onsite")
        self.assertIs(product.requires_handout, False)
        patched = self.client.patch(
            f"/api/manage/products/{product.id}/",
            {"use_type": "loan", "requires_handout": True},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        product.refresh_from_db()
        self.assertEqual(product.use_type, "loan")
        self.assertIs(product.requires_handout, True)

    def test_use_type_defaults_when_omitted(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/products/", self._payload(), format="json"
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["use_type"], "loan")
        self.assertIs(created.data["requires_handout"], True)

    def test_invalid_use_type_rejected(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            "/api/manage/products/", self._payload(use_type="x"), format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_borrower_cannot_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/products/").status_code, 403)

    @override_settings(MAX_PRODUCTS=1)
    def test_product_cap_blocks_creation(self):
        self.client.force_login(self.admin)
        first = self.client.post(
            "/api/manage/products/", self._payload(title="P1"), format="json"
        )
        self.assertEqual(first.status_code, 201)
        second = self.client.post(
            "/api/manage/products/", self._payload(title="P2"), format="json"
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Product.objects.count(), 1)

    def test_admin_create_fills_defaults_and_drops_unknown(self):
        self.client.force_login(self.admin)
        payload = self._payload(
            attributes={"resolution": "33 MP", "bogus": "x"}  # unknown key dropped
        )
        response = self.client.post("/api/manage/products/", payload, format="json")
        self.assertEqual(response.status_code, 201)
        attrs = response.data["attributes"]
        # short_text values are stored per language (issue #6); a plain string
        # maps to the canonical (German) language.
        self.assertEqual(attrs["resolution"], {"de": "33 MP", "en": ""})
        self.assertEqual(attrs["sensor"], {"de": "APS-C", "en": ""})  # default filled
        self.assertNotIn("bogus", attrs)
        self.assertEqual(response.data["product_type_name"], "Camera")

    def test_required_attribute_enforced(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            "/api/manage/products/", self._payload(attributes={}), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("attributes", response.data)

    def test_changing_type_keeps_matching_attribute_values(self):
        # Changing a product's type preserves values whose key exists in the new
        # type's schema, and drops the rest (UI warns before this).
        self.client.force_login(self.admin)
        product = Product.objects.create(
            product_type=self.product_type,
            title="A7",
            attributes={"resolution": "33 MP", "sensor": "full-frame"},
        )
        other = ProductType.objects.create(
            name="Scanner",
            attribute_schema=[
                {"key": "resolution", "label": "DPI", "type": "short_text",
                 "visible": True, "required": False, "default": ""},
            ],
        )
        response = self.client.patch(
            f"/api/manage/products/{product.id}/",
            {"product_type": other.id, "attributes": {"resolution": "33 MP", "sensor": "full-frame"}},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        attrs = response.data["attributes"]
        # short_text values are stored per language (issue #6).
        self.assertEqual(attrs["resolution"], {"de": "33 MP", "en": ""})  # matching key kept
        self.assertNotIn("sensor", attrs)  # not in new schema → dropped

    def test_update_and_delete(self):
        product = Product.objects.create(
            product_type=self.product_type, title="A7", attributes={"resolution": "33 MP"}
        )
        self.client.force_login(self.admin)
        patched = self.client.patch(
            f"/api/manage/products/{product.id}/", {"title": "A7 IV"}, format="json"
        )
        self.assertEqual(patched.data["title"], "A7 IV")
        self.assertEqual(
            self.client.delete(f"/api/manage/products/{product.id}/").status_code, 204
        )

    def test_return_info_round_trips(self):
        product = Product.objects.create(
            product_type=self.product_type, title="A7", attributes={"resolution": "33 MP"}
        )
        self.client.force_login(self.admin)
        patched = self.client.patch(
            f"/api/manage/products/{product.id}/",
            {"return_info": "Check the lens cap and count 3 batteries."},
            format="json",
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(
            patched.data["return_info"], "Check the lens cap and count 3 batteries."
        )
        product.refresh_from_db()
        self.assertEqual(
            product.return_info, "Check the lens cap and count 3 batteries."
        )

    def test_short_description_round_trips_and_shows_on_borrower_detail(self):
        product = Product.objects.create(
            product_type=self.product_type, title="A7", attributes={"resolution": "33 MP"}
        )
        self.client.force_login(self.admin)
        patched = self.client.patch(
            f"/api/manage/products/{product.id}/",
            {
                "short_description_de": "Kompakte Systemkamera",
                "short_description_en": "Compact mirrorless camera",
            },
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["short_description_de"], "Kompakte Systemkamera")
        self.assertEqual(patched.data["short_description_en"], "Compact mirrorless camera")
        product.refresh_from_db()
        self.assertEqual(product.short_description_de, "Kompakte Systemkamera")
        self.assertEqual(product.short_description_en, "Compact mirrorless camera")

        # A bookable resource makes the product visible in the shop.
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="DigiLab-001", qr_code_id="QR-DigiLab-001",
        )

        # Appears on the borrower-facing product detail, language-aware.
        en = self.client.get(f"/api/products/{product.id}/?lang=en")
        self.assertEqual(en.data["short_description"], "Compact mirrorless camera")
        de = self.client.get(f"/api/products/{product.id}/?lang=de")
        self.assertEqual(de.data["short_description"], "Kompakte Systemkamera")

    def test_cannot_delete_product_with_resources(self):
        product = Product.objects.create(
            product_type=self.product_type, title="A7", attributes={"resolution": "33 MP"}
        )
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="DigiLab-001", qr_code_id="QR-001",
        )
        self.client.force_login(self.admin)
        response = self.client.delete(f"/api/manage/products/{product.id}/")
        self.assertEqual(response.status_code, 400)


class BilingualAttributeValueTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "biling", "b@x.de", "pw", is_staff=True, is_superuser=True,
        )
        self.pt = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "material", "label": {"de": "Material", "en": "Material"},
                 "type": "short_text", "default": "", "visible": True, "required": True},
                {"key": "weight", "label": {"de": "Gewicht", "en": "Weight"},
                 "type": "number", "default": "", "visible": True, "required": False},
            ],
        )

    def _create(self, attributes):
        self.client.force_login(self.admin)
        return self.client.post(
            "/api/manage/products/",
            {"title_de": "Cam", "title_en": "Cam", "product_type": self.pt.id,
             "lending_type": "days", "attributes": attributes},
            format="json",
        )

    def test_text_dict_value_is_stored_per_language(self):
        res = self._create({"material": {"de": "Aluminium", "en": "Aluminum"}, "weight": 680})
        self.assertEqual(res.status_code, 201, res.data)
        p = Product.objects.get(pk=res.data["id"])
        self.assertEqual(p.attributes["material"], {"de": "Aluminium", "en": "Aluminum"})
        self.assertEqual(p.attributes["weight"], 680)   # number unchanged

    def test_plain_string_text_value_is_wrapped_to_canonical(self):
        res = self._create({"material": "Aluminium", "weight": 680})
        self.assertEqual(res.status_code, 201, res.data)
        p = Product.objects.get(pk=res.data["id"])
        self.assertEqual(p.attributes["material"], {"de": "Aluminium", "en": ""})

    def test_required_text_needs_canonical_language(self):
        res = self._create({"material": {"de": "", "en": "only english"}, "weight": 680})
        self.assertEqual(res.status_code, 400)
        self.assertIn("attributes", res.data)

    def test_visible_attributes_resolve_active_language(self):
        res = self._create({"material": {"de": "Aluminium", "en": "Aluminum"}})
        p = Product.objects.get(pk=res.data["id"])
        from catalog.serializers import ProductDetailSerializer
        with translation.override("en"):
            data = ProductDetailSerializer(p, context={"request": None}).data
        mat = next(a for a in data["visible_attributes"] if a["key"] == "material")
        self.assertEqual(mat["value"], "Aluminum")

    def test_visible_attributes_tolerate_legacy_single_value(self):
        # A product saved before the migration may still hold a plain string.
        p = Product.objects.create(
            title="Old", product_type=self.pt, lending_type="days",
            attributes={"material": "Altwert", "weight": 680},
        )
        from catalog.serializers import ProductDetailSerializer
        with translation.override("de"):
            data = ProductDetailSerializer(p, context={"request": None}).data
        mat = next(a for a in data["visible_attributes"] if a["key"] == "material")
        self.assertEqual(mat["value"], "Altwert")


class ManageProductTypeStructureApiTests(APITestCase):
    """Product types are pure attribute templates again (#78, ADR-0011): no
    image, position, product order or sections."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender_pool = ResourcePool.objects.create(name="Lab", pool_id="lab")
        self.lender = User.objects.create_user(username="lena")
        make_lender(self.lender, self.lender_pool)

    def test_lender_can_read_but_not_manage_types(self):
        # Lenders read types for the product form; writes stay admin-only.
        self.client.force_login(self.lender)
        self.assertEqual(self.client.get("/api/manage/product-types/").status_code, 200)
        created = self.client.post(
            "/api/manage/product-types/", {"name": "Camera"}, format="json"
        )
        self.assertEqual(created.status_code, 403)

    def test_navigation_fields_are_gone(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/product-types/",
            {"name": "Camera", "position": 99, "sections": [], "product_order": []},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        for key in ("image", "position", "sections", "products", "product_order"):
            self.assertNotIn(key, created.data)
        self.assertEqual(created.data["product_count"], 0)

    def test_list_is_ordered_by_name(self):
        ProductType.objects.create(name="Charlie")
        ProductType.objects.create(name="Alpha")
        self.client.force_login(self.admin)
        listed = self.client.get("/api/manage/product-types/").json()
        rows = listed["results"] if isinstance(listed, dict) else listed
        self.assertEqual([r["name"] for r in rows], ["Alpha", "Charlie"])

    def test_reorder_and_image_endpoints_are_gone(self):
        pt = ProductType.objects.create(name="Camera")
        self.client.force_login(self.admin)
        # ``reorder/`` now falls through to the detail route (no POST there).
        self.assertIn(
            self.client.post(
                "/api/manage/product-types/reorder/", {"order": [pt.id]}, format="json"
            ).status_code,
            (404, 405),
        )
        image_url = f"/api/manage/product-types/{pt.id}/image/"
        self.assertEqual(self.client.post(image_url).status_code, 404)
        self.assertEqual(self.client.delete(image_url).status_code, 404)

    def test_delete_soft_deletes_but_blocks_when_products_exist(self):
        used = ProductType.objects.create(name="Used")
        Product.objects.create(product_type=used, title="P")
        unused = ProductType.objects.create(name="Unused")
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.delete(f"/api/manage/product-types/{used.id}/").status_code, 400
        )
        self.assertEqual(
            self.client.delete(f"/api/manage/product-types/{unused.id}/").status_code, 204
        )
        self.assertFalse(ProductType.objects.filter(pk=unused.pk).exists())
        self.assertTrue(ProductType.all_objects.get(pk=unused.pk).is_trashed)


class ManageSectionApiTests(APITestCase):
    def setUp(self):
        from catalog.models import Category

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        self.c1 = Category.objects.create(name="Video Cameras")
        self.c2 = Category.objects.create(name="Action Cameras")

    def test_borrower_cannot_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/sections/").status_code, 403)

    def test_admin_crud_with_category_assignment(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/sections/",
            {"title": "Recording Technology", "categories": [self.c1.id, self.c2.id]},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["category_count"], 2)
        self.assertNotIn("product_types", created.data)
        self.assertNotIn("product_type_count", created.data)
        section_id = created.data["id"]

        patched = self.client.patch(
            f"/api/manage/sections/{section_id}/",
            {"categories": [self.c1.id]},
            format="json",
        )
        self.assertEqual(patched.data["category_count"], 1)
        self.assertEqual(patched.data["categories"], [self.c1.id])

        self.assertEqual(
            self.client.delete(f"/api/manage/sections/{section_id}/").status_code, 204
        )

    def test_set_order_is_saved_and_returned(self):
        from catalog.models import ProductSet

        pool = ResourcePool.objects.create(name="Lab", pool_id="lab")
        s1 = ProductSet.objects.create(name="Kit A", resource_pool=pool)
        s2 = ProductSet.objects.create(name="Kit B", resource_pool=pool)
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/sections/",
            {"title": "Ordered", "sets": [s2.id, s1.id]},
            format="json",
        )
        section_id = created.data["id"]
        self.assertEqual(created.data["sets"], [s2.id, s1.id])
        section = Section.objects.get(id=section_id)
        self.assertEqual(section.set_order, [s2.id, s1.id])
        self.client.patch(
            f"/api/manage/sections/{section_id}/",
            {"sets": [s1.id, s2.id]},
            format="json",
        )
        section.refresh_from_db()
        self.assertEqual(section.set_order, [s1.id, s2.id])


class ManageInventoryApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="A7")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")

    def _payload(self, **overrides):
        data = {
            "product": self.product.id,
            "resource_pool": self.pool.id,
            "inventory_number": "DigiLab-001",
            "qr_code_id": "QR-001",
            "status": "available",
        }
        data.update(overrides)
        return data

    def _create(self, **extra):
        self.client.force_login(self.admin)
        data = {"product": self.product.id, "resource_pool": self.pool.id,
                "inventory_number": "DigiLab-010", "status": "available", **extra}
        return self.client.post("/api/manage/inventory/", data, format="json")

    def test_create_without_qr_code_id_derives_it(self):
        res = self._create()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["qr_code_id"], "QR-DigiLab-010")

    def test_create_blank_qr_code_id_derives_it(self):
        res = self._create(qr_code_id="  ")
        self.assertEqual(res.data["qr_code_id"], "QR-DigiLab-010")

    def test_derived_qr_code_id_avoids_clash(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="Other-1", qr_code_id="QR-DigiLab-010",
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="Other-2", qr_code_id="QR-DigiLab-010-2",
        )
        res = self._create()
        self.assertEqual(res.data["qr_code_id"], "QR-DigiLab-010-3")

    def test_derived_qr_code_id_avoids_trashed_resource(self):
        # A trashed unit keeps its (DB-unique) qr_code_id, so the derivation
        # must not hand it out again.
        trashed = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="Other-1", qr_code_id="QR-DigiLab-010",
        )
        trashed.soft_delete()
        res = self._create()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["qr_code_id"], "QR-DigiLab-010-2")

    def test_derived_qr_code_id_makes_inventory_number_url_safe(self):
        res = self._create(inventory_number="Kamera 01")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["qr_code_id"], "QR-Kamera-01")
        res = self._create(inventory_number="IT/123#5?x")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["qr_code_id"], "QR-IT-123-5-x")

    def test_derived_qr_code_id_for_max_length_inventory_number(self):
        res = self._create(inventory_number="A" * 255)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertLessEqual(len(res.data["qr_code_id"]), 255)
        # A clash suffix must still fit the 255-character column.
        second = default_qr_code_id("A" * 255)
        self.assertNotEqual(second, res.data["qr_code_id"])
        self.assertLessEqual(len(second), 255)

    def test_derived_qr_code_id_for_garbage_inventory_number(self):
        for number in ("///", "  ", "#?#"):
            qr = default_qr_code_id(number)
            self.assertRegex(qr, r"^QR-[A-Za-z0-9._~-]+$")

    def test_derived_qr_code_id_ignores_longer_prefix_match(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="Other-1", qr_code_id="QR-DigiLab-0100",
        )
        res = self._create()
        self.assertEqual(res.data["qr_code_id"], "QR-DigiLab-010")

    def test_explicit_qr_code_id_kept(self):
        res = self._create(qr_code_id="LEGACY-42")
        self.assertEqual(res.data["qr_code_id"], "LEGACY-42")

    def test_update_with_blank_qr_code_id_keeps_stored(self):
        res = self._create(qr_code_id="LABEL-7")
        rid = res.data["id"]
        upd = self.client.patch(f"/api/manage/inventory/{rid}/", {"qr_code_id": ""}, format="json")
        self.assertEqual(upd.status_code, 200, upd.data)
        self.assertEqual(Resource.objects.get(pk=rid).qr_code_id, "LABEL-7")

    def test_borrower_cannot_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/inventory/").status_code, 403)

    @override_settings(MAX_RESOURCES=1)
    def test_resource_cap_blocks_creation(self):
        self.client.force_login(self.admin)
        first = self.client.post(
            "/api/manage/inventory/", self._payload(), format="json"
        )
        self.assertEqual(first.status_code, 201)
        second = self.client.post(
            "/api/manage/inventory/",
            self._payload(inventory_number="DigiLab-002", qr_code_id="QR-002"),
            format="json",
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Resource.objects.count(), 1)

    def test_admin_crud_flow(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/inventory/", self._payload(), format="json"
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["product_title"], "A7")
        self.assertEqual(created.data["pool_name"], "DigiLab")
        rid = created.data["id"]

        patched = self.client.patch(
            f"/api/manage/inventory/{rid}/", {"status": "blocked"}, format="json"
        )
        self.assertEqual(patched.data["status"], "blocked")
        self.assertEqual(
            self.client.delete(f"/api/manage/inventory/{rid}/").status_code, 204
        )

    def test_duplicate_inventory_number_rejected(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-x",
        )
        self.client.force_login(self.admin)
        response = self.client.post(
            "/api/manage/inventory/", self._payload(qr_code_id="QR-002"), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("inventory_number", response.data)

    def test_filter_by_pool_and_status(self):
        other_pool = ResourcePool.objects.create(name="Studio", pool_id="Studio")
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-1", status="available",
        )
        Resource.objects.create(
            product=self.product, resource_pool=other_pool,
            inventory_number="Studio-001", qr_code_id="QR-2", status="defective",
        )
        self.client.force_login(self.admin)
        by_pool = self.client.get(f"/api/manage/inventory/?pool={self.pool.id}")
        self.assertEqual(by_pool.data["count"], 1)
        by_status = self.client.get("/api/manage/inventory/?status=defective")
        self.assertEqual(by_status.data["count"], 1)

    def test_suggest_number_fills_lowest_gap(self):
        self.client.force_login(self.admin)
        # No resources yet -> first suggestion is 001.
        first = self.client.get(f"/api/manage/inventory/suggest-number/?pool={self.pool.id}")
        self.assertEqual(first.data["inventory_number"], "DigiLab-001")
        self.assertEqual(first.data["qr_code_id"], "QR-DigiLab-001")

        # Occupy 001 and 003; the next suggestion should reuse the gap at 002.
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-DigiLab-001",
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-003", qr_code_id="QR-DigiLab-003",
        )
        gap = self.client.get(f"/api/manage/inventory/suggest-number/?pool={self.pool.id}")
        self.assertEqual(gap.data["inventory_number"], "DigiLab-002")

    def test_suggest_number_requires_pool(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get("/api/manage/inventory/suggest-number/").status_code, 400
        )

    def test_defect_history_recorded_and_resolved(self):
        resource = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-1",
        )
        # Marking defective opens a defect record carrying the note.
        resource.status = "defective"
        resource.defect_note = "Lens cracked"
        resource.save()
        self.assertEqual(resource.defects.count(), 1)
        defect = resource.defects.first()
        self.assertEqual(defect.note, "Lens cracked")
        self.assertIsNone(defect.resolved_at)

        # Back to available resolves the open record (no duplicate created).
        resource.status = "available"
        resource.defect_note = ""
        resource.save()
        self.assertEqual(resource.defects.count(), 1)
        defect.refresh_from_db()
        self.assertIsNotNone(defect.resolved_at)

    def test_detail_endpoint_includes_defect_and_lending_history(self):
        from lending.services import create_reservation
        from django.utils import timezone
        from datetime import timedelta

        resource = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-1",
        )
        start = timezone.now() + timedelta(days=1)
        create_reservation(self.borrower, [(resource, start, start + timedelta(days=1))])
        resource.status = "defective"
        resource.defect_note = "Won't power on"
        resource.save()

        self.client.force_login(self.admin)
        response = self.client.get(f"/api/manage/inventory/{resource.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["defects"]), 1)
        self.assertEqual(response.data["defects"][0]["note"], "Won't power on")
        self.assertEqual(len(response.data["bookings"]), 1)
        self.assertEqual(response.data["bookings"][0]["borrower"], "alice")

    def test_cannot_delete_resource_with_bookings(self):
        from lending.services import create_reservation
        from django.utils import timezone
        from datetime import timedelta

        resource = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DigiLab-001", qr_code_id="QR-1",
        )
        start = timezone.now() + timedelta(days=1)
        create_reservation(self.borrower, [(resource, start, start + timedelta(days=1))])
        self.client.force_login(self.admin)
        response = self.client.delete(f"/api/manage/inventory/{resource.id}/")
        self.assertEqual(response.status_code, 400)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ImageUploadApiTests(APITestCase):
    """Upload/clear images on catalog entities via the multipart action."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="user")
        self.product_type = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(
            product_type=self.product_type, title="Sony Alpha 7"
        )
        self.section = Section.objects.create(title="Recording")
        from catalog.models import Category

        self.category = Category.objects.create(name="Cameras")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")

    def _png(self, name="pic.png"):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buffer = BytesIO()
        Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def test_rejects_non_image(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        bad = SimpleUploadedFile("note.txt", b"hello", content_type="text/plain")
        response = self.client.post(
            f"/api/manage/products/{self.product.id}/images/",
            {"image": bad},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)

    def test_upload_to_all_entities(self):
        self.client.force_login(self.admin)
        cases = [
            ("sections", self.section.id, "/sections/"),
            ("categories", self.category.id, "/categories/"),
            ("pools", self.pool.id, "/pools/"),
        ]
        for path, pk, prefix in cases:
            response = self.client.post(
                f"/api/manage/{path}/{pk}/image/",
                {"image": self._png(f"{path}.png")},
                format="multipart",
            )
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(prefix, response.data["image"], path)

    def test_category_image_shop_exposure(self):
        self.client.force_login(self.admin)
        url = f"/api/manage/categories/{self.category.id}/image/"
        self.client.post(url, {"image": self._png()}, format="multipart")
        self.section.categories.add(self.category)
        shop = self.client.get(f"/api/sections/{self.section.id}/").json()
        self.assertTrue(shop["categories"][0]["image"].startswith("http"))
        self.assertIn("/categories/", shop["categories"][0]["image"])

    def test_product_type_has_no_image_endpoint(self):
        """#78: type images moved to categories; the endpoint is gone, so it
        can't delete a file the migrated category still references."""
        self.client.force_login(self.admin)
        url = f"/api/manage/product-types/{self.product_type.id}/image/"
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(
            self.client.post(url, {"image": self._png()}, format="multipart").status_code,
            404,
        )


class FeaturedProductsTests(APITestCase):
    """Start-page featured rows: most popular and newest, eligibility-filtered."""

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from lending.models import Booking
        from lending.services import create_reservation

        self.Booking = Booking
        self.create_reservation = create_reservation
        self.pool = ResourcePool.objects.create(
            name="DigiLab", pool_id="DigiLab", closed_weekdays=[], max_booking_months=0
        )
        open_pool(self.pool)
        pt = ProductType.objects.create(name="Camera")
        # Created in order A, B, C → C is newest.
        self.a = Product.objects.create(product_type=pt, title="Alpha")
        self.b = Product.objects.create(product_type=pt, title="Bravo")
        self.c = Product.objects.create(product_type=pt, title="Charlie")
        self.now = timezone.now()
        self.day = timedelta(days=1)
        for product, count in [(self.a, 3), (self.b, 1)]:
            for i in range(count):
                r = Resource.objects.create(
                    product=product, resource_pool=self.pool,
                    inventory_number=f"{product.title}-{i}", qr_code_id=f"QR-{product.title}-{i}",
                )
                start = self.now + self.day * i
                self.create_reservation(
                    self.borrower_dummy(), [(r, start, start + self.day)],
                    status=Booking.Status.CONFIRMED,
                )
        # Charlie has a resource but no bookings.
        Resource.objects.create(
            product=self.c, resource_pool=self.pool,
            inventory_number="Charlie-0", qr_code_id="QR-Charlie-0",
        )

    def borrower_dummy(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        user, _ = User.objects.get_or_create(username="borrower")
        return user

    def test_popular_ranked_and_newest_ordered(self):
        res = self.client.get("/api/products/featured/")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        popular_titles = [p["title"] for p in body["popular"]]
        # Alpha (3) before Bravo (1); Charlie (0) excluded.
        self.assertEqual(popular_titles, ["Alpha", "Bravo"])
        newest_titles = [p["title"] for p in body["newest"]]
        self.assertEqual(newest_titles[0], "Charlie")  # most recently created
        self.assertEqual(set(newest_titles), {"Alpha", "Bravo", "Charlie"})

    def test_restricted_products_hidden_from_anonymous(self):
        from accounts.models import AccessGroup

        group = AccessGroup.objects.create(name="Locked")
        group.pools.add(self.pool)  # now every product here is gated
        close_pool(self.pool)
        body = self.client.get("/api/products/featured/").json()
        self.assertEqual(body["popular"], [])
        self.assertEqual(body["newest"], [])

    def test_featured_rows_can_be_toggled_off(self):
        from catalog.models import ShopSetting

        setting = ShopSetting.load()
        setting.show_popular = False
        setting.save()
        body = self.client.get("/api/products/featured/").json()
        self.assertEqual(body["popular"], [])
        self.assertTrue(body["newest"])  # new arrivals still shown

        setting.show_new_arrivals = False
        setting.save()
        body = self.client.get("/api/products/featured/").json()
        self.assertEqual(body["newest"], [])

    def test_is_new_follows_the_window(self):
        from catalog.models import ShopSetting

        # Freshly created products are within the default 30-day window.
        body = self.client.get("/api/products/featured/").json()
        self.assertTrue(body["newest"])
        self.assertTrue(all(p["is_new"] for p in body["newest"]))
        # A window of 0 days turns the "new" label off.
        setting = ShopSetting.load()
        setting.new_product_days = 0
        setting.save()
        body = self.client.get("/api/products/featured/").json()
        self.assertTrue(all(not p["is_new"] for p in body["newest"]))


class DefectsOverviewTests(APITestCase):
    """Admin overview of currently/previously defective resources with counts."""

    def setUp(self):
        from django.utils import timezone

        from .models import ResourceDefect

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pool = ResourcePool.objects.create(name="A", pool_id="A")
        pt = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=pt, title="Cam")

        # Currently defective — the defect-tracking signal opens the record.
        self.r1 = Resource.objects.create(
            product=product, resource_pool=pool, status="defective",
            defect_note="cracked", inventory_number="A-1", qr_code_id="QR-1",
        )
        # Previously defective twice, now repaired.
        self.r2 = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="A-2", qr_code_id="QR-2",
        )
        for _ in range(2):
            ResourceDefect.objects.create(
                resource=self.r2, note="x", resolved_at=timezone.now()
            )
        # Never defective.
        Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="A-3", qr_code_id="QR-3",
        )

    def test_overview_lists_defective_with_counts(self):
        self.client.force_login(self.admin)
        res = self.client.get("/api/manage/inventory/defects/")
        self.assertEqual(res.status_code, 200)
        rows = {r["inventory_number"]: r for r in res.json()["resources"]}
        self.assertEqual(set(rows), {"A-1", "A-2"})  # A-3 never defective
        self.assertTrue(rows["A-1"]["currently_defective"])
        self.assertEqual(rows["A-1"]["defect_count"], 1)
        self.assertEqual(rows["A-1"]["defect_note"], "cracked")
        self.assertFalse(rows["A-2"]["currently_defective"])
        self.assertEqual(rows["A-2"]["defect_count"], 2)

    def test_requires_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/inventory/defects/").status_code, 403
        )


class ManageProductSetApiTests(APITestCase):
    """Admin CRUD for product sets (concept §5.5)."""

    def setUp(self):
        from .models import ProductSet

        self.ProductSet = ProductSet
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera")
        self.cam = Product.objects.create(product_type=pt, title="Cam")
        self.mic = Product.objects.create(product_type=pt, title="Mic")
        self.pool = ResourcePool.objects.create(name="Studio", pool_id="STU")
        self.other_pool = ResourcePool.objects.create(name="Other", pool_id="OTH")
        Resource.objects.create(
            product=self.cam, resource_pool=self.pool,
            inventory_number="STU-cam-1", qr_code_id="QR-cam-1",
        )
        for i in range(2):
            Resource.objects.create(
                product=self.mic, resource_pool=self.pool,
                inventory_number=f"STU-mic-{i}", qr_code_id=f"QR-mic-{i}",
            )
        self.url = "/api/manage/product-sets/"

    def _create(self, **data):
        payload = {
            "name": "Podcast kit",
            "resource_pool": self.pool.id,
            "items": [
                {"product": self.cam.id, "quantity": 1},
                {"product": self.mic.id, "quantity": 2},
            ],
        }
        payload.update(data)
        return self.client.post(self.url, payload, format="json")

    def test_requires_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_pool_products(self):
        """The form's picker: products with a non-retired unit in the pool,
        their unit count and picker groups (#93)."""
        pt = ProductType.objects.get(name="Camera")
        tripod = Product.objects.create(product_type=pt, title="Tripod")
        Resource.objects.create(
            product=tripod, resource_pool=self.pool, status=Resource.Status.RETIRED,
            inventory_number="STU-tri-1", qr_code_id="QR-tri-1",
        )
        Resource.objects.create(
            product=self.mic, resource_pool=self.pool, status=Resource.Status.DEFECTIVE,
            inventory_number="STU-mic-9", qr_code_id="QR-mic-9",
        )
        Resource.objects.create(
            product=tripod, resource_pool=self.other_pool,
            inventory_number="OTH-tri-1", qr_code_id="QR-tri-2",
        )
        url = f"{self.url}pool-products/"
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get(url, {"pool": self.pool.id}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 400)
        rows = self.client.get(url, {"pool": self.pool.id}).json()["products"]
        self.assertEqual(
            [(r["title"], r["unit_count"]) for r in rows], [("Cam", 1), ("Mic", 3)]
        )
        self.assertEqual(rows[0]["groups"], [])
        self.assertEqual(rows[0]["lending_type"], self.cam.lending_type)
        rows = self.client.get(url, {"pool": self.other_pool.id}).json()["products"]
        self.assertEqual([(r["title"], r["unit_count"]) for r in rows], [("Tripod", 1)])

    def test_pool_products_lender_scope(self):
        """Lenders see their pools' products, plus a set's current pool when
        editing it (?set=); trashed products and unknown pools give none."""
        lender = User.objects.create_user(username="len")
        make_lender(lender, self.pool)
        foreign = self.ProductSet.objects.create(name="Foreign", resource_pool=self.other_pool)
        url = f"{self.url}pool-products/"
        self.client.force_login(lender)
        rows = self.client.get(url, {"pool": self.pool.id}).json()["products"]
        self.assertEqual([r["title"] for r in rows], ["Cam", "Mic"])
        self.assertEqual(self.client.get(url, {"pool": self.other_pool.id}).status_code, 403)
        other_set = self.client.get(url, {"pool": self.other_pool.id, "set": foreign.id})
        self.assertEqual(other_set.status_code, 200)
        # ?set= only unlocks that set's own pool.
        third = ResourcePool.objects.create(name="Third", pool_id="THI")
        self.assertEqual(
            self.client.get(url, {"pool": third.id, "set": foreign.id}).status_code, 403
        )
        self.client.force_login(self.admin)
        self.cam.soft_delete(self.admin)
        rows = self.client.get(url, {"pool": self.pool.id}).json()["products"]
        self.assertEqual([r["title"] for r in rows], ["Mic"])
        self.assertEqual(self.client.get(url, {"pool": 999999}).json()["products"], [])

    def test_lender_may_only_choose_managed_pools(self):
        lender = User.objects.create_user(username="len")
        make_lender(lender, self.pool)
        Resource.objects.create(
            product=self.cam, resource_pool=self.other_pool,
            inventory_number="OTH-cam-1", qr_code_id="QR-cam-o1",
        )
        self.client.force_login(lender)
        own = self._create()
        self.assertEqual(own.status_code, 201, own.json())
        foreign = self._create(
            name="Foreign kit",
            resource_pool=self.other_pool.id,
            items=[{"product": self.cam.id, "quantity": 1}],
        )
        self.assertEqual(foreign.status_code, 400)
        self.assertIn("resource_pool", foreign.json())
        # Changing an own set to a foreign pool is refused, too.
        moved = self.client.patch(
            f"{self.url}{own.json()['id']}/",
            {"resource_pool": self.other_pool.id,
             "items": [{"product": self.cam.id, "quantity": 1}]},
            format="json",
        )
        self.assertEqual(moved.status_code, 400)
        # A set in a foreign pool may be edited while its pool stays.
        theirs = self.ProductSet.objects.create(name="Theirs", resource_pool=self.other_pool)
        edited = self.client.patch(
            f"{self.url}{theirs.id}/",
            {"name": "Renamed", "resource_pool": self.other_pool.id,
             "items": [{"product": self.cam.id, "quantity": 1}]},
            format="json",
        )
        self.assertEqual(edited.status_code, 200, edited.json())
        self.assertEqual(edited.json()["name"], "Renamed")

    def test_crud_flow(self):
        self.client.force_login(self.admin)
        created = self._create()
        self.assertEqual(created.status_code, 201, created.json())
        body = created.json()
        set_id = body["id"]
        self.assertEqual(body["product_count"], 2)
        self.assertEqual(
            [(i["product"], i["quantity"]) for i in body["items"]],
            [(self.cam.id, 1), (self.mic.id, 2)],
        )
        self.assertEqual(body["items"][1]["title"], "Mic")
        self.assertEqual(body["items"][1]["units_in_pool"], 2)
        self.assertEqual(body["products"], [self.cam.id, self.mic.id])
        self.assertIsNone(body["image"])
        self.assertEqual(body["images"], [])
        self.assertEqual(body["categories"], [])

        # Reorder + change quantity + remove: a write replaces the items.
        patched = self.client.patch(
            f"{self.url}{set_id}/",
            {"items": [{"product": self.mic.id, "quantity": 2}]},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.json())
        self.assertEqual(patched.json()["product_count"], 1)
        self.assertEqual(
            [(i["product"], i["quantity"]) for i in patched.json()["items"]],
            [(self.mic.id, 2)],
        )
        reordered = self.client.patch(
            f"{self.url}{set_id}/",
            {"items": [
                {"product": self.mic.id, "quantity": 1},
                {"product": self.cam.id, "quantity": 1},
            ]},
            format="json",
        )
        self.assertEqual(
            [i["product"] for i in reordered.json()["items"]],
            [self.mic.id, self.cam.id],
        )
        pset = self.ProductSet.objects.get(pk=set_id)
        self.assertEqual(
            [(i.product_id, i.position) for i in pset.items.all()],
            [(self.mic.id, 0), (self.cam.id, 1)],
        )

        self.assertEqual(self.client.delete(f"{self.url}{set_id}/").status_code, 204)
        self.assertFalse(self.ProductSet.objects.filter(pk=set_id).exists())

    def test_pool_required_on_create(self):
        self.client.force_login(self.admin)
        res = self._create(resource_pool=None)
        self.assertEqual(res.status_code, 400)
        self.assertIn("resource_pool", res.json())
        payload = {"name": "No pool", "items": [{"product": self.cam.id, "quantity": 1}]}
        res = self.client.post(self.url, payload, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("resource_pool", res.json())

    def test_product_needs_a_unit_in_the_pool(self):
        self.client.force_login(self.admin)
        res = self._create(resource_pool=self.other_pool.id)
        self.assertEqual(res.status_code, 400)
        self.assertIn("items", res.json())
        # A retired unit does not count; blocked/defective ones do.
        Resource.objects.create(
            product=self.cam, resource_pool=self.other_pool,
            inventory_number="OTH-cam-1", qr_code_id="QR-oth-cam-1",
            status=Resource.Status.RETIRED,
        )
        res = self._create(
            resource_pool=self.other_pool.id,
            items=[{"product": self.cam.id, "quantity": 1}],
        )
        self.assertEqual(res.status_code, 400)
        Resource.objects.create(
            product=self.cam, resource_pool=self.other_pool,
            inventory_number="OTH-cam-2", qr_code_id="QR-oth-cam-2",
            status=Resource.Status.DEFECTIVE,
        )
        res = self._create(
            resource_pool=self.other_pool.id,
            items=[{"product": self.cam.id, "quantity": 1}],
        )
        self.assertEqual(res.status_code, 201, res.json())
        # Units counted for "M im Pool": non-retired ones.
        self.assertEqual(res.json()["items"][0]["units_in_pool"], 1)

    def test_quantity_and_duplicates_validated(self):
        self.client.force_login(self.admin)
        res = self._create(items=[{"product": self.cam.id, "quantity": 0}])
        self.assertEqual(res.status_code, 400)
        res = self._create(items=[
            {"product": self.cam.id, "quantity": 1},
            {"product": self.cam.id, "quantity": 2},
        ])
        self.assertEqual(res.status_code, 400)
        self.assertIn("items", res.json())

    def test_pool_change_revalidates_existing_items(self):
        self.client.force_login(self.admin)
        set_id = self._create().json()["id"]
        res = self.client.patch(
            f"{self.url}{set_id}/", {"resource_pool": self.other_pool.id}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("items", res.json())

    def test_legacy_set_without_pool_readable_but_update_needs_pool(self):
        legacy = self.ProductSet.objects.create(name="Legacy")
        legacy.products.add(self.cam)
        self.client.force_login(self.admin)
        listed = self.client.get(self.url).json()["results"]
        row = next(r for r in listed if r["id"] == legacy.id)
        self.assertIsNone(row["resource_pool"])
        self.assertEqual(row["items"][0]["quantity"], 1)
        res = self.client.patch(f"{self.url}{legacy.id}/", {"name": "Legacy 2"}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("resource_pool", res.json())
        res = self.client.patch(
            f"{self.url}{legacy.id}/",
            {"name": "Legacy 2", "resource_pool": self.pool.id},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.json())

    def test_description_is_sanitized_rich_html(self):
        self.client.force_login(self.admin)
        res = self._create(
            description_de="<p>Hallo <script>alert(1)</script><strong>Welt</strong></p>"
        )
        self.assertEqual(res.status_code, 201, res.json())
        pset = self.ProductSet.objects.get(pk=res.json()["id"])
        self.assertNotIn("<script", pset.description_de)
        self.assertIn("<strong>Welt</strong>", pset.description_de)

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp())
    def test_gallery_upload_reorder_delete_and_shop_exposure(self):
        """#93 follow-up: a set has an image gallery like a product — upload
        (one file per request, appended), reorder (cover = first), delete;
        the shop exposes the cover as ``image`` and the detail ``images``."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        def png(name):
            buffer = io.BytesIO()
            Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
            return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

        self.client.force_login(self.admin)
        set_id = self._create().json()["id"]
        url = f"{self.url}{set_id}/images/"
        try:
            self.client.force_login(self.borrower)
            self.assertEqual(
                self.client.post(url, {"image": png("x.png")}, format="multipart").status_code,
                403,
            )
            self.client.force_login(self.admin)
            self.assertEqual(self.client.post(url, {}, format="multipart").status_code, 400)
            a = self.client.post(url, {"image": png("a.png")}, format="multipart")
            b = self.client.post(url, {"image": png("b.png")}, format="multipart")
            self.assertEqual(a.status_code, 201, a.json())
            self.assertEqual((a.json()["position"], b.json()["position"]), (0, 1))
            self.assertIn("/sets/", a.json()["image"])
            body = self.client.get(f"{self.url}{set_id}/").json()
            self.assertEqual([i["id"] for i in body["images"]], [a.json()["id"], b.json()["id"]])
            self.assertEqual(body["image"], body["images"][0]["image"])

            order = self.client.post(
                f"{url}reorder/", {"order": [b.json()["id"], a.json()["id"]]}, format="json"
            )
            self.assertEqual(order.status_code, 200, order.json())
            self.assertEqual([i["id"] for i in order.json()], [b.json()["id"], a.json()["id"]])
            bad = self.client.post(f"{url}reorder/", {"order": [a.json()["id"]]}, format="json")
            self.assertEqual(bad.status_code, 400)

            section = Section.objects.create(title="Media")
            section.sets.add(set_id)
            shop = self.client.get(f"/api/sections/{section.id}/").json()
            self.assertEqual(shop["sets"][0]["image"], b.json()["image"])
            detail = self.client.get(f"/api/sets/{set_id}/").json()
            self.assertEqual(detail["image"], b.json()["image"])
            self.assertEqual(
                [i["id"] for i in detail["images"]], [b.json()["id"], a.json()["id"]]
            )

            self.assertEqual(
                self.client.delete(f"{url}{b.json()['id']}/").status_code, 204
            )
            body = self.client.get(f"{self.url}{set_id}/").json()
            self.assertEqual([i["id"] for i in body["images"]], [a.json()["id"]])
            self.assertEqual(body["image"], a.json()["image"])
            # The former single-image sub-resource is gone.
            self.assertEqual(
                self.client.post(
                    f"{self.url}{set_id}/image/", {"image": png("c.png")}, format="multipart"
                ).status_code,
                404,
            )
        finally:
            shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def test_quantity_capped_by_units_in_pool(self):
        """#93 follow-up: a quantity above the pool's non-retired units of
        that product is rejected — on create, update and pool change."""
        self.client.force_login(self.admin)
        res = self.client.post(
            self.url,
            {"name": "Podcast kit", "resource_pool": self.pool.id,
             "items": [{"product": self.mic.id, "quantity": 3}]},
            format="json", HTTP_ACCEPT_LANGUAGE="de",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("„Mic“: nur 2 im Pool.", res.json()["items"])
        # Retired units don't count, blocked/defective ones do.
        Resource.objects.create(
            product=self.mic, resource_pool=self.pool, status=Resource.Status.RETIRED,
            inventory_number="STU-mic-r", qr_code_id="QR-mic-r",
        )
        self.assertEqual(
            self._create(items=[{"product": self.mic.id, "quantity": 3}]).status_code, 400
        )
        Resource.objects.create(
            product=self.mic, resource_pool=self.pool, status=Resource.Status.DEFECTIVE,
            inventory_number="STU-mic-d", qr_code_id="QR-mic-d",
        )
        created = self._create(items=[{"product": self.mic.id, "quantity": 3}])
        self.assertEqual(created.status_code, 201, created.json())
        set_id = created.json()["id"]
        # Update above the cap.
        res = self.client.patch(
            f"{self.url}{set_id}/",
            {"items": [{"product": self.mic.id, "quantity": 4}]},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("items", res.json())
        # Pool change: the other pool has just one mic.
        Resource.objects.create(
            product=self.mic, resource_pool=self.other_pool,
            inventory_number="OTH-mic-1", qr_code_id="QR-oth-mic-1",
        )
        res = self.client.patch(
            f"{self.url}{set_id}/", {"resource_pool": self.other_pool.id}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("items", res.json())
        res = self.client.patch(
            f"{self.url}{set_id}/",
            {"resource_pool": self.other_pool.id,
             "items": [{"product": self.mic.id, "quantity": 1}]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.json())

    def test_categories_field(self):
        """#93 follow-up: sets sit in categories like products — live ones,
        not below a trashed category; hidden links survive a write."""
        from .models import Category

        root = Category.objects.create(name="Media")
        sub = Category.objects.create(name="Audio", parent=root)
        gone = Category.objects.create(name="Gone")
        below = Category.objects.create(name="Below", parent=gone)
        self.client.force_login(self.admin)
        res = self._create(categories=[sub.id, root.id])
        self.assertEqual(res.status_code, 201, res.json())
        set_id = res.json()["id"]
        self.assertEqual(sorted(res.json()["categories"]), sorted([sub.id, root.id]))
        gone.soft_delete(None)
        res = self.client.patch(
            f"{self.url}{set_id}/", {"categories": [gone.id]}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(
            f"{self.url}{set_id}/", {"categories": [below.id]}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("categories", res.json())
        # A link to a category below the trash is kept on writes.
        pset = self.ProductSet.objects.get(pk=set_id)
        pset.categories.add(below)
        res = self.client.patch(
            f"{self.url}{set_id}/", {"categories": [sub.id]}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.json())
        self.assertEqual(
            set(pset.categories.values_list("id", flat=True)), {sub.id, below.id}
        )

    def test_trashed_product_is_hidden_from_items(self):
        from lending.services import set_availability

        self.client.force_login(self.admin)
        set_id = self._create().json()["id"]
        self.mic.soft_delete(None)
        body = self.client.get(f"{self.url}{set_id}/").json()
        self.assertEqual([i["product"] for i in body["items"]], [self.cam.id])
        detail = self.client.get(f"/api/sets/{set_id}/").json()
        self.assertEqual([i["product"]["id"] for i in detail["items"]], [self.cam.id])
        now = timezone.now()
        rows = set_availability(
            self.ProductSet.objects.get(pk=set_id), now, now + timedelta(days=1)
        )["products"]
        self.assertEqual([r["id"] for r in rows], [self.cam.id])

    def test_saving_keeps_items_of_trashed_products(self):
        self.client.force_login(self.admin)
        set_id = self._create().json()["id"]
        self.cam.soft_delete(None)
        res = self.client.put(
            f"{self.url}{set_id}/",
            {"name": "Podcast kit", "resource_pool": self.pool.id,
             "items": [{"product": self.mic.id, "quantity": 2}]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.json())
        self.assertEqual([i["product"] for i in res.json()["items"]], [self.mic.id])
        self.cam.restore()
        pset = self.ProductSet.objects.get(pk=set_id)
        self.assertEqual(
            [(i.product_id, i.quantity, i.position) for i in pset.ordered_items()],
            [(self.mic.id, 2, 0), (self.cam.id, 1, 1)],
        )

    def test_quantity_check_constraint(self):
        from django.db import IntegrityError, transaction

        from .models import ProductSetItem

        pset = self.ProductSet.objects.create(name="C", resource_pool=self.pool)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductSetItem.objects.create(product_set=pset, product=self.cam, quantity=0)

    def test_list_queries_do_not_grow_per_set(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(self.admin)
        self._create()

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(self.url)
            return len(ctx)

        first = count()
        for n in range(3):
            self._create(name=f"Kit {n}")
        self.assertEqual(count(), first)

    def test_shop_detail_lists_items_with_quantity(self):
        self.client.force_login(self.admin)
        set_id = self._create(
            description_de="<p>Ein <em>Set</em></p>"
        ).json()["id"]
        detail = self.client.get(f"/api/sets/{set_id}/").json()
        self.assertEqual(
            [(i["product"]["id"], i["quantity"]) for i in detail["items"]],
            [(self.cam.id, 1), (self.mic.id, 2)],
        )
        self.assertEqual(detail["items"][1]["product"]["title"], "Mic")
        self.assertIn("<em>Set</em>", detail["description"])


class ResourceByQrTests(APITestCase):
    """Public device-QR resolution for the /r/<qr_id> redirect (concept §6.2)."""

    def test_resolve_returns_product(self):
        pt = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=pt, title="Camera")
        pool = ResourcePool.objects.create(name="Pool", pool_id="P")
        resource = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-001", qr_code_id="QR-1",
        )
        res = self.client.get(f"/api/resources/by-qr/{resource.qr_code_id}/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["product"], product.id)

    def test_unknown_qr_is_404(self):
        self.assertEqual(
            self.client.get("/api/resources/by-qr/nope/").status_code, 404
        )


class QrLabelTests(APITestCase):
    """Printable device-QR label image endpoint (concept §6.2, phase 2)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=pt, title="Camera")
        pool = ResourcePool.objects.create(name="Pool", pool_id="P")
        self.resource = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-001", qr_code_id="QR-1",
        )

    def test_admin_gets_png(self):
        self.client.force_login(self.admin)
        res = self.client.get(f"/api/manage/inventory/{self.resource.id}/qr/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "image/png")
        self.assertTrue(res.content.startswith(b"\x89PNG"))

    def test_non_admin_forbidden(self):
        self.client.force_login(self.borrower)
        res = self.client.get(f"/api/manage/inventory/{self.resource.id}/qr/")
        self.assertEqual(res.status_code, 403)


class InventoryCreatedAfterFilterTests(APITestCase):
    """`?created_after=` narrows inventory to newly added resources (QR labels)."""

    def test_created_after_excludes_older(self):
        from datetime import timedelta
        from django.utils import timezone

        admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        pt = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=pt, title="Camera")
        pool = ResourcePool.objects.create(name="Pool", pool_id="P")
        new = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-NEW", qr_code_id="QR-NEW",
        )
        old = Resource.objects.create(
            product=product, resource_pool=pool,
            inventory_number="P-OLD", qr_code_id="QR-OLD",
        )
        # created_at is auto-set; backdate the "old" one past the cutoff.
        Resource.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=10)
        )
        since = (timezone.now() - timedelta(days=1)).date().isoformat()
        self.client.force_login(admin)
        res = self.client.get(
            f"/api/manage/inventory/?pool={pool.id}&created_after={since}"
        )
        nums = [r["inventory_number"] for r in res.json()["results"]]
        self.assertIn("P-NEW", nums)
        self.assertNotIn("P-OLD", nums)


class InventoryOrderingApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="ordboss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        pt = ProductType.objects.create(name="Cam-ord")
        product = Product.objects.create(product_type=pt, title="GoPro-ord")
        pool = ResourcePool.objects.create(name="P-ord", pool_id="P-ord")
        # Ratings chosen so neither ascending nor descending rating order
        # equals the inventory-number order (A,B,C) — both are real
        # discriminators. ratings: A=4, B=5, C=2.
        self.by_number = {}
        for num, rating in [("P-ord-C", 2), ("P-ord-A", 4), ("P-ord-B", 5)]:
            r = Resource.objects.create(
                product=product, resource_pool=pool,
                inventory_number=num, qr_code_id=f"QR-{num}",
                condition_rating=rating,
            )
            self.by_number[num] = r

    def _numbers(self, ordering):
        resp = self.client.get(f"/api/manage/inventory/?ordering={ordering}")
        self.assertEqual(resp.status_code, 200)
        return [row["inventory_number"] for row in resp.data["results"]]

    def test_order_by_condition_rating_ascending(self):
        self.assertEqual(self._numbers("condition_rating"),
                         ["P-ord-C", "P-ord-A", "P-ord-B"])  # 2,4,5

    def test_order_by_condition_rating_descending(self):
        self.assertEqual(self._numbers("-condition_rating"),
                         ["P-ord-B", "P-ord-A", "P-ord-C"])  # 5,4,2

    def test_unknown_ordering_field_falls_back_to_default(self):
        # `value` is not in ordering_fields -> default inventory_number order.
        self.assertEqual(self._numbers("value"),
                         ["P-ord-A", "P-ord-B", "P-ord-C"])


class AttributeUsageTests(APITestCase):
    """Per-attribute usage count for the delete-attribute warning (§5.2)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        self.pt = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "color", "label": "Color", "type": "short_text",
                 "default": "black", "visible": True, "required": False},
                {"key": "weight", "label": "Weight", "type": "number",
                 "default": None, "visible": True, "required": False},
            ],
        )
        # filled non-default color + a weight
        Product.objects.create(product_type=self.pt, title="A",
                               attributes={"color": "red", "weight": 500})
        # color left at default -> does not count; weight empty
        Product.objects.create(product_type=self.pt, title="B",
                               attributes={"color": "black"})
        # color filled non-default; no weight
        Product.objects.create(product_type=self.pt, title="C",
                               attributes={"color": "blue"})

    def test_usage_counts_non_default_values(self):
        self.client.force_login(self.admin)
        body = self.client.get(
            f"/api/manage/product-types/{self.pt.id}/attribute-usage/"
        ).json()
        self.assertEqual(body["color"], 2)   # red, blue (black is the default)
        self.assertEqual(body["weight"], 1)  # 500

    def test_requires_admin(self):
        self.client.force_login(self.borrower)
        res = self.client.get(
            f"/api/manage/product-types/{self.pt.id}/attribute-usage/"
        )
        self.assertEqual(res.status_code, 403)


class LeihsImportTests(TestCase):
    """The leihs CSV importer maps models→products, items→resources,
    is idempotent, and never reads personal columns."""

    CSV = (
        "Produkt;Hersteller;Beschreibung;Inventarcode;Seriennummer;"
        "Ausmusterung;Ausleihbar;Gebäude;Raum;Ausleihende/r Nachname\n"
        "Kamera A;Sony;Eine Kamera;INV-1;SN1;;true;StudZ;101;Geheim\n"
        "Kamera A;Sony;Eine Kamera;INV-2;SN2;;false;StudZ;102;Geheim\n"
        "Mikrofon B;Rode;Ein Mikro;INV-3;;2023-01-01;true;EW;201;Geheim\n"
    )

    def _run(self, **kw):
        from django.core.management import call_command

        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", delete=False
        ) as f:
            f.write(self.CSV)
            path = f.name
        call_command("import_leihs", path, pool="TestPool", verbosity=0, **kw)

    def test_new_pool_gets_all_users_group_existing_pool_untouched(self):
        from accounts import roles

        self._run()
        pool = ResourcePool.objects.get(name="TestPool")
        self.assertEqual(
            list(pool.access_groups.all()), [roles.all_users_group()]
        )
        pool.access_groups.clear()  # an admin closed it
        self._run()
        self.assertFalse(pool.access_groups.exists())

    def test_import_maps_models_and_items(self):
        from catalog.models import Product, Resource

        self._run()
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(Resource.objects.count(), 3)

        kamera = Product.objects.get(title="Kamera A")
        self.assertEqual(kamera.attributes.get("hersteller"), "Sony")
        # #98: the description is rich HTML.
        self.assertEqual(kamera.description, "<p>Eine Kamera</p>")

        r1 = Resource.objects.get(inventory_number="INV-1")
        self.assertEqual(r1.status, Resource.Status.AVAILABLE)
        self.assertEqual(r1.serial_number, "SN1")
        self.assertEqual(r1.storage_location, "StudZ · 101")
        self.assertEqual(r1.qr_code_id, "leihs-INV-1")

        # Ausleihbar=false → blocked; Ausmusterung set → retired.
        self.assertEqual(
            Resource.objects.get(inventory_number="INV-2").status,
            Resource.Status.BLOCKED,
        )
        self.assertEqual(
            Resource.objects.get(inventory_number="INV-3").status,
            Resource.Status.RETIRED,
        )

    def test_personal_columns_are_never_imported(self):
        from catalog.models import Product, Resource

        self._run()
        # "Geheim" (a borrower surname) must not have landed anywhere.
        for p in Product.objects.all():
            self.assertNotIn("Geheim", p.description)
            self.assertNotIn("Geheim", str(p.attributes))
        for r in Resource.objects.all():
            blob = f"{r.serial_number}{r.storage_location}{r.procuring_institution}"
            self.assertNotIn("Geheim", blob)

    def test_import_is_idempotent(self):
        from catalog.models import Product, Resource

        self._run()
        self._run()  # second run must not duplicate
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(Resource.objects.count(), 3)

    def test_dry_run_writes_nothing(self):
        from catalog.models import Product, Resource

        self._run(dry_run=True)
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(Resource.objects.count(), 0)


class AdminListSearchPaginationTests(APITestCase):
    """Manage list endpoints support ?search= and ?page=/?page_size=."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.pt = ProductType.objects.create(name="Camera")
        for i in range(30):
            Product.objects.create(product_type=self.pt, title=f"Cam {i:02d}")
        Product.objects.create(product_type=self.pt, title="Tripod special")

    def test_default_page_size_paginates(self):
        res = self.client.get("/api/manage/products/")
        self.assertEqual(res.data["count"], 31)
        self.assertEqual(len(res.data["results"]), 25)  # first page
        self.assertIsNotNone(res.data["next"])

    def test_second_page(self):
        res = self.client.get("/api/manage/products/?page=2")
        self.assertEqual(len(res.data["results"]), 6)

    def test_search_filters(self):
        res = self.client.get("/api/manage/products/?search=Tripod")
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["title"], "Tripod special")

    def test_page_size_override_returns_all(self):
        res = self.client.get("/api/manage/products/?page_size=2000")
        self.assertEqual(len(res.data["results"]), 31)


class PdfAttributeTests(APITestCase):
    """A 'pdf' product-type attribute: upload, expose, validate, delete."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.pt = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "manual", "label": "Manual", "type": "pdf",
                 "visible": True, "required": False, "default": ""},
            ],
        )
        self.product = Product.objects.create(product_type=self.pt, title="A7")
        # An available unit so the product is visible in the borrower shop.
        pool = ResourcePool.objects.create(name="Lab", pool_id="LAB")
        Resource.objects.create(
            product=self.product, resource_pool=pool,
            inventory_number="LAB-1", qr_code_id="QR-LAB-1",
        )

    def _pdf(self, name="manual.pdf", content=b"%PDF-1.4 test"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, content, content_type="application/pdf")

    def test_upload_sets_media_url_value(self):
        import tempfile
        from django.test import override_settings
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            res = self.client.post(
                f"/api/manage/products/{self.product.id}/attribute-pdf/?key=manual",
                {"file": self._pdf()},
                format="multipart",
            )
            self.assertEqual(res.status_code, 200)
            url = res.data["attributes"]["manual"]
            self.assertTrue(url.startswith("/media/") and url.endswith(".pdf"), url)

    def test_rejects_non_pdf(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        import tempfile
        from django.test import override_settings
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            bad = SimpleUploadedFile("x.txt", b"hi", content_type="text/plain")
            res = self.client.post(
                f"/api/manage/products/{self.product.id}/attribute-pdf/?key=manual",
                {"file": bad},
                format="multipart",
            )
            self.assertEqual(res.status_code, 400)

    def test_rejects_unknown_or_non_pdf_attribute(self):
        res = self.client.post(
            f"/api/manage/products/{self.product.id}/attribute-pdf/?key=nope",
            {"file": self._pdf()},
            format="multipart",
        )
        self.assertEqual(res.status_code, 400)

    def test_delete_clears_value(self):
        import tempfile
        from django.test import override_settings
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            self.client.post(
                f"/api/manage/products/{self.product.id}/attribute-pdf/?key=manual",
                {"file": self._pdf()}, format="multipart",
            )
            res = self.client.delete(
                f"/api/manage/products/{self.product.id}/attribute-pdf/?key=manual"
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data["attributes"]["manual"], "")

    def test_visible_attribute_exposes_pdf(self):
        self.product.attributes = {"manual": "/media/product-docs/x.pdf"}
        self.product.save()
        res = self.client.get(f"/api/products/{self.product.id}/")
        attrs = {a["key"]: a for a in res.data["visible_attributes"]}
        self.assertEqual(attrs["manual"]["type"], "pdf")
        self.assertEqual(attrs["manual"]["value"], "/media/product-docs/x.pdf")


class PdfAttributeSecurityTests(APITestCase):
    """Security review finding 1: a lender must not be able to delete arbitrary
    media files via a forged ``pdf`` attribute value, and ``pdf``/``url``
    attribute values are validated."""

    def setUp(self):
        import tempfile
        from django.test import override_settings
        self._media = override_settings(MEDIA_ROOT=tempfile.mkdtemp())
        self._media.enable()
        self.addCleanup(self._media.disable)
        self.pt = ProductType.objects.create(
            name="Camera",
            attribute_schema=[
                {"key": "manual", "label": "Manual", "type": "pdf",
                 "visible": True, "required": False, "default": ""},
                {"key": "site", "label": "Website", "type": "url",
                 "visible": True, "required": False, "default": ""},
            ],
        )
        self.product = Product.objects.create(product_type=self.pt, title="A7")
        self.pool = ResourcePool.objects.create(name="Lab", pool_id="LAB")
        Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="LAB-1", qr_code_id="QR-LAB-1",
        )
        self.lender = User.objects.create_user(username="len")
        make_lender(self.lender, self.pool)
        self.client.force_login(self.lender)
        self.url = f"/api/manage/products/{self.product.id}/"
        self.pdf_url = f"{self.url}attribute-pdf/?key=manual"

    def _pdf(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("m.pdf", b"%PDF-1.4 t", content_type="application/pdf")

    def test_forged_value_cannot_delete_foreign_media_file(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        victim = default_storage.save("probe/victim.txt", ContentFile(b"keep me"))
        self.client.patch(
            self.url, {"attributes": {"manual": f"/media/{victim}"}}, format="json"
        )
        # Even if the value were stored (bypassing the serializer), DELETE must
        # not touch a file outside this product's own docs.
        self.product.refresh_from_db()
        self.product.attributes = {"manual": f"/media/{victim}"}
        self.product.save()
        self.client.delete(self.pdf_url)
        self.assertTrue(default_storage.exists(victim))

    def test_forged_other_products_doc_not_deleted(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        other = default_storage.save(
            f"product-docs/{self.product.id + 1000}-manual-{'a' * 32}.pdf",
            ContentFile(b"%PDF"),
        )
        self.product.attributes = {"manual": f"/media/{other}"}
        self.product.save()
        self.client.delete(self.pdf_url)
        self.assertTrue(default_storage.exists(other))

    def test_patch_rejects_pdf_value_not_from_upload(self):
        res = self.client.patch(
            self.url, {"attributes": {"manual": "/media/probe/victim.txt"}},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.product.refresh_from_db()
        self.assertNotEqual(
            (self.product.attributes or {}).get("manual"), "/media/probe/victim.txt"
        )

    def test_patch_keeps_stored_pdf_value_and_allows_clearing(self):
        res = self.client.post(self.pdf_url, {"file": self._pdf()}, format="multipart")
        stored = res.data["attributes"]["manual"]
        res = self.client.patch(
            self.url, {"attributes": {"manual": stored, "site": ""}}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["attributes"]["manual"], stored)
        res = self.client.patch(self.url, {"attributes": {"manual": ""}}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["attributes"]["manual"], "")

    def test_upload_then_delete_removes_exactly_that_file(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        bystander = default_storage.save("probe/bystander.txt", ContentFile(b"x"))
        res = self.client.post(self.pdf_url, {"file": self._pdf()}, format="multipart")
        self.assertEqual(res.status_code, 200)
        name = res.data["attributes"]["manual"].removeprefix("/media/")
        self.assertTrue(default_storage.exists(name))
        res = self.client.delete(self.pdf_url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["attributes"]["manual"], "")
        self.assertFalse(default_storage.exists(name))
        self.assertTrue(default_storage.exists(bystander))

    def test_url_attribute_rejects_javascript_scheme(self):
        res = self.client.patch(
            self.url, {"attributes": {"site": "javascript:alert(1)"}}, format="json"
        )
        self.assertEqual(res.status_code, 400)

    def test_url_attribute_accepts_https(self):
        res = self.client.patch(
            self.url, {"attributes": {"site": "https://example.org/x"}}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["attributes"]["site"], "https://example.org/x")

    def test_legacy_schemeless_url_kept_unless_changed(self):
        self.product.attributes = {"manual": "", "site": "www.example.org"}
        self.product.save()
        res = self.client.patch(self.url, {"short_description": "neu"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        res = self.client.patch(
            self.url, {"attributes": {"site": "www.example.org"}}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        res = self.client.patch(
            self.url, {"attributes": {"site": "www.other.org"}}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(
            self.url, {"attributes": {"site": "https://other.org"}}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)

    def test_type_switch_cannot_smuggle_value_into_pdf_attribute(self):
        url_type = ProductType.objects.create(
            name="Linked",
            attribute_schema=[
                {"key": "manual", "label": "Manual", "type": "url",
                 "visible": True, "required": False, "default": ""},
            ],
        )
        self.product.product_type = url_type
        self.product.attributes = {"manual": "https://evil.example/x.pdf"}
        self.product.save()
        res = self.client.patch(
            self.url,
            {"product_type": self.pt.id,
             "attributes": {"manual": "https://evil.example/x.pdf"}},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(self.url, {"product_type": self.pt.id}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_delete_with_non_string_stored_value(self):
        self.product.attributes = {"manual": 42}
        self.product.save()
        res = self.client.delete(self.pdf_url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["attributes"]["manual"], "")

    def test_ai_extraction_skips_file_and_schemeless_url_values(self):
        from catalog.views import _normalize_extraction
        from catalog.ai_prompts import build_product_extraction_prompt
        schema = self.pt.attribute_schema + [
            {"key": "website", "label": "Web", "type": "url"},
            {"key": "photo", "label": "Photo", "type": "image"},
        ]
        out = _normalize_extraction(
            {"attributes": {"manual": "manual.pdf", "website": "www.sony.de",
                            "photo": "x.jpg", "site": " https://sony.de "}},
            schema,
        )
        self.assertNotIn("manual", out["attributes"])
        self.assertNotIn("website", out["attributes"])
        self.assertNotIn("photo", out["attributes"])
        self.assertEqual(out["attributes"]["site"], "https://sony.de")
        _system, user = build_product_extraction_prompt(self.pt, "text")
        self.assertNotIn("manual", user)
        self.assertIn("site", user)


class ProductTypeFilterTests(APITestCase):
    """Admin product list filters by ?product_type=<id> (#20)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.pt = ProductType.objects.create(name="Camera")
        self.other = ProductType.objects.create(name="Tripod")
        self.a7 = Product.objects.create(product_type=self.pt, title="A7")
        Product.objects.create(product_type=self.other, title="Manfrotto")

    def test_filter_by_product_type(self):
        res = self.client.get(f"/api/manage/products/?product_type={self.pt.id}")
        titles = [p["title"] for p in res.data["results"]]
        self.assertEqual(titles, ["A7"])

    def test_invalid_product_type_returns_nothing(self):
        res = self.client.get("/api/manage/products/?product_type=none")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["count"], 0)

    def test_no_filter_returns_all(self):
        res = self.client.get("/api/manage/products/")
        self.assertEqual(res.data["count"], 2)


class WelcomePageTests(APITestCase):
    """Public welcome content + admin-editable rich text (HTML)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab", is_active=True)
        ResourcePool.objects.create(name="Old", pool_id="Old", is_active=False)

    def test_welcome_is_public_and_lists_active_pools(self):
        res = self.client.get("/api/welcome/")  # no auth
        self.assertEqual(res.status_code, 200)
        self.assertIn("text", res.data)
        names = [p["name"] for p in res.data["pools"]]
        self.assertEqual(names, ["DigiLab"])  # inactive pool excluded

    def test_admin_sets_text_and_it_shows_publicly(self):
        self.client.force_login(self.admin)
        put = self.client.put(
            "/api/manage/welcome-setting/",
            {"text": "## Willkommen\nBitte einloggen."},
            format="json",
        )
        self.assertEqual(put.status_code, 200)
        self.client.logout()
        res = self.client.get("/api/welcome/")
        self.assertEqual(res.data["text"], "## Willkommen\nBitte einloggen.")

    def test_setting_edit_requires_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(
            self.client.get("/api/manage/welcome-setting/").status_code, 403
        )


class LenderInventoryAccessTests(APITestCase):
    """Moved-to-Verleih features: lenders manage inventory/defects scoped to
    their pools, and the shared catalog (products/sets); admins are unscoped."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.pool_a = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.pool_b = ResourcePool.objects.create(name="Podcast", pool_id="Podcast")
        make_lender(self.lender, self.pool_a)
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="Cam")
        self.res_a = Resource.objects.create(
            product=self.product, resource_pool=self.pool_a,
            inventory_number="DigiLab-001", qr_code_id="QR-DigiLab-001",
        )
        self.res_b = Resource.objects.create(
            product=self.product, resource_pool=self.pool_b,
            inventory_number="Podcast-001", qr_code_id="QR-Podcast-001",
        )

    def test_lender_lists_only_their_pool_inventory(self):
        self.client.force_login(self.lender)
        res = self.client.get("/api/manage/inventory/")
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["id"], self.res_a.id)
        # Filtering to a foreign pool yields nothing (still scoped).
        res = self.client.get("/api/manage/inventory/", {"pool": self.pool_b.id})
        self.assertEqual(res.data["count"], 0)

    def test_admin_sees_all_inventory(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/api/manage/inventory/").data["count"], 2)

    def test_lender_cannot_retrieve_foreign_resource(self):
        self.client.force_login(self.lender)
        self.assertEqual(
            self.client.get(f"/api/manage/inventory/{self.res_b.id}/").status_code, 404
        )

    def test_lender_can_edit_own_resource(self):
        self.client.force_login(self.lender)
        res = self.client.patch(
            f"/api/manage/inventory/{self.res_a.id}/",
            {"storage_location": "Shelf 3"},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["storage_location"], "Shelf 3")

    def test_lender_cannot_create_in_unmanaged_pool(self):
        self.client.force_login(self.lender)
        payload = {
            "product": self.product.id,
            "resource_pool": self.pool_b.id,
            "inventory_number": "Podcast-002",
            "qr_code_id": "QR-Podcast-002",
            "status": "available",
        }
        self.assertEqual(
            self.client.post("/api/manage/inventory/", payload, format="json").status_code,
            403,
        )
        payload["resource_pool"] = self.pool_a.id
        payload["inventory_number"] = "DigiLab-002"
        payload["qr_code_id"] = "QR-DigiLab-002"
        self.assertEqual(
            self.client.post("/api/manage/inventory/", payload, format="json").status_code,
            201,
        )

    def test_lender_reads_only_managed_pools(self):
        self.client.force_login(self.lender)
        res = self.client.get("/api/manage/pools/")
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["id"], self.pool_a.id)

    def test_lender_can_edit_shared_catalog_product(self):
        self.client.force_login(self.lender)
        res = self.client.patch(
            f"/api/manage/products/{self.product.id}/",
            {"title": "Camera Pro"},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["title"], "Camera Pro")

    def test_lender_defects_overview_scoped_to_pools(self):
        ResourceDefect.objects.create(resource=self.res_a, note="lens")
        ResourceDefect.objects.create(resource=self.res_b, note="mic")
        self.client.force_login(self.lender)
        ids = {r["id"] for r in self.client.get("/api/manage/inventory/defects/").data["resources"]}
        self.assertEqual(ids, {self.res_a.id})
        self.client.force_login(self.admin)
        ids = {r["id"] for r in self.client.get("/api/manage/inventory/defects/").data["resources"]}
        self.assertEqual(ids, {self.res_a.id, self.res_b.id})


class SearchApiTests(APITestCase):
    """Shop search by product name (categories/sections: CategoryShopApiTests)."""

    def setUp(self):
        self.pt = ProductType.objects.create(name="Video Cameras")
        self.product = Product.objects.create(product_type=self.pt, title="Sony Alpha 7")
        self.section = Section.objects.create(title="Recording Technology")
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        open_pool(pool)
        Resource.objects.create(
            product=self.product, resource_pool=pool,
            inventory_number="D-1", qr_code_id="QR-D-1",
        )

    def test_product_name_returns_product_only(self):
        res = self.client.get("/api/search/", {"q": "Sony"})
        self.assertEqual([p["title"] for p in res.data["products"]], ["Sony Alpha 7"])
        self.assertEqual(res.data["categories"], [])
        self.assertEqual(res.data["sections"], [])
        # Product types are no longer matched (#78).
        self.assertNotIn("product_types", self.client.get("/api/search/", {"q": "Video"}).data)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ProductImagesApiTests(APITestCase):
    """Multi-image product gallery: upload/append, cover, delete, reorder."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        pool = ResourcePool.objects.create(name="P", pool_id="P")
        make_lender(self.lender, pool)
        self.borrower = User.objects.create_user(username="bob")
        pt = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=pt, title="Cam")

    def _png(self, name="pic.png"):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (8, 8), (10, 120, 200)).save(buf, format="PNG")
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")

    def _upload(self, name="pic.png"):
        return self.client.post(
            f"/api/manage/products/{self.product.id}/images/",
            {"image": self._png(name)},
            format="multipart",
        )

    def _manage(self):
        return self.client.get(f"/api/manage/products/{self.product.id}/").data

    def test_borrower_cannot_upload(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self._upload().status_code, 403)

    def test_lender_uploads_append_and_set_cover(self):
        self.client.force_login(self.lender)
        a = self._upload("a.png")
        b = self._upload("b.png")
        self.assertEqual(a.status_code, 201)
        self.assertEqual(a.data["position"], 0)
        self.assertEqual(b.data["position"], 1)
        data = self._manage()
        self.assertEqual(len(data["images"]), 2)
        self.assertEqual(data["image"], data["images"][0]["image"])  # cover = first

    def test_delete_image_updates_cover(self):
        self.client.force_login(self.lender)
        a = self._upload("a.png")
        b = self._upload("b.png")
        res = self.client.delete(
            f"/api/manage/products/{self.product.id}/images/{a.data['id']}/"
        )
        self.assertEqual(res.status_code, 204)
        data = self._manage()
        self.assertEqual([i["id"] for i in data["images"]], [b.data["id"]])
        self.assertEqual(data["image"], b.data["image"])

    def test_reorder_changes_cover(self):
        self.client.force_login(self.lender)
        a = self._upload("a.png")
        b = self._upload("b.png")
        res = self.client.post(
            f"/api/manage/products/{self.product.id}/images/reorder/",
            {"order": [b.data["id"], a.data["id"]]},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        data = self._manage()
        self.assertEqual([i["id"] for i in data["images"]], [b.data["id"], a.data["id"]])
        self.assertEqual(data["image"], b.data["image"])

    def test_reorder_rejects_incomplete_list(self):
        self.client.force_login(self.lender)
        a = self._upload("a.png")
        self._upload("b.png")
        res = self.client.post(
            f"/api/manage/products/{self.product.id}/images/reorder/",
            {"order": [a.data["id"]]},
            format="json",
        )
        self.assertEqual(res.status_code, 400)


class ShopPoolsApiTests(APITestCase):
    """Borrower browse-by-pool: /api/pools/ (eligible) and /api/products/?pool=."""

    def setUp(self):
        from accounts.models import AccessGroup

        pt = ProductType.objects.create(name="Camera")
        self.open_pool = ResourcePool.objects.create(name="Open", pool_id="OPEN")
        open_pool(self.open_pool)
        self.locked_pool = ResourcePool.objects.create(name="Locked", pool_id="LOCK")
        group = AccessGroup.objects.create(name="Music")
        group.pools.add(self.locked_pool)

        self.open_product = Product.objects.create(product_type=pt, title="Open Cam")
        Resource.objects.create(
            product=self.open_product, resource_pool=self.open_pool,
            inventory_number="O-1", qr_code_id="QR-O-1",
        )
        self.locked_product = Product.objects.create(product_type=pt, title="Locked Cam")
        Resource.objects.create(
            product=self.locked_product, resource_pool=self.locked_pool,
            inventory_number="L-1", qr_code_id="QR-L-1",
        )

    def test_anonymous_sees_only_open_pool(self):
        names = [p["name"] for p in self.client.get("/api/pools/").json()]
        self.assertEqual(names, ["Open"])

    def test_member_sees_restricted_pool(self):
        member = User.objects.create_user(username="m")
        from accounts.models import AccessGroup

        AccessGroup.objects.get(name="Music").members.add(member)
        self.client.force_login(member)
        names = {p["name"] for p in self.client.get("/api/pools/").json()}
        self.assertEqual(names, {"Open", "Locked"})

    def test_restricted_pools_listed_apart_for_admins_only(self):
        """Personal and group-restricted pools: hidden from anonymous
        visitors and strangers; admins get them flagged ``admin_only``; their
        lenders and members see them as their own pools."""
        from accounts.testing import make_lender

        personal = ResourcePool.objects.create(
            name="Lehrstuhl", pool_id="CHAIR", is_personal=True
        )
        owner = User.objects.create_user(username="owner")
        make_lender(owner, personal)
        admin = User.objects.create_user(username="admin", is_staff=True)
        stranger = User.objects.create_user(username="stranger")

        def cards(user=None):
            self.client.logout()
            if user is not None:
                self.client.force_login(user)
            return {p["name"]: p for p in self.client.get("/api/pools/").json()}

        self.assertNotIn("Lehrstuhl", cards())
        self.assertNotIn("Lehrstuhl", cards(stranger))
        admin_cards = cards(admin)
        self.assertTrue(admin_cards["Lehrstuhl"]["admin_only"])
        self.assertFalse(admin_cards["Open"]["admin_only"])
        # Group-restricted, admin not a member: apart as well.
        self.assertTrue(admin_cards["Locked"]["admin_only"])
        from accounts.models import AccessGroup

        AccessGroup.objects.get(name="Music").members.add(admin)
        self.assertFalse(cards(User.objects.get(pk=admin.pk))["Locked"]["admin_only"])
        self.assertFalse(cards(owner)["Lehrstuhl"]["admin_only"])
        # An admin who is also its lender sees it as their own.
        make_lender(admin, personal)
        self.assertFalse(cards(User.objects.get(pk=admin.pk))["Lehrstuhl"]["admin_only"])

    def test_products_filtered_by_pool(self):
        res = self.client.get("/api/products/", {"pool": self.open_pool.id})
        titles = [p["title"] for p in res.json()["results"]]
        self.assertEqual(titles, ["Open Cam"])

    def test_blocked_only_pool_product_hidden(self):
        # An open pool whose product has only a blocked unit stays out of the shop.
        pool = ResourcePool.objects.create(name="Empty", pool_id="EMP")
        open_pool(pool)
        pt = ProductType.objects.create(name="Beamer")
        prod = Product.objects.create(product_type=pt, title="Dead Cam")
        Resource.objects.create(
            product=prod, resource_pool=pool, status=Resource.Status.BLOCKED,
            inventory_number="E-1", qr_code_id="QR-E-1",
        )
        res = self.client.get("/api/products/", {"pool": pool.id})
        self.assertEqual(res.json()["results"], [])


class ShopPoolProductsGroupedApiTests(APITestCase):
    """/api/pools/<id>/products-grouped/ access (grouping: CategoryShopApiTests)."""

    def test_hidden_pool_404s(self):
        from accounts.models import AccessGroup

        locked_pool = ResourcePool.objects.create(name="Locked", pool_id="LOCK")
        group = AccessGroup.objects.create(name="Music")
        group.pools.add(locked_pool)
        res = self.client.get(f"/api/pools/{locked_pool.id}/products-grouped/")
        self.assertEqual(res.status_code, 404)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class BrandingApiTests(APITestCase):
    """Admin uploads the shop logo (image or SVG); /api/branding/ serves it."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="bob")

    def _png(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (8, 8), (1, 2, 3)).save(buf, format="PNG")
        return SimpleUploadedFile("logo.png", buf.getvalue(), content_type="image/png")

    def _post(self, upload):
        return self.client.post(
            "/api/manage/welcome-setting/logo/", {"logo": upload}, format="multipart"
        )

    def test_branding_empty_by_default(self):
        self.assertIsNone(self.client.get("/api/branding/").json()["logo"])

    def test_admin_uploads_png_and_branding_serves_it(self):
        self.client.force_login(self.admin)
        res = self._post(self._png())
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["logo"])
        self.client.logout()
        self.assertTrue(self.client.get("/api/branding/").json()["logo"])

    def test_svg_accepted(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        svg = SimpleUploadedFile(
            "logo.svg",
            b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            content_type="image/svg+xml",
        )
        res = self._post(svg)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["logo"].endswith(".svg"))

    def test_non_image_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        bad = SimpleUploadedFile("x.txt", b"hi", content_type="text/plain")
        self.assertEqual(self._post(bad).status_code, 400)

    def test_requires_admin(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self._post(self._png()).status_code, 403)

    def test_delete_clears_logo(self):
        self.client.force_login(self.admin)
        self._post(self._png())
        res = self.client.delete("/api/manage/welcome-setting/logo/")
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["logo"])


class EffectiveMaxDurationTests(APITestCase):
    """Product detail exposes the max lending duration with pool inheritance (#21)."""

    def setUp(self):
        self.pt = ProductType.objects.create(name="Camera", attribute_schema=[])
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        open_pool(self.pool)

    def _product(self, **kwargs):
        product = Product.objects.create(product_type=self.pt, title="Cam", **kwargs)
        Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number=f"D-{product.pk}",
            qr_code_id=f"QR-{product.pk}",
        )
        return product

    def _emax(self, product):
        res = self.client.get(f"/api/products/{product.id}/")
        self.assertEqual(res.status_code, 200)
        return res.data["effective_max_duration"]

    def test_product_override_wins(self):
        self.pool.default_max_days = 14
        self.pool.save()
        product = self._product(lending_type="days", max_duration=5)
        self.assertEqual(self._emax(product), 5)

    def test_inherits_pool_default_when_product_has_none(self):
        self.pool.default_max_days = 14
        self.pool.save()
        product = self._product(lending_type="days", max_duration=None)
        self.assertEqual(self._emax(product), 14)

    def test_hourly_inherits_hour_default_not_day_default(self):
        self.pool.default_max_days = 14
        self.pool.default_max_hours = 8
        self.pool.save()
        product = self._product(lending_type="hours", max_duration=None)
        self.assertEqual(self._emax(product), 8)

    def test_none_when_no_limit_anywhere(self):
        product = self._product(lending_type="days", max_duration=None)
        self.assertIsNone(self._emax(product))


class PageApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")
        # Start from a clean slate (the seed migration creates imprint/privacy).
        Page.objects.all().delete()
        self.published = Page.objects.create(
            slug="imprint", title="Impressum", body="# Impressum", footer_order=10
        )
        self.draft = Page.objects.create(
            slug="privacy",
            title="Datenschutz",
            body="draft",
            is_published=False,
            footer_order=20,
        )
        self.hidden = Page.objects.create(
            slug="internal", title="Internal", body="x", show_in_footer=False
        )

    def test_footer_lists_only_published_footer_pages(self):
        # Public, no auth required.
        res = self.client.get("/api/pages/")
        self.assertEqual(res.status_code, 200)
        slugs = [p["slug"] for p in res.data]
        self.assertEqual(slugs, ["imprint"])  # ordered by footer_order

    def test_public_detail_returns_published_page(self):
        res = self.client.get("/api/pages/imprint/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["body"], "# Impressum")

    def test_public_detail_hides_unpublished(self):
        self.assertEqual(self.client.get("/api/pages/privacy/").status_code, 404)

    def test_admin_reads_unpublished_detail(self):
        self.client.force_login(self.admin)
        res = self.client.get("/api/pages/privacy/")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.data["is_published"])

    def test_normal_user_cannot_read_unpublished_detail(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/pages/privacy/").status_code, 404)

    def test_borrower_cannot_manage(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/pages/").status_code, 403)

    def test_admin_crud(self):
        self.client.force_login(self.admin)
        # Admin sees drafts too (paginated response).
        listing = self.client.get("/api/manage/pages/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 3)

        created = self.client.post(
            "/api/manage/pages/",
            {"slug": "faq", "title": "FAQ", "body": "## FAQ"},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        page_id = created.data["id"]

        patched = self.client.patch(
            f"/api/manage/pages/{page_id}/",
            {"is_published": False},
            format="json",
        )
        self.assertEqual(patched.status_code, 200)
        self.assertFalse(patched.data["is_published"])

        self.assertEqual(
            self.client.delete(f"/api/manage/pages/{page_id}/").status_code, 204
        )

    def test_new_page_appends_at_end(self):
        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/manage/pages/",
            {"slug": "faq", "title": "FAQ", "body": "## FAQ"},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        # Highest existing footer_order is 20 (privacy) → new page gets 21.
        self.assertEqual(Page.objects.get(slug="faq").footer_order, 21)

    def test_reorder_rewrites_footer_order_and_footer_listing(self):
        self.client.force_login(self.admin)
        # Put the (published, footer) pages in a deliberate order.
        self.draft.is_published = True
        self.draft.save(update_fields=["is_published"])
        order = [self.draft.id, self.hidden.id, self.published.id]
        res = self.client.post(
            "/api/manage/pages/reorder/", {"order": order}, format="json"
        )
        self.assertEqual(res.status_code, 200)
        self.published.refresh_from_db()
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.footer_order, 0)
        self.assertEqual(self.published.footer_order, 2)
        # The public footer reflects the new order (privacy now before imprint).
        slugs = [p["slug"] for p in self.client.get("/api/pages/").data]
        self.assertEqual(slugs, ["privacy", "imprint"])

    def test_reorder_rejects_incomplete_id_list(self):
        self.client.force_login(self.admin)
        res = self.client.post(
            "/api/manage/pages/reorder/",
            {"order": [self.published.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 400)

    def test_reorder_requires_admin(self):
        self.client.force_login(self.borrower)
        res = self.client.post(
            "/api/manage/pages/reorder/",
            {"order": [self.published.id, self.draft.id, self.hidden.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 403)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TransferTests(APITestCase):
    """Export → import round-trip of the catalog data set (catalog/transfer.py)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    @staticmethod
    def _png_bytes():
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
        return buffer.getvalue()

    def setUp(self):
        from django.core.files.base import ContentFile

        from catalog.models import ProductSet

        self.ptype = ProductType.objects.create(name="Camera")
        self.ptype.description_en = "Cameras"
        self.ptype.save()
        self.mic_type = ProductType.objects.create(name="Microphone")
        self.product = Product.objects.create(
            product_type=self.ptype, title="Alpha 7", lending_type="days",
            attributes={"mp": 24},
        )
        self.product.title_en = "Alpha 7"
        self.product.description_en = "A camera"
        self.product.save()
        self.p2 = Product.objects.create(product_type=self.ptype, title="GoPro")
        self.mic = Product.objects.create(product_type=self.mic_type, title="Rode NT")
        self.section = Section.objects.create(title="Recording")
        self.set = ProductSet.objects.create(name="Video Kit")
        self.set.products.set([self.product])
        # Shop navigation (#78): Cameras › Action, plus a second root "Audio".
        self.cameras = Category.objects.create(name="Cameras", position=1)
        self.cameras.name_en = "Cameras"
        self.cameras.description_en = "All cameras"
        self.cameras.image.save("cams.png", ContentFile(self._png_bytes()), save=False)
        self.cameras.save()
        self.action = Category.objects.create(name="Action", parent=self.cameras)
        self.audio = Category.objects.create(name="Audio", position=0)
        self.cameras.products.set([self.product, self.p2])
        self.action.products.set([self.p2])
        self.audio.products.set([self.mic])
        self.cameras.product_order = [self.p2.id, self.product.id]
        self.cameras.save()
        # A trashed category is not part of the export.
        Category.objects.create(name="Old", parent=None).soft_delete(None)
        self.section.categories.set([self.cameras, self.audio])
        self.section.category_order = [self.cameras.id, self.audio.id]
        self.section.save()
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        self.r1 = Resource.objects.create(
            product=self.product, resource_pool=self.pool,
            inventory_number="DL-1", qr_code_id="qr-dl-1", serial_number="SN1",
        )
        # A second pool/resource to prove pool-scoped export filters.
        self.pool2 = ResourcePool.objects.create(name="Studio", pool_id="studio")
        Resource.objects.create(
            product=self.p2, resource_pool=self.pool2,
            inventory_number="ST-1", qr_code_id="qr-st-1",
        )

    def _archive(self, edit):
        import io, json, zipfile
        from catalog.transfer import build_archive
        zin = zipfile.ZipFile(io.BytesIO(build_archive("full")))
        manifest = json.loads(zin.read("manifest.json"))
        edit(manifest)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = json.dumps(manifest) if item.filename == "manifest.json" else zin.read(item.filename)
                zout.writestr(item, data)
        return io.BytesIO(out.getvalue())

    def _row(self, manifest, number):
        return next(r for r in manifest["resources"] if r["inventory_number"] == number)

    def test_export_has_use_type_and_requires_handout(self):
        from catalog.transfer import build_archive

        self.product.use_type = "onsite"
        self.product.requires_handout = False
        self.product.save()
        manifest = self._manifest(build_archive("full"))
        row = next(p for p in manifest["products"] if p["title"] == "Alpha 7")
        self.assertEqual(row["use_type"], "onsite")
        self.assertIs(row["requires_handout"], False)

    def test_import_without_use_type_keys_keeps_defaults(self):
        from catalog.transfer import import_archive

        def edit(m):
            for row in m["products"]:
                row.pop("use_type", None)
                row.pop("requires_handout", None)
        import_archive(self._archive(edit))
        self.product.refresh_from_db()
        self.assertEqual(self.product.use_type, "loan")
        self.assertIs(self.product.requires_handout, True)

    def test_import_stores_use_type_and_requires_handout(self):
        from catalog.transfer import import_archive

        def edit(m):
            row = next(p for p in m["products"] if p["title"] == "Alpha 7")
            row.update(use_type="onsite", requires_handout=False)
        import_archive(self._archive(edit))
        self.product.refresh_from_db()
        self.assertEqual(self.product.use_type, "onsite")
        self.assertIs(self.product.requires_handout, False)

    def test_transfer_roundtrip_overdue_reminders(self):
        """#221: the per-product reminder setting travels with the archive;
        an older archive without it leaves new products on ``auto``."""
        from catalog.transfer import build_archive, import_archive

        self.product.overdue_reminders = "always"
        self.product.save()
        manifest = self._manifest(build_archive("full"))
        row = next(p for p in manifest["products"] if p["title"] == "Alpha 7")
        self.assertEqual(row["overdue_reminders"], "always")
        pool_row = next(
            p for p in manifest["resource_pools"] if p["pool_id"] == "digilab"
        )
        self.assertIs(pool_row["notify_on_overdue_return"], True)

        def to_never(m):
            next(p for p in m["products"] if p["title"] == "Alpha 7").update(
                overdue_reminders="never"
            )
        import_archive(self._archive(to_never))
        self.product.refresh_from_db()
        self.assertEqual(self.product.overdue_reminders, "never")

        def old_archive(m):
            for row in m["products"]:
                row.pop("overdue_reminders", None)
            m["products"].append({
                **next(p for p in m["products"] if p["title"] == "GoPro"),
                "title": "GoPro Old", "title_de": "GoPro Old",
                "title_en": "GoPro Old", "images": [],
            })
        import_archive(self._archive(old_archive))
        self.product.refresh_from_db()
        self.assertEqual(self.product.overdue_reminders, "never")  # kept
        self.assertEqual(
            Product.objects.get(title="GoPro Old").overdue_reminders, "auto"
        )

        def bogus(m):
            next(p for p in m["products"] if p["title"] == "Alpha 7").update(
                overdue_reminders="sometimes"
            )
        import_archive(self._archive(bogus))
        self.product.refresh_from_db()
        self.assertEqual(self.product.overdue_reminders, "never")

    def test_transfer_roundtrip_checkin(self):
        """Item check-in settings travel with the archive; they only apply to
        self-service hourly products, out-of-range minutes are ignored and an
        archive without the keys keeps the current values."""
        from catalog.transfer import build_archive, import_archive

        self.product.lending_type = "hours"
        self.product.use_type = "onsite"
        self.product.requires_handout = False
        self.product.checkin_required = True
        self.product.checkin_release_minutes = 45
        self.product.save()
        manifest = self._manifest(build_archive("full"))
        row = next(p for p in manifest["products"] if p["title"] == "Alpha 7")
        self.assertIs(row["checkin_required"], True)
        self.assertEqual(row["checkin_release_minutes"], 45)

        def change(m):
            next(p for p in m["products"] if p["title"] == "Alpha 7").update(
                checkin_required=False, checkin_release_minutes=60
            )
            # A loan product can't require a check-in, whatever the archive says.
            next(p for p in m["products"] if p["title"] == "GoPro").update(
                checkin_required=True, checkin_release_minutes=999
            )
        import_archive(self._archive(change))
        self.product.refresh_from_db()
        self.assertIs(self.product.checkin_required, False)
        self.assertEqual(self.product.checkin_release_minutes, 60)
        self.p2.refresh_from_db()
        self.assertIs(self.p2.checkin_required, False)
        self.assertEqual(self.p2.checkin_release_minutes, 30)

        def old_archive(m):
            for row in m["products"]:
                row.pop("checkin_required", None)
                row.pop("checkin_release_minutes", None)
        import_archive(self._archive(old_archive))
        self.product.refresh_from_db()
        self.assertEqual(self.product.checkin_release_minutes, 60)  # kept

    def test_import_new_pool_is_open_existing_untouched(self):
        from accounts.roles import all_users_group
        from catalog.transfer import import_archive

        def edit(m):
            row = dict(m["resource_pools"][0], pool_id="fresh")
            row.pop("access_groups", None)  # older archive: default access
            for key in list(row):
                if key == "name" or key.startswith("name_"):
                    row[key] = "Fresh"
            m["resource_pools"].append(row)
        import_archive(self._archive(edit))
        all_group = all_users_group()
        self.assertTrue(all_group.pools.filter(pool_id="fresh").exists())
        # Existing pools (here: carrying no group) are not opened by an import.
        self.assertFalse(all_group.pools.filter(pool_id="digilab").exists())
        self.assertFalse(all_group.pools.filter(pool_id="studio").exists())

    def test_import_blank_qr_keeps_existing_id(self):
        from catalog.transfer import import_archive
        import_archive(self._archive(lambda m: self._row(m, "DL-1").update(qr_code_id="")))
        self.assertEqual(Resource.objects.get(inventory_number="DL-1").qr_code_id, "qr-dl-1")

    def test_import_clashing_qr_keeps_existing_id(self):
        from catalog.transfer import import_archive
        import_archive(self._archive(lambda m: self._row(m, "DL-1").update(qr_code_id="qr-st-1")))
        self.assertEqual(Resource.objects.get(inventory_number="DL-1").qr_code_id, "qr-dl-1")
        self.assertEqual(Resource.objects.get(inventory_number="ST-1").qr_code_id, "qr-st-1")

    def test_import_new_unit_without_qr_gets_default(self):
        from catalog.transfer import import_archive
        def edit(m):
            row = dict(self._row(m, "DL-1"), inventory_number="DL 2", qr_code_id="")
            m["resources"].append(row)
        import_archive(self._archive(edit))
        self.assertEqual(Resource.objects.get(inventory_number="DL 2").qr_code_id, "QR-DL-2")

    def test_import_new_unit_with_free_qr_keeps_it(self):
        from catalog.transfer import import_archive
        def edit(m):
            m["resources"].append(dict(self._row(m, "DL-1"), inventory_number="DL-3", qr_code_id="label-77"))
        import_archive(self._archive(edit))
        self.assertEqual(Resource.objects.get(inventory_number="DL-3").qr_code_id, "label-77")

    def test_import_existing_unit_takes_new_free_qr(self):
        from catalog.transfer import import_archive
        import_archive(self._archive(lambda m: self._row(m, "DL-1").update(qr_code_id="qr-new-1")))
        self.assertEqual(Resource.objects.get(inventory_number="DL-1").qr_code_id, "qr-new-1")

    def test_import_integer_qr_code_id_converted_to_string(self):
        from catalog.transfer import import_archive
        import_archive(self._archive(lambda m: self._row(m, "DL-1").update(qr_code_id=1234)))
        self.assertEqual(Resource.objects.get(inventory_number="DL-1").qr_code_id, "1234")

    def _manifest(self, archive):
        import json
        import zipfile

        return json.loads(zipfile.ZipFile(io.BytesIO(archive)).read("manifest.json"))

    def test_export_manifest_has_categories_by_path(self):
        import json
        import zipfile
        from catalog.transfer import build_archive

        zf = zipfile.ZipFile(io.BytesIO(build_archive("full")))
        manifest = json.loads(zf.read("manifest.json"))
        # Parents first; natural key = names from the root; trashed left out.
        self.assertEqual(
            [c["path"] for c in manifest["categories"]],
            [["Audio"], ["Cameras"], ["Cameras", "Action"]],
        )
        cams = manifest["categories"][1]
        self.assertEqual(cams["position"], 1)
        self.assertEqual(cams["product_order"], ["GoPro", "Alpha 7"])
        self.assertEqual(cams["description_en"], "All cameras")
        self.assertTrue(cams["image"].startswith("media/categories/"))
        self.assertEqual(zf.read(cams["image"]), self._png_bytes())
        gopro = next(p for p in manifest["products"] if p["title"] == "GoPro")
        self.assertEqual(gopro["categories"], [["Cameras"], ["Cameras", "Action"]])
        section = next(s for s in manifest["sections"] if s["title"] == "Recording")
        self.assertEqual(sorted(section["categories"]), ["Audio", "Cameras"])
        self.assertEqual(section["category_order"], ["Cameras", "Audio"])
        # Product types are attribute templates only (no navigation fields).
        self.assertNotIn("product_types", section)
        camera = next(t for t in manifest["product_types"] if t["name"] == "Camera")
        for key in ("position", "product_order", "image"):
            self.assertNotIn(key, camera)

    def _wipe(self):
        from catalog.models import ProductSet

        Resource.all_objects.all().delete()
        Section.all_objects.all().delete()
        ProductSet.all_objects.all().delete()
        Product.all_objects.all().delete()
        for category in Category.children_first(Category.all_objects.all()):
            category.delete()
        ProductType.all_objects.all().delete()
        ResourcePool.all_objects.all().delete()

    def test_full_roundtrip_recreates_data(self):
        import io
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        self._wipe()

        summary = import_archive(io.BytesIO(archive))
        self.assertGreaterEqual(summary["created"].get("products", 0), 2)
        self.assertEqual(summary["created"]["categories"], 3)
        self.assertEqual(summary["converted"], {})

        product = Product.objects.get(title="Alpha 7")
        gopro = Product.objects.get(title="GoPro")
        self.assertEqual(product.title_en, "Alpha 7")
        self.assertEqual(product.attributes, {"mp": 24})
        self.assertEqual(product.product_type.name, "Camera")

        cameras = Category.objects.get(name="Cameras")
        audio = Category.objects.get(name="Audio")
        action = Category.objects.get(name="Action")
        self.assertIsNone(cameras.parent)
        self.assertEqual(action.parent, cameras)
        self.assertEqual((cameras.position, audio.position), (1, 0))
        self.assertEqual(cameras.description_en, "All cameras")
        # product_order is remapped to the new ids, in the saved order.
        self.assertEqual(cameras.product_order, [gopro.id, product.id])
        self.assertEqual(set(cameras.products.all()), {product, gopro})
        self.assertEqual(list(action.products.all()), [gopro])
        self.assertTrue(cameras.image.name.startswith("categories/"))
        with cameras.image.open("rb") as fh:
            self.assertEqual(fh.read(), self._png_bytes())
        self.assertFalse(Category.all_objects.filter(name="Old").exists())
        section = Section.objects.get(title="Recording")
        self.assertEqual(set(section.categories.all()), {cameras, audio})
        self.assertEqual(section.category_order, [cameras.id, audio.id])

        resource = Resource.objects.get(inventory_number="DL-1")
        self.assertEqual(resource.resource_pool.pool_id, "digilab")
        self.assertEqual(resource.product.title, "Alpha 7")
        self.assertEqual(resource.serial_number, "SN1")

    def _kit_with_items(self):
        """The set gets a pool, quantities, an order, a two-image gallery,
        categories (one nested) and rich text."""
        from django.core.files.base import ContentFile

        from catalog.models import ProductSetImage, ProductSetItem

        Resource.objects.create(
            product=self.p2, resource_pool=self.pool,
            inventory_number="DL-2", qr_code_id="qr-dl-2",
        )
        self.set.resource_pool = self.pool
        self.set.description_de = "<p>Für <strong>Drehs</strong></p>"
        self.set.save()
        for position, name in enumerate(("kit.png", "kit2.png")):
            image = ProductSetImage(product_set=self.set, position=position)
            image.image.save(name, ContentFile(self._png_bytes()), save=False)
            image.save()
        self.set.categories.set([self.action, self.audio])
        ProductSetItem.objects.filter(product_set=self.set).delete()
        ProductSetItem.objects.create(
            product_set=self.set, product=self.p2, quantity=1, position=0
        )
        ProductSetItem.objects.create(
            product_set=self.set, product=self.product, quantity=2, position=1
        )

    def test_set_roundtrip_keeps_items_image_and_rich_text(self):
        from catalog.models import ProductSet
        from catalog.transfer import build_archive, import_archive

        self._kit_with_items()
        archive = build_archive("full")
        self._wipe()
        import_archive(io.BytesIO(archive))

        kit = ProductSet.objects.get(name="Video Kit")
        self.assertEqual(kit.resource_pool.pool_id, "digilab")
        self.assertEqual(
            [(i.product.title, i.quantity, i.position) for i in kit.items.all()],
            [("GoPro", 1, 0), ("Alpha 7", 2, 1)],
        )
        self.assertEqual(kit.description_de, "<p>Für <strong>Drehs</strong></p>")
        images = list(kit.images.all())
        self.assertEqual([i.position for i in images], [0, 1])
        for image in images:
            self.assertTrue(image.image.name.startswith("sets/"))
            with image.image.open("rb") as fh:
                self.assertEqual(fh.read(), self._png_bytes())
        self.assertEqual(
            sorted(c.name for c in kit.categories.all()), ["Action", "Audio"]
        )
        action = kit.categories.get(name="Action")
        self.assertEqual(action.parent.name, "Cameras")
        # A re-import doesn't duplicate gallery images.
        import_archive(io.BytesIO(archive))
        self.assertEqual(kit.images.count(), 2)

    def test_set_archive_with_single_image_imports_it_as_cover(self):
        """Archives from before the set gallery carry one ``image``."""
        from catalog.models import ProductSet
        from catalog.transfer import import_archive

        self._kit_with_items()

        def edit(manifest):
            row = next(s for s in manifest["product_sets"] if s["name"] == "Video Kit")
            row["image"] = row.pop("images")[1]["file"]
            row.pop("categories")

        archive = self._archive(edit)
        self._wipe()
        import_archive(archive)
        kit = ProductSet.objects.get(name="Video Kit")
        images = list(kit.images.all())
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].position, 0)
        self.assertTrue(images[0].image.name.startswith("sets/"))
        self.assertEqual(list(kit.categories.all()), [])

    def test_older_set_archive_imports_quantity_one_in_list_order(self):
        from catalog.models import ProductSet
        from catalog.transfer import import_archive

        def edit(manifest):
            row = next(s for s in manifest["product_sets"] if s["name"] == "Video Kit")
            row.pop("items", None)
            row.pop("image", None)
            row.pop("images", None)
            row.pop("categories", None)
            row["products"] = ["GoPro", "Alpha 7"]
            row["description_de"] = "Zeile 1\nZeile 2"

        archive = self._archive(edit)
        self._wipe()
        import_archive(archive)
        kit = ProductSet.objects.get(name="Video Kit")
        self.assertEqual(
            [(i.product.title, i.quantity) for i in kit.items.all()],
            [("GoPro", 1), ("Alpha 7", 1)],
        )
        self.assertEqual(kit.description_de, "<p>Zeile 1<br>Zeile 2</p>")

    def test_reimport_updates_categories_in_place(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        # The bare ``name`` column is the natural key.
        Category.objects.rewrite(False).filter(pk=self.action.pk).update(
            name="Changed", name_de="Changed", name_en="Changed"
        )
        Section.objects.get(pk=self.section.pk).categories.clear()

        summary = import_archive(io.BytesIO(archive))

        self.assertEqual(summary["updated"]["categories"], 2)
        self.assertEqual(summary["created"], {"categories": 1})  # "Action" again
        self.assertEqual(Category.objects.filter(name="Cameras").count(), 1)
        self.assertEqual(
            set(self.section.categories.all()), {self.cameras, self.audio}
        )

    def test_import_restores_trashed_category_chain(self):
        from catalog.transfer import import_archive, build_archive

        archive = build_archive("full")
        self.action.soft_delete(None)
        self.cameras.soft_delete(None)

        import_archive(io.BytesIO(archive))

        self.assertEqual(Category.objects.get(name="Cameras").pk, self.cameras.pk)
        self.assertEqual(Category.objects.get(name="Action").pk, self.action.pk)
        self.assertEqual(Category.all_objects.filter(name="Action").count(), 1)

    def test_import_rejects_duplicate_category_paths(self):
        from catalog.transfer import ImportError_, import_archive

        def edit(m):
            m["categories"].append(dict(m["categories"][2]))
        with self.assertRaisesMessage(ImportError_, "Cameras › Action"):
            import_archive(self._archive(edit))

    def test_import_rejects_category_without_parent_row(self):
        from catalog.transfer import ImportError_, import_archive

        def edit(m):
            m["categories"].append({"path": ["Lights", "LED"]})
        with self.assertRaisesMessage(ImportError_, "Lights › LED"):
            import_archive(self._archive(edit))

    def test_import_rejects_malformed_category_path(self):
        from catalog.transfer import ImportError_, import_archive

        for bad in ([], [""], "Cameras", None, [1]):
            with self.subTest(path=bad):
                with self.assertRaises(ImportError_):
                    import_archive(self._archive(
                        lambda m: m["categories"].append({"path": bad})
                    ))

    def test_import_rejects_too_long_category_name(self):
        from catalog.transfer import ImportError_, import_archive

        with self.assertRaisesMessage(ImportError_, "255"):
            import_archive(self._archive(
                lambda m: m["categories"].append({"path": ["x" * 256]})
            ))

    def test_import_view_turns_malformed_archive_into_400(self):
        admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin)

        def edit(m):
            del m["products"][0]["title"]  # KeyError deep in the import
        for archive in (
            self._archive(edit),
            self._archive(lambda m: m["categories"].append({"path": ["x" * 256]})),
        ):
            archive.name = "a.zip"
            res = self.client.post("/api/manage/import/", {"file": archive})
            self.assertEqual(res.status_code, 400, res.content)
            self.assertIn("detail", res.json())

    def test_import_db_error_becomes_import_error(self):
        from django.db import IntegrityError

        from catalog import transfer

        with patch.object(transfer, "_import_categories", side_effect=IntegrityError("dup")):
            with self.assertRaises(transfer.ImportError_):
                transfer.import_archive(self._archive(lambda m: None))

    def test_pool_import_keeps_existing_category_texts_and_assignments(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("pool", pool=self.pool)
        Category.objects.filter(pk=self.cameras.pk).update(
            name_en="Local EN", description_en="Local text"
        )
        local = Category.objects.create(name="Local")
        self.product.categories.add(local)

        import_archive(io.BytesIO(archive))

        cams = Category.objects.get(pk=self.cameras.pk)
        self.assertEqual((cams.name_en, cams.description_en), ("Local EN", "Local text"))
        self.assertEqual(
            set(self.product.categories.all()), {self.cameras, local}
        )

    def test_full_import_replaces_product_categories(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        local = Category.objects.create(name="Local")
        self.product.categories.add(local)
        import_archive(io.BytesIO(archive))
        self.assertEqual(list(self.product.categories.all()), [self.cameras])

    def test_section_keeps_only_top_level_categories(self):
        # A hand-edited section naming a subcategory (or an unknown name)
        # only gets the top-level ones.
        from catalog.transfer import import_archive

        def edit(m):
            sec = next(s for s in m["sections"] if s["title"] == "Recording")
            sec["categories"] = ["Action", "Cameras", "Nope"]
            sec["category_order"] = ["Action", "Cameras", "Nope"]
        import_archive(self._archive(edit))
        self.section.refresh_from_db()
        self.assertEqual(list(self.section.categories.all()), [self.cameras])
        self.assertEqual(self.section.category_order, [self.cameras.id])

    def test_import_is_idempotent(self):
        import io
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        summary = import_archive(io.BytesIO(archive))
        # Nothing was deleted, so a re-import only updates — never duplicates.
        self.assertEqual(summary["created"], {})
        self.assertEqual(Product.objects.filter(title="Alpha 7").count(), 1)
        self.assertEqual(Resource.objects.count(), 2)

    def test_pool_scope_includes_only_that_pool(self):
        from catalog.transfer import build_archive

        manifest = self._manifest(build_archive("pool", pool=self.pool))
        self.assertEqual([r["inventory_number"] for r in manifest["resources"]], ["DL-1"])
        self.assertEqual([p["title"] for p in manifest["products"]], ["Alpha 7"])
        self.assertEqual([p["pool_id"] for p in manifest["resource_pools"]], ["digilab"])
        # Pool scope carries no sections (system-wide structure), only the
        # needed product type and the product's categories.
        self.assertEqual(manifest["sections"], [])
        self.assertEqual([t["name"] for t in manifest["product_types"]], ["Camera"])
        self.assertEqual([c["path"] for c in manifest["categories"]], [["Cameras"]])
        self.assertNotIn("position", manifest["categories"][0])
        self.assertNotIn("product_order", manifest["categories"][0])

    def test_pool_scope_includes_category_ancestors(self):
        from catalog.transfer import build_archive

        Resource.objects.create(
            product=self.mic, resource_pool=self.pool2, inventory_number="ST-2",
        )
        sub = Category.objects.create(name="Mics", parent=self.audio)
        self.mic.categories.set([sub])
        manifest = self._manifest(build_archive("pool", pool=self.pool2))
        self.assertEqual(
            [c["path"] for c in manifest["categories"]],
            [["Audio"], ["Audio", "Mics"], ["Cameras"], ["Cameras", "Action"]],
        )

    def test_pool_import_keeps_existing_category_structure(self):
        # A pool archive carries only the pool's products; importing it must
        # not move a category, truncate its product order or swap its image,
        # and it never touches sections.
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("pool", pool=self.pool)
        image_name = self.cameras.image.name
        self.cameras.position = 5
        self.cameras.save()
        self.section.categories.set([self.audio])

        import_archive(io.BytesIO(archive))

        self.cameras.refresh_from_db()
        self.assertEqual(self.cameras.position, 5)
        self.assertEqual(self.cameras.product_order, [self.p2.id, self.product.id])
        self.assertEqual(self.cameras.image.name, image_name)
        self.assertEqual(list(self.section.categories.all()), [self.audio])

    def test_pool_import_fills_new_category_after_siblings(self):
        from catalog.transfer import build_archive, import_archive

        Resource.objects.create(
            product=self.p2, resource_pool=self.pool, inventory_number="DL-9",
        )
        archive = build_archive("pool", pool=self.pool)
        Resource.objects.all().delete()
        Product.objects.all().delete()
        self.action.delete()
        self.cameras.delete()
        Category.objects.create(name="Lights", position=7)

        import_archive(io.BytesIO(archive))

        cameras = Category.objects.get(name="Cameras")
        action = Category.objects.get(name="Action")
        self.assertTrue(cameras.image)
        self.assertEqual(cameras.position, 8)  # after Lights (7), not 0
        self.assertEqual(action.parent, cameras)
        self.assertEqual(action.position, 0)
        self.assertEqual(cameras.product_order, [])
        self.assertEqual(
            set(cameras.products.values_list("title", flat=True)), {"Alpha 7", "GoPro"}
        )

    def test_dry_run_changes_nothing(self):
        import io
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        Resource.objects.all().delete()
        summary = import_archive(io.BytesIO(archive), dry_run=True)
        self.assertTrue(summary.get("dry_run"))
        # Rolled back: the deleted resources were not recreated.
        self.assertEqual(Resource.objects.count(), 0)

    def test_dry_run_creates_no_categories(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        self._wipe()
        summary = import_archive(io.BytesIO(archive), dry_run=True)
        self.assertEqual(summary["created"]["categories"], 3)
        self.assertFalse(Category.all_objects.exists())

    def test_import_restores_trashed_natural_key_match(self):
        # I2: an import whose live item's natural key matches a currently
        # TRASHED row must update+restore that row instead of trying (and
        # failing) to INSERT a duplicate and aborting the whole import.
        import io

        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")  # snapshot while "Recording" is alive.
        self.section.soft_delete(None)
        self.assertIsNone(Section.objects.filter(title="Recording").first())
        self.assertTrue(Section.all_objects.get(pk=self.section.pk).is_trashed)

        summary = import_archive(io.BytesIO(archive))

        self.assertNotIn("dry_run", summary)
        section = Section.objects.get(title="Recording")
        self.assertEqual(section.pk, self.section.pk)  # same row, restored
        self.assertFalse(section.is_trashed)
        self.assertIsNone(section.deleted_at)
        # Not duplicated.
        self.assertEqual(Section.all_objects.filter(title="Recording").count(), 1)
        self.assertEqual(summary["updated"].get("sections", 0), 1)

    def test_import_restores_trashed_product_and_resource(self):
        # Same guarantee for Product (title) and Resource (inventory_number),
        # both listed in I1/I2 as affected soft-delete models.
        import io

        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        self.product.soft_delete(None)
        self.r1.soft_delete(None)
        self.assertTrue(Product.all_objects.get(pk=self.product.pk).is_trashed)
        self.assertTrue(Resource.all_objects.get(pk=self.r1.pk).is_trashed)

        summary = import_archive(io.BytesIO(archive))

        product = Product.objects.get(title="Alpha 7")
        self.assertEqual(product.pk, self.product.pk)
        self.assertFalse(product.is_trashed)
        resource = Resource.objects.get(inventory_number="DL-1")
        self.assertEqual(resource.pk, self.r1.pk)
        self.assertFalse(resource.is_trashed)
        # p2/second resource were never trashed, so they also count as
        # "updated" (plain re-import) — just confirm nothing was miscounted
        # as a fresh "created" row (which would mean a duplicate was made).
        self.assertNotIn("products", summary["created"])
        self.assertNotIn("resources", summary["created"])


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TransferPoolGroupTests(TestCase):
    """Pool visibility groups in the full-system archive (by group key)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        from accounts import roles

        self.all_group = roles.all_users_group()
        self.pool = ResourcePool.objects.create(name="Lab", pool_id="lab")

    def _archive(self, edit=None):
        from catalog.transfer import build_archive

        zin = zipfile.ZipFile(io.BytesIO(build_archive("full")))
        manifest = json.loads(zin.read("manifest.json"))
        if edit:
            edit(manifest)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = (json.dumps(manifest) if item.filename == "manifest.json"
                        else zin.read(item.filename))
                zout.writestr(item, data)
        return io.BytesIO(out.getvalue())

    def _as_new_pool(self, groups):
        """Archive whose pool row is a pool that doesn't exist yet."""
        def edit(manifest):
            row = next(r for r in manifest["resource_pools"] if r["pool_id"] == "lab")
            row["pool_id"] = "fresh"
            row["name"] = "Fresh"
            row.pop("name_de", None)
            row.pop("name_en", None)
            if groups is None:
                row.pop("access_groups", None)
            else:
                row["access_groups"] = groups
        return self._archive(edit)

    def _group_names(self, pool_id):
        return set(ResourcePool.objects.get(pool_id=pool_id)
                   .access_groups.values_list("name", flat=True))

    def test_export_lists_groups_without_course_groups(self):
        from catalog.transfer import build_archive
        import zipfile

        team = AccessGroup.objects.create(name="Team")
        team.pools.add(self.pool)
        self.all_group.pools.add(self.pool)
        manifest = json.loads(
            zipfile.ZipFile(io.BytesIO(build_archive("full"))).read("manifest.json")
        )
        row = next(r for r in manifest["resource_pools"] if r["pool_id"] == "lab")
        self.assertEqual(
            {(k["kind"], k["name"]) for k in row["access_groups"]},
            {("plain", "Team"), ("all", self.all_group.name)},
        )

    def test_new_pool_gets_exactly_archive_groups(self):
        from catalog.transfer import import_archive

        summary = import_archive(
            self._as_new_pool([{"name": "Team", "kind": "plain"}])
        )
        self.assertEqual(self._group_names("fresh"), {"Team"})
        self.assertEqual(summary["access_groups_created"], ["Team"])
        self.assertNotIn("pools_with_extra_groups", summary)

    def test_new_pool_without_key_gets_all_users_default(self):
        from catalog.transfer import import_archive

        import_archive(self._as_new_pool(None))
        self.assertEqual(self._group_names("fresh"), {self.all_group.name})

    def test_new_pool_empty_list_has_no_group(self):
        from catalog.transfer import import_archive

        import_archive(self._as_new_pool([]))
        self.assertEqual(self._group_names("fresh"), set())

    def test_existing_pool_only_gains_groups(self):
        from catalog.transfer import import_archive

        self.all_group.pools.add(self.pool)
        extra = AccessGroup.objects.create(name="Extra")
        extra.pools.add(self.pool)
        archive = self._archive(lambda m: next(
            r for r in m["resource_pools"] if r["pool_id"] == "lab"
        ).update(access_groups=[{"name": "Team", "kind": "plain"}]))
        summary = import_archive(archive)
        self.assertEqual(
            self._group_names("lab"), {self.all_group.name, "Extra", "Team"}
        )
        self.assertEqual(summary["pools_with_extra_groups"], ["lab"])

    def test_existing_pool_same_groups_not_listed(self):
        from catalog.transfer import import_archive

        self.all_group.pools.add(self.pool)
        summary = import_archive(self._archive())
        self.assertNotIn("pools_with_extra_groups", summary)
        self.assertEqual(self._group_names("lab"), {self.all_group.name})

    def test_course_group_is_neither_exported_nor_counted_extra(self):
        from basicbar_lti.models import LtiPlatform
        from catalog.transfer import import_archive
        from lti.models import LtiCourseLink

        self.all_group.pools.add(self.pool)
        platform = LtiPlatform.objects.create(
            name="Moodle", issuer="https://moodle.example.org", client_id="c",
            auth_login_url="https://lms.example.org/auth",
            auth_token_url="https://lms.example.org/token",
        )
        LtiCourseLink.objects.create(platform=platform, context_id="c1", pool=self.pool)
        archive = self._archive()
        manifest = json.loads(zipfile.ZipFile(archive).read("manifest.json"))
        row = next(r for r in manifest["resource_pools"] if r["pool_id"] == "lab")
        self.assertEqual([k["kind"] for k in row["access_groups"]], ["all"])
        archive.seek(0)
        summary = import_archive(archive)
        self.assertNotIn("pools_with_extra_groups", summary)

    def test_round_trip_reimport_idempotent_for_groups(self):
        from catalog.transfer import import_archive

        AccessGroup.objects.create(name="Team").pools.add(self.pool)
        archive = self._archive()
        summary = import_archive(archive)
        self.assertNotIn("access_groups_created", summary)
        self.assertEqual(self._group_names("lab"), {"Team"})

    def test_dry_run_creates_no_group(self):
        from catalog.transfer import import_archive

        summary = import_archive(
            self._as_new_pool([{"name": "Ghost", "kind": "plain"}]), dry_run=True
        )
        self.assertEqual(summary["access_groups_created"], ["Ghost"])
        self.assertFalse(AccessGroup.objects.filter(name="Ghost").exists())
        self.assertFalse(ResourcePool.objects.filter(pool_id="fresh").exists())

    def test_pool_gated_by_later_pools_lender_group(self):
        """Pool "a" visible to pool "b"'s lenders: "b" sorts later in the archive."""
        from catalog.transfer import import_archive

        pool_a = ResourcePool.objects.create(name="A", pool_id="a")
        pool_b = ResourcePool.objects.create(name="B", pool_id="b")
        AccessGroup.objects.get(system_pool=pool_b).pools.add(pool_a)
        archive = self._archive()
        ResourcePool.objects.filter(pool_id__in=["a", "b"]).delete()
        AccessGroup.objects.filter(system_pool__isnull=False).exclude(
            system_pool=self.pool
        ).delete()
        import_archive(archive)
        pool_a = ResourcePool.objects.get(pool_id="a")
        self.assertEqual(
            [g.system_pool.pool_id for g in pool_a.access_groups.all()], ["b"]
        )

    def test_pool_archive_carries_no_groups(self):
        from catalog.transfer import build_archive

        AccessGroup.objects.create(name="Team").pools.add(self.pool)
        manifest = json.loads(zipfile.ZipFile(
            io.BytesIO(build_archive("pool", pool=self.pool))
        ).read("manifest.json"))
        for row in manifest["resource_pools"]:
            self.assertNotIn("access_groups", row)

    def test_existing_pool_never_opened_to_all(self):
        from catalog.transfer import import_archive

        archive = self._archive(lambda m: next(
            r for r in m["resource_pools"] if r["pool_id"] == "lab"
        ).update(access_groups=[
            {"name": self.all_group.name, "kind": "all"},
            {"name": "Team", "kind": "plain"},
        ]))
        summary = import_archive(archive)
        self.assertEqual(self._group_names("lab"), {"Team"})
        self.assertEqual(summary["pools_not_opened"], ["lab"])

    def test_new_pool_gets_all_group_from_archive(self):
        from catalog.transfer import import_archive

        summary = import_archive(self._as_new_pool(
            [{"name": self.all_group.name, "kind": "all"}]
        ))
        self.assertEqual(self._group_names("fresh"), {self.all_group.name})
        self.assertNotIn("pools_not_opened", summary)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TransferOldArchiveTests(TestCase):
    """Importing a pre-#20 archive (flat ``categories`` with ``title``, sections
    listing ``categories``): its categories become top-level categories (#78)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    @staticmethod
    def _png(color):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
        return buffer.getvalue()

    def _archive(self):
        import json
        import zipfile

        def ptype(name, de=""):
            return {"name": name, "attribute_schema": [], "name_de": name, "name_en": name,
                    "description_de": de, "description_en": ""}

        def product(title, type_name):
            return {"title": title, "product_type": type_name, "lending_type": "days",
                    "attributes": {}, "images": [], "title_de": title, "title_en": title}

        def category(title, position, products, order=(), image=None, de="", en=""):
            return {"title": title, "position": position, "products": list(products),
                    "product_order": list(order), "image": image,
                    "title_de": title, "title_en": title,
                    "description_de": de, "description_en": en}

        manifest = {
            "format": "ausleihbar-transfer", "version": 1, "scope": "full",
            "product_types": [
                ptype("Camera"), ptype("Microphone", de="Vorhanden"),
                ptype("Tripod"), ptype("Unused"),
            ],
            "products": [
                product("Alpha", "Camera"), product("GoPro", "Camera"),
                product("Rode", "Microphone"), product("Manfrotto", "Tripod"),
            ],
            "categories": [
                category("Cams", 1, ["Alpha", "GoPro"], order=["GoPro", "Alpha"],
                         image="media/categories/cams.png", de="Kameras", en="Cameras"),
                category("Audio & Stands", 0, ["Rode", "Manfrotto"],
                         image="media/categories/mixed.png", de="Gemischt"),
                category("Mics", 2, ["Rode"], de="Mikros", en="Microphones"),
                category("Orphan", 3, ["Manfrotto"]),
            ],
            "product_sets": [],
            "sections": [
                {"title": "Audio", "position": 1, "image": None, "categories": ["Mics"],
                 "category_order": [], "sets": [], "set_order": [],
                 "title_de": "Audio", "title_en": "Audio"},
                {"title": "Recording", "position": 0, "image": None,
                 "categories": ["Cams", "Audio & Stands"],
                 "category_order": ["Audio & Stands", "Cams"], "sets": [], "set_order": [],
                 "title_de": "Recording", "title_en": "Recording"},
            ],
            "resource_pools": [], "resources": [],
        }
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.writestr("media/categories/cams.png", self._png((1, 2, 3)))
            zf.writestr("media/categories/mixed.png", self._png((4, 5, 6)))
        out.seek(0)
        return out

    def test_old_archive_categories_become_top_level_categories(self):
        from catalog.transfer import import_archive

        summary = import_archive(self._archive())

        self.assertEqual(summary["converted"], {"categories": 4})
        self.assertEqual(summary["created"]["categories"], 4)

        cams = Category.objects.get(name="Cams")
        mixed = Category.objects.get(name="Audio & Stands")
        mics = Category.objects.get(name="Mics")
        orphan = Category.objects.get(name="Orphan")
        self.assertFalse(Category.objects.filter(parent__isnull=False).exists())
        self.assertEqual(
            [c.position for c in (cams, mixed, mics, orphan)], [1, 0, 2, 3]
        )
        self.assertEqual((cams.name_de, cams.name_en), ("Cams", "Cams"))
        self.assertEqual((cams.description_de, cams.description_en), ("Kameras", "Cameras"))
        from catalog.rich_images import process_rich_image

        with cams.image.open("rb") as fh:  # stored re-encoded (#119)
            self.assertEqual(fh.read(), process_rich_image(self._png((1, 2, 3)))[0])
        self.assertFalse(mics.image)
        alpha, gopro = Product.objects.get(title="Alpha"), Product.objects.get(title="GoPro")
        self.assertEqual(set(cams.products.all()), {alpha, gopro})
        self.assertEqual(cams.product_order, [gopro.id, alpha.id])
        self.assertEqual(
            set(mixed.products.values_list("title", flat=True)), {"Rode", "Manfrotto"}
        )
        self.assertEqual(list(orphan.products.values_list("title", flat=True)), ["Manfrotto"])

        recording = Section.objects.get(title="Recording")
        self.assertEqual(set(recording.categories.all()), {cams, mixed})
        self.assertEqual(recording.category_order, [mixed.id, cams.id])
        audio = Section.objects.get(title="Audio")
        self.assertEqual(list(audio.categories.all()), [mics])

        # Product types stay attribute templates: nothing is copied onto them.
        self.assertEqual(ProductType.objects.get(name="Microphone").description_de, "Vorhanden")
        self.assertEqual(ProductType.objects.get(name="Camera").description_de, "")

    def test_old_archive_reimport_is_idempotent(self):
        from catalog.transfer import import_archive

        import_archive(self._archive())
        summary = import_archive(self._archive())
        self.assertNotIn("categories", summary["created"])
        self.assertEqual(summary["updated"]["categories"], 4)
        self.assertEqual(Category.all_objects.count(), 4)

    def test_old_archive_dry_run_changes_nothing(self):
        from catalog.transfer import import_archive

        summary = import_archive(self._archive(), dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["converted"], {"categories": 4})
        self.assertFalse(Category.all_objects.exists())
        self.assertFalse(ProductType.objects.exists())
        self.assertFalse(Section.objects.exists())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TransferTypeNavigationArchiveTests(TestCase):
    """Importing an ADR-0010-era archive (sections listing ``product_types``,
    types with image/position/product order): every type in a section becomes
    a top-level category, like data migration 0052 (#78)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    @staticmethod
    def _png():
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (9, 8, 7)).save(buffer, format="PNG")
        return buffer.getvalue()

    def _manifest(self):
        def ptype(name, position, order=(), image=None, en=""):
            return {"name": name, "attribute_schema": [], "name_de": name,
                    "name_en": name + " EN", "description_de": "",
                    "description_en": en, "image": image, "position": position,
                    "product_order": list(order)}

        def product(title, type_name):
            return {"title": title, "product_type": type_name, "lending_type": "days",
                    "attributes": {}, "images": [], "title_de": title, "title_en": title}

        def section(title, position, types, order):
            return {"title": title, "position": position, "image": None,
                    "product_types": types, "product_type_order": order,
                    "sets": [], "set_order": [], "title_de": title, "title_en": title}

        return {
            "format": "ausleihbar-transfer", "version": 1, "scope": "full",
            "product_types": [
                ptype("Camera", 1, order=["GoPro", "Alpha"],
                      image="media/product_types/cam.png", en="Cameras"),
                ptype("Microphone", 0), ptype("Tripod", 2), ptype("Unused", 3),
            ],
            "products": [
                product("Alpha", "Camera"), product("GoPro", "Camera"),
                product("Rode", "Microphone"), product("Manfrotto", "Tripod"),
                product("Spare", "Unused"),
            ],
            "product_sets": [],
            "sections": [
                # Tripod is in the section but not in its order: appended.
                section("Recording", 0, ["Camera", "Microphone", "Tripod"],
                        ["Microphone", "Camera"]),
                section("Audio", 1, ["Microphone"], ["Microphone"]),
            ],
            "resource_pools": [], "resources": [],
        }

    def _archive(self, manifest=None):
        import json
        import zipfile

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest or self._manifest()))
            zf.writestr("media/product_types/cam.png", self._png())
        out.seek(0)
        return out

    def test_types_in_sections_become_categories(self):
        from catalog.transfer import import_archive

        summary = import_archive(self._archive())

        self.assertEqual(summary["converted"], {"product_types": 3})
        self.assertEqual(summary["created"]["categories"], 3)
        self.assertFalse(Category.all_objects.filter(name_de="Unused").exists())
        camera = Category.objects.get(name_de="Camera")
        mic = Category.objects.get(name_de="Microphone")
        tripod = Category.objects.get(name_de="Tripod")
        self.assertIsNone(camera.parent)
        self.assertEqual((camera.position, mic.position, tripod.position), (1, 0, 2))
        self.assertEqual((camera.name_en, camera.description_en), ("Camera EN", "Cameras"))
        from catalog.rich_images import process_rich_image

        with camera.image.open("rb") as fh:  # stored re-encoded (#119)
            self.assertEqual(fh.read(), process_rich_image(self._png())[0])
        alpha, gopro = Product.objects.get(title="Alpha"), Product.objects.get(title="GoPro")
        self.assertEqual(set(camera.products.all()), {alpha, gopro})
        self.assertEqual(camera.product_order, [gopro.id, alpha.id])
        self.assertEqual(list(tripod.products.values_list("title", flat=True)), ["Manfrotto"])

        recording = Section.objects.get(title="Recording")
        self.assertEqual(set(recording.categories.all()), {camera, mic, tripod})
        self.assertEqual(recording.category_order, [mic.id, camera.id, tripod.id])
        self.assertEqual(Section.objects.get(title="Audio").category_order, [mic.id])
        # The archive's type navigation lands on categories only.
        self.assertTrue(ProductType.objects.filter(name_de="Camera").exists())

    def test_existing_category_is_reused_and_reimport_is_idempotent(self):
        from catalog.transfer import import_archive

        existing = Category.objects.create(name="Camera", position=9)
        import_archive(self._archive())
        summary = import_archive(self._archive())

        self.assertNotIn("categories", summary["created"])
        self.assertEqual(summary["updated"]["categories"], 3)
        self.assertEqual(Category.all_objects.filter(name_de="Camera").get().pk, existing.pk)
        # An existing category keeps its position (like migration 0052).
        self.assertEqual(Category.objects.get(pk=existing.pk).position, 9)
        self.assertEqual(Category.objects.get(name_de="Tripod").position, 2)
        self.assertEqual(Category.all_objects.count(), 3)

    def test_pool_archive_of_that_era_converts_nothing(self):
        from catalog.transfer import import_archive

        manifest = self._manifest()
        manifest["scope"] = "pool"
        manifest["sections"] = []
        for row in manifest["product_types"]:
            row.pop("position")
            row.pop("product_order")
        summary = import_archive(self._archive(manifest))

        self.assertEqual(summary["converted"], {})
        self.assertFalse(Category.objects.exists())
        self.assertTrue(Product.objects.filter(title="Alpha").exists())

    def test_dry_run_changes_nothing(self):
        from catalog.transfer import import_archive

        summary = import_archive(self._archive(), dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["converted"], {"product_types": 3})
        self.assertFalse(Category.all_objects.exists())
        self.assertEqual(summary["media"], 1)


class SeedDemoTests(TestCase):
    """``seed_demo`` builds sections and categories and is idempotent."""

    def test_seed_creates_section_types_and_is_idempotent(self):
        from catalog.models import Category

        out = io.StringIO()
        call_command("seed_demo", stdout=out)
        call_command("seed_demo", stdout=out)
        section = Section.objects.get(title="Recording Technology")
        self.assertEqual(
            set(ProductType.objects.values_list("name", flat=True)), {"Camera", "Room"}
        )
        self.assertEqual(Product.objects.filter(title="Sony Alpha 7 IV").count(), 1)
        # Shop navigation (#78): one top-level category per demo group.
        names = [
            Category.objects.get(pk=pk).name for pk in section.category_order
        ]
        self.assertEqual(names, ["Cameras", "Rooms"])
        self.assertEqual(
            Product.objects.get(title="Podcast Room").categories.get().name, "Rooms"
        )
        self.assertEqual(Category.objects.filter(name="Cameras").count(), 1)


class FavoritesApiTests(APITestCase):
    """Borrower favorites: add from a product, list, remove, is_favorite flag."""

    def setUp(self):
        self.user = User.objects.create_user(username="alice")
        pt = ProductType.objects.create(name="Camera-fav")
        self.product = Product.objects.create(product_type=pt, title="Alpha-fav")
        # A resource in an open pool makes the product visible/eligible.
        pool = ResourcePool.objects.create(name="FavPool", pool_id="favpool")
        open_pool(pool)
        Resource.objects.create(
            product=self.product,
            resource_pool=pool,
            inventory_number="FAV-001",
            qr_code_id="QR-FAV-001",
        )

    def test_requires_authentication(self):
        self.assertEqual(self.client.get("/api/favorites/").status_code, 403)

    def test_add_list_and_remove(self):
        self.client.force_login(self.user)
        # Add
        res = self.client.post(
            "/api/favorites/", {"product": self.product.id}, format="json"
        )
        self.assertEqual(res.status_code, 201)
        # Idempotent
        self.assertEqual(
            self.client.post(
                "/api/favorites/", {"product": self.product.id}, format="json"
            ).status_code,
            201,
        )
        # List
        listing = self.client.get("/api/favorites/")
        self.assertEqual(len(listing.data), 1)
        self.assertEqual(listing.data[0]["id"], self.product.id)
        # is_favorite on the product detail
        detail = self.client.get(f"/api/products/{self.product.id}/")
        self.assertTrue(detail.data["is_favorite"])
        # Remove
        self.assertEqual(
            self.client.delete(f"/api/favorites/{self.product.id}/").status_code, 204
        )
        self.assertEqual(len(self.client.get("/api/favorites/").data), 0)

    def test_is_favorite_false_for_anonymous(self):
        detail = self.client.get(f"/api/products/{self.product.id}/")
        self.assertFalse(detail.data["is_favorite"])


class PdfExtractTests(SimpleTestCase):
    def test_garbage_bytes_raise_pdf_text_error(self):
        with self.assertRaises(PdfTextError):
            extract_pdf_text(io.BytesIO(b"this is not a pdf"))

    def test_blank_pdf_has_no_text(self):
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        buf = io.BytesIO()
        writer.write(buf)
        buf.seek(0)
        with self.assertRaises(PdfTextError):
            extract_pdf_text(buf)

    def test_extracts_and_normalises_page_text(self):
        page1 = MagicMock()
        page1.extract_text.return_value = "Canon   EOS\nR6"
        page2 = MagicMock()
        page2.extract_text.return_value = "  20 MP  "
        reader = MagicMock()
        reader.pages = [page1, page2]
        with patch("pypdf.PdfReader", return_value=reader):
            text = extract_pdf_text(io.BytesIO(b"%PDF-1.4"))
        self.assertEqual(text, "Canon EOS R6 20 MP")

    def test_caps_at_max_chars(self):
        page = MagicMock()
        page.extract_text.return_value = "x" * 100
        reader = MagicMock()
        reader.pages = [page]
        with patch("pypdf.PdfReader", return_value=reader):
            text = extract_pdf_text(io.BytesIO(b"%PDF-1.4"), max_chars=10)
        self.assertEqual(len(text), 10)


class ExtractFromPdfTests(APITestCase):
    """AI feature 2: pre-fill product fields from an uploaded PDF manual."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="extractadmin", is_staff=True, is_superuser=True
        )
        self.pt = ProductType.objects.create(
            name="Camera-extract",
            attribute_schema=[
                {"key": "resolution", "label": {"de": "Auflösung", "en": "Resolution"},
                 "type": "short_text", "default": "", "visible": True, "required": False},
                {"key": "weight", "label": {"de": "Gewicht", "en": "Weight"},
                 "type": "number", "default": "", "visible": True, "required": False},
            ],
        )
        self.url = "/api/manage/products/extract-from-pdf/"

    def _pdf(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("m.pdf", b"%PDF-1.4 dummy", content_type="application/pdf")

    def _post(self):
        return self.client.post(
            self.url,
            {"product_type": self.pt.id, "file": self._pdf()},
            format="multipart",
        )

    @override_settings(AI_PROVIDER="none")
    def test_503_when_disabled(self):
        self.client.force_login(self.admin)
        self.assertEqual(self._post().status_code, 503)

    @override_settings(**_AI_ON)
    def test_400_when_no_file(self):
        self.client.force_login(self.admin)
        res = self.client.post(self.url, {"product_type": self.pt.id}, format="multipart")
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_404_unknown_product_type(self):
        self.client.force_login(self.admin)
        res = self.client.post(
            self.url,
            {"product_type": 99999, "file": self._pdf()},
            format="multipart",
        )
        self.assertEqual(res.status_code, 404)

    @override_settings(**_AI_ON)
    def test_422_when_no_text(self):
        self.client.force_login(self.admin)
        with patch("catalog.views.extract_pdf_text", side_effect=PdfTextError("x")):
            self.assertEqual(self._post().status_code, 422)

    @override_settings(**_AI_ON)
    def test_502_on_ai_error(self):
        from basicbar_integrations.ai import AIError
        self.client.force_login(self.admin)
        with patch("catalog.views.extract_pdf_text", return_value="some text"), \
             patch("catalog.views.ai.chat_json", side_effect=AIError("boom")):
            self.assertEqual(self._post().status_code, 502)

    @override_settings(**_AI_ON)
    def test_200_normalises_and_drops_unknown_keys(self):
        self.client.force_login(self.admin)
        reply = {
            "title": {"de": "Canon EOS R6", "en": "Canon EOS R6"},
            "description": {"de": "Kamera.", "en": "Camera."},
            "attributes": {
                "resolution": "20 MP",
                "weight": "680",          # number type -> coerced
                "bogus": "ignored",       # not in schema -> dropped
            },
        }
        with patch("catalog.views.extract_pdf_text", return_value="some text"), \
             patch("catalog.views.ai.chat_json", return_value=reply):
            res = self._post()
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["title"], {"de": "Canon EOS R6", "en": "Canon EOS R6"})
        # #98: the description is rich HTML for the editor.
        self.assertEqual(body["description"], {"de": "<p>Kamera.</p>", "en": "<p>Camera.</p>"})
        self.assertEqual(body["attributes"]["resolution"], {"de": "20 MP", "en": ""})
        self.assertEqual(body["attributes"]["weight"], 680)
        self.assertNotIn("bogus", body["attributes"])

    @override_settings(**_AI_ON)
    def test_400_when_pdf_too_large(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.admin)
        big = SimpleUploadedFile(
            "big.pdf",
            b"%PDF-1.4" + b"0" * (20 * 1024 * 1024 + 1),
            content_type="application/pdf",
        )
        res = self.client.post(
            self.url,
            {"product_type": self.pt.id, "file": big},
            format="multipart",
        )
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_400_when_not_a_pdf(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.admin)
        txt = SimpleUploadedFile("note.txt", b"hello", content_type="text/plain")
        res = self.client.post(
            self.url,
            {"product_type": self.pt.id, "file": txt},
            format="multipart",
        )
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_200_drops_unparseable_numbers_and_empty_values(self):
        self.client.force_login(self.admin)
        reply = {
            "title": {"de": "T", "en": "T"},
            "description": {"de": "D", "en": "D"},
            "attributes": {"weight": "n/a", "resolution": ""},
        }
        with patch("catalog.views.extract_pdf_text", return_value="text"), \
             patch("catalog.views.ai.chat_json", return_value=reply):
            res = self._post()
        self.assertEqual(res.status_code, 200)
        attributes = res.json()["attributes"]
        self.assertNotIn("weight", attributes)
        self.assertNotIn("resolution", attributes)


class ExtractFromPdfBilingualTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "extbi", "e2@x.de", "pw", is_staff=True, is_superuser=True,
        )
        self.pt = ProductType.objects.create(
            name="Cam",
            attribute_schema=[
                {"key": "material", "type": "short_text", "label": "Material",
                 "default": "", "visible": True, "required": False},
                {"key": "weight", "type": "number", "label": "Weight",
                 "default": "", "visible": True, "required": False},
            ],
        )
        self.url = "/api/manage/products/extract-from-pdf/"

    def _extract(self, reply):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.admin)
        with patch("catalog.views.extract_pdf_text", return_value="text"), \
             patch("catalog.views.ai.chat_json", return_value=reply):
            return self.client.post(
                self.url,
                {"product_type": self.pt.id, "file": SimpleUploadedFile(
                    "m.pdf", b"%PDF-1.4", content_type="application/pdf")},
                format="multipart",
            )

    @override_settings(**_AI_ON)
    def test_short_description_returned_and_truncated(self):
        reply = {"title": {"de": "K", "en": "C"}, "description": {"de": "d", "en": "d"},
                 "short_description": {"de": "Kurz", "en": "x" * 250}, "attributes": {}}
        res = self._extract(reply)
        self.assertEqual(res.status_code, 200)
        short = res.json()["short_description"]
        self.assertEqual(short["de"], "Kurz")
        self.assertEqual(len(short["en"]), 200)

    @override_settings(**_AI_ON)
    def test_short_description_missing_is_empty(self):
        res = self._extract({"title": {}, "description": {}, "attributes": {}})
        self.assertEqual(res.json()["short_description"], {"de": "", "en": ""})

    @override_settings(**_AI_ON)
    def test_description_plain_text_becomes_escaped_html(self):
        reply = {"title": {"de": "K", "en": "C"},
                 "description": {"de": "Satz <b> & mehr\n\nZweiter", "en": ""},
                 "attributes": {}}
        res = self._extract(reply)
        self.assertEqual(res.json()["description"], {
            "de": "<p>Satz &lt;b&gt; &amp; mehr</p><p>Zweiter</p>", "en": "",
        })

    @override_settings(**_AI_ON)
    def test_description_html_reply_is_sanitized(self):
        reply = {"title": {}, "attributes": {},
                 "description": {"de": "<p>Ok</p><script>x()</script>", "en": "<ul><li>A</li></ul>"}}
        res = self._extract(reply)
        self.assertEqual(res.json()["description"], {"de": "<p>Ok</p>", "en": "<ul><li>A</li></ul>"})

    def test_prompt_asks_for_short_description(self):
        from catalog.ai_prompts import build_product_extraction_prompt
        system, _ = build_product_extraction_prompt(self.pt, "text")
        self.assertIn("short_description", system)
        self.assertIn("200", system)

    @override_settings(**_AI_ON)
    def test_free_text_attribute_returned_bilingual(self):
        self.client.force_login(self.admin)
        reply = {"title": {"de": "K", "en": "C"}, "description": {"de": "d", "en": "d"},
                 "attributes": {"material": {"de": "Aluminium", "en": "Aluminum"}, "weight": "680"}}
        from django.core.files.uploadedfile import SimpleUploadedFile
        with patch("catalog.views.extract_pdf_text", return_value="text"), \
             patch("catalog.views.ai.chat_json", return_value=reply):
            res = self.client.post(
                self.url,
                {"product_type": self.pt.id, "file": SimpleUploadedFile(
                    "m.pdf", b"%PDF-1.4", content_type="application/pdf")},
                format="multipart",
            )
        self.assertEqual(res.status_code, 200)
        attrs = res.json()["attributes"]
        self.assertEqual(attrs["material"], {"de": "Aluminium", "en": "Aluminum"})
        self.assertEqual(attrs["weight"], 680)   # number still coerced

    @override_settings(**_AI_ON)
    def test_free_text_from_plain_string_wrapped(self):
        self.client.force_login(self.admin)
        reply = {"title": {}, "description": {}, "attributes": {"material": "Aluminium"}}
        from django.core.files.uploadedfile import SimpleUploadedFile
        with patch("catalog.views.extract_pdf_text", return_value="text"), \
             patch("catalog.views.ai.chat_json", return_value=reply):
            res = self.client.post(
                self.url,
                {"product_type": self.pt.id, "file": SimpleUploadedFile(
                    "m.pdf", b"%PDF-1.4", content_type="application/pdf")},
                format="multipart",
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["attributes"]["material"], {"de": "Aluminium", "en": ""})


class BilingualAttrMigrationTests(TestCase):
    def test_forwards_wraps_only_text_values_and_is_idempotent(self):
        import importlib
        from django.apps import apps
        module = importlib.import_module(
            "catalog.migrations.0037_bilingual_attr_values"
        )
        pt = ProductType.objects.create(
            name="Cam",
            attribute_schema=[
                {"key": "material", "type": "short_text", "label": "Material",
                 "default": "", "visible": True, "required": False},
                {"key": "weight", "type": "number", "label": "Weight",
                 "default": "", "visible": True, "required": False},
            ],
        )
        p = Product.objects.create(
            title="Old", product_type=pt, lending_type="days",
            attributes={"material": "Aluminium", "weight": 680},
        )
        module.forwards(apps, None)
        p.refresh_from_db()
        self.assertEqual(p.attributes["material"], {"de": "Aluminium", "en": ""})
        self.assertEqual(p.attributes["weight"], 680)
        # idempotent: running again leaves the dict unchanged
        module.forwards(apps, None)
        p.refresh_from_db()
        self.assertEqual(p.attributes["material"], {"de": "Aluminium", "en": ""})


class TransferAttrNormaliseTests(TestCase):
    def test_import_wraps_text_attribute_values(self):
        from catalog.transfer import _normalise_import_attributes
        schema = [
            {"key": "material", "type": "short_text", "label": "M", "default": "",
             "visible": True, "required": False},
            {"key": "weight", "type": "number", "label": "W", "default": "",
             "visible": True, "required": False},
        ]
        out = _normalise_import_attributes({"material": "Alu", "weight": 680, "extra": "x"}, schema)
        self.assertEqual(out["material"], {"de": "Alu", "en": ""})
        self.assertEqual(out["weight"], 680)
        self.assertEqual(out["extra"], "x")   # unknown key passes through


class ManageOnlyGapConditionExposureTests(TestCase):
    """min_gap/missing_notice_lead and condition_rating/condition_note (#48, #49)
    must be exposed on manage APIs only, never on borrower-facing serializers."""

    def test_manage_resource_serializer_exposes_condition(self):
        from catalog.serializers import ResourceManageSerializer
        self.assertIn("condition_rating", ResourceManageSerializer().fields)
        self.assertIn("condition_note", ResourceManageSerializer().fields)

    def test_condition_not_in_borrower_booking_serializer(self):
        from lending.serializers import BookingItemSerializer
        fields = set(BookingItemSerializer().fields)
        self.assertNotIn("condition_rating", fields)
        self.assertNotIn("condition_note", fields)


class SoftDeleteTests(TestCase):
    def test_soft_delete_hides_from_default_manager(self):
        c = Section.objects.create(title="Temp")
        c.soft_delete()
        self.assertFalse(Section.objects.filter(pk=c.pk).exists())      # hidden
        self.assertTrue(Section.all_objects.filter(pk=c.pk).exists())   # still there
        self.assertIsNotNone(Section.all_objects.get(pk=c.pk).deleted_at)

    def test_restore_makes_it_visible_again(self):
        c = Section.objects.create(title="Temp")
        c.soft_delete()
        Section.all_objects.get(pk=c.pk).restore()
        self.assertTrue(Section.objects.filter(pk=c.pk).exists())

    def test_relation_excludes_trashed_children(self):
        # A pool's `resources` (default manager) must not count a trashed resource.
        pt = ProductType.objects.create(name="SoftDelete-Type")
        product = Product.objects.create(product_type=pt, title="SoftDelete-Product")
        pool = ResourcePool.objects.create(name="SoftDelete-Pool", pool_id="SD-POOL")
        resource = Resource.objects.create(
            product=product,
            resource_pool=pool,
            inventory_number="SD-001",
            qr_code_id="QR-SD-001",
        )
        self.assertEqual(pool.resources.count(), 1)
        resource.soft_delete()
        self.assertEqual(pool.resources.count(), 0)
        self.assertEqual(pool.resources(manager="all_objects").count(), 1)

    def test_soft_delete_records_deleted_by(self):
        user = User.objects.create_user(username="deleter", password="x")
        c = Section.objects.create(title="Temp2")
        c.soft_delete(user=user)
        trashed = Section.all_objects.get(pk=c.pk)
        self.assertEqual(trashed.deleted_by, user)
        self.assertTrue(trashed.is_trashed)

    def test_restore_clears_deleted_by(self):
        user = User.objects.create_user(username="deleter2", password="x")
        c = Section.objects.create(title="Temp3")
        c.soft_delete(user=user)
        restored = Section.all_objects.get(pk=c.pk)
        restored.restore()
        self.assertIsNone(restored.deleted_by)
        self.assertFalse(restored.is_trashed)


class ManageSoftDeleteEndpointTests(APITestCase):
    """The manage `destroy` endpoints soft-delete instead of hard-deleting.
    A resource with ANY booking history (active or past) is blocked from
    trashing — it must be retired instead — so a trashed resource never has
    `BookingItem`s and `purge_trash` can always hard-delete it safely."""

    def setUp(self):
        from datetime import timedelta

        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
        from django.utils import timezone

        from lending.models import Booking, BookingItem

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice")

        self.empty_pool = ResourcePool.objects.create(
            name="Empty Pool", pool_id="EmptyPool"
        )
        self.pool_with_resource = ResourcePool.objects.create(
            name="Occupied Pool", pool_id="OccupiedPool"
        )

        pt = ProductType.objects.create(name="Camera-SD")
        product = Product.objects.create(product_type=pt, title="GoPro-SD")

        self.unbooked_resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool_with_resource,
            inventory_number="OccupiedPool-001",
            qr_code_id="QR-OccupiedPool-001",
        )

        self.booked_resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool_with_resource,
            inventory_number="OccupiedPool-002",
            qr_code_id="QR-OccupiedPool-002",
        )
        booked = Booking.objects.create(
            borrower=self.borrower, status=Booking.Status.CONFIRMED
        )
        BookingItem.objects.create(
            booking=booked,
            resource=self.booked_resource,
            period=DateTimeTZRange(
                timezone.now() + timedelta(days=1),
                timezone.now() + timedelta(days=2),
            ),
        )

        self.returned_resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool_with_resource,
            inventory_number="OccupiedPool-003",
            qr_code_id="QR-OccupiedPool-003",
        )
        history_only = Booking.objects.create(
            borrower=self.borrower, status=Booking.Status.RETURNED
        )
        BookingItem.objects.create(
            booking=history_only,
            resource=self.returned_resource,
            period=DateTimeTZRange(
                timezone.now() - timedelta(days=5),
                timezone.now() - timedelta(days=4),
            ),
            handed_out_at=timezone.now() - timedelta(days=5),
            returned_at=timezone.now() - timedelta(days=4),
            is_active=False,
        )

        self.client.force_login(self.admin)

    def test_delete_pool_soft_deletes(self):
        resp = self.client.delete(f"/api/manage/pools/{self.empty_pool.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(ResourcePool.objects.filter(pk=self.empty_pool.id).exists())
        self.assertTrue(ResourcePool.all_objects.filter(pk=self.empty_pool.id).exists())

    def test_delete_pool_with_resources_blocked(self):
        resp = self.client.delete(f"/api/manage/pools/{self.pool_with_resource.id}/")
        self.assertEqual(resp.status_code, 400)

    def test_delete_resource_with_active_booking_blocked(self):
        resp = self.client.delete(f"/api/manage/inventory/{self.booked_resource.id}/")
        self.assertEqual(resp.status_code, 400)

    def test_delete_resource_with_only_history_blocked(self):
        # Even past-only booking history blocks trashing (must retire
        # instead) — this guarantees purge_trash never hits a resource that
        # BookingItem.resource (PROTECT) still points to.
        resp = self.client.delete(f"/api/manage/inventory/{self.returned_resource.id}/")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(
            Resource.all_objects.get(pk=self.returned_resource.id).is_trashed
        )

    def test_delete_resource_without_bookings_soft_deletes(self):
        resp = self.client.delete(f"/api/manage/inventory/{self.unbooked_resource.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertTrue(
            Resource.all_objects.get(pk=self.unbooked_resource.id).is_trashed
        )

    def test_delete_product_type_soft_deletes(self):
        pt = ProductType.objects.create(name="Empty-Type-SD")
        resp = self.client.delete(f"/api/manage/product-types/{pt.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(ProductType.objects.filter(pk=pt.id).exists())
        self.assertTrue(ProductType.all_objects.filter(pk=pt.id).exists())

    def test_delete_product_soft_deletes(self):
        pt = ProductType.objects.create(name="Product-Type-SD")
        product = Product.objects.create(product_type=pt, title="Empty-Product-SD")
        resp = self.client.delete(f"/api/manage/products/{product.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Product.objects.filter(pk=product.id).exists())
        self.assertTrue(Product.all_objects.filter(pk=product.id).exists())

    def test_delete_section_soft_deletes(self):
        section = Section.objects.create(title="Section-SD")
        resp = self.client.delete(f"/api/manage/sections/{section.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Section.objects.filter(pk=section.id).exists())
        self.assertTrue(Section.all_objects.filter(pk=section.id).exists())

    def test_delete_product_set_soft_deletes(self):
        from catalog.models import ProductSet

        pset = ProductSet.objects.create(
            name="Set-SD", resource_pool=self.empty_pool
        )
        resp = self.client.delete(f"/api/manage/product-sets/{pset.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(ProductSet.objects.filter(pk=pset.id).exists())
        self.assertTrue(ProductSet.all_objects.filter(pk=pset.id).exists())


class TrashApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        make_lender(self.lender, self.pool)
        self.client.force_login(self.admin)

    def test_list_returns_trashed_items(self):
        c = Section.objects.create(title="Gone")
        c.soft_delete(self.admin)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertTrue(
            any(r["type"] == "section" and r["id"] == c.id for r in rows)
        )

    def test_restore_brings_it_back(self):
        c = Section.objects.create(title="Gone")
        c.soft_delete(self.admin)
        resp = self.client.post(f"/api/manage/trash/section/{c.id}/restore/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Section.objects.filter(pk=c.id).exists())

    def test_purge_one_hard_deletes(self):
        c = Section.objects.create(title="Gone")
        c.soft_delete(self.admin)
        resp = self.client.delete(f"/api/manage/trash/section/{c.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Section.all_objects.filter(pk=c.id).exists())

    def test_lender_cannot_see_admin_only_types(self):
        self.client.force_login(self.lender)
        s = Section.objects.create(title="X")
        s.soft_delete(self.admin)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertFalse(any(r["type"] == "section" for r in rows))

    def test_borrower_forbidden(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/trash/").status_code, 403)

    def test_lender_sees_trashed_resource_in_own_pool(self):
        product_type = ProductType.objects.create(name="Trash-Type")
        product = Product.objects.create(product_type=product_type, title="Trash-Product")
        resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="TR-001",
            qr_code_id="QR-TR-001",
        )
        resource.soft_delete(self.admin)
        self.client.force_login(self.lender)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertTrue(
            any(r["type"] == "resource" and r["id"] == resource.id for r in rows)
        )

    def test_lender_cannot_see_resource_in_other_pool(self):
        other_pool = ResourcePool.objects.create(name="Other", pool_id="Other")
        product_type = ProductType.objects.create(name="Trash-Type2")
        product = Product.objects.create(product_type=product_type, title="Trash-Product2")
        resource = Resource.objects.create(
            product=product,
            resource_pool=other_pool,
            inventory_number="TR-002",
            qr_code_id="QR-TR-002",
        )
        resource.soft_delete(self.admin)
        self.client.force_login(self.lender)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertFalse(any(r["type"] == "resource" for r in rows))

    def test_unknown_type_restore_returns_404(self):
        resp = self.client.post("/api/manage/trash/bogus/1/restore/")
        self.assertEqual(resp.status_code, 404)

    def test_purge_missing_item_returns_404(self):
        resp = self.client.delete("/api/manage/trash/section/999999/")
        self.assertEqual(resp.status_code, 404)

    def test_empty_trash_purges_everything_caller_may_manage(self):
        c1 = Section.objects.create(title="Gone1")
        c1.soft_delete(self.admin)
        c2 = Section.objects.create(title="Gone2")
        c2.soft_delete(self.admin)
        resp = self.client.delete("/api/manage/trash/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Section.all_objects.filter(pk__in=[c1.id, c2.id]).exists())

    def test_purge_at_reflects_retention_days(self):
        from catalog.models import TrashSetting

        TrashSetting.load()
        setting = TrashSetting.objects.get(pk=1)
        setting.retention_days = 5
        setting.save()
        c = Section.objects.create(title="Gone")
        c.soft_delete(self.admin)
        rows = self.client.get("/api/manage/trash/").json()
        row = next(r for r in rows if r["type"] == "section" and r["id"] == c.id)
        self.assertIn("purge_at", row)

    def test_empty_trash_purges_dependency_chain_in_order(self):
        # resource -> product -> product_type is a chain of PROTECT FKs; all
        # three trashed together must not trip ProtectedError on empty-trash.
        product_type = ProductType.objects.create(name="Chain-Type")
        product = Product.objects.create(product_type=product_type, title="Chain-Product")
        resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="CH-001",
            qr_code_id="QR-CH-001",
        )
        resource.soft_delete(self.admin)
        product.soft_delete(self.admin)
        product_type.soft_delete(self.admin)

        resp = self.client.delete("/api/manage/trash/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Resource.all_objects.filter(pk=resource.id).exists())
        self.assertFalse(Product.all_objects.filter(pk=product.id).exists())
        self.assertFalse(ProductType.all_objects.filter(pk=product_type.id).exists())

    def test_purge_one_blocked_by_dependent_then_succeeds_after_clearing(self):
        product_type = ProductType.objects.create(name="Blocked-Type")
        product = Product.objects.create(product_type=product_type, title="Blocked-Product")
        resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="BL-001",
            qr_code_id="QR-BL-001",
        )
        resource.soft_delete(self.admin)
        product.soft_delete(self.admin)
        product_type.soft_delete(self.admin)

        # The trashed product still references product_type (PROTECT) -> 400.
        blocked = self.client.delete(f"/api/manage/trash/product-type/{product_type.id}/")
        self.assertEqual(blocked.status_code, 400)
        self.assertTrue(ProductType.all_objects.filter(pk=product_type.id).exists())

        # Clear dependents first, then the product-type purge succeeds.
        self.assertEqual(
            self.client.delete(f"/api/manage/trash/resource/{resource.id}/").status_code,
            204,
        )
        self.assertEqual(
            self.client.delete(f"/api/manage/trash/product/{product.id}/").status_code,
            204,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/manage/trash/product-type/{product_type.id}/"
            ).status_code,
            204,
        )

    def test_empty_trash_skips_protected_row_and_empties_the_rest(self):
        # M2: the manage endpoint normally blocks trashing a Resource with
        # booking history, so this can only happen via a legacy/out-of-band
        # row (simulated here with .update(), bypassing that guard) — empty
        # trash must not 500 on it, and must still purge everything else.
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

        from lending.models import Booking, BookingItem

        product_type = ProductType.objects.create(name="Protected-Type")
        product = Product.objects.create(
            product_type=product_type, title="Protected-Product"
        )
        protected_resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="PROT-001",
            qr_code_id="QR-PROT-001",
        )
        borrower = User.objects.create_user(username="protected-borrower")
        booking = Booking.objects.create(
            borrower=borrower, status=Booking.Status.RETURNED
        )
        BookingItem.objects.create(
            booking=booking,
            resource=protected_resource,
            period=DateTimeTZRange(
                timezone.now() - timedelta(days=10),
                timezone.now() - timedelta(days=9),
            ),
            handed_out_at=timezone.now() - timedelta(days=10),
            returned_at=timezone.now() - timedelta(days=9),
            is_active=False,
        )
        # Bypass the endpoint block (.update() skips model methods) to
        # simulate a legacy row already in the trash despite booking history.
        Resource.all_objects.filter(pk=protected_resource.pk).update(
            deleted_at=timezone.now()
        )

        other = Section.objects.create(title="Emptiable")
        other.soft_delete(self.admin)

        resp = self.client.delete("/api/manage/trash/")

        self.assertEqual(resp.status_code, 204)
        # Protected row survives, still in the trash.
        self.assertTrue(
            Resource.all_objects.filter(pk=protected_resource.pk).exists()
        )
        # Everything else was still purged.
        self.assertFalse(Section.all_objects.filter(pk=other.pk).exists())

    def test_lender_restore_and_purge_forbidden_outside_managed_pool(self):
        other_pool = ResourcePool.objects.create(name="Other2", pool_id="Other2")
        product_type = ProductType.objects.create(name="Trash-Type3")
        product = Product.objects.create(product_type=product_type, title="Trash-Product3")
        resource = Resource.objects.create(
            product=product,
            resource_pool=other_pool,
            inventory_number="TR-003",
            qr_code_id="QR-TR-003",
        )
        resource.soft_delete(self.admin)
        self.client.force_login(self.lender)
        restore_resp = self.client.post(
            f"/api/manage/trash/resource/{resource.id}/restore/"
        )
        self.assertEqual(restore_resp.status_code, 404)
        delete_resp = self.client.delete(f"/api/manage/trash/resource/{resource.id}/")
        self.assertEqual(delete_resp.status_code, 404)


class UniqueCollisionWithTrashedRowTests(APITransactionTestCase):
    """I1: recreating an object with the same unique value as a TRASHED one
    must be a clean 400 (not an unhandled IntegrityError / 500) — the
    default manager `UniqueValidator` can't see the trashed row, so it's the
    DB's unique constraint that trips on `.save()`.

    Uses APITransactionTestCase (not APITestCase): APITestCase wraps the
    whole test body in one shared transaction, so a failed INSERT would mark
    that shared transaction for rollback and the *test's* follow-up query
    would itself blow up with TransactionManagementError — masking the very
    thing under test. A TransactionTestCase runs each request the same way
    production does (autocommit, no enclosing atomic), which is what
    actually proves the connection survives for the next request."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)

    def test_recreate_with_trashed_name_returns_400_not_500(self):
        pt = ProductType.objects.create(name="Camera-Trash")
        pt.soft_delete(self.admin)

        resp = self.client.post(
            "/api/manage/product-types/",
            {"name": "Camera-Trash", "attribute_schema": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("trash", resp.json().get("detail", "").lower())

        # The failed INSERT must not poison the connection for the next
        # request — a hallmark of the bug being an unhandled 500 instead of
        # a handled 400.
        follow_up = self.client.get("/api/manage/product-types/")
        self.assertEqual(follow_up.status_code, 200)


class TrashSettingApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss-ts", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="alice-ts")

    def test_get_returns_default(self):
        self.client.force_login(self.admin)
        resp = self.client.get("/api/manage/trash-setting/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["retention_days"], 30)

    def test_put_updates_retention_days(self):
        self.client.force_login(self.admin)
        resp = self.client.put(
            "/api/manage/trash-setting/", {"retention_days": 45}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["retention_days"], 45)
        self.assertEqual(TrashSetting.load().retention_days, 45)

    def test_borrower_forbidden(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get("/api/manage/trash-setting/").status_code, 403)


class PurgeTrashCommandTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss-purge", is_staff=True, is_superuser=True
        )
        self.pool = ResourcePool.objects.create(name="PurgePool", pool_id="PurgePool")

    def test_purges_only_past_retention(self):
        old = Section.objects.create(title="Old")
        old.soft_delete(self.admin)
        recent = Section.objects.create(title="Recent")
        recent.soft_delete(self.admin)
        # Backdate `old` beyond the 30-day window.
        Section.all_objects.filter(pk=old.pk).update(
            deleted_at=timezone.now() - timedelta(days=31)
        )
        call_command("purge_trash")
        self.assertFalse(Section.all_objects.filter(pk=old.pk).exists())
        self.assertTrue(Section.all_objects.filter(pk=recent.pk).exists())

    def test_dry_run_writes_nothing(self):
        c = Section.objects.create(title="Old")
        c.soft_delete(self.admin)
        Section.all_objects.filter(pk=c.pk).update(
            deleted_at=timezone.now() - timedelta(days=99)
        )
        call_command("purge_trash", "--dry-run")
        self.assertTrue(Section.all_objects.filter(pk=c.pk).exists())

    def test_respects_configured_retention_days(self):
        setting = TrashSetting.load()
        setting.retention_days = 5
        setting.save()
        c = Section.objects.create(title="Custom")
        c.soft_delete(self.admin)
        Section.all_objects.filter(pk=c.pk).update(
            deleted_at=timezone.now() - timedelta(days=6)
        )
        call_command("purge_trash")
        self.assertFalse(Section.all_objects.filter(pk=c.pk).exists())

    def test_full_dependency_chain_purges_without_protected_error(self):
        product_type = ProductType.objects.create(name="Purge-Type")
        product = Product.objects.create(
            product_type=product_type, title="Purge-Product"
        )
        resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="PG-001",
            qr_code_id="QR-PG-001",
        )
        cutoff = timezone.now() - timedelta(days=31)
        resource.soft_delete(self.admin)
        product.soft_delete(self.admin)
        product_type.soft_delete(self.admin)
        Resource.all_objects.filter(pk=resource.pk).update(deleted_at=cutoff)
        Product.all_objects.filter(pk=product.pk).update(deleted_at=cutoff)
        ProductType.all_objects.filter(pk=product_type.pk).update(deleted_at=cutoff)

        call_command("purge_trash")

        self.assertFalse(Resource.all_objects.filter(pk=resource.pk).exists())
        self.assertFalse(Product.all_objects.filter(pk=product.pk).exists())
        self.assertFalse(ProductType.all_objects.filter(pk=product_type.pk).exists())

    def test_protected_row_is_skipped_without_raising(self):
        """The manage endpoint blocks trashing a Resource with booking
        history, so this should never happen via the API — but simulate a
        legacy/edge case (bypassing the endpoint via .update()) to prove a
        single ProtectedError can't abort the whole scheduled run."""
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

        from lending.models import Booking, BookingItem

        product_type = ProductType.objects.create(name="Protected-Type")
        product = Product.objects.create(
            product_type=product_type, title="Protected-Product"
        )
        protected_resource = Resource.objects.create(
            product=product,
            resource_pool=self.pool,
            inventory_number="PG-PROT-001",
            qr_code_id="QR-PG-PROT-001",
        )
        borrower = User.objects.create_user(username="protected-borrower")
        booking = Booking.objects.create(
            borrower=borrower, status=Booking.Status.RETURNED
        )
        BookingItem.objects.create(
            booking=booking,
            resource=protected_resource,
            period=DateTimeTZRange(
                timezone.now() - timedelta(days=40),
                timezone.now() - timedelta(days=39),
            ),
            handed_out_at=timezone.now() - timedelta(days=40),
            returned_at=timezone.now() - timedelta(days=39),
            is_active=False,
        )
        cutoff = timezone.now() - timedelta(days=31)
        # Bypass the endpoint block (.update() skips model methods/signals)
        # to simulate a legacy row that slipped into the trash already
        # referenced by booking history.
        Resource.all_objects.filter(pk=protected_resource.pk).update(deleted_at=cutoff)

        unprotected = Section.objects.create(title="Unprotected")
        unprotected.soft_delete(self.admin)
        Section.all_objects.filter(pk=unprotected.pk).update(deleted_at=cutoff)

        # Must not raise ProtectedError.
        call_command("purge_trash")

        self.assertTrue(
            Resource.all_objects.filter(pk=protected_resource.pk).exists()
        )
        self.assertFalse(Section.all_objects.filter(pk=unprotected.pk).exists())


class ComplementaryProductTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="boss", is_staff=True, is_superuser=True)
        self.lender = User.objects.create_user(username="len")
        self.borrower = User.objects.create_user(username="alice")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        open_pool(self.pool)
        make_lender(self.lender, self.pool)
        self.ptype = ProductType.objects.create(name="Gear", attribute_schema=[])
        self.a = Product.objects.create(title="Camera", product_type=self.ptype, lending_type="days")
        self.b = Product.objects.create(title="Tripod", product_type=self.ptype, lending_type="days")
        self.c = Product.objects.create(title="Mic", product_type=self.ptype, lending_type="days")
        for i, p in enumerate([self.a, self.b, self.c]):
            Resource.objects.create(
                product=p, resource_pool=self.pool,
                inventory_number=f"R-{i}", qr_code_id=f"QR-R-{i}",
            )

    def _set(self, product, ids, user=None):
        self.client.force_login(user or self.lender)
        return self.client.patch(
            f"/api/manage/products/{product.id}/",
            {"complementary_products": ids}, format="json",
        )

    def _complements(self, product):
        self.client.force_login(self.lender)
        return self.client.get(f"/api/manage/products/{product.id}/").data["complementary_products"]

    def test_lender_can_set_and_link_is_symmetric(self):
        res = self._set(self.a, [self.b.id])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._complements(self.a), [self.b.id])
        self.assertEqual(self._complements(self.b), [self.a.id])  # symmetric

    def test_curated_order_is_kept(self):
        self._set(self.a, [self.c.id, self.b.id])
        self.assertEqual(self._complements(self.a), [self.c.id, self.b.id])
        self._set(self.a, [self.b.id, self.c.id])
        self.assertEqual(self._complements(self.a), [self.b.id, self.c.id])

    def test_link_from_other_side_sorts_after_curated(self):
        self._set(self.a, [self.b.id])          # a: [b]
        self._set(self.c, [self.a.id])          # symmetric → a also has c, not in a's order
        self.assertEqual(self._complements(self.a), [self.b.id, self.c.id])

    def test_cannot_complement_itself(self):
        res = self._set(self.a, [self.a.id])
        self.assertEqual(res.status_code, 400)

    def test_duplicates_are_collapsed(self):
        self._set(self.a, [self.b.id, self.b.id])
        self.assertEqual(self._complements(self.a), [self.b.id])

    def test_update_without_key_leaves_complements(self):
        self._set(self.a, [self.b.id])
        self.client.force_login(self.lender)
        self.client.patch(f"/api/manage/products/{self.a.id}/", {"title": "Cam"}, format="json")
        self.assertEqual(self._complements(self.a), [self.b.id])

    def _detail(self, product, user):
        self.client.force_login(user)
        return self.client.get(f"/api/products/{product.id}/").data["complementary_products"]

    def test_borrower_sees_ordered_complements_with_pools(self):
        self.b.short_description = "Steady shots"
        self.b.save(update_fields=["short_description"])
        self._set(self.a, [self.c.id, self.b.id])
        rows = self._detail(self.a, self.borrower)
        self.assertEqual([r["id"] for r in rows], [self.c.id, self.b.id])
        self.assertEqual(rows[1]["short_description"], "Steady shots")
        self.assertEqual([p["id"] for p in rows[0]["pools"]], [self.pool.id])
        self.assertNotIn("available", rows[0])  # no availability

    def test_complement_rows_carry_thumbnail_and_type(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        from .models import ProductImage

        media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=media):
                buffer = BytesIO()
                Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
                ProductImage.objects.create(
                    product=self.b,
                    image=SimpleUploadedFile("tripod.png", buffer.getvalue(), content_type="image/png"),
                )
                self._set(self.a, [self.b.id, self.c.id])
                rows = self._detail(self.a, self.borrower)
                self.assertIn("tripod", rows[0]["image"])
                self.assertIsNone(rows[1]["image"])  # no gallery → emoji fallback
                self.assertEqual(rows[0]["product_type_name"], "Gear")
        finally:
            shutil.rmtree(media, ignore_errors=True)

    def test_complement_in_restricted_pool_hidden_for_non_member(self):
        from accounts.models import AccessGroup

        locked = ResourcePool.objects.create(name="Locked", pool_id="locked")
        AccessGroup.objects.create(name="Staff only").pools.add(locked)
        hidden = Product.objects.create(title="Secret", product_type=self.ptype, lending_type="days")
        Resource.objects.create(product=hidden, resource_pool=locked,
                                inventory_number="S-1", qr_code_id="QR-S-1")
        self._set(self.a, [hidden.id, self.b.id])
        ids = [r["id"] for r in self._detail(self.a, self.borrower)]
        self.assertEqual(ids, [self.b.id])

    def test_only_eligible_pools_listed(self):
        from accounts.models import AccessGroup

        locked = ResourcePool.objects.create(name="Locked", pool_id="locked")
        AccessGroup.objects.create(name="Staff only").pools.add(locked)
        Resource.objects.create(product=self.b, resource_pool=locked,
                                inventory_number="B-L", qr_code_id="QR-B-L")
        self._set(self.a, [self.b.id])
        pools = self._detail(self.a, self.borrower)[0]["pools"]
        self.assertEqual([p["id"] for p in pools], [self.pool.id])

    def test_trashed_complement_hidden(self):
        self._set(self.a, [self.b.id, self.c.id])
        self.c.soft_delete()
        ids = [r["id"] for r in self._detail(self.a, self.borrower)]
        self.assertEqual(ids, [self.b.id])

    def test_complement_with_only_retired_units_hidden(self):
        # I1: a complement with no bookable unit anywhere must follow the same
        # visibility rule as any other product (visible_products) — it's
        # currently invisible via /api/products/<id>/, so it shouldn't be
        # listed (with a pool chip) as a complement either.
        self.b.resources.update(status=Resource.Status.RETIRED)
        self._set(self.a, [self.b.id, self.c.id])
        ids = [r["id"] for r in self._detail(self.a, self.borrower)]
        self.assertEqual(ids, [self.c.id])

    def test_complement_pool_chips_are_bookable_units_only(self):
        # I1: a complement with one AVAILABLE unit in pool P and one RETIRED
        # unit in pool Q lists only P — not the non-bookable pool.
        retired_pool = ResourcePool.objects.create(name="Retired store", pool_id="retired")
        open_pool(retired_pool)
        Resource.objects.create(
            product=self.b, resource_pool=retired_pool, status=Resource.Status.RETIRED,
            inventory_number="B-RET", qr_code_id="QR-B-RET",
        )
        self._set(self.a, [self.b.id])
        rows = self._detail(self.a, self.borrower)
        self.assertEqual(len(rows), 1)
        self.assertEqual([p["id"] for p in rows[0]["pools"]], [self.pool.id])

    def test_manage_representation_prefetch_and_trashed_link_survives_removal_and_restore(self):
        # Regression (M4/pins a review claim): trashing a linked complement and
        # then saving the product with the list the form would actually send
        # (which excludes it, since a trashed product isn't a selectable
        # option) must not sever the underlying link — restoring the complement
        # should make it reappear in the manage representation.
        self._set(self.a, [self.b.id])
        self.b.soft_delete()
        # What the manage GET returns for A right now (the "list the form would
        # send" back unchanged) already excludes the trashed B.
        current = self._complements(self.a)
        self.assertEqual(current, [])
        # Lender saves A (e.g. edits an unrelated field) with that list.
        res = self._set(self.a, current)
        self.assertEqual(res.status_code, 200)
        self.b.restore()
        self.assertEqual(self._complements(self.a), [self.b.id])


class _PreRegisterPrivacyPage:
    """The earlier privacy-draft migrations are tested against the page as
    they left it; 0076 (ADR-0025) has since replaced the inventory section, so
    step it back first."""

    def setUp(self):
        import importlib

        from django.apps import apps

        super().setUp()
        importlib.import_module(
            "catalog.migrations.0076_privacy_data_register"
        ).restore_inventory(apps, None)


class PrivacyFreeTextMigrationTests(_PreRegisterPrivacyPage, TestCase):
    """Migration 0046 extends the seeded privacy draft (#26, #38).

    By the time the test DB is built, migration 0047 (#5) has already run and
    turned the seeded page's Markdown into HTML, so the "as seeded" check
    below looks for the HTML form; the idempotent/reversible checks reset the
    page to the raw Markdown state 0046 itself produces, to exercise its own
    anchor-replace logic in isolation from 0047's later conversion.
    """

    NOTE_LINE = "**Nachricht des Verleihteams** zur Bestätigung"
    NOTE_LINE_HTML = "<strong>Nachricht des Verleihteams</strong> zur Bestätigung"
    CLAUSE_LINE = "Buchungen (Nachrichten) und die Begründungen von Verwarnungen."

    def _mod(self):
        import importlib

        return importlib.import_module("catalog.migrations.0046_privacy_free_texts")

    def _page(self):
        return Page.objects.get(slug="privacy")

    def test_seeded_page_gets_both_additions_once(self):
        body = self._page().body_de
        self.assertEqual(body.count(self.NOTE_LINE_HTML), 1)
        self.assertEqual(body.count(self.CLAUSE_LINE), 1)

    def test_idempotent_and_reversible(self):
        from django.apps import apps

        mod = self._mod()
        page = self._page()
        page.body_de = "".join(replacement for _, replacement in mod.EDITS)
        page.save()

        mod.add_free_texts(apps, None)  # second run: no duplicates
        body = self._page().body_de
        self.assertEqual(body.count(self.NOTE_LINE), 1)
        self.assertEqual(body.count(self.CLAUSE_LINE), 1)
        mod.remove_free_texts(apps, None)
        body = self._page().body_de
        self.assertNotIn(self.NOTE_LINE, body)
        self.assertNotIn(self.CLAUSE_LINE, body)
        self.assertIn("**Nachricht an das Verleihteam**", body)
        mod.add_free_texts(apps, None)
        self.assertEqual(self._page().body_de.count(self.NOTE_LINE), 1)

    def test_admin_edited_text_is_left_alone(self):
        from django.apps import apps

        page = self._page()
        page.body_de = "Eigener Text der Datenschutzstelle."
        page.save()
        self._mod().add_free_texts(apps, None)
        self.assertEqual(self._page().body_de, "Eigener Text der Datenschutzstelle.")


class PrivacyCheckinMigrationTests(_PreRegisterPrivacyPage, TestCase):
    """Data step 0074: check-in and item door signs in the privacy draft."""

    CHECKIN_LINE = "der Zeitpunkt des <strong>Check-ins</strong>"
    SIGN_HEADING = "<h3>Türschilder an Gegenständen</h3>"
    STATUS_LINE = "(Absenden der Buchung, Hinzufügen einzelner Positionen,"

    def _mod(self):
        import importlib

        return importlib.import_module("catalog.migrations.0074_privacy_checkin")

    def _page(self):
        return Page.objects.get(slug="privacy")

    def _counts(self):
        body = self._page().body_de
        return [body.count(s) for s in (self.CHECKIN_LINE, self.SIGN_HEADING, self.STATUS_LINE)]

    def test_seeded_page_gets_each_addition_once(self):
        self.assertEqual(self._counts(), [1, 1, 1])
        body = self._page().body_de
        # The sign section sits right before the technical data.
        self.assertIn(
            "</ul>\n<h3>Technisch notwendige Daten</h3>",
            body[body.index(self.SIGN_HEADING):],
        )

    def test_idempotent_and_reversible(self):
        from django.apps import apps

        mod = self._mod()
        mod.add_checkin(apps, None)  # second run: no duplicates
        self.assertEqual(self._counts(), [1, 1, 1])
        mod.remove_checkin(apps, None)
        self.assertEqual(self._counts(), [0, 0, 0])
        body = self._page().body_de
        self.assertIn("(Ausgabe, Rückgabe, Ablauf der Reservierung)", body)
        self.assertIn("<h3>Technisch notwendige Daten</h3>", body)
        mod.add_checkin(apps, None)
        self.assertEqual(self._counts(), [1, 1, 1])

    def test_admin_edited_text_is_left_alone(self):
        from django.apps import apps

        page = self._page()
        page.body_de = "Eigener Text der Datenschutzstelle."
        page.save()
        self._mod().add_checkin(apps, None)
        self.assertEqual(self._page().body_de, "Eigener Text der Datenschutzstelle.")


class RichTextHelperTests(SimpleTestCase):
    def test_markdown_to_html(self):
        from catalog.richtext import markdown_to_html

        html = markdown_to_html("## Titel\n\n**fett** und [Link](https://uni-osnabrueck.de)\n\n- a\n- b")
        self.assertIn("<h2>Titel</h2>", html)
        self.assertIn("<strong>fett</strong>", html)
        self.assertIn('href="https://uni-osnabrueck.de"', html)
        self.assertIn("<li>a</li>", html)

    def test_markdown_single_newline_becomes_space_not_br(self):
        # I3: a hard-wrapped paragraph must render like the previous
        # react-markdown client rendering — a single newline is just
        # whitespace; only a blank line starts a new paragraph.
        from catalog.richtext import markdown_to_html

        html = markdown_to_html("Zeile eins\nZeile zwei")
        self.assertNotIn("<br", html)
        self.assertEqual(html.count("<p>"), 1)
        collapsed = " ".join(html.replace("<p>", "").replace("</p>", "").split())
        self.assertEqual(collapsed, "Zeile eins Zeile zwei")

    def test_markdown_heading_remap(self):
        # I3: headings the allowlist doesn't keep (h1, h4-h6) are remapped
        # rather than stripped down to plain text.
        from catalog.richtext import markdown_to_html

        self.assertEqual(markdown_to_html("# Titel"), "<h2>Titel</h2>")
        self.assertEqual(markdown_to_html("#### Klein"), "<h3>Klein</h3>")
        self.assertEqual(markdown_to_html("##### Kleiner"), "<h3>Kleiner</h3>")
        self.assertEqual(markdown_to_html("###### Am kleinsten"), "<h3>Am kleinsten</h3>")

    def test_plain_to_html_escapes_and_breaks(self):
        from catalog.richtext import plain_to_html

        html = plain_to_html("Erdgeschoss <links>\nRaum 1\n\nZweiter Absatz")
        self.assertEqual(html, "<p>Erdgeschoss &lt;links&gt;<br>Raum 1</p><p>Zweiter Absatz</p>")

    def test_looks_like_html(self):
        from catalog.richtext import looks_like_html

        self.assertTrue(looks_like_html("<p>x</p>"))
        self.assertTrue(looks_like_html("<h2>Section</h2>"))
        self.assertFalse(looks_like_html("a < b and c > d"))
        self.assertFalse(looks_like_html("## Markdown"))

    def test_looks_like_html_ignores_inline_br_in_markdown(self):
        # M2: a Markdown source may legitimately contain an inline "<br>"
        # without becoming "HTML" — only a leading allowlisted block tag
        # (p/h2/h3/ul/ol) counts.
        from catalog.richtext import looks_like_html

        self.assertFalse(looks_like_html("Zeile eins<br>Zeile zwei"))
        self.assertFalse(looks_like_html("<br>Am Zeilenanfang"))

    def test_html_to_text(self):
        from catalog.richtext import html_to_text

        text = html_to_text(
            '<p>Eingang <strong>Nord</strong></p><ul><li>2. OG</li><li>Raum 5</li></ul>'
            '<p><a href="https://x.de/plan">Lageplan</a></p>'
        )
        self.assertEqual(text, "Eingang Nord\n- 2. OG\n- Raum 5\nLageplan (https://x.de/plan)")


class CleanRichEmptyContentTests(SimpleTestCase):
    """M1: an editor left with no visible content should store "" rather
    than markup like "<p></p>"."""

    def test_empty_paragraph_becomes_empty_string(self):
        from catalog.richtext import clean_rich

        self.assertEqual(clean_rich("<p></p>"), "")
        self.assertEqual(clean_rich("<p><br></p>"), "")
        self.assertEqual(clean_rich("<p>   </p>"), "")
        self.assertEqual(clean_rich("<p></p><p><br></p>"), "")

    def test_image_only_content_is_kept(self):
        from catalog.richtext import clean_rich

        html = clean_rich('<p><img src="/media/rich/a.png" alt=""></p>')
        self.assertIn("<img", html)

    def test_actual_text_is_kept(self):
        from catalog.richtext import clean_rich

        self.assertEqual(clean_rich("<p>ok</p>"), "<p>ok</p>")


class RichFieldSanitizeTests(APITestCase):
    """Rich-HTML fields are sanitized on save (#5) — the backend is the
    security boundary for whatever the rich-text editor sends."""

    DIRTY = '<p onclick="x()">ok</p><script>alert(1)</script><img src="https://evil.example/a.png">'
    FORMATTED = '<h2>Title</h2><p><strong>bold</strong></p><p><a href="https://uni-osnabrueck.de">link</a></p>'

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )

    def assertClean(self, value):
        self.assertIn("<p>ok</p>", value)
        self.assertNotIn("script", value)
        self.assertNotIn("onclick", value)
        self.assertNotIn("evil.example", value)

    def test_page_body_sanitized_on_save(self):
        page = Page.objects.create(slug="rt-page", title="RT", body="x")
        self.client.force_login(self.admin)
        res = self.client.patch(
            f"/api/manage/pages/{page.id}/",
            {"body_de": self.DIRTY, "body_en": self.FORMATTED},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        page.refresh_from_db()
        self.assertClean(page.body_de)
        self.assertIn("<strong>bold</strong>", page.body_en)
        self.assertIn("<h2>Title</h2>", page.body_en)
        self.assertIn('href="https://uni-osnabrueck.de"', page.body_en)

    def test_welcome_text_sanitized_on_save(self):
        from .models import WelcomeSetting

        self.client.force_login(self.admin)
        res = self.client.put(
            "/api/manage/welcome-setting/",
            {"text": self.DIRTY},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertClean(WelcomeSetting.load().text)

    def test_pool_description_and_directions_sanitized_on_save(self):
        pool = ResourcePool.objects.create(name="RT Pool", pool_id="RTPool")
        self.client.force_login(self.admin)
        res = self.client.patch(
            f"/api/manage/pools/{pool.id}/",
            {"description_de": self.DIRTY, "directions_en": self.FORMATTED},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        pool.refresh_from_db()
        self.assertClean(pool.description_de)
        self.assertIn("<strong>bold</strong>", pool.directions_en)
        self.assertIn("<h2>Title</h2>", pool.directions_en)
        self.assertIn('href="https://uni-osnabrueck.de"', pool.directions_en)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RichImageUploadApiTests(APITestCase):
    """POST /api/manage/rich-images/ — admin-only image upload for rich text (#5)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.borrower = User.objects.create_user(username="user")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.lender = User.objects.create_user(username="lender")
        make_lender(self.lender, self.pool)

    def _png(self, name="pic.png"):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buffer = BytesIO()
        Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def test_lender_forbidden(self):
        self.client.force_login(self.lender)
        response = self.client.post(
            "/api/manage/rich-images/",
            {"file": self._png()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)

    def test_borrower_forbidden(self):
        self.client.force_login(self.borrower)
        response = self.client.post(
            "/api/manage/rich-images/",
            {"file": self._png()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)

    def test_rejects_non_image(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        bad = SimpleUploadedFile("note.txt", b"hello", content_type="text/plain")
        response = self.client.post(
            "/api/manage/rich-images/",
            {"file": bad},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_oversized_image(self):
        from catalog import rich_images

        self.client.force_login(self.admin)
        with patch.object(rich_images, "RICH_IMAGE_MAX_BYTES", 10):
            response = self.client.post(
                "/api/manage/rich-images/",
                {"file": self._png()},
                format="multipart",
            )
        self.assertEqual(response.status_code, 400)

    def test_admin_upload_returns_relative_media_url(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            "/api/manage/rich-images/",
            {"file": self._png()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        url = response.data["url"]
        self.assertTrue(url.startswith("/media/rich/"), url)
        self.assertTrue(url.endswith(".png"), url)
        self.assertTrue(default_storage.exists(url.removeprefix("/media/")))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RichImageHardeningTests(APITestCase):
    """#43: the upload re-encodes images (real format, no metadata, bomb guard)."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)

    def _upload(self, data, name, content_type="image/png"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(
            "/api/manage/rich-images/",
            {"file": SimpleUploadedFile(name, data, content_type=content_type)},
            format="multipart",
        )

    def _stored(self, response):
        from PIL import Image

        name = response.data["url"].removeprefix("/media/")
        with default_storage.open(name) as fh:
            data = fh.read()
        return name, Image.open(io.BytesIO(data))

    def _bytes(self, img, **kwargs):
        buffer = io.BytesIO()
        img.save(buffer, **kwargs)
        return buffer.getvalue()

    def test_real_format_decides_extension(self):
        from PIL import Image

        data = self._bytes(Image.new("RGB", (8, 8), (1, 2, 3)), format="PNG")
        response = self._upload(data, "evil.jpg", "image/jpeg")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["url"].endswith(".png"))

    def test_exif_and_gps_are_stripped(self):
        from PIL import Image

        img = Image.new("RGB", (8, 8), (1, 2, 3))
        exif = Image.Exif()
        exif[0x010F] = "Camera Inc"
        exif[0x8825] = {1: "N", 2: (52.0, 16.0, 0.0), 3: "E", 4: (8.0, 2.0, 0.0)}
        data = self._bytes(img, format="JPEG", exif=exif.tobytes())
        self.assertTrue(Image.open(io.BytesIO(data)).getexif())  # sanity
        response = self._upload(data, "photo.jpg", "image/jpeg")
        self.assertEqual(response.status_code, 201)
        name, stored = self._stored(response)
        self.assertTrue(name.endswith(".jpg"))
        self.assertEqual(len(stored.getexif()), 0)
        self.assertEqual(dict(stored.getexif().get_ifd(0x8825)), {})

    def test_exif_orientation_is_applied(self):
        from PIL import Image

        exif = Image.Exif()
        exif[0x0112] = 6
        data = self._bytes(
            Image.new("RGB", (20, 10), (1, 2, 3)), format="JPEG", exif=exif.tobytes()
        )
        response = self._upload(data, "rot.jpg", "image/jpeg")
        self.assertEqual(response.status_code, 201)
        _, stored = self._stored(response)
        self.assertEqual(stored.size, (10, 20))
        self.assertEqual(len(stored.getexif()), 0)

    def test_animated_gif_keeps_frames(self):
        from PIL import Image

        frames = [
            Image.new("RGB", (6, 6), c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))
        ]
        data = self._bytes(
            frames[0], format="GIF", save_all=True, append_images=frames[1:],
            duration=80, loop=0,
        )
        self.assertEqual(Image.open(io.BytesIO(data)).n_frames, 3)
        response = self._upload(data, "a.gif", "image/gif")
        self.assertEqual(response.status_code, 201)
        name, stored = self._stored(response)
        self.assertTrue(name.endswith(".gif"))
        self.assertEqual(getattr(stored, "n_frames", 1), 3)

    def test_too_many_frames_rejected(self):
        from catalog import rich_images
        from PIL import Image

        frames = [Image.new("RGB", (2, 2), (i, 0, 0)) for i in range(5)]
        data = self._bytes(frames[0], format="GIF", save_all=True, append_images=frames[1:])
        with patch.object(rich_images, "RICH_IMAGE_MAX_FRAMES", 3):
            self.assertEqual(self._upload(data, "a.gif", "image/gif").status_code, 400)
        with patch.object(rich_images, "RICH_IMAGE_MAX_TOTAL_PIXELS", 10):
            self.assertEqual(self._upload(data, "a.gif", "image/gif").status_code, 400)

    def test_animated_webp_keeps_durations_and_loop(self):
        from PIL import Image

        frames = [
            Image.new("RGB", (6, 6), c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))
        ]
        data = self._bytes(
            frames[0], format="WEBP", save_all=True, append_images=frames[1:],
            duration=[50, 120, 300], loop=3,
        )
        response = self._upload(data, "a.webp", "image/webp")
        self.assertEqual(response.status_code, 201)
        _, stored = self._stored(response)
        self.assertEqual(stored.n_frames, 3)
        self.assertEqual(stored.info.get("loop"), 3)
        durations = []
        for n in range(3):
            stored.seek(n)
            stored.load()
            durations.append(stored.info["duration"])
        self.assertEqual(durations, [50, 120, 300])

    def test_gif_without_loop_stays_without_loop(self):
        from PIL import Image

        frames = [Image.new("RGB", (6, 6), c) for c in ((255, 0, 0), (0, 255, 0))]
        data = self._bytes(frames[0], format="GIF", save_all=True,
                           append_images=frames[1:], duration=80)
        self.assertNotIn("loop", Image.open(io.BytesIO(data)).info)
        response = self._upload(data, "a.gif", "image/gif")
        _, stored = self._stored(response)
        self.assertNotIn("loop", stored.info)

    def test_gif_comment_is_dropped(self):
        from PIL import Image

        data = self._bytes(Image.new("RGB", (6, 6), (9, 9, 9)), format="GIF", comment=b"secret")
        self.assertEqual(Image.open(io.BytesIO(data)).info.get("comment"), b"secret")
        _, stored = self._stored(self._upload(data, "a.gif", "image/gif"))
        self.assertNotIn("comment", stored.info)

    def test_mpo_is_accepted_as_jpeg(self):
        from PIL import Image

        a = Image.new("RGB", (8, 8), (1, 2, 3))
        b = Image.new("RGB", (8, 8), (3, 2, 1))
        data = self._bytes(a, format="MPO", save_all=True, append_images=[b])
        self.assertEqual(Image.open(io.BytesIO(data)).format, "MPO")
        response = self._upload(data, "p.jpg", "image/jpeg")
        self.assertEqual(response.status_code, 201)
        name, stored = self._stored(response)
        self.assertTrue(name.endswith(".jpg"))
        self.assertEqual(stored.format, "JPEG")

    def test_pixel_limit_rejected(self):
        from catalog import rich_images
        from PIL import Image

        data = self._bytes(Image.new("RGB", (20, 20)), format="PNG")
        with patch.object(rich_images, "RICH_IMAGE_MAX_PIXELS", 100):
            response = self._upload(data, "big.png")
        self.assertEqual(response.status_code, 400)

    def test_non_image_rejected(self):
        response = self._upload(b"<svg></svg>", "x.png", "image/png")
        self.assertEqual(response.status_code, 400)

    def test_oversized_rejected(self):
        from catalog import rich_images
        from PIL import Image

        data = self._bytes(Image.new("RGB", (8, 8)), format="PNG")
        with patch.object(rich_images, "RICH_IMAGE_MAX_BYTES", 10):
            response = self._upload(data, "x.png")
        self.assertEqual(response.status_code, 400)

    def test_non_admin_forbidden(self):
        from PIL import Image

        self.client.force_login(User.objects.create_user(username="plain"))
        data = self._bytes(Image.new("RGB", (8, 8)), format="PNG")
        self.assertEqual(self._upload(data, "x.png").status_code, 403)


    XMP_GPS = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" '
        b'exif:GPSLatitude="52,16.0N" exif:GPSLongitude="8,2.0E"/>'
        b"</rdf:RDF></x:xmpmeta>"
    )

    def _stored_bytes(self, response):
        name = response.data["url"].removeprefix("/media/")
        with default_storage.open(name) as fh:
            return fh.read()

    def _assert_no_xmp(self, data, fmt, content_type, **kwargs):
        from PIL import Image

        self.assertIn(b"GPSLatitude", data)  # sanity: the source carries it
        response = self._upload(data, f"x.{fmt}", content_type)
        self.assertEqual(response.status_code, 201)
        stored = self._stored_bytes(response)
        self.assertNotIn(b"GPSLatitude", stored)
        self.assertNotIn(b"xmpmeta", stored)
        self.assertNotIn("xmp", Image.open(io.BytesIO(stored)).info)

    def test_xmp_dropped_from_jpeg(self):
        from PIL import Image

        data = self._bytes(Image.new("RGB", (8, 8), (1, 2, 3)), format="JPEG",
                           xmp=self.XMP_GPS)
        self._assert_no_xmp(data, "jpg", "image/jpeg")

    def test_xmp_dropped_from_webp(self):
        from PIL import Image

        data = self._bytes(Image.new("RGB", (8, 8), (1, 2, 3)), format="WEBP",
                           xmp=self.XMP_GPS)
        self._assert_no_xmp(data, "webp", "image/webp")

    def test_xmp_dropped_from_animated_webp(self):
        from PIL import Image

        frames = [Image.new("RGB", (8, 8), (i * 40, 0, 0)) for i in range(3)]
        data = self._bytes(frames[0], format="WEBP", save_all=True,
                           append_images=frames[1:], duration=50, xmp=self.XMP_GPS)
        self._assert_no_xmp(data, "webp", "image/webp")

    def test_xmp_dropped_from_png(self):
        from PIL import Image, PngImagePlugin

        info = PngImagePlugin.PngInfo()
        info.add_itxt("XML:com.adobe.xmp", self.XMP_GPS.decode())
        data = self._bytes(Image.new("RGB", (8, 8), (1, 2, 3)), format="PNG", pnginfo=info)
        self._assert_no_xmp(data, "png", "image/png")

    def _icc(self):
        from PIL import ImageCms

        return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    def test_icc_profile_kept_for_jpeg_and_webp(self):
        from PIL import Image

        icc = self._icc()
        for fmt, ct in (("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
            with self.subTest(fmt=fmt):
                data = self._bytes(Image.new("RGB", (8, 8), (1, 2, 3)), format=fmt,
                                   icc_profile=icc)
                response = self._upload(data, "c.img", ct)
                self.assertEqual(response.status_code, 201)
                _, stored = self._stored(response)
                self.assertEqual(stored.info.get("icc_profile"), icc)

    @staticmethod
    def _webp_chunks(data):
        pos, chunks = 12, []
        while pos + 8 <= len(data):
            chunks.append(data[pos:pos + 4])
            size = int.from_bytes(data[pos + 4:pos + 8], "little")
            pos += 8 + size + (size & 1)
        return chunks

    def test_lossless_webp_stays_lossless(self):
        from PIL import Image

        img = Image.effect_noise((32, 32), 64).convert("RGB")
        for extra in ({}, {"icc_profile": self._icc()}):  # simple and VP8X file
            with self.subTest(extended=bool(extra)):
                data = self._bytes(img, format="WEBP", lossless=True, **extra)
                response = self._upload(data, "l.webp", "image/webp")
                self.assertEqual(response.status_code, 201)
                stored = self._stored_bytes(response)
                self.assertIn(b"VP8L", self._webp_chunks(stored))
                self.assertEqual(
                    list(Image.open(io.BytesIO(stored)).get_flattened_data()),
                    list(img.get_flattened_data()),
                )

    def test_lossy_webp_stays_lossy(self):
        from PIL import Image

        data = self._bytes(Image.new("RGB", (16, 16), (9, 9, 9)), format="WEBP", quality=50)
        response = self._upload(data, "q.webp", "image/webp")
        self.assertEqual(response.status_code, 201)
        chunks = self._webp_chunks(self._stored_bytes(response))
        self.assertIn(b"VP8 ", chunks)
        self.assertNotIn(b"VP8L", chunks)

    def test_webp_lossless_detection(self):
        from catalog.rich_images import _webp_is_lossless

        self.assertFalse(_webp_is_lossless(b""))
        self.assertFalse(_webp_is_lossless(b"RIFF\0\0\0\0WEBPVP8 "))
        self.assertTrue(_webp_is_lossless(b"RIFF\0\0\0\0WEBPVP8L\0\0\0\0"))
        vp8x = b"VP8X" + (10).to_bytes(4, "little") + b"\0" * 10
        self.assertTrue(_webp_is_lossless(b"RIFF\0\0\0\0WEBP" + vp8x + b"VP8L\0\0\0\0"))
        self.assertFalse(_webp_is_lossless(b"RIFF\0\0\0\0WEBP" + vp8x + b"VP8 \0\0\0\0"))

    def test_apng_is_stored_as_first_frame(self):
        from PIL import Image

        frames = [Image.new("RGB", (8, 8), c) for c in ((255, 0, 0), (0, 255, 0))]
        data = self._bytes(frames[0], format="PNG", save_all=True,
                           append_images=frames[1:], duration=100)
        self.assertEqual(Image.open(io.BytesIO(data)).n_frames, 2)  # sanity
        response = self._upload(data, "a.png", "image/png")
        self.assertEqual(response.status_code, 201)
        _, stored = self._stored(response)
        self.assertEqual(getattr(stored, "n_frames", 1), 1)
        self.assertEqual(stored.convert("RGB").getpixel((0, 0)), (255, 0, 0))

class RichMediaNamesTests(SimpleTestCase):
    def test_parses_relative_and_absolute_urls(self):
        from catalog.richtext import rich_media_names

        html = (
            '<p><img src="/media/rich/x.png"></p>'
            '<img src="https://example.org/media/rich/y.jpg" alt="a">'
            "<img src='http://h/media/rich/z.webp'>"
            '<img src="/media/other/q.png"><img src="/static/rich/w.png">'
        )
        self.assertEqual(
            rich_media_names(html), {"rich/x.png", "rich/y.jpg", "rich/z.webp"}
        )

    def test_normalises_like_the_browser(self):
        from catalog.richtext import rich_media_names

        cases = {
            '<img src="/media/rich/%61bc.png">': {"rich/abc.png"},
            '<img src="/media/./rich/abc.png">': {"rich/abc.png"},
            '<img src="/media//rich/abc.png">': {"rich/abc.png"},
            '<img src="/media/x/../rich/abc.png">': {"rich/abc.png"},
            '<img src="/media/rich/a&amp;b.png">': {"rich/a&b.png"},
            '<img src="/media/rich/abc.png?v=1#top">': {"rich/abc.png"},
            '<img src=/media/rich/abc.png alt=x>': {"rich/abc.png"},
        }
        for html, expected in cases.items():
            with self.subTest(html=html):
                self.assertEqual(rich_media_names(html), expected)

    def test_ignores_urls_escaping_rich(self):
        from catalog.richtext import rich_media_names

        for src in ("/media/rich/../products/x.png", "/media/rich/", "/media/rich",
                    "//media/rich/x.png", "/media/rich/%2e%2e/branding/l.png",
                    "/media/richer/x.png", "media/rich/x.png", "/static/media/rich/x.png"):
            with self.subTest(src=src):
                self.assertEqual(rich_media_names(f'<img src="{src}">'), set())

    def test_text_outside_attributes_is_ignored(self):
        from catalog.richtext import rich_media_names

        self.assertEqual(rich_media_names("<p>see /media/rich/x.png</p>"), set())
        self.assertEqual(rich_media_names('<img data-src="/media/rich/x.png">'), set())

    def test_replace_rich_media_rewrites_to_canonical(self):
        from catalog.richtext import replace_rich_media

        html = ('<img src="/media/./rich/a.png" alt="1"><img src="/media/rich/%61.png">'
                "<img src='/media/rich/b.png'><a href=\"/media/rich/a.png\">a</a>")
        self.assertEqual(
            replace_rich_media(html, {"rich/a.png": "rich/a_X.png"}),
            '<img src="/media/rich/a_X.png" alt="1"><img src="/media/rich/a_X.png">'
            "<img src='/media/rich/b.png'><a href=\"/media/rich/a_X.png\">a</a>",
        )

    def test_empty(self):
        from catalog.richtext import rich_media_names

        self.assertEqual(rich_media_names(""), set())
        self.assertEqual(rich_media_names(None), set())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class CleanupRichImagesTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        import os

        self.os = os

    def _file(self, name, age_days):
        from django.core.files.base import ContentFile

        default_storage.save(f"rich/{name}", ContentFile(b"x"))
        path = default_storage.path(f"rich/{name}")
        ts = (timezone.now() - timedelta(days=age_days)).timestamp()
        self.os.utime(path, (ts, ts))

    def _run(self, *args):
        out = io.StringIO()
        call_command("cleanup_rich_images", *args, stdout=out)
        return out.getvalue()

    def test_deletes_only_old_unreferenced(self):
        pool = ResourcePool.objects.create(name="P", pool_id="P")
        pool.description_en = '<p><img src="/media/rich/pool.png"></p>'
        pool.save()
        pool.soft_delete()  # trashed pool still counts
        page = Page.objects.create(slug="s", title="S", body="")
        page.body_en = '<p><img src="/media/rich/page.png"></p>'
        page.save()
        for name in ("pool.png", "page.png", "orphan-old.png"):
            self._file(name, 30)
        self._file("orphan-new.png", 1)
        out = self._run()
        self.assertIn("orphan-old.png", out)
        self.assertTrue(default_storage.exists("rich/pool.png"))
        self.assertTrue(default_storage.exists("rich/page.png"))
        self.assertTrue(default_storage.exists("rich/orphan-new.png"))
        self.assertFalse(default_storage.exists("rich/orphan-old.png"))

    def test_dry_run_deletes_nothing(self):
        self._file("orphan-old.png", 30)
        out = self._run("--dry-run")
        self.assertIn("orphan-old.png", out)
        self.assertTrue(default_storage.exists("rich/orphan-old.png"))

    def test_days_option(self):
        self._file("a.png", 3)
        self._run("--days", "2")
        self.assertFalse(default_storage.exists("rich/a.png"))

    def test_non_canonical_reference_keeps_file(self):
        page = Page.objects.create(slug="nc", title="NC", body="")
        page.body_en = (
            '<p><img src="/media/./rich/dot.png"><img src="/media/rich/%65nc.png">'
            '<img src="/media//rich/dbl.png"><img src="/media/x/../rich/up.png">'
            '<img src="/media/rich/a&amp;b.png"></p>'
        )
        page.save()
        for name in ("dot.png", "enc.png", "dbl.png", "up.png", "a&b.png", "gone.png"):
            self._file(name, 30)
        self._run()
        for name in ("dot.png", "enc.png", "dbl.png", "up.png", "a&b.png"):
            self.assertTrue(default_storage.exists(f"rich/{name}"), name)
        self.assertFalse(default_storage.exists("rich/gone.png"))

    def test_negative_days_rejected(self):
        from django.core.management.base import CommandError

        self._file("keep.png", 30)
        with self.assertRaises(CommandError):
            self._run("--days", "-1")
        self.assertTrue(default_storage.exists("rich/keep.png"))

    def test_absolute_media_url_rejected(self):
        from django.core.management.base import CommandError

        self._file("keep.png", 30)
        for url in ("https://cdn.example.org/media/", "http://cdn/media/", "//cdn/media/"):
            with self.subTest(url=url), override_settings(MEDIA_URL=url):
                with self.assertRaises(CommandError):
                    self._run()
        self.assertTrue(default_storage.exists("rich/keep.png"))


class RichTextMigrationTests(TestCase):
    """Migration 0047 converts existing rich-text fields to HTML (#5): CMS
    page bodies and the welcome text (Markdown), pool description/directions
    (plain text). Already-HTML content that is already sanitized is left
    byte-identical; already-HTML content that still carries unsafe markup is
    re-sanitized rather than passed through (I2)."""

    def _forwards(self):
        import importlib

        from django.apps import apps

        mod = importlib.import_module("catalog.migrations.0047_rich_text_html")
        mod.forwards(apps, None)

    def test_page_markdown_body_becomes_html(self):
        page = Page.objects.create(slug="migr-page", title="Test", body_de="**fett**")
        self._forwards()
        page.refresh_from_db()
        self.assertIn("<strong>fett</strong>", page.body_de)

    def test_already_html_page_body_is_untouched(self):
        html = "<p>Schon <strong>HTML</strong></p>"
        page = Page.objects.create(slug="migr-page-html", title="Test", body_de=html)
        self._forwards()
        page.refresh_from_db()
        self.assertEqual(page.body_de, html)

    def test_welcome_text_markdown_becomes_html(self):
        welcome = WelcomeSetting.load()
        welcome.text = "## Willkommen"
        welcome.save()
        self._forwards()
        welcome.refresh_from_db()
        self.assertIn("<h2>Willkommen</h2>", welcome.text)

    def test_pool_plain_directions_becomes_html(self):
        pool = ResourcePool.objects.create(
            name="Migr Pool", pool_id="migr-pool", directions_de="EG\nRaum 1"
        )
        self._forwards()
        pool.refresh_from_db()
        self.assertEqual(pool.directions_de, "<p>EG<br>Raum 1</p>")

    def test_second_run_changes_nothing_further(self):
        pool = ResourcePool.objects.create(
            name="Migr Pool 2", pool_id="migr-pool-2", directions_de="EG\nRaum 1"
        )
        self._forwards()
        pool.refresh_from_db()
        converted = pool.directions_de
        self._forwards()
        pool.refresh_from_db()
        self.assertEqual(pool.directions_de, converted)

    def test_already_html_pool_description_with_unsafe_markup_is_cleaned(self):
        # I2: this value is already HTML (so it's not run through
        # plain_to_html), but it still carries markup the allowlist rejects
        # — e.g. written straight to the DB before the model-level save()
        # sanitization (RichHtmlModelMixin) existed. QuerySet.update()
        # bypasses save() (like a raw SQL write would), so this reproduces
        # that pre-existing-data case without the live model cleaning it
        # first.
        pool = ResourcePool.objects.create(name="Migr Pool 3", pool_id="migr-pool-3")
        ResourcePool.all_objects.filter(pk=pool.pk).update(
            description_de='<p onclick="x()">a</p><script>b</script>'
        )
        self._forwards()
        pool.refresh_from_db()
        self.assertEqual(pool.description_de, "<p>a</p>")

    def test_second_run_of_unsafe_html_cleanup_is_idempotent(self):
        pool = ResourcePool.objects.create(name="Migr Pool 4", pool_id="migr-pool-4")
        ResourcePool.all_objects.filter(pk=pool.pk).update(
            description_de='<p onclick="x()">a</p><script>b</script>'
        )
        self._forwards()
        pool.refresh_from_db()
        cleaned = pool.description_de
        self._forwards()
        pool.refresh_from_db()
        self.assertEqual(pool.description_de, cleaned)


class TransferRichTextTests(APITestCase):
    """The ZIP import normalises rich fields the same way the migration does
    (#5): plain pool directions become HTML; already-HTML content is
    sanitized (script tags stripped)."""

    def _archive_with_directions(self, directions):
        import io
        import json
        import zipfile

        from catalog.transfer import build_archive

        pool = ResourcePool.objects.create(name="Rich Pool", pool_id="rich-pool")
        archive = build_archive("pool", pool=pool)
        zin = zipfile.ZipFile(io.BytesIO(archive))
        manifest = json.loads(zin.read("manifest.json"))
        manifest["resource_pools"][0]["directions"] = directions
        manifest["resource_pools"][0]["directions_de"] = directions
        manifest["resource_pools"][0]["directions_en"] = directions
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == "manifest.json":
                    zout.writestr(item, json.dumps(manifest))
                else:
                    zout.writestr(item, zin.read(item.filename))
        return out.getvalue()

    def test_import_converts_plain_directions_to_html(self):
        import io

        from catalog.transfer import import_archive

        archive = self._archive_with_directions("EG\nRaum 1")
        import_archive(io.BytesIO(archive))
        pool = ResourcePool.objects.get(pool_id="rich-pool")
        self.assertEqual(pool.directions, "<p>EG<br>Raum 1</p>")

    def test_import_sanitizes_html_directions(self):
        import io

        from catalog.transfer import import_archive

        archive = self._archive_with_directions(
            "<p>Eingang Nord</p><script>alert(1)</script>"
        )
        import_archive(io.BytesIO(archive))
        pool = ResourcePool.objects.get(pool_id="rich-pool")
        self.assertIn("Eingang Nord", pool.directions)
        self.assertNotIn("<script", pool.directions)


class RichHtmlModelSaveTests(TestCase):
    """I1: rich-HTML fields are sanitized at the model level too, not just
    through the DRF serializer mixin — the Django admin, a data import, or a
    plain shell/ORM caller all go through Model.save() and must not be able
    to store unsafe markup."""

    DIRTY = '<img src=x onerror=alert(1)><script>alert(2)</script><p>ok</p>'

    def assertClean(self, value):
        self.assertIn("<p>ok</p>", value)
        self.assertNotIn("<script", value)
        self.assertNotIn("onerror", value)

    def test_page_body_sanitized_on_create(self):
        page = Page.objects.create(slug="orm-page", title="ORM", body_de=self.DIRTY)
        page.refresh_from_db()
        self.assertClean(page.body_de)

    def test_page_body_sanitized_on_update_fields_save(self):
        page = Page.objects.create(slug="orm-page-2", title="ORM", body_de="x")
        page.body_de = self.DIRTY
        page.save(update_fields=["body_de"])
        page.refresh_from_db()
        self.assertClean(page.body_de)

    def test_resourcepool_description_and_directions_sanitized_on_save(self):
        pool = ResourcePool.objects.create(
            name="ORM Pool", pool_id="orm-pool",
            description_de=self.DIRTY, directions_de=self.DIRTY,
        )
        pool.refresh_from_db()
        self.assertClean(pool.description_de)
        self.assertClean(pool.directions_de)

    def test_welcomesetting_text_sanitized_on_save(self):
        welcome = WelcomeSetting.load()
        welcome.text = self.DIRTY
        welcome.save()
        welcome.refresh_from_db()
        self.assertClean(welcome.text)

    def test_update_fields_only_cleans_the_named_fields(self):
        # A save() naming only one rich field must not skip cleaning it, nor
        # reach into a sibling rich field that wasn't part of this save.
        page = Page.objects.create(slug="orm-page-3", title="ORM", body_de="a", body_en="b")
        page.body_de = self.DIRTY
        page.body_en = self.DIRTY  # deliberately not included below
        page.save(update_fields=["body_de", "updated_at"])
        page.refresh_from_db()
        self.assertClean(page.body_de)
        self.assertEqual(page.body_en, "b")


class RichHtmlAdminSaveTests(TestCase):
    """I1: the Django admin change form writes through Model.save(), which
    must sanitize exactly like the API/serializer path does."""

    DIRTY_DE = '<p onclick="x()">ok</p><script>alert(1)</script>'
    FORMATTED_EN = '<p><strong>bold</strong></p>'

    def setUp(self):
        self.admin = User.objects.create_user(
            username="admin-rt", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)

    def test_page_admin_change_form_sanitizes_body(self):
        page = Page.objects.create(slug="admin-rt-page", title="T", body_de="old")
        response = self.client.post(
            reverse("admin:catalog_page_change", args=[page.id]),
            {
                "slug": "admin-rt-page",
                "title_de": "T",
                "title_en": "T",
                "body_de": self.DIRTY_DE,
                "body_en": self.FORMATTED_EN,
                "footer_order": 0,
                "show_in_footer": "on",
                "is_published": "on",
                "_save": "Save",
            },
        )
        # A redirect (302) is the normal "save succeeded" response; accept
        # 200 too in case validation errors leave a form unrelated to our
        # sanitize assertion, but still verify the field's stored value below.
        self.assertIn(response.status_code, (200, 302))
        page.refresh_from_db()
        self.assertIn("<p>ok</p>", page.body_de)
        self.assertNotIn("<script", page.body_de)
        self.assertNotIn("onclick", page.body_de)
        self.assertIn("<strong>bold</strong>", page.body_en)


class CategoriesFromTypesTests(SimpleTestCase):
    """catalog.structure.categories_from_types (#78): the ADR-0010 type
    navigation mapped to categories with the rules of migration 0052."""

    TYPES = [
        {"key": "cam", "name": "Camera", "position": 1},
        {"key": "mic", "name": "Microphone", "position": 0},
        {"key": "led", "name": "Light", "position": 1},
        {"key": "unused", "name": "Unused", "position": 0},
    ]

    def test_only_types_in_sections_by_position_then_name(self):
        from catalog.structure import categories_from_types

        converted, _ = categories_from_types(self.TYPES, [
            {"key": "s1", "types": ["led", "cam"], "type_order": []},
            {"key": "s2", "types": ["mic"], "type_order": ["mic"]},
        ])
        self.assertEqual(converted, ["mic", "cam", "led"])

    def test_section_order_then_missing_types_appended(self):
        from catalog.structure import categories_from_types

        _, sections = categories_from_types(self.TYPES, [
            {"key": "s1", "types": ["led", "cam", "mic"], "type_order": ["led", "x", "cam"]},
            {"key": "s2", "types": [], "type_order": ["cam"]},
        ])
        # Order entries outside the section are dropped; mic is appended in
        # type position order.
        self.assertEqual(sections, {"s1": ["led", "cam", "mic"], "s2": []})

    def test_unknown_type_keys_are_ignored(self):
        from catalog.structure import categories_from_types

        converted, sections = categories_from_types(self.TYPES, [
            {"key": "s1", "types": ["ghost", "cam"], "type_order": ["ghost"]},
        ])
        self.assertEqual(converted, ["cam"])
        self.assertEqual(sections, {"s1": ["cam"]})


class CategoriesToProductTypesMigrationTests(TransactionTestCase):
    """Data step 0049 (#20): run 0048 → 0050 on hand-built pre-migration data.

    0049 is irreversible, so the test steps back to 0047 manually: 0050 and
    0048 are unapplied for real, 0049 only fake-unapplied (no data step runs
    backwards). Only catalog moves: the lti/accounts migrations that depend
    on catalog 0071 just stay applied (0071/0072 only add ``ResourcePool.owner``
    and ``is_personal``).
    """

    BEFORE = ("catalog", "0047_rich_text_html")
    AFTER = ("catalog", "0050_remove_category")
    STEPS = (
        ("0076_privacy_data_register", False),
        ("0075_dataregisterack", False),
        ("0074_privacy_checkin", False),
        ("0073_product_checkin_release_minutes_and_more", False),
        ("0072_resourcepool_is_personal", False),
        ("0071_resourcepool_owner", False),
        ("0070_overdue_reminders", False),
        ("0069_category_constraint_names", False),
        ("0068_product_use_type", False),
        ("0067_remove_productset_image", False),
        ("0066_productset_gallery_categories", False),
        ("0065_productsetitem_quantity_check", False),
        ("0064_productset_image_rich_text", False),
        ("0063_productset_items", False),
        ("0062_pickup_reminder_send_time", False),
        ("0061_pickup_reminder", False),
        ("0060_remove_resourcepool_email_language", False),
        # #78 re-adds a ``catalog_category`` table: step back over it first.
        ("0059_resource_attributes", False),
        ("0058_resource_duration_limits", False),
        ("0057_product_rich_text", False),
        ("0056_remove_type_navigation", False),
        ("0055_category_unique_live_names", False),
        ("0054_dedupe_category_names", False),
        ("0053_section_categories_top_level", False),
        ("0052_product_types_to_categories", False),
        ("0051_category", False),
        ("0050_remove_category", False),
        ("0049_categories_to_product_types", True),
        ("0048_product_types_structure_fields", False),
    )

    def setUp(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        loader = executor.loader
        for name, fake in self.STEPS:
            # unapply() replays forwards from the state *before* the migration.
            state = loader.project_state(("catalog", name), at_end=False)
            executor.unapply_migration(
                state, loader.get_migration("catalog", name), fake=fake
            )
        self.old_apps = MigrationExecutor(connection).loader.project_state(
            self.BEFORE
        ).apps

    def tearDown(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(executor.loader.graph.leaf_nodes())

    def _migrate_forward(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            executor.migrate([self.AFTER])
        return out.getvalue()

    def test_sections_get_types_and_single_type_categories_hand_over(self):
        apps = self.old_apps
        PT = apps.get_model("catalog", "ProductType")
        Product = apps.get_model("catalog", "Product")
        Category = apps.get_model("catalog", "Category")
        OldSection = apps.get_model("catalog", "Section")
        now = timezone.now()

        def ptype(name, **kw):
            return PT.objects.create(name=name, name_de=name, **kw)

        def product(title, t, **kw):
            return Product.objects.create(title=title, title_de=title, product_type=t, **kw)

        # Single-type category's type already has a German description.
        ta = ptype("Alpha", description="Schon da", description_de="Schon da")
        tb, tc, td = ptype("beta"), ptype("Camera"), ptype("Delta")
        hidden = ptype("hidden")  # only in a trashed category
        for name in ("Zebra", "apple", "Mango"):  # never reached
            ptype(name)

        p1, p2, p3 = product("A1", ta), product("A2", ta), product("A3", ta)
        p_trashed = product("B-trashed", tb, deleted_at=now)
        q1, q2 = product("B1", tb), product("C1", tc)
        r1 = product("D1", td)
        h1 = product("H1", hidden)

        single = Category.objects.create(
            title="Single", title_de="Single", position=1,
            description="Beschreibung", description_de="Beschreibung",
            description_en="Description", image="categories/single.png",
            # p2 missing, p_trashed (other type) and a dangling id listed.
            product_order=[p3.pk, p_trashed.pk, p1.pk, 99999],
        )
        single.products.set([p1, p2, p3, p_trashed])
        multi = Category.objects.create(
            title="Multi", title_de="Multi", position=0,
            image="categories/multi.png", description_en="Multi text",
            product_order=[q2.pk, q1.pk],
        )
        multi.products.set([q1, q2])
        other = Category.objects.create(title="Other", title_de="Other", position=2)
        other.products.set([r1])
        trashed_cat = Category.objects.create(
            title="Trashed", title_de="Trashed", position=3, deleted_at=now,
            image="categories/trashed.png",
        )
        trashed_cat.products.set([h1])

        s1 = OldSection.objects.create(
            title="S1", title_de="S1", position=0,
            category_order=[multi.pk, single.pk],
        )
        s1.categories.set([single, multi])
        # "Other" is not in category_order → sorts after "Single".
        s2 = OldSection.objects.create(
            title="S2", title_de="S2", position=1, category_order=[single.pk],
        )
        s2.categories.set([other, single, trashed_cat])

        output = self._migrate_forward()
        self.assertIn("Product types replace categories", output)

        # Read back through the post-migration historical models: plain
        # columns, no modeltranslation accessors (``description`` would
        # otherwise resolve to the active language).
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        new_apps = MigrationExecutor(connection).loader.project_state(self.AFTER).apps
        NewSection = new_apps.get_model("catalog", "Section")
        types = {t.name: t for t in new_apps.get_model("catalog", "ProductType").objects.all()}
        s1, s2 = NewSection.objects.get(pk=s1.pk), NewSection.objects.get(pk=s2.pk)
        self.assertEqual(s1.product_type_order, [tc.pk, tb.pk, ta.pk])
        self.assertEqual(
            set(s1.product_types.values_list("pk", flat=True)), {ta.pk, tb.pk, tc.pk}
        )
        self.assertEqual(s2.product_type_order, [ta.pk, td.pk])
        self.assertEqual(
            set(s2.product_types.values_list("pk", flat=True)), {ta.pk, td.pk}
        )

        alpha = types["Alpha"]
        self.assertEqual(alpha.image.name, "categories/single.png")
        self.assertEqual(alpha.description_de, "Schon da")  # kept
        self.assertEqual(alpha.description, "Schon da")  # kept
        self.assertEqual(alpha.description_en, "Description")  # copied
        self.assertEqual(alpha.product_order, [p3.pk, p1.pk])
        # Multi-type and trashed categories hand nothing over.
        for name in ("beta", "Camera", "hidden"):
            self.assertFalse(types[name].image, name)
            self.assertFalse(types[name].description_en, name)
            self.assertEqual(types[name].product_order, [], name)
        # Single-type "Other" had nothing to copy.
        self.assertFalse(types["Delta"].image)
        self.assertEqual(types["Delta"].product_order, [])

        positions = sorted(types.values(), key=lambda t: t.position)
        self.assertEqual(
            [t.name for t in positions],
            ["Camera", "beta", "Alpha", "Delta", "apple", "hidden", "Mango", "Zebra"],
        )
        self.assertEqual([t.position for t in positions], list(range(8)))
        self.assertNotIn("catalog_category", connection.introspection.table_names())


class TransferRichImageTests(TestCase):
    """Rich-text images (#42) travel in the ZIP archive, and importing media
    neither duplicates files on re-import nor writes anything in a dry-run (#64)."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        from django.core.files.base import ContentFile

        from catalog.models import Page, WelcomeSetting

        for name, colour in (
            ("page-de.png", 1), ("page-en.png", 2), ("welcome.png", 3),
            ("pool.png", 4), ("pool-dir.png", 5), ("other-pool.png", 6),
        ):
            default_storage.save(f"rich/{name}", ContentFile(self._png(colour)))
        category = Category.objects.create(name="Camera")
        category.image.save("camera.png", ContentFile(self._png(9)), save=True)
        self.page = Page.objects.create(slug="about", title="About")
        self.page.body_de = '<p>de</p><p><img src="/media/rich/page-de.png" alt=""></p>'
        self.page.body_en = '<p>en</p><p><img src="/media/rich/page-en.png" alt=""></p>'
        self.page.save()
        WelcomeSetting.objects.create(
            text='<p>hi</p><p><img src="/media/rich/welcome.png" alt=""></p>'
        )
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        self.pool.description_en = '<p><img src="/media/rich/pool.png" alt=""></p>'
        self.pool.directions_de = '<p><img src="/media/rich/pool-dir.png" alt=""></p>'
        self.pool.save()
        self.pool2 = ResourcePool.objects.create(
            name="Studio", pool_id="studio",
            description='<p><img src="/media/rich/other-pool.png" alt=""></p>',
        )

    @staticmethod
    def _png(colour):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (colour * 20, 10, 10)).save(buffer, format="PNG")
        return buffer.getvalue()

    def _files(self):
        import os

        found = set()
        for root, _dirs, files in os.walk(self.media_root):
            for name in files:
                found.add(os.path.relpath(os.path.join(root, name), self.media_root))
        return found

    def _snapshot(self):
        import os

        return {
            name: open(os.path.join(self.media_root, name), "rb").read()
            for name in self._files()
        }

    @staticmethod
    def _names(archive):
        import zipfile

        return set(zipfile.ZipFile(io.BytesIO(archive)).namelist())

    def test_full_export_contains_rich_images(self):
        from catalog.transfer import build_archive

        names = self._names(build_archive("full"))
        for name in ("page-de", "page-en", "welcome", "pool", "pool-dir", "other-pool"):
            self.assertIn(f"media/rich/{name}.png", names)

    def test_pool_export_contains_only_that_pools_rich_images(self):
        from catalog.transfer import build_archive

        rich = {n for n in self._names(build_archive("pool", pool=self.pool))
                if n.startswith("media/rich/")}
        self.assertEqual(rich, {"media/rich/pool.png", "media/rich/pool-dir.png"})

    def test_import_into_empty_storage_restores_rich_images(self):
        from catalog.models import Page, WelcomeSetting
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        originals = self._snapshot()
        shutil.rmtree(self.media_root)
        import os
        os.makedirs(self.media_root)

        import_archive(io.BytesIO(archive))
        # Rich (#68) and category (#119) images are stored re-encoded.
        from catalog.rich_images import process_rich_image

        expected = {
            name: process_rich_image(data)[0] for name, data in originals.items()
        }
        self.assertEqual(self._snapshot(), expected)
        page = Page.objects.get(slug="about")
        self.assertIn('src="/media/rich/page-de.png"', page.body_de)
        self.assertIn('src="/media/rich/page-en.png"', page.body_en)
        self.assertIn('src="/media/rich/welcome.png"', WelcomeSetting.objects.get().text)
        pool = ResourcePool.objects.get(pool_id="digilab")
        self.assertIn('src="/media/rich/pool.png"', pool.description_en)
        self.assertIn('src="/media/rich/pool-dir.png"', pool.directions_de)

    def test_reimport_creates_no_new_files(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        before = self._files()
        summary = import_archive(io.BytesIO(archive))
        self.assertEqual(self._files(), before)
        self.assertEqual(summary["media"], 0)
        category = Category.objects.get(name="Camera")
        self.assertEqual(category.image.name, "categories/camera.png")

    def test_dry_run_writes_nothing_and_reports_would_be_media(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        before = self._snapshot()
        shutil.rmtree(self.media_root)
        import os
        os.makedirs(self.media_root)

        summary = import_archive(io.BytesIO(archive), dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(self._files(), set())
        # 6 rich images + the product type image would be written.
        self.assertEqual(summary["media"], len(before))
        self.assertEqual(summary["media"], 7)

    def test_dry_run_with_existing_files_leaves_storage_unchanged(self):
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        default_storage.delete("rich/welcome.png")
        before = self._snapshot()
        summary = import_archive(io.BytesIO(archive), dry_run=True)
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(summary["media"], 1)  # only the missing welcome image

    def test_name_collision_with_different_content_renames_and_rewrites_html(self):
        from django.core.files.base import ContentFile

        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        default_storage.delete("rich/page-en.png")
        default_storage.save("rich/page-en.png", ContentFile(b"not the same image"))

        summary = import_archive(io.BytesIO(archive))
        self.assertEqual(summary["media"], 1)
        new = self._files() - set(self._snapshot_names_before_collision())
        self.assertEqual(len(new), 1)
        new_name = new.pop()
        self.assertTrue(new_name.startswith("rich/page-en"))
        self.assertNotEqual(new_name, "rich/page-en.png")
        from catalog.rich_images import process_rich_image

        with default_storage.open(new_name, "rb") as fh:
            self.assertEqual(fh.read(), process_rich_image(self._png(2))[0])
        with default_storage.open("rich/page-en.png", "rb") as fh:
            self.assertEqual(fh.read(), b"not the same image")  # untouched
        page = Page.objects.get(slug="about")
        self.assertIn(f'src="/media/{new_name}"', page.body_en)
        self.assertNotIn("/media/rich/page-en.png", page.body_en)
        self.assertIn('src="/media/rich/page-de.png"', page.body_de)

    def _rebuild(self, archive, edit, extra=None):
        import json
        import zipfile

        zin = zipfile.ZipFile(io.BytesIO(archive))
        manifest = json.loads(zin.read("manifest.json"))
        edit(manifest)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zout:
            for item in zin.infolist():
                if item.filename == "manifest.json":
                    zout.writestr(item, json.dumps(manifest))
                else:
                    zout.writestr(item, zin.read(item.filename))
            for name, data in (extra or {}).items():
                zout.writestr(name, data)
        return io.BytesIO(out.getvalue())

    def test_malicious_media_paths_are_ignored(self):
        import os

        from catalog.transfer import build_archive, import_archive

        def edit(manifest):
            manifest["categories"][0]["image"] = "media/../x.png"
            manifest["resource_pools"][0]["image"] = "media/rich/a\0.png"
            manifest["resource_pools"][0]["description_en"] = (
                '<p><img src="/media/rich/../../y.png" alt=""></p>'
            )

        archive = self._rebuild(
            build_archive("full"), edit,
            extra={"media/../x.png": self._png(7), "media/rich/../../y.png": self._png(8)},
        )
        parent = os.path.dirname(self.media_root)
        outside_before = set(os.listdir(parent))
        Category.objects.filter(name="Camera").update(image="")
        before = self._snapshot()

        summary = import_archive(archive)  # no exception
        self.assertEqual(self._snapshot(), before)
        # Only images written by the import count: the parent is the shared
        # temp dir, where other processes (e.g. Docker's runc) come and go.
        created = set(os.listdir(parent)) - outside_before
        self.assertFalse({n for n in created if n.endswith(".png")}, created)
        self.assertEqual(summary["media"], 0)
        self.assertFalse(Category.objects.get(name="Camera").image)

    def test_rename_does_not_touch_similar_or_case_variant_names(self):
        from django.core.files.base import ContentFile

        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        default_storage.save("rich/a.png", ContentFile(self._png(10)))
        default_storage.save("rich/ab.png", ContentFile(self._png(11)))
        Page.objects.create(
            slug="similar", title="Similar",
            body_de='<p><img src="/media/rich/a.png" alt=""><img src="/media/rich/ab.png" alt="">'
                    '<img src="/media/RICH/A.PNG" alt=""></p>',
        )
        archive = build_archive("full")
        default_storage.delete("rich/a.png")
        default_storage.save("rich/a.png", ContentFile(b"other content"))

        import_archive(io.BytesIO(archive))  # case variant must not raise
        body = Page.objects.get(slug="similar").body_de
        self.assertNotIn('src="/media/rich/a.png"', body)
        self.assertRegex(body, r'src="/media/rich/a_\w+\.png"')
        self.assertIn('src="/media/rich/ab.png"', body)
        self.assertIn('src="/media/RICH/A.PNG"', body)

    def test_reference_missing_from_archive_leaves_html_unchanged(self):
        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        Page.objects.create(
            slug="missing", title="Missing",
            body_de='<p><img src="/media/rich/gone.png" alt=""></p>',
        )
        archive = build_archive("full")  # gone.png doesn't exist: not exported
        self.assertNotIn("media/rich/gone.png", self._names(archive))
        before = self._files()

        import_archive(io.BytesIO(archive))
        self.assertEqual(self._files(), before)
        self.assertIn('src="/media/rich/gone.png"', Page.objects.get(slug="missing").body_de)

    def _snapshot_names_before_collision(self):
        return {
            "rich/page-de.png", "rich/page-en.png", "rich/welcome.png",
            "rich/pool.png", "rich/pool-dir.png", "rich/other-pool.png",
            "categories/camera.png",
        }

    def test_directory_media_names_are_ignored(self):
        from django.core.files.base import ContentFile

        from catalog.transfer import _safe_media_name, build_archive, import_archive

        for name in (".", "rich", "products", "rich/", "rich/.", "./rich/x.png"):
            self.assertFalse(_safe_media_name(name), name)
        self.assertTrue(_safe_media_name("rich/x.png"))

        def edit(manifest):
            manifest["categories"][0]["image"] = "media/products"
            manifest["resource_pools"][0]["image"] = "media/rich"

        default_storage.save("products/p.png", ContentFile(self._png(12)))
        archive = self._rebuild(
            build_archive("full"), edit,
            extra={"media/products": self._png(7), "media/rich": self._png(8)},
        )
        before = self._snapshot()
        summary = import_archive(archive)  # no IsADirectoryError
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(summary["media"], 0)

    def test_storage_error_skips_the_file(self):
        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        shutil.rmtree(self.media_root)
        import os
        os.makedirs(self.media_root)
        with patch.object(default_storage, "save", side_effect=OSError("disk full")):
            summary = import_archive(io.BytesIO(archive))
        self.assertEqual(summary["media"], 0)
        self.assertTrue(Page.objects.filter(slug="about").exists())

    def test_rename_rewrites_non_canonical_references(self):
        import re

        from django.core.files.base import ContentFile

        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        default_storage.save("rich/nc.png", ContentFile(self._png(13)))
        Page.objects.create(
            slug="nc", title="NC",
            body_de='<p><img src="/media/./rich/nc.png" alt=""><img src="/media/rich/%6Ec.png" alt="">'
                    '<img src="/media/rich/nc.png" alt=""></p>',
        )
        archive = build_archive("full")
        self.assertIn("media/rich/nc.png", self._names(archive))
        default_storage.delete("rich/nc.png")
        default_storage.save("rich/nc.png", ContentFile(b"other content"))

        import_archive(io.BytesIO(archive))
        body = Page.objects.get(slug="nc").body_de
        new = re.findall(r'src="/media/(rich/nc_\w+\.png)"', body)
        self.assertEqual(len(new), 3)
        self.assertEqual(len(set(new)), 1)
        self.assertNotIn("/media/./rich/", body)
        from catalog.rich_images import process_rich_image

        with default_storage.open(new[0], "rb") as fh:
            self.assertEqual(fh.read(), process_rich_image(self._png(13))[0])

    # --- #68: archive rich images get the upload's validation + re-encode ---

    def _empty_storage(self):
        import os

        shutil.rmtree(self.media_root)
        os.makedirs(self.media_root)

    @staticmethod
    def _jpeg_with_gps():
        from PIL import Image

        exif = Image.Exif()
        exif[0x0110] = "Secret Phone"  # Model
        exif[0x8825] = {1: "N", 2: (52.0, 16.0, 30.0)}  # GPS IFD
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (200, 10, 10)).save(buffer, format="JPEG", exif=exif)
        data = buffer.getvalue()
        assert Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825)
        return data

    def _page_with(self, slug, name, data):
        from django.core.files.base import ContentFile

        from catalog.models import Page

        default_storage.save(f"rich/{name}", ContentFile(data))
        return Page.objects.create(
            slug=slug, title=slug, body_de=f'<p><img src="/media/rich/{name}" alt=""></p>',
        )

    def test_import_strips_exif_and_gps_from_rich_images(self):
        from PIL import Image

        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        self._page_with("gps", "photo.jpeg", self._jpeg_with_gps())
        archive = build_archive("full")
        self._empty_storage()

        summary = import_archive(io.BytesIO(archive))
        self.assertEqual(summary["skipped_media"], [])
        # ".jpeg" already names the JPEG format: the name is kept.
        with default_storage.open("rich/photo.jpeg", "rb") as fh:
            stored = Image.open(io.BytesIO(fh.read()))
        self.assertEqual(stored.format, "JPEG")
        self.assertNotIn("exif", stored.info)
        self.assertEqual(dict(stored.getexif()), {})
        self.assertIn('src="/media/rich/photo.jpeg"', Page.objects.get(slug="gps").body_de)

    def test_oversized_rich_image_is_skipped_before_decompression(self):
        from catalog import rich_images
        from catalog.transfer import build_archive, import_archive

        archive = build_archive("full")
        self._empty_storage()

        with patch.object(rich_images, "RICH_IMAGE_MAX_BYTES", 10):
            summary = import_archive(io.BytesIO(archive))
        self.assertIn("rich/page-de.png", summary["skipped_media"])
        self.assertFalse(default_storage.exists("rich/page-de.png"))
        self.assertFalse(any(f.startswith("rich/") for f in self._files()))

    def test_rich_image_formats_all_have_extensions(self):
        from catalog.rich_images import RICH_IMAGE_EXTENSIONS, RICH_IMAGE_FORMATS

        self.assertLessEqual(set(RICH_IMAGE_FORMATS.values()), set(RICH_IMAGE_EXTENSIONS))

    def test_invalid_rich_image_is_skipped_and_reported(self):
        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        self._page_with("bad", "bad.png", b"definitely not an image")
        archive = build_archive("full")
        self.assertIn("media/rich/bad.png", self._names(archive))
        self._empty_storage()

        summary = import_archive(io.BytesIO(archive))  # no exception
        self.assertEqual(summary["skipped_media"], ["rich/bad.png"])
        self.assertFalse(default_storage.exists("rich/bad.png"))
        self.assertEqual(summary["media"], 7)  # the valid ones still arrive
        self.assertIn('src="/media/rich/bad.png"', Page.objects.get(slug="bad").body_de)
        self.assertTrue(Page.objects.filter(slug="about").exists())

    def test_png_named_jpg_is_stored_as_png_and_html_rewritten(self):
        from PIL import Image

        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        self._page_with("mislabeled", "shot.jpg", self._png(14))
        archive = build_archive("full")
        self._empty_storage()

        import_archive(io.BytesIO(archive))
        self.assertFalse(default_storage.exists("rich/shot.jpg"))
        with default_storage.open("rich/shot.png", "rb") as fh:
            self.assertEqual(Image.open(io.BytesIO(fh.read())).format, "PNG")
        body = Page.objects.get(slug="mislabeled").body_de
        self.assertIn('src="/media/rich/shot.png"', body)
        self.assertNotIn("shot.jpg", body)

        # Importing the very same archive again writes nothing new.
        before = self._snapshot()
        summary = import_archive(io.BytesIO(archive))
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(summary["media"], 0)
        self.assertIn('src="/media/rich/shot.png"',
                      Page.objects.get(slug="mislabeled").body_de)

    def test_reimport_of_reencoded_jpeg_writes_no_new_file(self):
        from catalog.transfer import build_archive, import_archive

        self._page_with("gps", "photo.jpg", self._jpeg_with_gps())
        archive = build_archive("full")
        self._empty_storage()
        import_archive(io.BytesIO(archive))
        before = self._snapshot()

        summary = import_archive(io.BytesIO(archive))
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(summary["media"], 0)

    def test_dry_run_processes_rich_images_but_writes_nothing(self):
        from catalog.models import Page
        from catalog.transfer import build_archive, import_archive

        self._page_with("bad", "bad.png", b"definitely not an image")
        self._page_with("mislabeled", "shot.jpg", self._png(14))
        archive = build_archive("full")
        self._empty_storage()

        summary = import_archive(io.BytesIO(archive), dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(self._files(), set())
        self.assertEqual(summary["skipped_media"], ["rich/bad.png"])
        self.assertEqual(summary["media"], 8)  # 7 + the renamed shot.png
        # The rename is not applied either (rolled back).
        self.assertIn("rich/shot.jpg", Page.objects.get(slug="mislabeled").body_de)


class AdminPoolScopeManageListTests(APITestCase):
    """Lending-area lists default to an admin's own pools ("My pools").

    A view filter only: retrieve/update and an explicit ?pool= still reach any
    pool; ``X-Pool-Scope: all`` widens it; lenders are unaffected by the header.
    """

    ALL = {"HTTP_X_POOL_SCOPE": "all"}

    def setUp(self):
        self.scoped_admin = User.objects.create_user(
            username="scoped-admin", is_staff=True, is_superuser=True
        )
        self.plain_admin = User.objects.create_user(
            username="plain-admin", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="scope-lender")
        pt = ProductType.objects.create(name="ScopeType")
        product = Product.objects.create(product_type=pt, title="Scope cam")
        self.pool_a = ResourcePool.objects.create(name="Scope A", pool_id="SA")
        self.pool_b = ResourcePool.objects.create(name="Scope B", pool_id="SB")
        self.pool_c = ResourcePool.objects.create(
            name="Scope C", pool_id="SC", is_active=False
        )
        for pool in (self.pool_a, self.pool_c):
            make_lender(self.scoped_admin, pool)
        make_lender(self.lender, self.pool_a)
        self.res = {}
        for pool in (self.pool_a, self.pool_b, self.pool_c):
            resource = Resource.objects.create(
                product=product, resource_pool=pool,
                inventory_number=f"{pool.pool_id}-1", qr_code_id=f"QR-{pool.pool_id}-1",
            )
            ResourceDefect.objects.create(resource=resource, note="broken")
            self.res[pool.pool_id] = resource

    def _get(self, user, url, params=None, **headers):
        self.client.force_login(user)
        response = self.client.get(url, params or {}, **headers)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def _inventory(self, user, params=None, **headers):
        body = self._get(user, "/api/manage/inventory/", params, **headers)
        return sorted(r["inventory_number"] for r in body["results"])

    def test_inventory_list_scoped(self):
        self.assertEqual(self._inventory(self.scoped_admin), ["SA-1"])
        every = ["SA-1", "SB-1", "SC-1"]
        self.assertEqual(self._inventory(self.scoped_admin, **self.ALL), every)
        self.assertEqual(self._inventory(self.plain_admin), every)
        self.assertEqual(self._inventory(self.lender, **self.ALL), ["SA-1"])
        # Explicit pool filter and detail access still reach other pools.
        self.assertEqual(
            self._inventory(self.scoped_admin, {"pool": self.pool_b.id}), ["SB-1"]
        )
        self._get(self.scoped_admin, f"/api/manage/inventory/{self.res['SB'].id}/")
        res = self.client.patch(
            f"/api/manage/inventory/{self.res['SB'].id}/",
            {"storage_location": "Shelf 2"}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_scoped_admin_can_patch_defect_ticket_of_other_pool(self):
        self.client.force_login(self.scoped_admin)
        res = self.client.patch(
            f"/api/manage/defect-tickets/{self.pool_b.id}/",
            {"defect_gitlab_url": "https://gitlab.example.org/g/p"}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.pool_b.refresh_from_db()
        self.assertEqual(self.pool_b.defect_gitlab_url, "https://gitlab.example.org/g/p")

    def test_scoped_admin_can_update_resource_of_other_pool(self):
        self.client.force_login(self.scoped_admin)
        res = self.client.patch(
            f"/api/manage/inventory/{self.res['SB'].id}/",
            {"storage_location": "Shelf 9"}, format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.res["SB"].refresh_from_db()
        self.assertEqual(self.res["SB"].storage_location, "Shelf 9")

    def test_inventory_defects_scoped(self):
        url = "/api/manage/inventory/defects/"

        def numbers(user, **headers):
            rows = self._get(user, url, **headers)["resources"]
            return sorted(r["inventory_number"] for r in rows)

        self.assertEqual(numbers(self.scoped_admin), ["SA-1"])
        every = ["SA-1", "SB-1", "SC-1"]
        self.assertEqual(numbers(self.scoped_admin, **self.ALL), every)
        self.assertEqual(numbers(self.plain_admin), every)
        self.assertEqual(numbers(self.lender, **self.ALL), ["SA-1"])

    def test_defect_tickets_list_scoped(self):
        url = "/api/manage/defect-tickets/"

        def names(user, **headers):
            return [p["name"] for p in self._get(user, url, **headers)]

        self.assertEqual(names(self.scoped_admin), ["Scope A"])
        every = ["Scope A", "Scope B", "Scope C"]
        self.assertEqual(names(self.scoped_admin, **self.ALL), every)
        self.assertEqual(names(self.plain_admin), every)
        self.assertEqual(names(self.lender, **self.ALL), ["Scope A"])
        self._get(self.scoped_admin, f"{url}{self.pool_b.id}/")

    def test_pool_list_scoped_only_for_lending_pickers(self):
        url = "/api/manage/pools/"

        def names(user, params=None, **headers):
            return sorted(p["name"] for p in self._get(user, url, params, **headers)["results"])

        every = ["Scope A", "Scope B", "Scope C"]
        lending = {"scope": "lending"}
        # The admin area (no opt-in) keeps the full list.
        self.assertEqual(names(self.scoped_admin), every)
        self.assertEqual(names(self.scoped_admin, lending), ["Scope A"])
        self.assertEqual(names(self.scoped_admin, lending, **self.ALL), every)
        self.assertEqual(names(self.plain_admin, lending), every)
        self.assertEqual(names(self.lender, lending, **self.ALL), ["Scope A"])
        self.assertEqual(names(self.lender, **self.ALL), ["Scope A"])
        # Detail access is not narrowed.
        self._get(self.scoped_admin, f"{url}{self.pool_b.id}/")


class CategoryModelTests(TestCase):
    """Hierarchical categories (#78, ADR-0011): tree rules and trash semantics."""

    def setUp(self):
        from catalog.models import Category

        self.Category = Category
        self.root = Category.objects.create(name="Kameras")
        self.child = Category.objects.create(name="Video", parent=self.root)
        self.grandchild = Category.objects.create(name="4K", parent=self.child)

    def test_str_ancestors_and_descendants(self):
        self.assertEqual(str(self.grandchild), "4K")
        self.assertEqual(self.grandchild.ancestors(), [self.root, self.child])
        self.assertEqual(self.root.ancestors(), [])
        self.assertEqual(
            self.root.descendant_ids(), {self.child.pk, self.grandchild.pk}
        )
        self.assertEqual(self.grandchild.depth, 2)

    def test_clean_rejects_self_and_descendant_as_parent(self):
        from django.core.exceptions import ValidationError

        self.root.parent = self.root
        with self.assertRaises(ValidationError):
            self.root.full_clean()
        self.root.parent = self.grandchild
        with self.assertRaises(ValidationError):
            self.root.full_clean()
        self.root.parent = None
        self.root.full_clean()  # fine again

    def test_validate_parent(self):
        from django.core.exceptions import ValidationError

        self.root.validate_parent(None)
        other = self.Category.objects.create(name="Audio")
        self.child.validate_parent(other)  # fine
        for bad in (self.root, self.child, self.grandchild):
            with self.assertRaises(ValidationError):
                self.root.validate_parent(bad)
        other.soft_delete()
        with self.assertRaises(ValidationError):
            self.child.validate_parent(other)
        self.child.parent = other
        with self.assertRaises(ValidationError):
            self.child.full_clean()

    def test_section_admin_offers_top_level_categories_only(self):
        field = Section._meta.get_field("categories")
        choices = field.remote_field.model.objects.complex_filter(
            field.get_limit_choices_to()
        )
        self.assertEqual(list(choices), [self.root])

    def test_clean_rejects_parent_for_category_in_a_section(self):
        from django.core.exceptions import ValidationError

        other = self.Category.objects.create(name="Audio")
        section = Section.objects.create(title="Medien")
        section.categories.add(other)
        other.parent = self.root
        with self.assertRaises(ValidationError):
            other.full_clean()

    def test_product_and_section_relations(self):
        pt = ProductType.objects.create(name="Cam")
        product = Product.objects.create(product_type=pt, title="GoPro")
        product.categories.add(self.child, self.root)
        self.assertEqual(
            set(self.child.products.all()), {product}
        )
        section = Section.objects.create(title="Medien", category_order=[self.root.pk])
        section.categories.add(self.root)
        self.assertEqual(list(self.root.sections.all()), [section])

    def test_hard_delete_refused_while_it_has_children(self):
        from django.db.models import ProtectedError

        with self.assertRaises(ProtectedError):
            self.child.delete()

    def test_restore_also_restores_trashed_ancestors(self):
        for c in (self.grandchild, self.child, self.root):
            c.soft_delete()
        self.Category.all_objects.get(pk=self.grandchild.pk).restore()
        self.assertEqual(
            set(self.Category.objects.values_list("pk", flat=True)),
            {self.root.pk, self.child.pk, self.grandchild.pk},
        )

    def test_children_first(self):
        ordered = self.Category.children_first(
            [self.root, self.grandchild, self.child]
        )
        self.assertEqual(ordered, [self.grandchild, self.child, self.root])


class CategoryTrashTests(APITestCase):
    def setUp(self):
        from catalog.models import Category

        self.Category = Category
        self.admin = User.objects.create_user(
            username="boss-cat", is_staff=True, is_superuser=True
        )
        self.root = Category.objects.create(name="Root")
        self.child = Category.objects.create(name="Child", parent=self.root)
        self.leaf = Category.objects.create(name="Leaf", parent=self.child)
        for c in (self.leaf, self.child, self.root):
            c.soft_delete(self.admin)

    def test_trash_lists_categories_for_admins_only(self):
        self.client.force_login(self.admin)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertTrue(any(r["type"] == "category" and r["id"] == self.root.pk for r in rows))
        lender = User.objects.create_user(username="len-cat")
        pool = ResourcePool.objects.create(name="CatPool", pool_id="CatPool")
        make_lender(lender, pool)
        self.client.force_login(lender)
        rows = self.client.get("/api/manage/trash/").json()
        self.assertFalse(any(r["type"] == "category" for r in rows))

    def test_empty_trash_purges_children_first(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.delete("/api/manage/trash/").status_code, 204)
        self.assertFalse(self.Category.all_objects.exists())

    def test_purge_trash_command_purges_children_first(self):
        self.Category.all_objects.update(deleted_at=timezone.now() - timedelta(days=99))
        call_command("purge_trash", stdout=io.StringIO(), stderr=io.StringIO())
        self.assertFalse(self.Category.all_objects.exists())


class ProductTypesToCategoriesMigrationTests(TransactionTestCase):
    """Data step 0052 (#78): product types in sections become categories."""

    BEFORE = ("catalog", "0051_category")
    AFTER = ("catalog", "0052_product_types_to_categories")

    def _state_apps(self, target):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection).loader.project_state(target).apps

    def _migrate(self, target):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            executor.migrate([target])
        return out.getvalue()

    def setUp(self):
        self._migrate(self.BEFORE)

    def tearDown(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(executor.loader.graph.leaf_nodes())

    def _build(self):
        apps = self._state_apps(self.BEFORE)
        PT = apps.get_model("catalog", "ProductType")
        Product = apps.get_model("catalog", "Product")
        Sec = apps.get_model("catalog", "Section")
        now = timezone.now()
        cam = PT.objects.create(
            name="Kamera", name_de="Kamera", name_en="Camera",
            description="Filmen", description_de="Filmen", description_en="Filming",
            image="product_types/cam.png", position=3,
        )
        mic = PT.objects.create(name="Mikro", name_de="Mikro", name_en="Mic", position=1)
        PT.objects.create(name="Lonely", name_de="Lonely", position=0)  # no section
        gone = PT.objects.create(name="Gone", name_de="Gone", deleted_at=now)
        c1 = Product.objects.create(title="C1", title_de="C1", product_type=cam)
        c2 = Product.objects.create(title="C2", title_de="C2", product_type=cam)
        c_dead = Product.objects.create(
            title="Cx", title_de="Cx", product_type=cam, deleted_at=now
        )
        m1 = Product.objects.create(title="M1", title_de="M1", product_type=mic)
        cam.product_order = [c2.pk, c1.pk]
        cam.save()
        s1 = Sec.objects.create(
            title="S1", title_de="S1", product_type_order=[mic.pk, cam.pk]
        )
        s1.product_types.set([cam, mic, gone])
        s2 = Sec.objects.create(
            title="S2", title_de="S2", deleted_at=now, product_type_order=[cam.pk]
        )
        s2.product_types.set([cam])
        return locals()

    def test_types_in_sections_become_categories(self):
        data = self._build()
        output = self._migrate(self.AFTER)
        self.assertIn("Categories from product types", output)

        apps = self._state_apps(self.AFTER)
        Category = apps.get_model("catalog", "Category")
        Sec = apps.get_model("catalog", "Section")
        Product = apps.get_model("catalog", "Product")
        cats = {c.name_de: c for c in Category.objects.all()}
        self.assertEqual(set(cats), {"Kamera", "Mikro"})
        cam = cats["Kamera"]
        self.assertIsNone(cam.parent_id)
        self.assertEqual(
            (cam.name, cam.name_en, cam.description_de, cam.description_en),
            ("Kamera", "Camera", "Filmen", "Filming"),
        )
        self.assertEqual(cam.image.name, "product_types/cam.png")
        self.assertEqual(cam.position, 3)
        self.assertEqual(cam.product_order, [data["c2"].pk, data["c1"].pk])
        # Trashed products are linked too (hidden while trashed, categorised
        # once restored).
        self.assertEqual(
            set(
                Product._base_manager.filter(categories=cam).values_list(
                    "pk", flat=True
                )
            ),
            {data["c1"].pk, data["c2"].pk, data["c_dead"].pk},
        )
        mic = cats["Mikro"]
        self.assertEqual((mic.position, mic.name_en), (1, "Mic"))
        self.assertFalse(mic.image)

        s1 = Sec.objects.get(pk=data["s1"].pk)
        self.assertEqual(s1.category_order, [mic.pk, cam.pk])
        self.assertEqual(
            set(s1.categories.values_list("pk", flat=True)), {mic.pk, cam.pk}
        )
        s2 = Sec.objects.get(pk=data["s2"].pk)
        self.assertEqual(s2.category_order, [cam.pk])
        self.assertEqual(list(s2.categories.values_list("pk", flat=True)), [cam.pk])

    def test_rerun_is_idempotent(self):
        import importlib

        self._build()
        self._migrate(self.AFTER)
        module = importlib.import_module(
            "catalog.migrations.0052_product_types_to_categories"
        )
        apps = self._state_apps(self.AFTER)
        Category = apps.get_model("catalog", "Category")
        Sec = apps.get_model("catalog", "Section")
        Product = apps.get_model("catalog", "Product")

        def snapshot():
            return (
                sorted(Category.objects.values_list(
                    "pk", "name", "position", "product_order", "image"
                )),
                sorted(
                    (s.pk, tuple(s.category_order),
                     tuple(sorted(s.categories.values_list("pk", flat=True))))
                    for s in Sec.objects.all()
                ),
                sorted(Product.categories.through.objects.values_list(
                    "product_id", "category_id"
                )),
            )

        before = snapshot()
        with contextlib.redirect_stdout(io.StringIO()):
            module.forwards(apps, None)
        self.assertEqual(snapshot(), before)

    def test_type_missing_from_order_is_appended(self):
        data = self._build()
        apps = self._state_apps(self.BEFORE)
        PT = apps.get_model("catalog", "ProductType")
        extra = PT.objects.create(name="Stativ", name_de="Stativ", position=9)
        apps.get_model("catalog", "Section").objects.get(
            pk=data["s1"].pk
        ).product_types.add(extra)
        self._migrate(self.AFTER)

        apps = self._state_apps(self.AFTER)
        cats = {c.name: c.pk for c in apps.get_model("catalog", "Category").objects.all()}
        s1 = apps.get_model("catalog", "Section").objects.get(pk=data["s1"].pk)
        self.assertEqual(
            s1.category_order, [cats["Mikro"], cats["Kamera"], cats["Stativ"]]
        )

    def test_existing_live_category_is_reused_trashed_one_ignored(self):
        data = self._build()
        apps = self._state_apps(self.BEFORE)
        Category = apps.get_model("catalog", "Category")
        live = Category.objects.create(
            name="Kamera", name_de="Kamera", position=42, product_order=[7]
        )
        trashed = Category.objects.create(
            name="Mikro", name_de="Mikro", deleted_at=timezone.now()
        )
        output = self._migrate(self.AFTER)
        self.assertIn("Already present (left unchanged): Kamera", output)

        apps = self._state_apps(self.AFTER)
        Category = apps.get_model("catalog", "Category")
        Product = apps.get_model("catalog", "Product")
        Sec = apps.get_model("catalog", "Section")
        self.assertEqual(Category.objects.filter(name="Kamera").count(), 1)
        live = Category.objects.get(pk=live.pk)
        self.assertEqual((live.position, live.product_order), (42, [7]))
        self.assertEqual(
            set(Product.objects.filter(categories=live).values_list("pk", flat=True)),
            {data["c1"].pk, data["c2"].pk, data["c_dead"].pk},  # trashed too
        )
        fresh_mic = Category.objects.get(name="Mikro", deleted_at__isnull=True)
        self.assertNotEqual(fresh_mic.pk, trashed.pk)
        s1 = Sec.objects.get(pk=data["s1"].pk)
        self.assertEqual(s1.category_order, [fresh_mic.pk, live.pk])
        self.assertFalse(Product.objects.filter(categories__pk=trashed.pk).exists())

    def test_fresh_install_stays_quiet(self):
        self.assertEqual(self._migrate(self.AFTER).strip(), "")


class CategoryShopFixture:
    """Shared tree for the category shop API tests (#78)::

        Section "Recording" (category_order: Audio, Cameras)
          Cameras (pos 0)
            Video (pos 0)
              4K (pos 0)
            Photo (pos 1)
          Audio (pos 1)
    """

    def build(self):
        from catalog.models import Category

        self.pool = ResourcePool.objects.create(name="Lab", pool_id="LAB")
        open_pool(self.pool)
        self.pt = ProductType.objects.create(name="Gear")
        self.cameras = Category.objects.create(name="Cameras", position=0)
        self.video = Category.objects.create(name="Video", parent=self.cameras, position=0)
        self.k4 = Category.objects.create(name="4K", parent=self.video, position=0)
        self.photo = Category.objects.create(name="Photo", parent=self.cameras, position=1)
        self.audio = Category.objects.create(name="Audio", position=1)
        self.section = Section.objects.create(title="Recording", position=0)
        self.section.categories.add(self.cameras, self.audio)
        self.section.category_order = [self.audio.id, self.cameras.id]
        self.section.save()
        self._n = 0

    def product(self, title, *categories, lending_type="days", pool=None):
        self._n += 1
        product = Product.objects.create(
            product_type=self.pt, title=title, lending_type=lending_type
        )
        product.categories.add(*categories)
        Resource.objects.create(
            product=product, resource_pool=pool or self.pool,
            inventory_number=f"C-{self._n}", qr_code_id=f"QR-C-{self._n}",
        )
        return product

    def count_queries(self, method):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            response = method()
        self.assertEqual(response.status_code, 200)
        self._last = "\n".join(q["sql"][:200] for q in ctx.captured_queries)
        return len(ctx.captured_queries), response.json()


class CategoryShopApiTests(CategoryShopFixture, APITestCase):
    """Shop navigation by categories (#78): sections, category pages, search,
    pool grouping and product filters."""

    def setUp(self):
        self.build()

    def test_section_list_counts_categories_and_subtree_products(self):
        self.product("A", self.video)
        self.product("B", self.k4, self.cameras)  # counted once
        self.product("C", self.audio)
        self.product("Unrelated")
        row = self.client.get("/api/sections/").json()["results"][0]
        self.assertEqual(row["category_count"], 2)
        self.assertEqual(row["product_count"], 3)
        self.assertNotIn("product_type_count", row)

    def test_section_list_query_count_is_flat(self):
        from catalog.models import Category

        self.product("A", self.video)

        def get():
            return self.client.get("/api/sections/")

        self.count_queries(get)  # warm-up
        small, body = self.count_queries(get)
        self.assertEqual(len(body["results"]), 1)
        for i in range(4):
            section = Section.objects.create(title=f"S{i}", position=i + 1)
            root = Category.objects.create(name=f"R{i}")
            sub = Category.objects.create(name=f"Sub{i}", parent=root)
            section.categories.add(root)
            self.product(f"P{i}", sub)
        large, body = self.count_queries(get)
        self.assertEqual(len(body["results"]), 5)
        self.assertEqual([s["product_count"] for s in body["results"]], [1, 1, 1, 1, 1])
        self.assertEqual(large, small, self._last)

    def test_section_detail_groups_by_top_level_category(self):
        a = self.product("Alpha", self.video)
        self.product("Bravo", self.audio)
        body = self.client.get(f"/api/sections/{self.section.id}/").json()
        self.assertNotIn("product_types", body)
        groups = body["categories"]
        self.assertEqual([g["name"] for g in groups], ["Audio", "Cameras"])
        self.assertEqual(
            set(groups[1]),
            {"id", "name", "description", "image", "product_count",
             "set_count", "child_count", "children", "products", "sets"},
        )
        # Photo has no visible product, so borrowers don't count it.
        self.assertEqual(groups[1]["child_count"], 1)
        self.assertEqual(groups[1]["product_count"], 1)
        self.assertEqual([p["id"] for p in groups[1]["products"]], [a.id])

    def test_section_detail_children_filter_payload(self):
        a = self.product("A", self.k4)
        b = self.product("B", self.video, self.k4)  # dedup within subtree
        c = self.product("C", self.photo)
        self.product("Own", self.cameras)  # not in any child
        self.product("Audio", self.audio)
        groups = self.client.get(f"/api/sections/{self.section.id}/").json()["categories"]
        cams = next(g for g in groups if g["id"] == self.cameras.id)
        # Direct children only, sibling order (Video pos 0, Photo pos 1).
        self.assertEqual(
            cams["children"],
            [
                {"id": self.video.id, "name": "Video", "product_count": 2,
                 "product_ids": sorted([a.id, b.id]), "set_count": 0, "set_ids": []},
                {"id": self.photo.id, "name": "Photo", "product_count": 1,
                 "product_ids": [c.id], "set_count": 0, "set_ids": []},
            ],
        )
        self.assertEqual(cams["child_count"], 2)
        audio = next(g for g in groups if g["id"] == self.audio.id)
        self.assertEqual(audio["children"], [])

    def test_category_detail_children_have_product_ids(self):
        a = self.product("A", self.k4)
        b = self.product("B", self.photo)
        body = self.client.get(f"/api/categories/{self.cameras.id}/").json()
        self.assertEqual(
            [(c["id"], c["product_count"], c["product_ids"]) for c in body["children"]],
            [(self.video.id, 1, [a.id]), (self.photo.id, 1, [b.id])],
        )
        self.assertIn("child_count", body["children"][0])

    def test_section_detail_query_count_ignores_children(self):
        from catalog.models import Category

        self.product("A", self.k4)

        def get():
            return self.client.get(f"/api/sections/{self.section.id}/")

        self.count_queries(get)  # warm-up
        small, _ = self.count_queries(get)
        for i in range(4):
            sub = Category.objects.create(name=f"Extra{i}", parent=self.cameras, position=5 + i)
            self.product(f"P{i}", sub)
        large, body = self.count_queries(get)
        cams = next(g for g in body["categories"] if g["id"] == self.cameras.id)
        self.assertEqual(len(cams["children"]), 5)
        self.assertEqual(large, small, self._last)

    def test_section_detail_shop_order_dedup_and_daily_first(self):
        own_b = self.product("Own B", self.cameras)
        self.product("Own A", self.cameras)
        hourly = self.product("Hourly", self.cameras, lending_type="hours")
        self.product("In video", self.video)
        self.product("In 4K", self.k4, self.photo)
        self.product("In photo", self.photo)
        self.product("Both", self.cameras, self.video)
        self.cameras.product_order = [hourly.id, own_b.id]
        self.cameras.save()
        body = self.client.get(f"/api/sections/{self.section.id}/").json()
        cams = next(g for g in body["categories"] if g["id"] == self.cameras.id)
        # Own products (curated, then title), then Video subtree (Video, 4K),
        # then Photo; "Both" listed once; hourly after all daily ones.
        self.assertEqual(
            [p["title"] for p in cams["products"]],
            ["Own B", "Both", "Own A", "In video", "In 4K", "In photo", "Hourly"],
        )
        self.assertEqual(cams["product_count"], 7)

    def test_section_detail_hides_trashed_and_nested_categories(self):
        from catalog.models import Category

        trashed = Category.objects.create(name="Trashed")
        self.section.categories.add(trashed)
        trashed.soft_delete(None)
        # A sub-category put into a section by other means is ignored.
        Section.categories.through.objects.create(
            section_id=self.section.id, category_id=self.video.id
        )
        self.product("Cam", self.video)
        self.product("Mic", self.audio)
        body = self.client.get(f"/api/sections/{self.section.id}/").json()
        self.assertEqual([g["name"] for g in body["categories"]], ["Audio", "Cameras"])

    def test_section_detail_query_count_is_flat(self):
        from catalog.models import Category, ProductImage

        def add(start, stop):
            for i in range(start, stop):
                root = Category.objects.create(name=f"R{i}", position=10 + i)
                sub = Category.objects.create(name=f"S{i}", parent=root)
                self.section.categories.add(root)
                for j, cat in enumerate((root, sub)):
                    p = self.product(f"P{i}-{j}", cat, lending_type=("days", "hours")[j])
                    ProductImage.objects.create(product=p, image=f"x/{i}-{j}.png")

        def get():
            return self.client.get(f"/api/sections/{self.section.id}/")

        add(0, 1)
        self.count_queries(get)  # warm-up
        small, body = self.count_queries(get)
        self.assertEqual(len(body["categories"]), 1)  # empty ones hidden
        add(1, 5)
        large, body = self.count_queries(get)
        self.assertEqual(len(body["categories"]), 5)
        self.assertEqual(large, small, self._last)
        self.assertLessEqual(small, 12, self._last)

    def test_category_detail(self):
        own = self.product("Own", self.cameras)
        sub = self.product("Sub", self.k4)
        self.product("Photo cam", self.photo)
        self.cameras.description = "All cameras"
        self.cameras.save()
        body = self.client.get(f"/api/categories/{self.video.id}/").json()
        self.assertEqual(body["name"], "Video")
        self.assertEqual(body["parent"], self.cameras.id)
        self.assertEqual(body["ancestors"], [{"id": self.cameras.id, "name": "Cameras"}])
        self.assertEqual(body["sections"], [{"id": self.section.id, "title": "Recording"}])
        self.assertEqual(
            [(c["name"], c["product_count"]) for c in body["children"]], [("4K", 1)]
        )
        self.assertEqual([p["id"] for p in body["products"]], [sub.id])
        self.assertEqual(body["product_count"], 1)

        root = self.client.get(f"/api/categories/{self.cameras.id}/").json()
        self.assertEqual(root["ancestors"], [])
        self.assertEqual(root["parent"], None)
        self.assertEqual(
            [(c["name"], c["product_count"]) for c in root["children"]],
            [("Video", 1), ("Photo", 1)],
        )
        self.assertEqual(root["product_count"], 3)
        self.assertEqual(root["products"][0]["id"], own.id)

    def test_category_detail_404s(self):
        from catalog.models import Category

        self.assertEqual(self.client.get("/api/categories/999999/").status_code, 404)
        self.photo.soft_delete(None)
        self.assertEqual(
            self.client.get(f"/api/categories/{self.photo.id}/").status_code, 404
        )
        # A live category below a trashed parent is unreachable.
        orphan_parent = Category.objects.create(name="Gone")
        orphan = Category.objects.create(name="Orphan", parent=orphan_parent)
        orphan_parent.soft_delete(None)
        self.assertEqual(
            self.client.get(f"/api/categories/{orphan.id}/").status_code, 404
        )
        # No list route: the shop navigates via sections.
        self.assertEqual(self.client.get("/api/categories/").status_code, 404)

    def test_category_detail_query_count_is_flat(self):
        from catalog.models import Category

        def get():
            return self.client.get(f"/api/categories/{self.cameras.id}/")

        self.product("A", self.k4)
        self.count_queries(get)  # warm-up
        small, _ = self.count_queries(get)
        parent = self.k4
        for i in range(4):
            parent = Category.objects.create(name=f"Deep{i}", parent=parent)
            self.product(f"D{i}", parent)
            Category.objects.create(name=f"Side{i}", parent=self.cameras, position=5 + i)
        large, body = self.count_queries(get)
        self.assertEqual(body["product_count"], 5)
        self.assertEqual(large, small, self._last)

    def test_search_matches_categories_with_path(self):
        a = self.product("Sony", self.k4)
        res = self.client.get("/api/search/", {"q": "4k"}).json()
        self.assertEqual(set(res), {"sections", "categories", "products"})
        cats = res["categories"]
        self.assertEqual([c["name"] for c in cats], ["4K"])
        self.assertEqual(
            cats[0]["path"],
            [{"id": self.cameras.id, "name": "Cameras"}, {"id": self.video.id, "name": "Video"}],
        )
        self.assertEqual([p["id"] for p in cats[0]["products"]], [a.id])
        # Empty categories are left out; a matched section lists its categories.
        res = self.client.get("/api/search/", {"q": "e"}).json()
        self.assertEqual(
            [c["name"] for c in res["categories"]], ["Cameras", "Video"]
        )
        sec = self.client.get("/api/search/", {"q": "Record"}).json()["sections"]
        self.assertEqual([g["name"] for g in sec[0]["categories"]], ["Cameras"])

    def test_search_empty_query(self):
        res = self.client.get("/api/search/", {"q": ""})
        self.assertEqual(res.data, {"sections": [], "categories": [], "products": []})

    def test_search_query_count_is_flat(self):
        from catalog.models import Category

        def get():
            return self.client.get("/api/search/", {"q": "Rec"})

        self.product("A", self.video)
        self.count_queries(get)
        small, body = self.count_queries(get)
        self.assertEqual(len(body["sections"]), 1)
        for i in range(4):
            section = Section.objects.create(title=f"Rec {i}", position=i + 1)
            root = Category.objects.create(name=f"Rec root {i}")
            sub = Category.objects.create(name=f"Rec sub {i}", parent=root)
            section.categories.add(root)
            self.product(f"P{i}", sub)
        large, body = self.count_queries(get)
        self.assertEqual(len(body["sections"]), 5)
        self.assertEqual(len(body["categories"]), 8)
        self.assertEqual(large, small, self._last)

    def test_product_filters_by_category_subtree_and_section(self):
        from catalog.models import Category

        in_4k = self.product("4K cam", self.k4)
        in_audio = self.product("Mic", self.audio)
        other = Category.objects.create(name="Other")
        loose = self.product("Loose", other)

        def ids(params):
            res = self.client.get("/api/products/", params)
            self.assertEqual(res.status_code, 200)
            return {p["id"] for p in res.data["results"]}

        self.assertEqual(ids({"category": self.cameras.id}), {in_4k.id})
        self.assertEqual(ids({"category": self.photo.id}), set())
        self.assertEqual(ids({"section": self.section.id}), {in_4k.id, in_audio.id})
        self.assertEqual(ids({"category": "x"}), set())
        self.assertEqual(ids({"category": 999999}), set())
        self.assertIn(loose.id, ids({}))

    def test_pool_grouped_by_top_level_category(self):
        from catalog.models import Category

        self.audio.position = 0
        self.audio.save()
        self.cameras.position = 1
        self.cameras.save()
        lone = Category.objects.create(name="Empty root", position=5)
        both = self.product("Both", self.k4, self.audio)
        hourly = self.product("Hourly", self.photo, lending_type="hours")
        daily = self.product("Daily", self.photo)
        none = self.product("No category")
        locked = ResourcePool.objects.create(name="Else", pool_id="ELSE")
        self.product("Elsewhere", self.audio, pool=locked)
        groups = self.client.get(f"/api/pools/{self.pool.id}/products-grouped/").json()
        self.assertEqual(
            [g["category"] for g in groups],
            [
                {"id": self.audio.id, "name": "Audio"},
                {"id": self.cameras.id, "name": "Cameras"},
                None,
            ],
        )
        self.assertNotIn(lone.id, [g["category"] and g["category"]["id"] for g in groups])
        self.assertEqual([p["id"] for p in groups[0]["products"]], [both.id])
        self.assertEqual(
            [p["id"] for p in groups[1]["products"]], [both.id, daily.id, hourly.id]
        )
        self.assertEqual([p["id"] for p in groups[2]["products"]], [none.id])

    def test_pool_grouped_query_count_is_flat(self):
        from catalog.models import Category

        def get():
            return self.client.get(f"/api/pools/{self.pool.id}/products-grouped/")

        self.product("A", self.video)
        self.count_queries(get)
        small, _ = self.count_queries(get)
        for i in range(4):
            root = Category.objects.create(name=f"R{i}")
            self.product(f"P{i}", Category.objects.create(name=f"S{i}", parent=root))
        large, groups = self.count_queries(get)
        self.assertEqual(len(groups), 5)
        self.assertEqual(large, small, self._last)


class CategorySetsShopTests(CategoryShopFixture, APITestCase):
    """#93 follow-up: sets sit in categories; a category page lists the live
    sets of its subtree the requester may see (eligible, active pool),
    deduplicated, by name, with per-child ``set_ids`` for the filter."""

    def setUp(self):
        from accounts.models import AccessGroup

        self.build()
        self.cam = self.product("Cam", self.video)
        self.locked = ResourcePool.objects.create(name="Locked", pool_id="LOCK")
        group = AccessGroup.objects.create(name="Music")
        group.pools.add(self.locked)
        self.member = User.objects.create_user(username="member")
        group.members.add(self.member)

    def kit(self, name, *categories, pool=None, quantity=1):
        from catalog.models import ProductSet, ProductSetItem

        product_set = ProductSet.objects.create(
            name=name, resource_pool=pool or self.pool,
            description="<p>Alles <strong>drin</strong></p>",
        )
        ProductSetItem.objects.create(
            product_set=product_set, product=self.cam, quantity=quantity
        )
        product_set.categories.add(*categories)
        return product_set

    def test_category_page_lists_subtree_sets(self):
        zulu = self.kit("Zulu kit", self.k4, self.video, quantity=2)  # dedup
        alpha = self.kit("alpha kit", self.photo)
        self.kit("Audio kit", self.audio)  # other subtree
        self.kit("Locked kit", self.k4, pool=self.locked)
        inactive = ResourcePool.objects.create(name="Off", pool_id="OFF", is_active=False)
        open_pool(inactive)
        self.kit("Inactive kit", self.k4, pool=inactive)
        self.kit("Trashed kit", self.k4).soft_delete(None)
        from catalog.models import ProductSet

        ProductSet.objects.create(name="No pool").categories.add(self.k4)

        body = self.client.get(f"/api/categories/{self.cameras.id}/").json()
        self.assertEqual([s["name"] for s in body["sets"]], ["alpha kit", "Zulu kit"])
        self.assertEqual(body["set_count"], 2)
        self.assertEqual(body["product_count"], 1)  # unchanged semantics
        card = body["sets"][1]
        self.assertEqual(
            set(card),
            {"id", "name", "image", "description_text", "item_count", "items"},
        )
        self.assertEqual(card["id"], zulu.id)
        self.assertEqual(card["item_count"], 2)
        self.assertEqual(card["description_text"], "Alles drin")
        self.assertEqual(
            card["items"], [{"product": {"id": self.cam.id, "title": "Cam"}, "quantity": 2}]
        )
        self.assertIsNone(card["image"])
        # Subcategory filter: each child lists its subtree's set ids.
        children = {c["id"]: c for c in body["children"]}
        self.assertEqual(children[self.video.id]["set_ids"], [zulu.id])
        self.assertEqual(children[self.video.id]["set_count"], 1)
        self.assertEqual(children[self.photo.id]["set_ids"], [alpha.id])

    def test_restricted_pool_sets_only_for_members(self):
        self.kit("Locked kit", self.k4, pool=self.locked)
        for user, expected in ((None, []), (self.member, ["Locked kit"])):
            self.client.logout()
            if user:
                self.client.force_login(user)
            body = self.client.get(f"/api/categories/{self.video.id}/").json()
            self.assertEqual([s["name"] for s in body["sets"]], expected)

    def test_category_with_only_sets_is_shown(self):
        """A borrower reaches a category that holds only a set."""
        alpha = self.kit("alpha kit", self.photo)
        body = self.client.get(f"/api/categories/{self.photo.id}/").json()
        self.assertEqual([s["id"] for s in body["sets"]], [alpha.id])
        self.assertEqual(body["products"], [])
        cams = self.client.get(f"/api/categories/{self.cameras.id}/").json()
        self.assertIn(self.photo.id, [c["id"] for c in cams["children"]])
        self.assertEqual(
            self.client.get(f"/api/categories/{self.audio.id}/").status_code, 404
        )

    def test_category_page_query_count_does_not_grow_per_set(self):
        self.kit("Kit 0", self.k4)

        def get():
            return self.client.get(f"/api/categories/{self.cameras.id}/")

        self.count_queries(get)  # warm-up
        small, _ = self.count_queries(get)
        for i in range(1, 4):
            self.kit(f"Kit {i}", self.k4 if i % 2 else self.photo)
        large, body = self.count_queries(get)
        self.assertEqual(len(body["sets"]), 4)
        self.assertEqual(large, small, self._last)

    def _hidden_kits(self):
        """Sets a borrower must not see: restricted pool, inactive pool, no
        pool, trashed — plus one visible kit. Returns ``(visible, locked,
        hidden)``."""
        from catalog.models import ProductSet

        visible = self.kit("Open kit")
        locked = self.kit("Locked kit", pool=self.locked)
        inactive = ResourcePool.objects.create(name="Off", pool_id="OFF", is_active=False)
        open_pool(inactive)
        off = self.kit("Inactive kit", pool=inactive)
        no_pool = ProductSet.objects.create(name="No pool")
        trashed = self.kit("Trashed kit")
        trashed.soft_delete(None)
        return visible, locked, [off, no_pool, trashed]

    def test_section_detail_sets_respect_eligibility(self):
        visible, locked, hidden = self._hidden_kits()
        self.section.sets.add(visible, locked, *hidden)
        url = f"/api/sections/{self.section.id}/"
        body = self.client.get(url).json()
        self.assertEqual([s["name"] for s in body["sets"]], ["Open kit"])
        self.client.force_login(self.member)
        body = self.client.get(url).json()
        self.assertEqual(
            sorted(s["name"] for s in body["sets"]), ["Locked kit", "Open kit"]
        )

    def test_set_detail_404_unless_eligible(self):
        visible, locked, hidden = self._hidden_kits()
        self.assertEqual(self.client.get(f"/api/sets/{visible.id}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/sets/{locked.id}/").status_code, 404)
        for product_set in hidden:
            self.assertEqual(
                self.client.get(f"/api/sets/{product_set.id}/").status_code,
                404, product_set.name,
            )
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(f"/api/sets/{locked.id}/").status_code, 200)

    def test_shop_set_list_route_is_gone(self):
        self.kit("Open kit")
        self.assertEqual(self.client.get("/api/sets/").status_code, 404)

    def test_search_matches_category_with_only_sets(self):
        alpha = self.kit("alpha kit", self.photo)
        res = self.client.get("/api/search/", {"q": "Photo"}).json()
        self.assertEqual([c["id"] for c in res["categories"]], [self.photo.id])
        self.assertEqual([s["id"] for s in res["categories"][0]["sets"]], [alpha.id])
        # Inside a matched section, a set-only category is kept too.
        Category = type(self.photo)
        gear = Category.objects.create(name="Gear box")
        self.kit("Box kit", gear)
        self.section.categories.add(gear)
        sec = self.client.get("/api/search/", {"q": "Record"}).json()["sections"][0]
        self.assertIn(gear.id, [g["id"] for g in sec["categories"]])

    def test_section_list_counts_visible_sets(self):
        self.product("P", self.audio)
        visible, locked, hidden = self._hidden_kits()
        visible.categories.add(self.k4)
        locked.categories.add(self.k4)
        self.section.sets.add(visible, locked, *hidden)  # direct + via category: once
        self.kit("Audio kit", self.audio)

        def counts():
            row = self.client.get("/api/sections/").json()["results"][0]
            return row["product_count"], row["set_count"]

        self.assertEqual(counts(), (2, 2))
        self.client.force_login(self.member)
        self.assertEqual(counts(), (2, 3))


class CategoryShopVisibilityTests(CategoryShopFixture, APITestCase):
    """Products in an AccessGroup-restricted pool stay hidden (and uncounted)
    for non-members in every category view (concept §3.4, #78)."""

    def setUp(self):
        from accounts.models import AccessGroup

        self.build()
        self.locked = ResourcePool.objects.create(name="Locked", pool_id="LOCK")
        group = AccessGroup.objects.create(name="Music")
        group.pools.add(self.locked)
        self.member = User.objects.create_user(username="member")
        group.members.add(self.member)
        self.outsider = User.objects.create_user(username="outsider")
        self.product("Open cam", self.video)
        self.product("Locked cam", self.k4, pool=self.locked)

    def _seen(self, user):
        self.client.logout()
        if user:
            self.client.force_login(user)
        listed = self.client.get("/api/sections/").json()["results"][0]
        detail = self.client.get(f"/api/sections/{self.section.id}/").json()
        cams = next(g for g in detail["categories"] if g["id"] == self.cameras.id)
        cat = self.client.get(f"/api/categories/{self.video.id}/").json()
        search = self.client.get("/api/search/", {"q": "4K"}).json()
        return {
            "list": listed["product_count"],
            "detail": [p["title"] for p in cams["products"]],
            "category": [p["title"] for p in cat["products"]],
            "children": [(c["name"], c["product_count"]) for c in cat["children"]],
            "search": [c["name"] for c in search["categories"]],
        }

    def test_non_members_do_not_see_restricted_products(self):
        for user in (None, self.outsider):
            self.assertEqual(
                self._seen(user),
                {"list": 1, "detail": ["Open cam"], "category": ["Open cam"],
                 "children": [], "search": []},
            )

    def test_section_list_counts_per_section_respect_eligibility(self):
        """#63: one grouped computation, still correct per section."""
        from catalog.models import Category

        locked_root = Category.objects.create(name="Synths")
        locked_section = Section.objects.create(title="Locked only", position=5)
        locked_section.categories.add(locked_root)
        self.product("Moog", locked_root, pool=self.locked)

        def counts(user):
            self.client.logout()
            if user:
                self.client.force_login(user)
            results = self.client.get("/api/sections/").json()["results"]
            return {s["title"]: s["product_count"] for s in results}

        for user in (None, self.outsider):
            self.assertEqual(counts(user), {"Recording": 1, "Locked only": 0})
        self.assertEqual(counts(self.member), {"Recording": 2, "Locked only": 1})

    def test_restricted_children_hidden_and_ids_not_leaked(self):
        for user in (None, self.outsider):
            self.client.logout()
            if user:
                self.client.force_login(user)
            detail = self.client.get(f"/api/sections/{self.section.id}/").json()
            cams = next(g for g in detail["categories"] if g["id"] == self.cameras.id)
            # 4K is only used in the locked pool: its subtree product is
            # Video's visible one only, and no chip for 4K at root level.
            self.assertEqual([c["name"] for c in cams["children"]], ["Video"])
            self.assertEqual(len(cams["children"][0]["product_ids"]), 1)
            cat = self.client.get(f"/api/categories/{self.cameras.id}/").json()
            self.assertEqual(
                [c["product_ids"] for c in cat["children"]],
                [c["product_ids"] for c in cams["children"]],
            )
        locked_id = Product.objects.get(title="Locked cam").id
        self.client.force_login(self.member)
        detail = self.client.get(f"/api/sections/{self.section.id}/").json()
        cams = next(g for g in detail["categories"] if g["id"] == self.cameras.id)
        self.assertIn(locked_id, cams["children"][0]["product_ids"])

    def test_restricted_only_child_is_hidden_for_borrowers(self):
        from catalog.models import Category

        secret = Category.objects.create(name="Secret", parent=self.cameras, position=9)
        self.product("Hidden", secret, pool=self.locked)
        self.client.force_login(self.outsider)
        detail = self.client.get(f"/api/sections/{self.section.id}/").json()
        cams = next(g for g in detail["categories"] if g["id"] == self.cameras.id)
        self.assertNotIn("Secret", [c["name"] for c in cams["children"]])
        self.assertNotIn("Secret", str(cams))

    def test_member_sees_restricted_products(self):
        self.assertEqual(
            self._seen(self.member),
            {"list": 2, "detail": ["Open cam", "Locked cam"],
             "category": ["Open cam", "Locked cam"], "children": [("4K", 1)],
             "search": ["4K"]},
        )


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ManageCategoryApiTests(APITestCase):
    """Admin category management (#78): /api/manage/categories/."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        from catalog.models import Category

        self.Category = Category
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        pool = ResourcePool.objects.create(name="Lab", pool_id="lab")
        self.lender = User.objects.create_user(username="lena")
        make_lender(self.lender, pool)
        self.borrower = User.objects.create_user(username="alice")
        self.root = Category.objects.create(name="Cameras", position=0)
        self.child = Category.objects.create(name="Video", parent=self.root, position=0)
        self.other = Category.objects.create(name="Audio", position=1)
        self.url = "/api/manage/categories/"

    def test_permissions(self):
        self.client.force_login(self.borrower)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.lender)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(
            self.client.get(f"{self.url}{self.root.id}/").status_code, 200
        )
        for method, url, data in (
            ("post", self.url, {"name": "X"}),
            ("patch", f"{self.url}{self.root.id}/", {"name": "X"}),
            ("delete", f"{self.url}{self.other.id}/", None),
            ("post", f"{self.url}reorder/", {"order": [self.other.id, self.root.id]}),
        ):
            res = getattr(self.client, method)(url, data, format="json")
            self.assertEqual(res.status_code, 403, (method, url))

    def test_list_is_flat_tree_with_path_and_depth(self):
        self.client.force_login(self.admin)
        rows = self.client.get(self.url).json()
        self.assertIsInstance(rows, list)  # not paginated
        self.assertEqual(
            [(r["name"], r["parent"], r["depth"], r["path"]) for r in rows],
            [
                ("Cameras", None, 0, ["Cameras"]),
                ("Video", self.root.id, 1, ["Cameras", "Video"]),
                ("Audio", None, 0, ["Audio"]),
            ],
        )
        for key in (
            "name_de", "name_en", "description_de", "description_en", "image",
            "position", "sections", "products", "product_order", "product_count",
            "child_count",
        ):
            self.assertIn(key, rows[0])
        self.assertEqual(rows[0]["child_count"], 1)

    def test_list_query_count_is_flat(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(self.admin)
        pt = ProductType.objects.create(name="T")

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(self.url)
            return len(ctx.captured_queries)

        small = count()
        for i in range(5):
            c = self.Category.objects.create(name=f"N{i}", parent=self.child)
            Product.objects.create(product_type=pt, title=f"P{i}").categories.add(c)
        self.assertEqual(count(), small)

    def test_search_keeps_paths(self):
        self.client.force_login(self.admin)
        rows = self.client.get(self.url, {"search": "vid"}).json()
        self.assertEqual([r["path"] for r in rows], [["Cameras", "Video"]])

    def test_create_appends_among_siblings_and_validates_parent(self):
        self.client.force_login(self.admin)
        res = self.client.post(
            self.url, {"name_de": "Foto", "parent": self.root.id}, format="json"
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["position"], 1)
        self.assertEqual(res.data["path"], ["Cameras", "Foto"])
        top = self.client.post(self.url, {"name": "Licht"}, format="json")
        self.assertEqual(top.data["position"], 2)
        # Self / descendant / trashed parent are refused.
        bad_self = self.client.patch(
            f"{self.url}{self.root.id}/", {"parent": self.root.id}, format="json"
        )
        self.assertEqual(bad_self.status_code, 400)
        bad_desc = self.client.patch(
            f"{self.url}{self.root.id}/", {"parent": self.child.id}, format="json"
        )
        self.assertEqual(bad_desc.status_code, 400)
        self.other.soft_delete(None)
        bad_trashed = self.client.patch(
            f"{self.url}{self.child.id}/", {"parent": self.other.id}, format="json"
        )
        self.assertEqual(bad_trashed.status_code, 400)

    def test_moving_appends_to_new_siblings(self):
        self.client.force_login(self.admin)
        res = self.client.patch(
            f"{self.url}{self.other.id}/", {"parent": self.root.id}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["position"], 1)
        self.assertEqual(res.data["depth"], 1)

    def test_sections_only_for_top_level(self):
        section = Section.objects.create(title="Rec")
        self.client.force_login(self.admin)
        ok = self.client.patch(
            f"{self.url}{self.root.id}/", {"sections": [section.id]}, format="json"
        )
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["sections"], [section.id])
        bad = self.client.patch(
            f"{self.url}{self.child.id}/", {"sections": [section.id]}, format="json"
        )
        self.assertEqual(bad.status_code, 400)
        # A category in a section can't get a parent.
        moved = self.client.patch(
            f"{self.url}{self.root.id}/", {"parent": self.other.id}, format="json"
        )
        self.assertEqual(moved.status_code, 400)
        both = self.client.patch(
            f"{self.url}{self.root.id}/",
            {"parent": self.other.id, "sections": []},
            format="json",
        )
        self.assertEqual(both.status_code, 200, both.data)

    def test_reorder_among_siblings(self):
        third = self.Category.objects.create(name="Licht", position=2)
        sub2 = self.Category.objects.create(name="Foto", parent=self.root, position=1)
        self.client.force_login(self.admin)
        res = self.client.post(
            f"{self.url}reorder/",
            {"parent": None, "order": [third.id, self.root.id, self.other.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        names = [r["name"] for r in self.client.get(self.url).json() if r["depth"] == 0]
        self.assertEqual(names, ["Licht", "Cameras", "Audio"])
        res = self.client.post(
            f"{self.url}reorder/",
            {"parent": self.root.id, "order": [sub2.id, self.child.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.child.refresh_from_db()
        sub2.refresh_from_db()
        self.assertEqual((sub2.position, self.child.position), (0, 1))
        for payload in (
            {"parent": self.root.id, "order": [sub2.id]},  # incomplete
            {"order": [self.child.id, sub2.id]},  # parent missing → top level
            {"parent": "x", "order": [sub2.id, self.child.id]},
        ):
            res = self.client.post(f"{self.url}reorder/", payload, format="json")
            self.assertEqual(res.status_code, 400, payload)

    def test_product_order(self):
        pt = ProductType.objects.create(name="T")
        p1 = Product.objects.create(product_type=pt, title="B")
        p2 = Product.objects.create(product_type=pt, title="A")
        foreign = Product.objects.create(product_type=pt, title="Z")
        p1.categories.add(self.root)
        p2.categories.add(self.root)
        self.client.force_login(self.admin)
        url = f"{self.url}{self.root.id}/"
        self.assertEqual(
            self.client.get(url).data["products"],
            [{"id": p2.id, "title": "A"}, {"id": p1.id, "title": "B"}],
        )
        res = self.client.patch(
            url, {"product_order": [p1.id, foreign.id, p1.id, 99999]}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["product_order"], [p1.id])
        self.assertEqual([p["id"] for p in res.data["products"]], [p1.id, p2.id])
        self.assertEqual(res.data["product_count"], 2)

    def test_image_upload(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buffer = BytesIO()
        Image.new("RGB", (8, 8), (10, 120, 200)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("c.png", buffer.getvalue(), content_type="image/png")
        self.client.force_login(self.admin)
        res = self.client.post(
            f"{self.url}{self.root.id}/image/", {"image": upload}, format="multipart"
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("/categories/", res.data["image"])
        cleared = self.client.delete(f"{self.url}{self.root.id}/image/")
        self.assertIsNone(cleared.data["image"])
        # image is read-only in JSON
        res = self.client.patch(
            f"{self.url}{self.root.id}/", {"image": "x.png", "position": 9}, format="json"
        )
        self.root.refresh_from_db()
        self.assertFalse(self.root.image)
        self.assertEqual(self.root.position, 0)

    def test_destroy_refused_with_live_children(self):
        pt = ProductType.objects.create(name="T")
        product = Product.objects.create(product_type=pt, title="A")
        product.categories.add(self.child)
        self.client.force_login(self.admin)
        res = self.client.delete(f"{self.url}{self.root.id}/")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            self.client.delete(f"{self.url}{self.child.id}/").status_code, 204
        )
        self.assertTrue(self.Category.all_objects.get(pk=self.child.pk).is_trashed)
        # Trashed children don't block (purge order handles them).
        self.assertEqual(
            self.client.delete(f"{self.url}{self.root.id}/").status_code, 204
        )


class ManageSectionCategoryApiTests(APITestCase):
    """Sections pick and order top-level categories (#78)."""

    def setUp(self):
        from catalog.models import Category

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.a = Category.objects.create(name="A")
        self.b = Category.objects.create(name="B")
        self.sub = Category.objects.create(name="Sub", parent=self.a)

    def test_categories_and_order(self):
        res = self.client.post(
            "/api/manage/sections/",
            {"title": "S", "categories": [self.b.id, self.a.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["categories"], [self.b.id, self.a.id])
        self.assertEqual(res.data["category_count"], 2)
        section = Section.objects.get(pk=res.data["id"])
        self.assertEqual(section.category_order, [self.b.id, self.a.id])
        res = self.client.patch(
            f"/api/manage/sections/{section.id}/",
            {"categories": [self.a.id, self.b.id]},
            format="json",
        )
        self.assertEqual(res.data["categories"], [self.a.id, self.b.id])
        section.refresh_from_db()
        self.assertEqual(section.category_order, [self.a.id, self.b.id])

    def test_rejects_sub_category(self):
        res = self.client.post(
            "/api/manage/sections/",
            {"title": "S", "categories": [self.sub.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("categories", res.data)


class ManageProductCategoriesTests(APITestCase):
    """The product manage serializer carries ``categories`` (ids, #78)."""

    def test_round_trip(self):
        from catalog.models import Category

        admin = User.objects.create_user(username="boss", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        a = Category.objects.create(name="A")
        b = Category.objects.create(name="B", parent=a)
        pt = ProductType.objects.create(name="T")
        res = self.client.post(
            "/api/manage/products/",
            {"title": "P", "product_type": pt.id, "categories": [b.id, a.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(sorted(res.data["categories"]), sorted([a.id, b.id]))
        pid = res.data["id"]
        res = self.client.patch(
            f"/api/manage/products/{pid}/", {"categories": [a.id]}, format="json"
        )
        self.assertEqual(res.data["categories"], [a.id])
        self.assertEqual(
            list(Product.objects.get(pk=pid).categories.all()), [a]
        )
        # Omitting categories leaves them untouched.
        self.client.patch(f"/api/manage/products/{pid}/", {"title": "Q"}, format="json")
        self.assertEqual(list(Product.objects.get(pk=pid).categories.all()), [a])

    def test_write_keeps_links_to_trashed_categories(self):
        from catalog.models import Category

        admin = User.objects.create_user(username="boss", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        a = Category.objects.create(name="A")
        b = Category.objects.create(name="B")
        c = Category.objects.create(name="C")
        pt = ProductType.objects.create(name="T")
        product = Product.objects.create(title="P", product_type=pt)
        product.categories.set([a, b])
        b.soft_delete(admin)
        res = self.client.patch(
            f"/api/manage/products/{product.id}/", {"categories": [c.id]}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        linked = set(Category.all_objects.filter(products=product).values_list("id", flat=True))
        self.assertEqual(linked, {c.id, b.id})
        Category.all_objects.get(pk=b.pk).restore()
        res = self.client.get(f"/api/manage/products/{product.id}/")
        self.assertEqual(sorted(res.data["categories"]), sorted([b.id, c.id]))


class CategoryFixRound1Tests(CategoryShopFixture, APITestCase):
    """#78 fix round 1: empty categories hidden from borrowers, trashed
    ancestors, trashed sections in the filter, restore position."""

    def setUp(self):
        from accounts.models import AccessGroup

        self.build()
        self.locked = ResourcePool.objects.create(name="Locked", pool_id="LOCK")
        group = AccessGroup.objects.create(name="Music")
        group.pools.add(self.locked)
        self.member = User.objects.create_user(username="member")
        group.members.add(self.member)
        self.outsider = User.objects.create_user(username="outsider")
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.lender = User.objects.create_user(username="lena")
        make_lender(self.lender, self.pool)
        self.product("Open cam", self.k4)
        # Audio and Photo only hold restricted products.
        self.product("Locked mic", self.audio, pool=self.locked)
        self.product("Locked photo", self.photo, pool=self.locked)

    def _views(self, user):
        self.client.logout()
        if user:
            self.client.force_login(user)
        listed = self.client.get("/api/sections/").json()["results"][0]
        detail = self.client.get(f"/api/sections/{self.section.id}/").json()
        cams = self.client.get(f"/api/categories/{self.cameras.id}/").json()
        audio = self.client.get(f"/api/categories/{self.audio.id}/")
        return {
            "category_count": listed["category_count"],
            "groups": [g["name"] for g in detail["categories"]],
            "children": [c["name"] for c in cams["children"]],
            "audio": audio.status_code,
        }

    def test_borrowers_do_not_see_empty_categories(self):
        for user in (None, self.outsider):
            self.assertEqual(
                self._views(user),
                {"category_count": 1, "groups": ["Cameras"],
                 "children": ["Video"], "audio": 404},
            )
        self.assertEqual(
            self._views(self.member),
            {"category_count": 2, "groups": ["Audio", "Cameras"],
             "children": ["Video", "Photo"], "audio": 200},
        )

    def test_staff_and_lenders_see_everything(self):
        from catalog.models import Category

        empty = Category.objects.create(name="Empty", position=9)
        self.section.categories.add(empty)
        for user in (self.admin, self.lender):
            seen = self._views(user)
            self.assertEqual(seen["category_count"], 3, user)
            self.assertEqual(seen["groups"], ["Audio", "Cameras", "Empty"], user)
            self.assertEqual(seen["children"], ["Video", "Photo"], user)
            self.assertEqual(seen["audio"], 200, user)
            self.assertEqual(
                self.client.get(f"/api/categories/{empty.id}/").status_code, 200
            )

    def test_trashed_ancestor_rejected_as_parent_and_product_category(self):
        from catalog.models import Category

        self.cameras.soft_delete(None)  # Video/4K stay live but unreachable
        with self.assertRaises(Exception):
            Category(name="X").validate_parent(self.video)
        self.client.force_login(self.admin)
        res = self.client.post(
            "/api/manage/categories/",
            {"name": "X", "parent": self.k4.id}, format="json",
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.post(
            "/api/manage/products/",
            {"title": "P", "product_type": self.pt.id, "categories": [self.video.id]},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("categories", res.data)
        ok = self.client.post(
            "/api/manage/products/",
            {"title": "Q", "product_type": self.pt.id, "categories": [self.audio.id]},
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.data)

    def test_manage_list_paths_of_unreachable_rows_without_extra_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(self.admin)

        def get():
            with CaptureQueriesContext(connection) as ctx:
                rows = self.client.get("/api/manage/categories/").json()
            return len(ctx.captured_queries), rows

        small, _ = get()
        self.cameras.soft_delete(None)
        large, rows = get()
        by_name = {r["name"]: r for r in rows}
        self.assertEqual(by_name["4K"]["path"], ["Cameras", "Video", "4K"])
        self.assertEqual(by_name["4K"]["depth"], 2)
        self.assertLessEqual(large, small)

    def test_section_filter_ignores_trashed_section(self):
        self.client.force_login(self.member)
        res = self.client.get("/api/products/", {"section": self.section.id})
        self.assertEqual(res.data["count"], 3)
        self.section.soft_delete(None)
        res = self.client.get("/api/products/", {"section": self.section.id})
        self.assertEqual(res.data["count"], 0)

    def test_restored_category_goes_to_end_of_siblings(self):
        from catalog.models import Category

        self.video.soft_delete(None)  # was position 0 among Cameras' children
        Category.objects.create(name="Drone", parent=self.cameras, position=0)
        video = Category.all_objects.get(pk=self.video.pk)
        video.restore()
        video.refresh_from_db()
        self.assertEqual(video.position, 2)  # after Photo (1) and Drone (0)
        # A restored ancestor is appended among its own siblings too.
        self.cameras.soft_delete(None)
        Category.objects.filter(pk=self.audio.pk).update(position=7)
        k4 = Category.all_objects.get(pk=self.k4.pk)
        k4.soft_delete(None)
        k4.restore()
        cameras = Category.all_objects.get(pk=self.cameras.pk)
        self.assertFalse(cameras.is_trashed)
        self.assertEqual(cameras.position, 8)


class CategoryUniqueNameTests(APITestCase):
    """Live sibling names (and live root names) are unique (#78 fix round 1):
    DB constraints, a clean 400 in the manage API, a conflict on restore, and
    migration 0054 renaming existing duplicates."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.root = self._make("Cameras")
        self.child = self._make("Video", parent=self.root)
        self.client.force_login(self.admin)

    @staticmethod
    def _make(name, **kwargs):
        return Category.objects.create(name=name, name_de=name, name_en=name, **kwargs)

    def test_db_rejects_live_duplicates(self):
        from django.db import IntegrityError, transaction

        for kwargs in ({"name": "Cameras"}, {"name": "Video", "parent": self.root}):
            with self.subTest(**kwargs):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Category.objects.create(**kwargs)

    def test_same_name_allowed_elsewhere_and_next_to_trashed(self):
        Category.objects.create(name="Video")  # root, other level
        Category.objects.create(name="Cameras", parent=self.root)
        self.child.soft_delete(None)
        Category.objects.create(name="Video", parent=self.root)
        self.assertEqual(Category.all_objects.filter(name="Video").count(), 3)

    def test_manage_api_returns_400_on_duplicate(self):
        url = "/api/manage/categories/"
        res = self.client.post(url, {"name_de": "Cameras"}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        self.assertTrue(any(key.startswith("name") for key in res.json()), res.json())
        res = self.client.post(
            url, {"name_de": "Video", "parent": self.root.id}, format="json"
        )
        self.assertEqual(res.status_code, 400, res.content)
        other = self._make("Audio")
        res = self.client.patch(f"{url}{other.id}/", {"name_de": "Cameras"}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        # Moving a category next to a sibling of the same name is refused too.
        video2 = self._make("Video")
        res = self.client.patch(f"{url}{video2.id}/", {"parent": self.root.id}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        # A distinct name still works, and a root's name is fine one level down.
        res = self.client.post(url, {"name_de": "Lights"}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        res = self.client.post(
            url, {"name_de": "Cameras", "name_en": "Cameras", "parent": self.root.id},
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        # Same name next to a trashed sibling is fine too.
        self.child.soft_delete(None)
        res = self.client.post(
            url, {"name_de": "Video", "parent": self.root.id}, format="json"
        )
        self.assertEqual(res.status_code, 201, res.content)

    def test_restore_conflict_is_reported(self):
        self.child.soft_delete(None)
        Category.objects.create(name="Video", parent=self.root)
        res = self.client.post(f"/api/manage/trash/category/{self.child.id}/restore/")
        self.assertEqual(res.status_code, 409, res.content)
        self.assertIn("detail", res.json())
        self.assertTrue(Category.all_objects.get(pk=self.child.pk).is_trashed)

    def test_restore_conflict_of_trashed_ancestor_rolls_back(self):
        self.child.soft_delete(None)
        self.root.soft_delete(None)
        Category.objects.create(name="Cameras")
        res = self.client.post(f"/api/manage/trash/category/{self.child.id}/restore/")
        self.assertEqual(res.status_code, 409, res.content)
        self.assertTrue(Category.all_objects.get(pk=self.child.pk).is_trashed)
        self.assertTrue(Category.all_objects.get(pk=self.root.pk).is_trashed)

    def test_migration_renames_existing_duplicates(self):
        import importlib

        from django.apps import apps
        from django.db import connection

        module = importlib.import_module("catalog.migrations.0054_dedupe_category_names")
        # Dropped inside the test transaction (PostgreSQL DDL is
        # transactional), so the rollback brings them back.
        constraints = list(Category._meta.constraints)
        with connection.schema_editor() as editor:
            for constraint in constraints:
                editor.remove_constraint(Category, constraint)
        Category.objects.create(name="Cameras", position=5)
        Category.objects.create(name="Cameras (2)")  # suffix already taken
        third = Category.objects.create(name="Cameras", position=9)
        Category.objects.create(name="Video", parent=self.root)
        trashed = Category.objects.create(name="Video", parent=self.root)
        trashed.soft_delete(None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            module.forwards(apps, None)
        names = sorted(
            Category.all_objects.filter(parent__isnull=True)
            .rewrite(False).values_list("name", flat=True)
        )
        self.assertEqual(
            names, ["Cameras", "Cameras (2)", "Cameras (3)", "Cameras (4)"]
        )
        self.root.refresh_from_db()
        self.assertEqual(self.root.name, "Cameras")  # first by position wins
        third.refresh_from_db()
        self.assertEqual((third.name, third.name_en), ("Cameras (4)", "Cameras (4)"))
        self.assertEqual(
            sorted(
                Category.objects.filter(parent=self.root)
                .rewrite(False).values_list("name", flat=True)
            ),
            ["Video", "Video (2)"],
        )
        self.assertEqual(Category.all_objects.get(pk=trashed.pk).name, "Video")
        self.assertIn("Cameras (3)", out.getvalue())


class ProductRichTextTests(TestCase):
    """#98: product description and return info are rich HTML — sanitized on
    save and via the manage API, carried in the ZIP archive (rich images)
    and seen by ``cleanup_rich_images``."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.pt = ProductType.objects.create(name="Rich-Cam")

    def _png(self, colour=1):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (colour * 20, 10, 10)).save(buffer, format="PNG")
        return buffer.getvalue()

    def test_rich_fields_cover_all_language_columns(self):
        self.assertEqual(
            set(Product.rich_fields),
            {"description", "description_de", "description_en",
             "return_info", "return_info_de", "return_info_en"},
        )

    def test_model_save_sanitizes(self):
        product = Product.objects.create(
            product_type=self.pt, title="R1",
            description_de='<p onclick="x()">a</p><script>b</script>',
            return_info_en="<p>ok</p><script>bad()</script>",
        )
        product.refresh_from_db()
        self.assertEqual(product.description_de, "<p>a</p>")
        self.assertEqual(product.return_info_en, "<p>ok</p>")

    def test_manage_serializer_sanitizes(self):
        admin = User.objects.create_user(username="richadm", is_staff=True, is_superuser=True)
        product = Product.objects.create(product_type=self.pt, title="R2")
        self.client.force_login(admin)
        res = self.client.patch(
            f"/api/manage/products/{product.id}/",
            {"description_de": '<p>x</p><img src="x" onerror="y()">',
             "return_info_de": "<h2>Check</h2><script>z()</script>"},
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("onerror", res.json()["description_de"])
        self.assertEqual(res.json()["return_info_de"], "<h2>Check</h2>")

    def test_cleanup_keeps_images_referenced_by_products(self):
        from datetime import timedelta as _td
        import os

        from django.core.files.base import ContentFile

        Product.objects.create(
            product_type=self.pt, title="R3",
            description_en='<p><img src="/media/rich/prod.png"></p>',
            return_info_de='<p><img src="/media/rich/ret.png"></p>',
        )
        for name in ("prod.png", "ret.png", "orphan.png"):
            default_storage.save(f"rich/{name}", ContentFile(b"x"))
            ts = (timezone.now() - _td(days=30)).timestamp()
            os.utime(default_storage.path(f"rich/{name}"), (ts, ts))
        call_command("cleanup_rich_images", stdout=io.StringIO())
        self.assertTrue(default_storage.exists("rich/prod.png"))
        self.assertTrue(default_storage.exists("rich/ret.png"))
        self.assertFalse(default_storage.exists("rich/orphan.png"))

    def test_transfer_round_trip_carries_product_rich_images(self):
        import os
        import zipfile

        from django.core.files.base import ContentFile

        from catalog.transfer import build_archive, import_archive

        default_storage.save("rich/prod-de.png", ContentFile(self._png(1)))
        default_storage.save("rich/prod-ret.png", ContentFile(self._png(2)))
        Product.objects.create(
            product_type=self.pt, title="R4",
            description_de='<p>de</p><p><img src="/media/rich/prod-de.png" alt=""></p>',
            return_info_en='<p><img src="/media/rich/prod-ret.png" alt=""></p>',
        )
        archive = build_archive("full")
        names = set(zipfile.ZipFile(io.BytesIO(archive)).namelist())
        self.assertIn("media/rich/prod-de.png", names)
        self.assertIn("media/rich/prod-ret.png", names)

        shutil.rmtree(self.media_root)
        os.makedirs(self.media_root)
        import_archive(io.BytesIO(archive))
        self.assertTrue(default_storage.exists("rich/prod-de.png"))
        self.assertTrue(default_storage.exists("rich/prod-ret.png"))
        product = Product.objects.get(title="R4")
        self.assertIn('src="/media/rich/prod-de.png"', product.description_de)
        self.assertIn('src="/media/rich/prod-ret.png"', product.return_info_en)

    def test_transfer_import_renamed_image_rewrites_product_html(self):
        from django.core.files.base import ContentFile

        from catalog.transfer import build_archive, import_archive

        default_storage.save("rich/prod-x.png", ContentFile(self._png(3)))
        Product.objects.create(
            product_type=self.pt, title="R5",
            description_en='<p><img src="/media/rich/prod-x.png" alt=""></p>',
        )
        archive = build_archive("full")
        default_storage.delete("rich/prod-x.png")
        default_storage.save("rich/prod-x.png", ContentFile(b"different"))
        import_archive(io.BytesIO(archive))
        product = Product.objects.get(title="R5")
        self.assertNotIn("/media/rich/prod-x.png", product.description_en)
        self.assertIn('src="/media/rich/prod-x', product.description_en)

    def test_transfer_import_converts_plain_text_from_old_archive(self):
        import json
        import zipfile

        from catalog.transfer import build_archive, import_archive

        Product.objects.create(product_type=self.pt, title="R6")
        archive = build_archive("full")
        zin = zipfile.ZipFile(io.BytesIO(archive))
        manifest = json.loads(zin.read("manifest.json"))
        row = next(p for p in manifest["products"] if p["title"] == "R6")
        row["description_de"] = "Zeile 1\nZeile 2 & <b>"
        row["return_info_de"] = "Prüfen"
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zout:
            for item in zin.infolist():
                data = json.dumps(manifest) if item.filename == "manifest.json" else zin.read(item.filename)
                zout.writestr(item, data)
        import_archive(io.BytesIO(out.getvalue()))
        product = Product.objects.get(title="R6")
        self.assertEqual(product.description_de, "<p>Zeile 1<br>Zeile 2 &amp; &lt;b&gt;</p>")
        self.assertEqual(product.return_info_de, "<p>Prüfen</p>")


class ProductRichTextMigrationTests(TransactionTestCase):
    """#98: migration 0057 converts plain-text product descriptions and return
    info (bare + de/en columns) to HTML. Runs the real migration via the
    executor against historical models (no modeltranslation, no sanitizing
    save())."""

    BEFORE = ("catalog", "0056_remove_type_navigation")
    AFTER = ("catalog", "0057_product_rich_text")

    def _executor(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection)

    def _migrate(self, target):
        executor = self._executor()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            executor.migrate([target])
        return out.getvalue()

    def setUp(self):
        self._migrate(self.BEFORE)
        apps = self._executor().loader.project_state(self.BEFORE).apps
        self.Product = apps.get_model("catalog", "Product")
        PT = apps.get_model("catalog", "ProductType")
        self.pt = PT.objects.create(name="Migr-PT", name_de="Migr-PT")

    def tearDown(self):
        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(executor.loader.graph.leaf_nodes())

    def _product(self, title, **fields):
        return self.Product.objects.create(
            product_type=self.pt, title=title, title_de=title, **fields
        ).pk

    def _row(self, pk):
        return self.Product._base_manager.filter(pk=pk).values(
            "description", "description_de", "description_en",
            "return_info", "return_info_de", "return_info_en",
        ).get()

    def test_converts_mixed_columns(self):
        html = "<p>Schon <strong>HTML</strong></p>"
        pk = self._product(
            "M1",
            description="Bare <b> & 'q' \"d\"",
            description_de="Achtung <script>alert(1)</script> & Co\nZeile 2\n\nAbsatz 2",
            description_en=html,
            return_info="",
            return_info_de="Deckel\nAkku",
            return_info_en=None,
        )
        out = self._migrate(self.AFTER)
        self.assertIn("Converted texts of 1 product(s)", out)
        row = self._row(pk)
        self.assertEqual(row["description"], self._expected_bare)
        self.assertEqual(
            row["description_de"],
            "<p>Achtung &lt;script&gt;alert(1)&lt;/script&gt; &amp; Co<br>Zeile 2</p>"
            "<p>Absatz 2</p>",
        )
        self.assertEqual(row["description_en"], html)  # existing HTML untouched
        self.assertEqual(row["return_info"], "")  # empty skipped
        self.assertEqual(row["return_info_de"], "<p>Deckel<br>Akku</p>")
        self.assertIsNone(row["return_info_en"])

    @property
    def _expected_bare(self):
        from catalog.richtext import plain_to_html

        return plain_to_html("Bare <b> & 'q' \"d\"")

    def test_trashed_rows_converted(self):
        pk = self._product("M2", description_en="Line\n\n\nPara", deleted_at=timezone.now())
        self._migrate(self.AFTER)
        self.assertEqual(self._row(pk)["description_en"], "<p>Line</p><p>Para</p>")

    def test_second_run_is_byte_identical(self):
        import importlib

        pk = self._product(
            "M3",
            description_de="Quotes 'single' \"double\" & amp <tag>\nnext",
            return_info_en="It's \"fine\" & <ok>\n\nPara 2",
            description="Bare 'x' & \"y\"",
        )
        self._migrate(self.AFTER)
        first = self._row(pk)
        self.assertIn("&amp;", first["description_de"])
        self.assertNotIn("<tag>", first["description_de"])
        mod = importlib.import_module("catalog.migrations.0057_product_rich_text")
        apps = self._executor().loader.project_state(self.AFTER).apps
        with contextlib.redirect_stdout(io.StringIO()) as out:
            mod.forwards(apps, None)
        self.assertEqual(self._row(pk), first)
        self.assertEqual(out.getvalue(), "")


class SuggestCategoriesTests(APITestCase):
    """#98: AI suggests up to 3 existing categories for a product."""

    url = "/api/manage/products/suggest-categories/"

    def setUp(self):
        self.admin = User.objects.create_user(
            username="sugcatadm", is_staff=True, is_superuser=True
        )
        self.video = Category.objects.create(name="Video")
        self.cams = Category.objects.create(name="Kameras", parent=self.video)
        self.audio = Category.objects.create(name="Audio")
        self.trashed = Category.objects.create(name="Alt")
        self.trashed.soft_delete()
        self.pt = ProductType.objects.create(name="Kamera-Typ")

    def _post(self, data=None, user=None):
        self.client.force_login(user or self.admin)
        return self.client.post(
            self.url,
            data if data is not None else {"title": "Canon EOS R6"},
            format="json",
        )

    @override_settings(AI_PROVIDER="none")
    def test_503_when_disabled(self):
        self.assertEqual(self._post().status_code, 503)

    @override_settings(**_AI_ON)
    def test_borrower_forbidden_and_lender_allowed(self):
        borrower = User.objects.create_user(username="sugcatb")
        self.assertEqual(self._post(user=borrower).status_code, 403)
        lender = User.objects.create_user(username="sugcatl")
        pool = ResourcePool.objects.create(name="SugPool", pool_id="sugpool")
        make_lender(lender, pool)
        with patch("catalog.views.ai.chat_json", return_value={"suggestions": []}):
            self.assertEqual(self._post(user=lender).status_code, 200)

    def test_anonymous_rejected(self):
        res = self.client.post(self.url, {"title": "x"}, format="json")
        self.assertIn(res.status_code, (401, 403))

    @override_settings(**_AI_ON)
    def test_400_when_no_text(self):
        res = self._post({"title": " ", "description": "<p> </p>"})
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_400_unknown_product_type(self):
        res = self._post({"title": "Cam", "product_type": 999999})
        self.assertEqual(res.status_code, 400)

    @override_settings(**_AI_ON)
    def test_400_boolean_product_type(self):
        for value in (True, False):
            with patch("catalog.views.ai.chat_json") as chat:
                res = self._post({"title": "Cam", "product_type": value})
            self.assertEqual(res.status_code, 400, value)
            chat.assert_not_called()

    @override_settings(**_AI_ON)
    def test_valid_suggestions_with_paths(self):
        reply = {"suggestions": [
            {"id": self.cams.id, "reason": "Eine Kamera."},
            {"id": str(self.video.id), "reason": "Videotechnik"},
        ]}
        with patch("catalog.views.ai.chat_json", return_value=reply) as chat:
            res = self._post({
                "title": "Canon EOS R6",
                "short_description": "Vollformat",
                "description": "<p>Eine <strong>Kamera</strong></p>",
                "product_type": self.pt.id,
            })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"suggestions": [
            {"id": self.cams.id, "path": "Video › Kameras", "reason": "Eine Kamera."},
            {"id": self.video.id, "path": "Video", "reason": "Videotechnik"},
        ]})
        system, user = chat.call_args[0]
        self.assertIn("Video › Kameras", user)
        self.assertIn(str(self.cams.id), user)
        self.assertNotIn("Alt", user)  # trashed category not offered
        self.assertIn("Kamera-Typ", user)
        self.assertIn("Eine Kamera", user)
        self.assertNotIn("<strong>", user)  # HTML stripped to text

    @override_settings(**_AI_ON)
    def test_unknown_trashed_duplicate_dropped_and_capped(self):
        reply = {"suggestions": [
            {"id": 999999, "reason": "x"},
            {"id": self.trashed.id, "reason": "x"},
            {"id": self.cams.id, "reason": "a"},
            {"id": self.cams.id, "reason": "dup"},
            {"id": True, "reason": "bool"},
            {"id": self.video.id},
            {"id": self.audio.id, "reason": 5},
            {"id": self.audio.id, "reason": "late"},
        ]}
        extra = Category.objects.create(name="Licht")
        reply["suggestions"].append({"id": extra.id, "reason": "over cap"})
        with patch("catalog.views.ai.chat_json", return_value=reply):
            res = self._post()
        ids = [s["id"] for s in res.json()["suggestions"]]
        self.assertEqual(ids, [self.cams.id, self.video.id, self.audio.id])
        self.assertEqual(res.json()["suggestions"][1]["reason"], "")

    @override_settings(**_AI_ON)
    def test_malformed_output_gives_empty_list(self):
        for reply in (None, [], "text", {"suggestions": "x"}, {"suggestions": [1, "a", None]},
                      {"other": []}):
            with patch("catalog.views.ai.chat_json", return_value=reply):
                res = self._post()
            self.assertEqual(res.status_code, 200, reply)
            self.assertEqual(res.json(), {"suggestions": []}, reply)

    @override_settings(**_AI_ON)
    def test_502_on_ai_error(self):
        from basicbar_integrations.ai import AIError

        with patch("catalog.views.ai.chat_json", side_effect=AIError("boom")):
            self.assertEqual(self._post().status_code, 502)

    @override_settings(**_AI_ON)
    def test_no_categories_skips_ai(self):
        for c in (self.cams, self.video, self.audio):
            c.soft_delete()
        with patch("catalog.views.ai.chat_json") as chat:
            res = self._post()
        self.assertEqual(res.json(), {"suggestions": []})
        chat.assert_not_called()

    @override_settings(**_AI_ON)
    def test_input_is_capped(self):
        with patch("catalog.views.ai.chat_json", return_value={"suggestions": []}) as chat:
            res = self._post({"title": "T" * 5000, "description": "D" * 50000})
        self.assertEqual(res.status_code, 200)
        _, user = chat.call_args[0]
        self.assertLess(len(user), 10000)

    @override_settings(**_AI_ON)
    def test_reason_language_follows_request(self):
        with patch("catalog.views.ai.chat_json", return_value={"suggestions": []}) as chat:
            self.client.force_login(self.admin)
            self.client.post(self.url, {"title": "x"}, format="json", HTTP_ACCEPT_LANGUAGE="en")
        system, _ = chat.call_args[0]
        self.assertIn("English", system)


class ProductHtmlSearchTests(APITestCase):
    """#98: descriptions are HTML — search matches their visible text, not
    tag names or entity spellings (shop search, shop list, manage list)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="htmlsearch", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        pt = ProductType.objects.create(name="HS-PT")
        pool = ResourcePool.objects.create(name="HS-Pool", pool_id="hs-pool")
        self.tags = Product.objects.create(
            product_type=pt, title="Alpha",
            description_de="<ul><li>Zeile</li></ul><p>eins<br>zwei</p>",
            description_en="<ul><li>Line</li></ul><p>one<br>two</p>",
        )
        self.rnd = Product.objects.create(
            product_type=pt, title="Beta",
            description_de="<p>Für R&amp;D Labore</p>",
            description_en="<p>For R&amp;D labs</p>",
        )
        for i, product in enumerate((self.tags, self.rnd)):
            Resource.objects.create(
                product=product, resource_pool=pool,
                inventory_number=f"HS-{i}", qr_code_id=f"HS-QR-{i}",
            )

    def _ids(self, query):
        shop = {p["id"] for p in self.client.get("/api/search/", {"q": query}).json()["products"]}
        listed = self.client.get("/api/products/", {"search": query}).json()
        listed = listed["results"] if isinstance(listed, dict) else listed
        manage = self.client.get("/api/manage/products/", {"search": query}).json()["results"]
        return shop, {p["id"] for p in listed}, {p["id"] for p in manage}

    def test_tag_names_do_not_match(self):
        for query in ("br", "ul", "<p>"):
            with self.subTest(query=query):
                self.assertEqual(self._ids(query), (set(), set(), set()))

    def test_ampersand_matches_escaped_text(self):
        for found in self._ids("R&D"):
            self.assertEqual(found, {self.rnd.id})

    def test_words_and_titles_still_match(self):
        # Requests run in English (no LocaleMiddleware): the _en column.
        for found in self._ids("two"):
            self.assertEqual(found, {self.tags.id})
        for found in self._ids("Beta"):
            self.assertEqual(found, {self.rnd.id})

    def test_manage_search_requires_every_term(self):
        res = self.client.get("/api/manage/products/", {"search": "Alpha two"}).json()
        self.assertEqual([p["id"] for p in res["results"]], [self.tags.id])
        res = self.client.get("/api/manage/products/", {"search": "Alpha labs"}).json()
        self.assertEqual(res["results"], [])


class DurationLimitsShopTests(APITestCase):
    """Product detail exposes effective limits overall and per pool (#109)."""

    def setUp(self):
        self.pt = ProductType.objects.create(name="DurShopType", attribute_schema=[])
        self.pool_a = ResourcePool.objects.create(
            name="DigiLab", pool_id="DUR-A", default_max_days=7, position=0,
        )
        open_pool(self.pool_a)
        self.pool_b = ResourcePool.objects.create(
            name="Videostudio", pool_id="DUR-B", position=1,
        )
        open_pool(self.pool_b)
        self.product = Product.objects.create(
            product_type=self.pt, title="DurShopCam", lending_type="days",
        )
        self._n = 0

    def _unit(self, pool, **kwargs):
        self._n += 1
        return Resource.objects.create(
            product=self.product, resource_pool=pool,
            inventory_number=f"DS-{self._n}", qr_code_id=f"QR-DS-{self._n}", **kwargs,
        )

    def _detail(self):
        res = self.client.get(f"/api/products/{self.product.id}/")
        self.assertEqual(res.status_code, 200)
        return res.data

    def test_widest_range_and_per_pool_ranges(self):
        self._unit(self.pool_a)
        self._unit(self.pool_b)
        data = self._detail()
        # Videostudio has no limit → overall no limit.
        self.assertIsNone(data["effective_max_duration"])
        self.assertIsNone(data["effective_min_duration"])
        self.assertEqual(
            data["duration_limits_by_pool"],
            [
                {"pool_id": self.pool_a.id, "pool_name": "DigiLab", "min": None, "max": 7},
                {"pool_id": self.pool_b.id, "pool_name": "Videostudio", "min": None, "max": None},
            ],
        )

    def test_device_override_widens_its_pool(self):
        self.product.min_duration, self.product.max_duration = 2, 3
        self.product.save()
        self._unit(self.pool_a)
        self._unit(self.pool_a, max_duration=10, min_duration=1)
        data = self._detail()
        self.assertEqual(
            (data["effective_min_duration"], data["effective_max_duration"]), (1, 10)
        )
        self.assertEqual(
            data["duration_limits_by_pool"],
            [{"pool_id": self.pool_a.id, "pool_name": "DigiLab", "min": 1, "max": 10}],
        )

    def test_unbookable_units_are_ignored(self):
        self._unit(self.pool_a)
        self._unit(self.pool_b, status=Resource.Status.DEFECTIVE)
        data = self._detail()
        self.assertEqual(data["effective_max_duration"], 7)
        self.assertEqual(len(data["duration_limits_by_pool"]), 1)

    def test_hidden_pools_are_ignored(self):
        from accounts.models import AccessGroup

        self._unit(self.pool_a)
        self._unit(self.pool_b)
        group = AccessGroup.objects.create(name="Staff only")
        group.pools.add(self.pool_b)
        close_pool(self.pool_b)
        data = self._detail()  # anonymous → only DigiLab is visible
        self.assertEqual(data["effective_max_duration"], 7)
        self.assertEqual(
            [p["pool_id"] for p in data["duration_limits_by_pool"]], [self.pool_a.id]
        )

    def test_detail_query_count_independent_of_device_count(self):
        self._unit(self.pool_a)
        self._unit(self.pool_b)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as few:
            self._detail()
        for _ in range(15):
            self._unit(self.pool_a)
            self._unit(self.pool_b, max_duration=3)
        with CaptureQueriesContext(connection) as many:
            self._detail()
        self.assertEqual(len(many), len(few))


class DurationLimitsManageTests(APITestCase):
    """Manage product/resource expose inherited values and their source (#109)."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="duradmin", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.pt = ProductType.objects.create(name="DurManType", attribute_schema=[])
        self.pool_a = ResourcePool.objects.create(
            name="DigiLab", pool_id="DM-A", default_max_days=7, default_min_days=1,
            default_max_hours=4, position=0,
        )
        self.pool_b = ResourcePool.objects.create(
            name="Videostudio", pool_id="DM-B", position=1,
        )
        self.product = Product.objects.create(
            product_type=self.pt, title="DurManCam", lending_type="days",
        )
        self.unit_a = Resource.objects.create(
            product=self.product, resource_pool=self.pool_a,
            inventory_number="DM-1", qr_code_id="QR-DM-1",
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool_b,
            inventory_number="DM-2", qr_code_id="QR-DM-2",
        )

    def test_manage_product_lists_pool_defaults(self):
        data = self.client.get(f"/api/manage/products/{self.product.id}/").data
        self.assertEqual(
            data["pool_duration_defaults"],
            [
                {"pool_id": self.pool_a.id, "pool_name": "DigiLab", "min": 1, "max": 7},
                {"pool_id": self.pool_b.id, "pool_name": "Videostudio", "min": None, "max": None},
            ],
        )
        # The unit follows the product's lending type.
        self.product.lending_type = "hours"
        self.product.save()
        data = self.client.get(f"/api/manage/products/{self.product.id}/").data
        self.assertEqual(data["pool_duration_defaults"][0]["max"], 4)
        listed = self.client.get("/api/manage/products/").data["results"]
        self.assertEqual(listed[0]["pool_duration_defaults"][0]["max"], 4)

    def test_manage_resource_shows_effective_value_and_source(self):
        url = f"/api/manage/inventory/{self.unit_a.id}/"
        data = self.client.get(url).data
        self.assertEqual(data["lending_unit"], "days")
        self.assertEqual(
            (data["effective_max_duration"], data["effective_max_duration_source"]),
            (7, "pool"),
        )
        self.assertEqual(
            (data["inherited_max_duration"], data["inherited_max_duration_source"]),
            (7, "pool"),
        )
        self.product.max_duration = 5
        self.product.save()
        data = self.client.get(url).data
        self.assertEqual(
            (data["effective_max_duration"], data["effective_max_duration_source"]),
            (5, "product"),
        )
        res = self.client.patch(url, {"max_duration": 9}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            (res.data["effective_max_duration"], res.data["effective_max_duration_source"]),
            (9, "resource"),
        )
        self.assertEqual(
            (res.data["inherited_max_duration"], res.data["inherited_max_duration_source"]),
            (5, "product"),
        )
        self.assertEqual(res.data["max_duration"], 9)
        res = self.client.patch(url, {"max_duration": None}, format="json")
        self.assertEqual(res.data["effective_max_duration_source"], "product")
        unlimited = self.client.get(
            f"/api/manage/inventory/{Resource.objects.get(inventory_number='DM-2').id}/"
        ).data
        self.assertEqual(
            (unlimited["effective_min_duration"], unlimited["effective_min_duration_source"]),
            (None, "none"),
        )

    def test_manage_resource_rejects_min_above_max_and_zero(self):
        url = f"/api/manage/inventory/{self.unit_a.id}/"
        res = self.client.patch(url, {"min_duration": 5, "max_duration": 2}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(url, {"max_duration": 0}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_manage_product_rejects_min_above_max(self):
        url = f"/api/manage/products/{self.product.id}/"
        res = self.client.patch(url, {"min_duration": 5, "max_duration": 3}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("min_duration", res.data)
        self.product.max_duration = 3
        self.product.save()
        res = self.client.patch(url, {"min_duration": 4}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.patch(url, {"min_duration": 2}, format="json")
        self.assertEqual(res.status_code, 200, res.content)

    def test_manage_resource_rejects_inverted_effective_range(self):
        url = f"/api/manage/inventory/{self.unit_a.id}/"
        # Pool DigiLab: default 1–7 days; product min 5.
        self.product.min_duration = 5
        self.product.save()
        res = self.client.patch(url, {"max_duration": 3}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("max_duration", res.data)
        self.assertIn("5 days", str(res.data["max_duration"]))
        self.assertIn("3 days", str(res.data["max_duration"]))
        # Own min above the pool's default max (7).
        self.product.min_duration = None
        self.product.save()
        res = self.client.patch(url, {"min_duration": 9}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("min_duration", res.data)
        # Fixing both own values is fine.
        res = self.client.patch(
            url, {"min_duration": 9, "max_duration": 10}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_pool_defaults_only_list_active_pools_with_available_units(self):
        Resource.objects.filter(resource_pool=self.pool_b).update(
            status=Resource.Status.DEFECTIVE
        )
        data = self.client.get(f"/api/manage/products/{self.product.id}/").data
        self.assertEqual(
            [r["pool_id"] for r in data["pool_duration_defaults"]], [self.pool_a.id]
        )
        self.pool_a.is_active = False
        self.pool_a.save()
        data = self.client.get(f"/api/manage/products/{self.product.id}/").data
        self.assertEqual(data["pool_duration_defaults"], [])

    def test_resource_durations_round_trip_in_zip(self):
        from catalog.transfer import build_archive, import_archive

        self.unit_a.min_duration, self.unit_a.max_duration = 2, 6
        self.unit_a.save()
        archive = build_archive("full")
        Resource.objects.filter(pk=self.unit_a.pk).update(
            min_duration=None, max_duration=None
        )
        import_archive(io.BytesIO(archive))
        self.unit_a.refresh_from_db()
        self.assertEqual((self.unit_a.min_duration, self.unit_a.max_duration), (2, 6))


class DeviceAttributeTests(APITestCase):
    """Device-scope product-type properties stored on resources (#106)."""

    SCHEMA = [
        {"key": "mp", "label": "MP", "type": "number", "scope": "product"},
        {"key": "note", "label": "Note", "type": "short_text", "scope": "device"},
        {"key": "serviced", "label": "Serviced", "type": "date", "scope": "device"},
    ]

    def setUp(self):
        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        self.pt = ProductType.objects.create(name="Camera", attribute_schema=self.SCHEMA)
        self.product = Product.objects.create(product_type=self.pt, title="A7")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")

    def _post(self, product=None, **extra):
        data = {
            "product": (product or self.product).id, "resource_pool": self.pool.id,
            "inventory_number": "DL-1", "status": "available", **extra,
        }
        return self.client.post("/api/manage/inventory/", data, format="json")

    def test_create_cleans_attributes(self):
        res = self._post(attributes={
            "note": "hello", "serviced": "2026-01-02", "mp": 24, "bogus": 1,
        })
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(
            res.data["attributes"],
            {"note": {"de": "hello", "en": ""}, "serviced": "2026-01-02"},
        )

    def test_required_device_attribute_enforced(self):
        schema = [dict(a) for a in self.SCHEMA]
        schema[1]["required"] = True
        self.pt.attribute_schema = schema
        self.pt.save()
        res = self._post()
        self.assertEqual(res.status_code, 400)
        self.assertIn("note", res.data["attributes"])

    def test_product_change_keeps_shared_keys_only(self):
        other_type = ProductType.objects.create(name="Mic", attribute_schema=[
            {"key": "note", "label": "Note", "type": "short_text", "scope": "device"},
        ])
        other = Product.objects.create(product_type=other_type, title="Rode")
        res = self._post(attributes={"note": "n", "serviced": "2026-01-02"})
        rid = res.data["id"]
        res = self.client.patch(
            f"/api/manage/inventory/{rid}/", {"product": other.id}, format="json"
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["attributes"], {"note": {"de": "n", "en": ""}})

    def test_unrelated_edit_does_not_revalidate_attributes(self):
        res = self._post()
        schema = [dict(a) for a in self.SCHEMA]
        schema[1]["required"] = True
        self.pt.attribute_schema = schema
        self.pt.save()
        patch = self.client.patch(
            f"/api/manage/inventory/{res.data['id']}/",
            {"product": self.product.id, "storage_location": "Shelf"}, format="json",
        )
        self.assertEqual(patch.status_code, 200, patch.data)

    def test_serial_number_roundtrip(self):
        res = self._post(serial_number="SN-9")
        self.assertEqual(res.data["serial_number"], "SN-9")
        res = self.client.patch(
            f"/api/manage/inventory/{res.data['id']}/", {"serial_number": "SN-10"},
            format="json",
        )
        self.assertEqual(res.data["serial_number"], "SN-10")

    def _patch_schema(self, schema):
        return self.client.patch(
            f"/api/manage/product-types/{self.pt.id}/",
            {"attribute_schema": schema}, format="json",
        )

    def test_switch_to_device_scope_copies_product_value(self):
        self.pt.attribute_schema = [
            {"key": "mp", "label": "MP", "type": "short_text", "scope": "product"},
        ]
        self.pt.save()
        self.product.attributes = {"mp": {"de": "x", "en": ""}}
        self.product.save()
        r1 = Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R1", qr_code_id="qR1"
        )
        r2 = Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R2", qr_code_id="qR2",
            attributes={"mp": {"de": "y", "en": ""}},
        )
        res = self._patch_schema([
            {"key": "mp", "label": "MP", "type": "short_text", "scope": "device"},
        ])
        self.assertEqual(res.status_code, 200, res.data)
        r1.refresh_from_db()
        r2.refresh_from_db()
        self.assertEqual(r1.attributes, {"mp": {"de": "x", "en": ""}})
        self.assertEqual(r2.attributes, {"mp": {"de": "y", "en": ""}})
        # device -> product copies nothing
        res = self._patch_schema([
            {"key": "mp", "label": "MP", "type": "short_text", "scope": "product"},
        ])
        self.assertEqual(res.status_code, 200, res.data)
        self.product.refresh_from_db()
        # the product value was removed on the first switch: starts empty
        self.assertEqual(self.product.attributes, {})

    def test_switch_with_type_change_copies_nothing(self):
        self.pt.attribute_schema = [
            {"key": "mp", "label": "MP", "type": "short_text", "scope": "product"},
        ]
        self.pt.save()
        self.product.attributes = {"mp": {"de": "x", "en": ""}}
        self.product.save()
        r1 = Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R1", qr_code_id="qR1"
        )
        res = self._patch_schema([
            {"key": "mp", "label": "MP", "type": "date", "scope": "device"},
        ])
        self.assertEqual(res.status_code, 200, res.data)
        r1.refresh_from_db()
        self.assertEqual(r1.attributes, {})

    def test_attribute_usage_counts_devices(self):
        Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R1", qr_code_id="qR1",
            attributes={"serviced": "2026-01-02"},
        )
        Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R2", qr_code_id="qR2",
        )
        res = self.client.get(
            f"/api/manage/product-types/{self.pt.id}/attribute-usage/"
        )
        self.assertEqual(res.data["serviced"], 1)
        self.assertEqual(res.data["note"], 0)

    def test_transfer_roundtrip_and_product_import_drops_device_keys(self):
        from catalog.transfer import _normalise_import_attributes, build_archive, import_archive

        r = Resource.objects.create(
            product=self.product, resource_pool=self.pool, inventory_number="R1", qr_code_id="qR1",
            attributes={"serviced": "2026-01-02"},
        )
        archive = build_archive("full")
        Resource.objects.filter(pk=r.pk).update(attributes={})
        import json, zipfile
        zin0 = zipfile.ZipFile(io.BytesIO(archive))
        m0 = json.loads(zin0.read("manifest.json"))
        for row in m0["resources"]:
            row["attributes"]["mp"] = 5  # product-scope key must be dropped
        out0 = io.BytesIO()
        with zipfile.ZipFile(out0, "w") as zo:
            for item in zin0.infolist():
                zo.writestr(item, json.dumps(m0) if item.filename == "manifest.json" else zin0.read(item.filename))
        import_archive(io.BytesIO(out0.getvalue()))
        r.refresh_from_db()
        self.assertEqual(r.attributes, {"serviced": "2026-01-02"})

        import json, zipfile
        zin = zipfile.ZipFile(io.BytesIO(archive))
        manifest = json.loads(zin.read("manifest.json"))
        for row in manifest["resources"]:
            row.pop("attributes", None)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, json.dumps(manifest) if item.filename == "manifest.json" else zin.read(item.filename))
        import_archive(io.BytesIO(out.getvalue()))
        r.refresh_from_db()
        self.assertEqual(r.attributes, {})

        cleaned = _normalise_import_attributes(
            {"mp": 1, "note": "x", "unknown": 2}, self.SCHEMA, product=True
        )
        self.assertEqual(cleaned, {"mp": 1, "unknown": 2})


class ItemListTests(APITestCase):
    """Item list filters, property ordering and lent-until (items page)."""

    URL = "/api/manage/inventory/"

    def setUp(self):
        self.admin = User.objects.create_user(
            username="itemboss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        schema = [{"key": "last_maintenance", "type": "date", "scope": "device",
                   "label": "Last maintenance"}]
        pt = ProductType.objects.create(name="Cam", attribute_schema=schema)
        self.product = Product.objects.create(product_type=pt, title="A7")
        self.other = Product.objects.create(product_type=pt, title="B9")
        self.pool = ResourcePool.objects.create(name="Lab", pool_id="Lab")

    def _res(self, number, product=None, attributes=None):
        return Resource.objects.create(
            product=product or self.product, resource_pool=self.pool,
            inventory_number=number, qr_code_id=f"QR-{number}",
            attributes=attributes if attributes is not None else {},
        )

    def _numbers(self, query=""):
        res = self.client.get(f"{self.URL}?{query}")
        self.assertEqual(res.status_code, 200, getattr(res, "data", None))
        data = res.data["results"] if isinstance(res.data, dict) else res.data
        return [r["inventory_number"] for r in data]

    def _dated(self):
        self._res("a", attributes={"last_maintenance": "2026-01-10"})
        self._res("b", attributes={"last_maintenance": "2026-06-01"})
        self._res("c", attributes={"last_maintenance": ""})
        self._res("d")

    def test_product_filter(self):
        self._res("a")
        self._res("b", product=self.other)
        self.assertEqual(self._numbers(f"product={self.product.id}"), ["a"])
        self.assertEqual(self._numbers("product=abc"), [])

    def test_attr_before(self):
        self._dated()
        self.assertEqual(
            self._numbers("attr=last_maintenance&attr_before=2026-03-01"), ["a"]
        )

    def test_attr_empty(self):
        self._dated()
        self.assertEqual(
            sorted(self._numbers("attr=last_maintenance&attr_empty=1")), ["c", "d"]
        )

    def test_attr_before_invalid_date(self):
        res = self.client.get(
            f"{self.URL}?attr=last_maintenance&attr_before=nonsense"
        )
        self.assertEqual(res.status_code, 400)

    def test_attr_invalid_key(self):
        res = self.client.get(f"{self.URL}?attr=bad-key&attr_empty=1")
        self.assertEqual(res.status_code, 400)

    def test_ordering_by_property(self):
        self._dated()
        self.assertEqual(
            self._numbers("ordering=attr:last_maintenance"), ["a", "b", "c", "d"]
        )
        self.assertEqual(
            self._numbers("ordering=-attr:last_maintenance"), ["b", "a", "c", "d"]
        )

    def test_unknown_ordering_keeps_default(self):
        self._dated()
        self.assertEqual(self._numbers("ordering=bogus"), ["a", "b", "c", "d"])
        self.assertEqual(self._numbers("ordering=attr:bad-key"), ["a", "b", "c", "d"])

    def _lend(self, resource, end, handed_out=True, returned=False):
        from lending.models import Booking, BookingItem
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange as Range

        now = timezone.now()
        booking = Booking.objects.create(
            borrower=self.admin, status=Booking.Status.CONFIRMED,
            resource_pool=self.pool,
        )
        return BookingItem.objects.create(
            booking=booking, resource=resource,
            period=Range(end - timedelta(days=3), end),
            handed_out_at=now - timedelta(days=1) if handed_out else None,
            returned_at=now if returned else None,
        )

    def _rows(self):
        res = self.client.get(self.URL)
        data = res.data["results"] if isinstance(res.data, dict) else res.data
        return {r["inventory_number"]: r for r in data}

    def test_lent_until_and_overdue(self):
        now = timezone.now()
        late, fut = self._res("late"), self._res("fut")
        ret, notout = self._res("ret"), self._res("notout")
        self._res("free")
        self._lend(late, now - timedelta(days=1))
        self._lend(fut, now + timedelta(days=2))
        self._lend(ret, now - timedelta(days=1), returned=True)
        self._lend(notout, now + timedelta(days=2), handed_out=False)
        rows = self._rows()
        self.assertIsNotNone(rows["late"]["lent_until"])
        self.assertTrue(rows["late"]["overdue"])
        self.assertIsNotNone(rows["fut"]["lent_until"])
        self.assertFalse(rows["fut"]["overdue"])
        for key in ("ret", "notout", "free"):
            self.assertIsNone(rows[key]["lent_until"])
            self.assertFalse(rows[key]["overdue"])

    def test_retrieve_has_lent_until(self):
        r = self._res("x")
        self._lend(r, timezone.now() + timedelta(days=2))
        res = self.client.get(f"{self.URL}{r.id}/")
        self.assertEqual(res.status_code, 200)
        self.assertIsNotNone(res.data["lent_until"])
        self.assertFalse(res.data["overdue"])

    def test_product_filter_non_ascii_digit(self):
        self._res("a")
        self.assertEqual(self._numbers("product=%C2%B2"), [])

    def test_non_numeric_pool_gives_empty_list(self):
        self._res("a")
        self.assertEqual(self._numbers("pool=abc"), [])

    def test_attr_key_trailing_newline_rejected(self):
        res = self.client.get(f"{self.URL}?attr=last_maintenance%0A&attr_empty=1")
        self.assertEqual(res.status_code, 400)
        self._res("a")
        self.assertEqual(self._numbers("ordering=attr:last_maintenance%0A"), ["a"])


class ItemsByProductTests(APITestCase):
    """GET /api/manage/inventory/by-product/ (items page summaries)."""

    URL = "/api/manage/inventory/by-product/"

    def setUp(self):
        self.admin = User.objects.create_user(
            username="bpboss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        schema = [{"key": "last_maintenance", "type": "date", "scope": "device",
                   "label": "Last maintenance"}]
        self.pt = ProductType.objects.create(name="Cam", attribute_schema=schema)
        self.pt2 = ProductType.objects.create(name="Mic")
        self.pool = ResourcePool.objects.create(name="Lab", pool_id="Lab")
        self.pool2 = ResourcePool.objects.create(name="Studio", pool_id="Studio")
        self.product = Product.objects.create(product_type=self.pt, title="A7")
        self.empty = Product.objects.create(product_type=self.pt2, title="Boom")
        self._n = 0

    def _res(self, status="available", product=None, pool=None, **extra):
        self._n += 1
        return Resource.objects.create(
            product=product or self.product, resource_pool=pool or self.pool,
            inventory_number=f"N{self._n}", qr_code_id=f"QR-BP{self._n}",
            status=status, **extra,
        )

    def _lend(self, resource, end):
        from lending.models import Booking, BookingItem
        from django.db.backends.postgresql.psycopg_any import DateTimeTZRange as Range

        booking = Booking.objects.create(
            borrower=self.admin, status=Booking.Status.CONFIRMED,
            resource_pool=resource.resource_pool,
        )
        return BookingItem.objects.create(
            booking=booking, resource=resource,
            period=Range(end - timedelta(days=3), end),
            handed_out_at=timezone.now() - timedelta(days=1),
        )

    def _get(self, query=""):
        res = self.client.get(f"{self.URL}?{query}")
        self.assertEqual(res.status_code, 200, getattr(res, "data", None))
        return res.data

    def _rows(self, query=""):
        return {r["title"]: r for r in self._get(query)["results"]}

    def test_counts_and_return_dates(self):
        now = timezone.now()
        self._res()
        self._res()
        self._res("blocked")
        self._res("defective")
        self._res("retired")
        fut = self._res()
        late = self._res()
        self._lend(fut, now + timedelta(days=2))
        self._lend(late, now - timedelta(days=1))
        row = self._rows()["A7"]
        self.assertEqual(row["item_count"], 7)
        self.assertEqual(
            row["counts"],
            {"available": 2, "blocked": 1, "defective": 1, "retired": 1},
        )
        # The chips partition the items.
        self.assertEqual(
            sum(row["counts"].values()) + row["lent_out"] + row["overdue"], 7
        )
        self.assertEqual(row["lent_out"], 1)
        self.assertEqual(row["overdue"], 1)
        self.assertEqual(
            row["next_return"].date(), (now + timedelta(days=2)).date()
        )
        self.assertEqual(
            row["overdue_since"].date(), (now - timedelta(days=1)).date()
        )
        self.assertEqual(row["product_type"], self.pt.id)
        self.assertEqual(row["product_type_name"], "Cam")
        self.assertIsNone(row["image"])

    def test_lent_defective_item_counts_only_as_lent(self):
        # A unit marked defective while it's still out sits in one chip only.
        self._lend(self._res("defective"), timezone.now() - timedelta(days=2))
        row = self._rows()["A7"]
        self.assertEqual(row["overdue"], 1)
        self.assertEqual(row["counts"]["defective"], 0)
        self.assertEqual(
            sum(row["counts"].values()) + row["lent_out"] + row["overdue"],
            row["item_count"],
        )

    def test_hourly_loan_due_earlier_today_is_not_overdue(self):
        from django.utils import timezone as tz

        end = tz.localtime().replace(hour=0, minute=0, second=30, microsecond=0)
        res = self._res()
        self._lend(res, end)
        row = self._rows()["A7"]
        self.assertEqual(row["lent_out"], 1)
        self.assertEqual(row["overdue"], 0)
        self.assertIsNone(row["overdue_since"])
        self.assertEqual(row["next_return"], end)
        data = self.client.get(f"/api/manage/inventory/?product={self.product.id}").data
        results = data["results"] if isinstance(data, dict) else data
        self.assertFalse(results[0]["overdue"])

    def test_product_filter_counts_as_item_filter(self):
        self._res()
        rows = self._rows(f"product={self.product.id}")
        self.assertEqual(list(rows), ["A7"])

    def test_attr_empty_only_for_types_with_the_property(self):
        self._res()
        self._res(product=self.empty)
        rows = self._rows("attr=last_maintenance&attr_empty=1")
        self.assertEqual(list(rows), ["A7"])
        self.assertEqual(rows["A7"]["item_count"], 1)

    def test_attr_before_only_for_types_with_the_property(self):
        self._res(attributes={"last_maintenance": "2026-01-10"})
        self._res(product=self.empty, attributes={"last_maintenance": "2026-01-10"})
        rows = self._rows("attr=last_maintenance&attr_before=2026-03-01")
        self.assertEqual(list(rows), ["A7"])

    def test_no_lending_gives_null_dates(self):
        self._res()
        row = self._rows()["A7"]
        self.assertEqual(row["lent_out"], 0)
        self.assertEqual(row["overdue"], 0)
        self.assertIsNone(row["next_return"])
        self.assertIsNone(row["overdue_since"])

    def test_product_without_items_listed_with_zeros(self):
        self._res()
        row = self._rows()["Boom"]
        self.assertEqual(row["item_count"], 0)
        self.assertEqual(
            row["counts"],
            {"available": 0, "blocked": 0, "defective": 0, "retired": 0},
        )

    def test_paginated_and_ordered_by_title(self):
        data = self._get()
        self.assertEqual(data["count"], 2)
        self.assertEqual([r["title"] for r in data["results"]], ["A7", "Boom"])

    def test_product_type_filter(self):
        self.assertEqual(list(self._rows(f"product_type={self.pt2.id}")), ["Boom"])
        self.assertEqual(self._get("product_type=abc")["count"], 0)
        self.assertEqual(self._get("product_type=%C2%B2")["count"], 0)

    def test_search_title_or_item_numbers(self):
        self._res(serial_number="SN-XYZ")
        self.assertEqual(list(self._rows("search=boom")), ["Boom"])
        self.assertEqual(list(self._rows("search=xyz")), ["A7"])
        self.assertEqual(list(self._rows("search=N1")), ["A7"])
        self.assertEqual(self._get("search=boom+xyz")["count"], 0)

    def test_item_filter_omits_products_and_limits_counts(self):
        self._res()
        self._res("defective")
        rows = self._rows("status=defective")
        self.assertEqual(list(rows), ["A7"])
        self.assertEqual(rows["A7"]["item_count"], 1)
        self.assertEqual(rows["A7"]["counts"]["available"], 0)

    def test_attr_filter_active(self):
        self._res(attributes={"last_maintenance": "2026-01-10"})
        self._res(attributes={"last_maintenance": "2026-06-01"})
        rows = self._rows("attr=last_maintenance&attr_before=2026-03-01")
        self.assertEqual(list(rows), ["A7"])
        self.assertEqual(rows["A7"]["item_count"], 1)

    def test_pool_filter_active(self):
        self._res()
        self._res(pool=self.pool2)
        rows = self._rows(f"pool={self.pool2.id}")
        self.assertEqual(list(rows), ["A7"])
        self.assertEqual(rows["A7"]["item_count"], 1)

    def test_lender_scope(self):
        self._res()
        self._res(pool=self.pool2)
        lender = User.objects.create_user(username="bplender")
        make_lender(lender, self.pool2)
        self.client.force_login(lender)
        rows = self._rows()
        self.assertEqual(rows["A7"]["item_count"], 1)
        self.assertEqual(rows["Boom"]["item_count"], 0)
        self.assertEqual(list(self._rows(f"pool={self.pool2.id}")), ["A7"])

    def test_empty_filter_values_are_no_filter(self):
        rows = self._rows("status=&pool=&attr=")
        self.assertEqual(sorted(rows), ["A7", "Boom"])

    def test_non_numeric_pool_is_empty(self):
        self._res()
        self.assertEqual(self._get("pool=abc")["count"], 0)
        self.assertEqual(self._get("pool=%C2%B2")["count"], 0)

    def test_requires_lender_or_admin(self):
        self.client.force_login(User.objects.create_user(username="bpplain"))
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_image_is_cover_url(self):
        from .models import ProductImage

        ProductImage.objects.create(product=self.product, image="x/cover.png")
        self.assertTrue(self._rows()["A7"]["image"].startswith("http"))


class NotificationSettingApiTests(APITestCase):
    """The admin notification settings expose the pickup reminder (#81 f/u)."""

    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_authenticate(self.admin)
        self.url = "/api/manage/notification-setting/"

    def test_pickup_reminder_fields_round_trip(self):
        from .models import NotificationSetting

        data = self.client.get(self.url).data
        self.assertIs(data["pickup_reminder_enabled"], True)
        self.assertEqual(data["pickup_reminder_send_time"], "09:00:00")
        self.assertFalse(data["pickup_reminder_note_de"])
        response = self.client.put(
            self.url,
            {
                "pickup_reminder_enabled": False,
                "pickup_reminder_send_time": "07:30",
                "pickup_reminder_note_de": "Bitte Ausweis mitbringen.",
                "pickup_reminder_note_en": "Please bring your ID.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        setting = NotificationSetting.load()
        self.assertFalse(setting.pickup_reminder_enabled)
        self.assertEqual(setting.pickup_reminder_send_time.strftime("%H:%M"), "07:30")
        self.assertEqual(setting.pickup_reminder_note_de, "Bitte Ausweis mitbringen.")
        self.assertEqual(setting.pickup_reminder_note_en, "Please bring your ID.")


class OverdueReminderSettingApiTests(APITestCase):
    """#221: missed pickup / missed return settings, the pool notice switch
    and the per-product reminder setting in the manage APIs."""

    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_authenticate(self.admin)
        self.url = "/api/manage/notification-setting/"

    def test_defaults_and_round_trip(self):
        from .models import NotificationSetting

        data = self.client.get(self.url).data
        self.assertNotIn("reminder_note", data)
        self.assertIs(data["overdue_pickup_enabled"], True)
        self.assertEqual(data["overdue_pickup_count"], 1)
        self.assertEqual(data["overdue_pickup_interval_days"], 1)
        self.assertIs(data["overdue_return_enabled"], True)
        self.assertEqual(data["overdue_return_count"], 3)
        self.assertEqual(data["overdue_return_interval_days"], 1)
        response = self.client.put(self.url, {
            "overdue_pickup_enabled": False,
            "overdue_pickup_count": 2,
            "overdue_pickup_interval_days": 14,
            "overdue_pickup_note_de": "Abholen!",
            "overdue_return_count": 10,
            "overdue_return_interval_days": 3,
            "overdue_return_note_en": "Bring it back.",
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        setting = NotificationSetting.load()
        self.assertFalse(setting.overdue_pickup_enabled)
        self.assertEqual(setting.overdue_pickup_count, 2)
        self.assertEqual(setting.overdue_pickup_interval_days, 14)
        self.assertEqual(setting.overdue_pickup_note_de, "Abholen!")
        self.assertEqual(setting.overdue_return_count, 10)
        self.assertEqual(setting.overdue_return_interval_days, 3)
        self.assertEqual(setting.overdue_return_note_en, "Bring it back.")

    def test_bounds(self):
        for field, value in (
            ("overdue_pickup_count", 0), ("overdue_pickup_count", 11),
            ("overdue_return_count", 0), ("overdue_return_count", 11),
            ("overdue_pickup_interval_days", 0), ("overdue_pickup_interval_days", 15),
            ("overdue_return_interval_days", 0), ("overdue_return_interval_days", 15),
        ):
            response = self.client.put(self.url, {field: value}, format="json")
            self.assertEqual(response.status_code, 400, (field, value))
            self.assertIn(field, response.data)

    def test_pool_switch_and_product_setting(self):
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        data = self.client.get(f"/api/manage/pools/{pool.id}/").data
        self.assertIs(data["notify_on_overdue_return"], True)
        response = self.client.patch(
            f"/api/manage/pools/{pool.id}/", {"notify_on_overdue_return": False},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        pool.refresh_from_db()
        self.assertFalse(pool.notify_on_overdue_return)

        ptype = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=ptype, title="Alpha")
        url = f"/api/manage/products/{product.id}/"
        self.assertEqual(self.client.get(url).data["overdue_reminders"], "auto")
        response = self.client.patch(url, {"overdue_reminders": "never"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.overdue_reminders, "never")
        response = self.client.patch(url, {"overdue_reminders": "sometimes"}, format="json")
        self.assertEqual(response.status_code, 400)


class SetItemsMigrationTests(TransactionTestCase):
    """#93: 0063 turns the set↔product M2M into ``ProductSetItem`` rows
    (quantity 1, positions in the old id order) without losing data, and 0064
    converts plain-text set descriptions to HTML. Reversible back to 0062."""

    BEFORE = ("catalog", "0062_pickup_reminder_send_time")
    AFTER = ("catalog", "0064_productset_image_rich_text")

    def _executor(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection)

    def _migrate(self, target):
        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate([target])

    def _apps(self, target):
        return self._executor().loader.project_state(target).apps

    def setUp(self):
        self._migrate(self.BEFORE)
        apps = self._apps(self.BEFORE)
        PT = apps.get_model("catalog", "ProductType")
        Product = apps.get_model("catalog", "Product")
        ProductSet = apps.get_model("catalog", "ProductSet")
        pt = PT.objects.create(name="Mig-PT", name_de="Mig-PT")
        self.p = [
            Product.objects.create(product_type=pt, title=t, title_de=t).pk
            for t in ("Z-last-title", "A-first-title", "M-mid")
        ]
        kit = ProductSet.objects.create(
            name="Mig kit", name_de="Mig kit",
            description="Plain & <b>\n\nPara", description_de="Zeile 1\nZeile 2",
            description_en="<p>Already</p>",
        )
        # Added in a non-id order; positions follow the through-row id order.
        kit.products.add(self.p[2])
        kit.products.add(self.p[0])
        kit.products.add(self.p[1])
        self.kit = kit.pk

    def tearDown(self):
        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(executor.loader.graph.leaf_nodes())

    def test_forward_and_backward(self):
        self._migrate(self.AFTER)
        apps = self._apps(self.AFTER)
        Item = apps.get_model("catalog", "ProductSetItem")
        ProductSet = apps.get_model("catalog", "ProductSet")
        rows = list(
            Item.objects.filter(product_set_id=self.kit)
            .order_by("position", "id")
            .values_list("product_id", "quantity", "position")
        )
        self.assertEqual(
            rows, [(self.p[2], 1, 0), (self.p[0], 1, 1), (self.p[1], 1, 2)]
        )
        kit = ProductSet._base_manager.get(pk=self.kit)
        self.assertEqual(set(kit.products.values_list("pk", flat=True)), set(self.p))
        self.assertEqual(kit.description_de, "<p>Zeile 1<br>Zeile 2</p>")
        self.assertEqual(kit.description_en, "<p>Already</p>")
        self.assertIn("&amp; &lt;b&gt;", kit.description)
        self.assertFalse(kit.image)

        self._migrate(self.BEFORE)
        old = self._apps(self.BEFORE).get_model("catalog", "ProductSet")
        kit = old._base_manager.get(pk=self.kit)
        self.assertEqual(set(kit.products.values_list("pk", flat=True)), set(self.p))


class SetGalleryMigrationTests(TransactionTestCase):
    """#93 follow-up: 0066 moves a set's single ``image`` into its gallery
    (position 0) before 0067 drops the column; reversible."""

    BEFORE = ("catalog", "0065_productsetitem_quantity_check")
    AFTER = ("catalog", "0067_remove_productset_image")

    def _executor(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        return MigrationExecutor(connection)

    def _migrate(self, target):
        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate([target])

    def _apps(self, target):
        return self._executor().loader.project_state(target).apps

    def setUp(self):
        self._migrate(self.BEFORE)
        ProductSet = self._apps(self.BEFORE).get_model("catalog", "ProductSet")
        self.with_image = ProductSet.objects.create(
            name="Pictured", name_de="Pictured", image="sets/kit.png"
        ).pk
        self.without = ProductSet.objects.create(name="Plain", name_de="Plain").pk

    def tearDown(self):
        executor = self._executor()
        with contextlib.redirect_stdout(io.StringIO()):
            executor.migrate(executor.loader.graph.leaf_nodes())

    def test_forward_and_backward(self):
        self._migrate(self.AFTER)
        Image = self._apps(self.AFTER).get_model("catalog", "ProductSetImage")
        self.assertEqual(
            list(Image.objects.values_list("product_set_id", "image", "position")),
            [(self.with_image, "sets/kit.png", 0)],
        )
        self._migrate(self.BEFORE)
        ProductSet = self._apps(self.BEFORE).get_model("catalog", "ProductSet")
        self.assertEqual(
            ProductSet._base_manager.get(pk=self.with_image).image.name, "sets/kit.png"
        )
        self.assertFalse(ProductSet._base_manager.get(pk=self.without).image)


class UploadedImageValidationTests(APITestCase):
    """#119: gallery and single-image uploads are decoded and re-encoded like
    rich-text images (real format, no metadata, size/pixel limits, uuid
    names), and replaced/removed files are deleted unless still referenced."""

    GALLERIES = ("products", "product-sets")
    SINGLES = ("pools", "sections", "categories")

    def setUp(self):
        from catalog.models import ProductSet

        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        self.admin = User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.admin)
        product_type = ProductType.objects.create(name="Camera")
        self.product = Product.objects.create(product_type=product_type, title="Alpha")
        self.pool = ResourcePool.objects.create(name="DigiLab", pool_id="DigiLab")
        self.pset = ProductSet.objects.create(name="Kit", resource_pool=self.pool)
        self.section = Section.objects.create(title="Recording")
        self.category = Category.objects.create(name="Cameras")
        self.ids = {
            "products": self.product.id, "product-sets": self.pset.id,
            "pools": self.pool.id, "sections": self.section.id,
            "categories": self.category.id,
        }
        self.prefix = {
            "products": "products/", "product-sets": "sets/", "pools": "pools/",
            "sections": "sections/", "categories": "categories/",
        }

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _png_bytes(size=(8, 8)):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", size, (10, 120, 200)).save(buffer, format="PNG")
        return buffer.getvalue()

    @staticmethod
    def _exif_jpeg_bytes():
        from PIL import Image

        img = Image.new("RGB", (8, 8), (1, 2, 3))
        exif = Image.Exif()
        exif[0x010F] = "Camera Inc"
        exif[0x8825] = {1: "N", 2: (52.0, 16.0, 0.0), 3: "E", 4: (8.0, 2.0, 0.0)}
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", exif=exif.tobytes())
        return buffer.getvalue()

    def _url(self, kind):
        action = "images" if kind in self.GALLERIES else "image"
        return f"/api/manage/{kind}/{self.ids[kind]}/{action}/"

    def _post(self, kind, data, name="pic.png", content_type="image/png", **extra):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(name, data, content_type=content_type)
        # File deletes run on commit (#119): execute them like a real request.
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                self._url(kind), {"image": upload}, format="multipart", **extra
            )

    def _delete(self, url):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.delete(url)

    def _stored_name(self, kind, response):
        url = response.json()["image"]
        return url[url.index("/media/") + len("/media/"):]

    def _files(self):
        import os

        found = set()
        for root, _dirs, files in os.walk(self.media_root):
            for name in files:
                found.add(os.path.relpath(os.path.join(root, name), self.media_root))
        return found

    # -- validation ----------------------------------------------------------
    def test_valid_image_is_reencoded_without_exif_under_uuid_name(self):
        import re

        from PIL import Image

        for kind in self.GALLERIES + self.SINGLES:
            response = self._post(kind, self._exif_jpeg_bytes(), name="my photo.png")
            self.assertIn(response.status_code, (200, 201), (kind, response.content))
            name = self._stored_name(kind, response)
            self.assertRegex(
                name, rf"^{re.escape(self.prefix[kind])}[0-9a-f]{{32}}\.jpg$", kind
            )
            with default_storage.open(name) as fh:
                stored = Image.open(io.BytesIO(fh.read()))
                self.assertEqual(stored.format, "JPEG", kind)
                self.assertFalse(stored.getexif(), kind)

    def test_png_keeps_png_extension(self):
        for kind in self.GALLERIES + self.SINGLES:
            response = self._post(kind, self._png_bytes(), name="x.jpg", content_type="image/jpeg")
            self.assertIn(response.status_code, (200, 201), kind)
            self.assertTrue(self._stored_name(kind, response).endswith(".png"), kind)

    def test_text_named_png_is_rejected(self):
        for kind in self.GALLERIES + self.SINGLES:
            response = self._post(kind, b"just some text, not an image")
            self.assertEqual(response.status_code, 400, kind)
            self.assertEqual(
                response.json()["detail"],
                "The file is not a supported image (PNG, JPEG, GIF, WebP).",
                kind,
            )
        self.assertEqual(self._files(), set())

    def test_svg_is_rejected(self):
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
               b'<script>alert(1)</script></svg>')
        for kind in self.GALLERIES + self.SINGLES:
            response = self._post(kind, svg, name="x.svg", content_type="image/svg+xml")
            self.assertEqual(response.status_code, 400, kind)
        self.assertEqual(self._files(), set())

    def test_oversized_file_is_rejected(self):
        from catalog import images

        with patch.object(images, "UPLOAD_IMAGE_MAX_BYTES", 10):
            for kind in self.GALLERIES + self.SINGLES:
                response = self._post(kind, self._png_bytes())
                self.assertEqual(response.status_code, 400, kind)
                self.assertEqual(
                    response.json()["detail"], "The image is too large (max. 15 MB).", kind
                )
        self.assertEqual(self._files(), set())

    def test_limit_is_15_mb(self):
        from catalog import images

        self.assertEqual(images.UPLOAD_IMAGE_MAX_BYTES, 15 * 1024 * 1024)

    def test_too_many_pixels_is_rejected(self):
        from catalog import images

        with patch.object(images, "UPLOAD_IMAGE_MAX_PIXELS", 10):
            for kind in self.GALLERIES + self.SINGLES:
                response = self._post(kind, self._png_bytes())
                self.assertEqual(response.status_code, 400, kind)
                self.assertEqual(
                    response.json()["detail"],
                    "The image has too many pixels (max. 64 megapixels).",
                    kind,
                )
        self.assertEqual(self._files(), set())

    def test_limits(self):
        from catalog import images, rich_images

        self.assertEqual(images.UPLOAD_IMAGE_MAX_PIXELS, 64_000_000)
        self.assertEqual(images.UPLOAD_IMAGE_MAX_EDGE, 4096)
        self.assertEqual(rich_images.RICH_IMAGE_MAX_PIXELS, 40_000_000)

    def test_upload_above_rich_pixel_limit_is_accepted_and_downscaled(self):
        """A 50 MP photo (scaled down here: limits patched to keep the test
        fast) passes the 64 MP upload limit although rich text allows only
        40 MP, and is stored with the long edge capped."""
        from PIL import Image

        from catalog import images, rich_images

        def jpeg(size):
            buffer = io.BytesIO()
            Image.new("RGB", size, (200, 30, 30)).save(buffer, format="JPEG")
            return buffer.getvalue()

        with patch.object(rich_images, "RICH_IMAGE_MAX_PIXELS", 40 * 40), \
                patch.object(images, "UPLOAD_IMAGE_MAX_PIXELS", 64 * 64), \
                patch.object(images, "UPLOAD_IMAGE_MAX_EDGE", 16):
            for kind, data in (("products", jpeg((50, 40))),
                               ("pools", self._png_bytes((50, 40)))):
                response = self._post(kind, data)
                self.assertIn(response.status_code, (200, 201), (kind, response.content))
                with default_storage.open(self._stored_name(kind, response)) as fh:
                    stored = Image.open(io.BytesIO(fh.read()))
                    self.assertLessEqual(max(stored.size), 16, kind)
                    self.assertEqual(stored.size, (16, 13), kind)

    def test_animation_is_downscaled_frame_by_frame(self):
        from PIL import Image

        from catalog import images

        frames = [Image.new("RGB", (40, 20), (80 * i, 0, 0)) for i in range(3)]
        buffer = io.BytesIO()
        frames[0].save(buffer, format="GIF", save_all=True, append_images=frames[1:],
                       duration=50, loop=0)
        with patch.object(images, "UPLOAD_IMAGE_MAX_EDGE", 10):
            response = self._post("products", buffer.getvalue(), name="a.gif",
                                  content_type="image/gif")
        self.assertEqual(response.status_code, 201, response.content)
        with default_storage.open(self._stored_name("products", response)) as fh:
            stored = Image.open(io.BytesIO(fh.read()))
            self.assertEqual(stored.size, (10, 5))
            self.assertEqual(stored.n_frames, 3)

    def test_messages_are_translated_to_german(self):
        from catalog import images

        response = self._post("pools", b"text", HTTP_ACCEPT_LANGUAGE="de")
        self.assertEqual(
            response.json()["detail"],
            "Die Datei ist kein unterstütztes Bild (PNG, JPEG, GIF, WebP).",
        )
        with patch.object(images, "UPLOAD_IMAGE_MAX_BYTES", 10):
            response = self._post("pools", self._png_bytes(), HTTP_ACCEPT_LANGUAGE="de")
        self.assertEqual(response.json()["detail"], "Das Bild ist zu groß (max. 15 MB).")

    # -- file cleanup --------------------------------------------------------
    def test_replacing_single_image_deletes_old_file(self):
        for kind in self.SINGLES:
            first = self._stored_name(kind, self._post(kind, self._png_bytes()))
            second = self._stored_name(kind, self._post(kind, self._png_bytes()))
            self.assertNotEqual(first, second)
            self.assertFalse(default_storage.exists(first), kind)
            self.assertTrue(default_storage.exists(second), kind)

    def test_clearing_single_image_deletes_file(self):
        for kind in self.SINGLES:
            name = self._stored_name(kind, self._post(kind, self._png_bytes()))
            response = self._delete(self._url(kind))
            self.assertEqual(response.status_code, 200, kind)
            self.assertIsNone(response.json()["image"], kind)
            self.assertFalse(default_storage.exists(name), kind)

    def test_shared_file_is_kept(self):
        """A category image migrated from a product type (#78) may share its
        file with other categories — also trashed ones."""
        from django.core.files.base import ContentFile

        name = default_storage.save("categories/shared.png", ContentFile(self._png_bytes()))
        Category.objects.filter(pk=self.category.pk).update(image=name)
        other = Category.objects.create(name="Other", image=name)
        other.soft_delete()  # trashed: still references the file
        self.assertTrue(Category.all_objects.get(pk=other.pk).is_trashed)

        self._delete(self._url("categories"))
        self.assertTrue(default_storage.exists(name))
        # Replacing (instead of clearing) keeps it too.
        Category.objects.filter(pk=self.category.pk).update(image=name)
        self._post("categories", self._png_bytes())
        self.assertTrue(default_storage.exists(name))
        # Once nothing references it any more, it goes.
        Category.all_objects.filter(pk=other.pk).update(image=None)
        Category.objects.filter(pk=self.category.pk).update(image=name)
        self._delete(self._url("categories"))
        self.assertFalse(default_storage.exists(name))

    def test_file_shared_with_another_model_is_kept(self):
        from django.core.files.base import ContentFile

        name = default_storage.save("pools/shared.png", ContentFile(self._png_bytes()))
        ResourcePool.objects.filter(pk=self.pool.pk).update(image=name)
        Section.objects.filter(pk=self.section.pk).update(image=name)
        self._delete(self._url("pools"))
        self.assertTrue(default_storage.exists(name))

    def test_gallery_delete_removes_file(self):
        for kind in self.GALLERIES:
            response = self._post(kind, self._png_bytes())
            name = self._stored_name(kind, response)
            image_id = response.json()["id"]
            deleted = self._delete(f"{self._url(kind)}{image_id}/")
            self.assertEqual(deleted.status_code, 204, kind)
            self.assertFalse(default_storage.exists(name), kind)

    def test_gallery_delete_keeps_file_referenced_by_trashed_row(self):
        response = self._post("products", self._png_bytes())
        name = self._stored_name("products", response)
        trashed = Section.objects.create(title="Old", image=name)
        trashed.soft_delete()
        self._delete(f"{self._url('products')}{response.json()['id']}/")
        self.assertTrue(default_storage.exists(name))

    def test_failing_file_delete_does_not_fail_the_request(self):
        name = self._stored_name("pools", self._post("pools", self._png_bytes()))
        with patch.object(default_storage, "delete", side_effect=RuntimeError("boom")), \
                self.assertLogs("catalog.images", "WARNING"):
            response = self._delete(self._url("pools"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(default_storage.exists(name))

    def test_rolled_back_change_keeps_the_file(self):
        """Deletes wait for the commit: without one, the file stays."""
        name = self._stored_name("pools", self._post("pools", self._png_bytes()))
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.client.delete(self._url("pools"))
        self.assertEqual(len(callbacks), 1)
        self.assertTrue(default_storage.exists(name))

    def test_gallery_delete_keeps_shared_file(self):
        from catalog.models import ProductImage

        response = self._post("products", self._png_bytes())
        name = self._stored_name("products", response)
        ProductImage.objects.create(product=self.product, image=name, position=5)
        self._delete(f"{self._url('products')}{response.json()['id']}/")
        self.assertTrue(default_storage.exists(name))


class TransferImageValidationTests(TestCase):
    """#119: images imported from a ZIP archive (galleries, pools, sections,
    categories) go through the same validation and re-encode as uploads;
    invalid ones are skipped and listed, the import still succeeds."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

    def _wipe_media(self):
        import os

        shutil.rmtree(self.media_root)
        os.makedirs(self.media_root)

    def test_import_reencodes_valid_and_skips_invalid_images(self):
        from django.core.files.base import ContentFile
        from PIL import Image

        from catalog.models import ProductImage
        from catalog.transfer import build_archive, import_archive

        product_type = ProductType.objects.create(name="Camera")
        product = Product.objects.create(product_type=product_type, title="Alpha")
        image = ProductImage(product=product, position=0)
        image.image.save(
            "photo.jpg", ContentFile(UploadedImageValidationTests._exif_jpeg_bytes()),
            save=True,
        )
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        pool.image.save("evil.png", ContentFile(b"<svg>not an image</svg>"), save=True)
        section = Section.objects.create(title="Recording")
        section.image.save(
            "sec.jpg", ContentFile(UploadedImageValidationTests._png_bytes()), save=True
        )
        archive = build_archive("full")
        self._wipe_media()

        summary = import_archive(io.BytesIO(archive))
        self.assertIn("pools/evil.png", summary["skipped_media"])
        self.assertFalse(default_storage.exists("pools/evil.png"))
        stored = ProductImage.objects.get(product=product, position=0).image.name
        self.assertEqual(stored, "products/photo.jpg")
        with default_storage.open(stored) as fh:
            self.assertFalse(Image.open(io.BytesIO(fh.read())).getexif())
        # A PNG named .jpg is stored under its real format's extension.
        section.refresh_from_db()
        self.assertEqual(section.image.name, "sections/sec.png")
        self.assertTrue(default_storage.exists("sections/sec.png"))

    def test_oversized_archive_image_is_skipped(self):
        from django.core.files.base import ContentFile

        from catalog import images
        from catalog.transfer import build_archive, import_archive

        category = Category.objects.create(name="Camera")
        category.image.save(
            "cam.png", ContentFile(UploadedImageValidationTests._png_bytes()), save=True
        )
        archive = build_archive("full")
        self._wipe_media()
        with patch.object(images, "UPLOAD_IMAGE_MAX_BYTES", 10):
            summary = import_archive(io.BytesIO(archive))
        self.assertIn("categories/cam.png", summary["skipped_media"])
        self.assertFalse(default_storage.exists("categories/cam.png"))

    def test_skipped_invalid_image_keeps_existing_rows_image(self):
        from django.core.files.base import ContentFile

        from catalog.transfer import build_archive, import_archive

        pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        pool.image.save("evil.png", ContentFile(b"not an image"), save=True)
        archive = build_archive("full")
        # Meanwhile the pool got a proper image (under another name).
        name = default_storage.save(
            "pools/good.png", ContentFile(UploadedImageValidationTests._png_bytes())
        )
        ResourcePool.objects.filter(pk=pool.pk).update(image=name)

        summary = import_archive(io.BytesIO(archive))
        self.assertIn("pools/evil.png", summary["skipped_media"])
        pool.refresh_from_db()
        self.assertEqual(pool.image.name, "pools/good.png")

    def test_raster_logo_is_processed_svg_kept(self):
        from django.core.files.base import ContentFile

        from catalog.transfer import build_archive, import_archive

        ws = WelcomeSetting.objects.create()
        ws.logo.save("logo.png", ContentFile(b"<html>not a png</html>"), save=True)
        archive = build_archive("full")
        self._wipe_media()
        summary = import_archive(io.BytesIO(archive))
        self.assertIn("branding/logo.png", summary["skipped_media"])

        svg = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
        ws = WelcomeSetting.objects.get()
        ws.logo.save("logo.svg", ContentFile(svg), save=True)
        archive = build_archive("full")
        self._wipe_media()
        import_archive(io.BytesIO(archive))
        ws.refresh_from_db()
        with ws.logo.open("rb") as fh:
            self.assertEqual(fh.read(), svg)


class AdminImageFieldsReadOnlyTests(TestCase):
    """#119: the Django admin shows catalog images read-only, so a raw admin
    upload can't bypass the validation and re-encode."""

    def setUp(self):
        from django.core.files.base import ContentFile

        from catalog.models import ProductImage, ProductSet, ProductSetImage

        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        admin_user = User.objects.create_user(
            username="root", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin_user)
        png = UploadedImageValidationTests._png_bytes()
        product = Product.objects.create(
            product_type=ProductType.objects.create(name="Camera"), title="Alpha"
        )
        ProductImage(product=product).image.save("p.png", ContentFile(png))
        pool = ResourcePool.objects.create(name="DigiLab", pool_id="digilab")
        pool.image.save("pool.png", ContentFile(png))
        pset = ProductSet.objects.create(name="Kit", resource_pool=pool)
        ProductSetImage(product_set=pset).image.save("s.png", ContentFile(png))
        category = Category.objects.create(name="Cameras")
        section = Section.objects.create(title="Recording")
        self.objects = [product, pool, pset, category, section]

    def test_change_forms_have_no_file_input(self):
        for obj in self.objects:
            opts = obj._meta
            url = reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=[obj.pk])
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, opts.model_name)
            self.assertNotContains(response, 'type="file"', msg_prefix=opts.model_name)
        response = self.client.get(
            reverse("admin:catalog_resourcepool_change", args=[self.objects[1].pk])
        )
        self.assertContains(response, "pools/pool.png")
        self.assertContains(response, "uploaded and changed in the Ausleihbar app")
        response = self.client.get(
            reverse("admin:catalog_product_change", args=[self.objects[0].pk])
        )
        self.assertContains(response, "products/p.png")

    def test_welcome_setting_logo_is_read_only(self):
        from django.core.files.base import ContentFile

        ws = WelcomeSetting.objects.create()
        ws.logo.save("logo.svg", ContentFile(b"<svg/>"), save=True)
        response = self.client.get(
            reverse("admin:catalog_welcomesetting_change", args=[ws.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'type="file"')
        self.assertContains(response, "branding/logo.svg")
        self.assertContains(response, "app&#x27;s admin page")

    def test_add_forms_have_no_file_input(self):
        for model in ("resourcepool", "category", "section", "product", "productset",
                      "welcomesetting"):
            response = self.client.get(reverse(f"admin:catalog_{model}_add"))
            self.assertEqual(response.status_code, 200, model)
            self.assertNotContains(response, 'type="file"', msg_prefix=model)


class LogoUploadHardeningTests(APITestCase):
    """#119: the logo upload allows image extensions only, re-encodes raster
    logos, stores SVG as is and uses random file names."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.client.force_login(User.objects.create_user(
            username="boss", is_staff=True, is_superuser=True
        ))

    def _post(self, name, data, content_type="image/png"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                "/api/manage/welcome-setting/logo/",
                {"logo": SimpleUploadedFile(name, data, content_type=content_type)},
                format="multipart",
            )

    def _stored(self):
        return WelcomeSetting.objects.get().logo.name

    def test_extension_allowlist(self):
        for name in ("logo.html", "logo.png.html", "logo", "logo.svgz"):
            response = self._post(name, UploadedImageValidationTests._png_bytes())
            self.assertEqual(response.status_code, 400, name)

    def test_raster_logo_is_reencoded_under_uuid_name(self):
        from PIL import Image

        response = self._post("My Logo.png", UploadedImageValidationTests._exif_jpeg_bytes())
        self.assertEqual(response.status_code, 200, response.content)
        name = self._stored()
        self.assertRegex(name, r"^branding/[0-9a-f]{32}\.jpg$")
        with default_storage.open(name) as fh:
            self.assertFalse(Image.open(io.BytesIO(fh.read())).getexif())

    def test_invalid_raster_logo_is_rejected(self):
        response = self._post("logo.png", b"<svg onload='x'></svg>")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"],
            "The file is not a supported image (PNG, JPEG, GIF, WebP).",
        )

    def test_svg_kept_as_is_under_uuid_name_and_old_file_deleted(self):
        svg = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
        self._post("logo.png", UploadedImageValidationTests._png_bytes())
        first = self._stored()
        response = self._post("Logo.SVG", svg, content_type="image/svg+xml")
        self.assertEqual(response.status_code, 200)
        name = self._stored()
        self.assertRegex(name, r"^branding/[0-9a-f]{32}\.svg$")
        with default_storage.open(name) as fh:
            self.assertEqual(fh.read(), svg)
        self.assertFalse(default_storage.exists(first))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.delete("/api/manage/welcome-setting/logo/")
        self.assertFalse(default_storage.exists(name))


class DocsDemoSeedTests(TestCase):
    """``seed_docs_demo`` (website screenshots): guarded, idempotent, and it
    creates every object the shot list needs."""

    def _seed(self, *args):
        out = io.StringIO()
        with patch("common.docs_guard.docs_database_active", return_value=True):
            call_command("seed_docs_demo", *args, stdout=out)
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def test_guard_refuses_a_non_docs_database(self):
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "Only for the docs database"):
            call_command("seed_docs_demo", stdout=io.StringIO())
        self.assertFalse(get_user_model().objects.filter(username="alex").exists())

    def test_guard_checks_the_database_name(self):
        from common import docs_guard

        self.assertFalse(docs_guard.docs_database_active())  # test_ausleihbar
        with patch.dict(docs_guard.connection.settings_dict, {"NAME": "ausleihbar_docs"}):
            self.assertTrue(docs_guard.docs_database_active())

    def test_seed_creates_the_shot_data(self):
        from accounts import roles
        from lending.models import Block, Booking
        from lending.services import overdue_items

        summary = self._seed()
        User = get_user_model()
        alex = User.objects.get(username="alex")
        robin = User.objects.get(username="robin")
        kim = User.objects.get(username="kim")
        sam = User.objects.get(username="sam")

        self.assertEqual(
            set(summary),
            {"users", "pools", "categories", "products", "resources", "sets", "bookings",
             "desks", "displays", "lti", "checkin_product"},
        )
        self.assertEqual(set(summary["users"]), {"alex", "kim", "sam", "robin"})
        self.assertEqual(summary["users"]["alex"], alex.id)
        self.assertTrue(Category.objects.filter(pk=summary["categories"]["kameras"]).exists())
        # Three lending pools plus the desk department and the course pool.
        self.assertEqual(ResourcePool.objects.count(), 5)
        self.assertEqual(len(summary["pools"]), 3)
        interview = ProductSet.objects.get(name_de="Interview-Set")
        self.assertEqual(interview.items.count(), 3)
        self.assertEqual(summary["sets"]["interview-set"], interview.id)
        self.assertTrue(
            Product.objects.filter(
                use_type=Product.UseType.ONSITE, requires_handout=False
            ).exists()
        )
        self.assertTrue(
            Product.objects.filter(
                use_type=Product.UseType.ONSITE, requires_handout=True
            ).exists()
        )
        self.assertTrue(Product.objects.filter(lending_type=Product.LendingType.HOURS).exists())
        for slug, pid in summary["products"].items():
            self.assertTrue(Product.objects.filter(pk=pid).exists(), slug)

        statuses = set(alex.bookings.values_list("status", flat=True))
        self.assertTrue(
            {"cart", "pending", "confirmed", "handed_out", "returned", "cancelled"}
            <= statuses,
            statuses,
        )
        cart = alex.bookings.get(status=Booking.Status.CART)
        self.assertEqual(
            len({i.resource.resource_pool_id for i in cart.items.filter(is_active=True)}), 2
        )
        self.assertTrue(cart.expires_at > timezone.now())
        overdue = Booking.objects.get(code=summary["bookings"]["alex_overdue"])
        self.assertTrue(overdue_items(overdue)[1])  # overdue return

        self.assertTrue(robin.is_blocked())
        self.assertFalse(alex.is_blocked())
        self.assertTrue(
            Strike.objects.exclude(user__in=[robin, alex]).exists()
        )
        strike_target = Booking.objects.get(code=summary["bookings"]["strike_target"])
        self.assertNotIn(strike_target.borrower, [alex, robin])
        self.assertTrue(Block.objects.filter(resource_pool__isnull=True).exists())
        self.assertTrue(Block.objects.filter(resource_pool__isnull=False).exists())
        self.assertTrue(alex.favorites.exists())

        roles.invalidate_cache()
        pools = summary["pools"]
        self.assertEqual(
            roles.managed_pool_ids(kim),
            {pools["medienlabor"], pools["podcast-studio"], summary["desks"]["pool"]},
        )
        # Open lending pools carry "Alle Angemeldeten" (ADR-0021), also after --reset.
        from accounts.eligibility import eligible_pool_ids

        open_ids = eligible_pool_ids(None)
        self.assertIn(pools["medienlabor"], open_ids)
        self.assertIn(pools["podcast-studio"], open_ids)
        self.assertNotIn(pools["makerspace"], open_ids)
        self.assertTrue(roles.is_app_admin(sam))
        self.assertFalse(roles.is_app_admin(kim))

    def test_seed_pins_the_shop_rows_and_clears_the_logo(self):
        from catalog.models import ShopSetting, WelcomeSetting

        ShopSetting.objects.update_or_create(
            pk=1, defaults={"show_popular": False, "show_new_arrivals": False}
        )
        welcome = WelcomeSetting.load()
        WelcomeSetting.objects.filter(pk=welcome.pk).update(logo="branding/real-logo.svg")
        self._seed()
        shop = ShopSetting.load()
        self.assertTrue(shop.show_popular)
        self.assertTrue(shop.show_new_arrivals)
        self.assertFalse(WelcomeSetting.load().logo)

    def test_language_option_sets_users_language_and_free_texts(self):
        from accounts.models import AccessGroup
        from lending.models import Block, Booking

        summary = self._seed("--reset", "--language", "en")
        users = get_user_model().objects.filter(username__in=["alex", "kim", "sam", "robin"])
        self.assertEqual(set(users.values_list("language", flat=True)), {"en"})
        self.assertTrue(AccessGroup.objects.filter(name="Teaching staff").exists())
        pending = Booking.objects.get(code=summary["bookings"]["alex_pending"])
        self.assertEqual(pending.note, "For the media practice seminar")
        self.assertTrue(Block.objects.filter(reason="Stocktaking").exists())
        # Back to German: the same objects, German texts again.
        self._seed("--language", "de")
        self.assertEqual(
            get_user_model().objects.get(username="alex").language, "de"
        )
        self.assertEqual(
            list(AccessGroup.objects.filter(name__in=["Lehrende", "Teaching staff"])
                 .values_list("name", flat=True)),
            ["Lehrende"],
        )

    def test_day_overview_has_every_bucket(self):
        summary = self._seed()
        kim = get_user_model().objects.get(username="kim")
        self.client.force_login(kim)
        data = self.client.get("/api/manage/bookings/day/").json()
        for bucket in ("to_confirm", "pickups", "returns", "overdue", "onsite"):
            self.assertTrue(data[bucket], bucket)
        self.assertIn(summary["bookings"]["alex_pickup_today"], [b["code"] for b in data["pickups"]])
        self.assertIn(summary["bookings"]["alex_return_today"], [b["code"] for b in data["returns"]])

    def test_hourly_bookings_lie_within_opening_hours(self):
        from lending.models import BookingItem
        from lending.services import _within_opening_hours

        summary = self._seed()
        # Except the check-in booth: its booking follows the seed's clock (so
        # its check-in is open whenever the shots run), not the opening hours.
        items = BookingItem.objects.filter(
            resource__product__lending_type=Product.LendingType.HOURS
        ).exclude(
            booking__code=summary["bookings"]["alex_checkin_today"]
        ).select_related("resource__resource_pool")
        today = timezone.localdate()
        touching_today = 0
        for item in items:
            hours = item.resource.resource_pool.opening_hours
            label = f"{item.resource} {item.period}"
            self.assertTrue(_within_opening_hours(hours, item.period.lower, is_end=False), label)
            self.assertTrue(_within_opening_hours(hours, item.period.upper, is_end=True), label)
            self.assertEqual(
                timezone.localtime(item.period.lower).date(),
                timezone.localtime(item.period.upper).date(), label,
            )
            if timezone.localtime(item.period.lower).date() == today:
                touching_today += 1
        self.assertGreaterEqual(touching_today, 3)

    def test_a_blocked_weekday_soon_without_bookings(self):
        from lending.models import Block, BookingItem

        self._seed()
        today = timezone.localdate()
        soon = [
            b for b in Block.objects.filter(resource_pool__isnull=False)
            if timezone.localtime(b.period.lower).date() <= today + timedelta(days=18)
        ]
        self.assertTrue(soon)
        block = soon[0]
        self.assertLess(timezone.localtime(block.period.lower).weekday(), 5)
        self.assertFalse(
            BookingItem.objects.filter(
                resource__resource_pool=block.resource_pool, period__overlap=block.period
            ).exists()
        )

    def test_statistics_have_past_returned_loans(self):
        from lending.models import BookingItem

        self._seed()
        past = timezone.now() - timedelta(days=14)
        returned = BookingItem.objects.filter(returned_at__lt=past)
        self.assertGreaterEqual(returned.count(), 10)
        self.assertTrue(returned.filter(returned_at__gt=Upper("period")).exists())

    def test_seed_is_idempotent(self):
        from basicbar_lti.models import LtiPlatform
        from desksharing.models import Display, Feature, Floor, Place, Reservation, Room
        from lending.models import Block, Booking
        from lti.models import LtiCourseLink

        def counts():
            return {
                "users": get_user_model().objects.count(),
                "pools": ResourcePool.all_objects.count(),
                "products": Product.all_objects.count(),
                "resources": Resource.all_objects.count(),
                "categories": Category.all_objects.count(),
                "sections": Section.all_objects.count(),
                "sets": ProductSet.all_objects.count(),
                "bookings": Booking.objects.count(),
                "blocks": Block.objects.count(),
                "strikes": Strike.objects.count(),
                "groups": AccessGroup.objects.count(),
                "floors": Floor.objects.count(),
                "rooms": Room.objects.count(),
                "places": Place.objects.count(),
                "features": Feature.objects.count(),
                "reservations": Reservation.objects.count(),
                "displays": Display.objects.count(),
                "course_links": LtiCourseLink.objects.count(),
                "platforms": LtiPlatform.objects.count(),
            }

        self._seed()
        first = counts()
        summary = self._seed()
        self.assertEqual(counts(), first)
        self.assertTrue(get_user_model().objects.get(username="robin").is_blocked())
        self.assertEqual(
            Booking.objects.filter(borrower__username="alex", status="cart").count(), 1
        )
        self.assertTrue(Booking.objects.filter(code=summary["bookings"]["alex_pending"]).exists())

    def test_reset_rebuilds_from_scratch(self):
        self._seed()
        stray = ProductType.objects.create(name="Stray")
        Product.objects.create(product_type=stray, title="Stray product")
        get_user_model().objects.create(username="stray.user")
        summary = self._seed("--reset")
        self.assertFalse(Product.all_objects.filter(title="Stray product").exists())
        self.assertFalse(get_user_model().objects.filter(username="stray.user").exists())
        self.assertEqual(ResourcePool.all_objects.count(), 5)
        self.assertEqual(
            get_user_model().objects.get(username="alex").id, summary["users"]["alex"]
        )

    def test_seed_creates_desk_display_and_course_data(self):
        from accounts.eligibility import eligible_pool_ids
        from desksharing import displays as display_auth
        from datetime import datetime, time

        from desksharing.models import DeskSettings, Display, Floor, Place, Reservation
        from desksharing.serializers import validate_plan
        from lending import checkin
        from lending.models import BookingItem
        from lti.models import LtiCourseLink

        # An in-hours moment today, so the check-in window is open whenever
        # the test runs (check-in itself ignores opening hours).
        moment = timezone.make_aware(datetime.combine(timezone.localdate(), time(11, 7)))
        with patch("django.utils.timezone.now", return_value=moment):
            summary = self._seed()
        User = get_user_model()
        lea = User.objects.get(username="lea")
        mika = User.objects.get(username="mika")
        today = timezone.localdate()

        desks = summary["desks"]
        pool_id = desks["pool"]
        self.assertTrue(DeskSettings.objects.get(pool_id=pool_id).enabled)
        floor = Floor.objects.get(pk=desks["floor"])
        validate_plan(floor.plan, set(floor.rooms.values_list("pk", flat=True)))
        room_shapes = [s for s in floor.plan["shapes"] if s["type"] == "room"]
        self.assertGreaterEqual(len(room_shapes), 2)
        places = Place.objects.filter(room__floor=floor, pool_id=pool_id)
        self.assertGreaterEqual(places.filter(plan_symbol__isnull=False).count(), 6)
        meeting = Place.objects.get(pk=desks["meeting_room"])
        self.assertEqual(meeting.kind, Place.Kind.MEETING_ROOM)
        self.assertEqual(places.filter(kind=Place.Kind.MEETING_ROOM).count(), 1)
        for slug, data in desks["places"].items():
            self.assertEqual(Place.objects.get(pk=data["id"]).qr_token, data["token"], slug)
        self.assertEqual(set(desks["rooms"].values()),
                         set(floor.rooms.values_list("pk", flat=True)))

        todays = [
            r for r in Reservation.objects.filter(status=Reservation.Status.ACTIVE)
            if timezone.localtime(r.period.lower).date() == today
        ]
        self.assertGreaterEqual(len(todays), 3)
        mikas = [r for r in todays if r.holder_id == mika.id]
        self.assertTrue(mikas)
        self.assertTrue(all(r.holder_hidden and r.place.kind == Place.Kind.DESK for r in mikas))
        self.assertTrue(mika.desk_profile.hide_name)
        self.assertTrue(any(r.place_id == meeting.id for r in todays))

        shown = summary["displays"]
        self.assertTrue(Display.objects.filter(room_id=shown["room_sign_room"]).exists())
        self.assertTrue(display_auth.valid_secret(shown["board_secret"]))
        board = Display.objects.get(secret_hash=display_auth.hash_secret(shown["board_secret"]))
        self.assertEqual(board.kind, Display.Kind.BOARD)
        self.assertTrue(board.is_paired)
        self.assertEqual(list(board.board_pools.values_list("pk", flat=True)), [pool_id])
        self.assertTrue(board.board_groups.exists())
        item_sign = Display.objects.get(resource_id=shown["item_sign_resource"])
        self.assertTrue(item_sign.resource.product.is_self_service)

        course_pool = ResourcePool.objects.get(pk=summary["lti"]["pool"])
        self.assertTrue(course_pool.is_personal)
        self.assertEqual(course_pool.owner, lea)
        self.assertTrue(LtiCourseLink.objects.filter(pool=course_pool, is_active=True).exists())
        self.assertNotIn(course_pool.id, eligible_pool_ids(None))

        product = Product.objects.get(pk=summary["products"][summary["checkin_product"]])
        self.assertTrue(product.checkin_required)
        self.assertTrue(product.is_self_service)
        self.assertEqual(item_sign.resource.product_id, product.id)
        def open_checkin_items(at):
            return [
                item for item in BookingItem.objects.filter(
                    resource__product=product, checkin_required=True, is_active=True
                ).select_related("booking", "resource__product")
                if timezone.localtime(item.period.lower).date() == today
                and checkin.checkin_error(item, at) is None
            ]

        self.assertTrue(open_checkin_items(moment))
        # Tomorrow's desk day carries a meeting (the closed door sign names it).
        tomorrow = today + timedelta(days=1)
        self.assertTrue(any(
            r.place_id == meeting.id and timezone.localtime(r.period.lower).date() == tomorrow
            for r in Reservation.objects.filter(status=Reservation.Status.ACTIVE)
        ))
        # Past weeks for the desk statistics; the data register stays
        # unconfirmed (the /admin review card is one of the shots).
        midnight = timezone.make_aware(datetime.combine(today, time(0)))
        past = [r for r in Reservation.objects.all() if r.period.upper <= midnight]
        self.assertGreaterEqual(len(past), 40)
        self.assertTrue(any(r.no_show for r in past))
        self.assertFalse(DataRegisterAck.objects.exists())

        # A plain re-run keeps everything (same secret, same objects).
        with patch("django.utils.timezone.now", return_value=moment):
            again = self._seed()
        self.assertEqual(again["displays"], shown)
        self.assertEqual(again["desks"], desks)
        self.assertEqual(again["lti"], summary["lti"])

        # The check-in is open at any time of day the seed runs (it ignores
        # opening hours), also some minutes later when the shots are taken.
        for hour, minute in ((6, 20), (21, 7), (23, 40)):
            at = timezone.make_aware(datetime.combine(today, time(hour, minute)))
            with self.subTest(at=at.time()):
                with patch("django.utils.timezone.now", return_value=at):
                    self._seed()
                self.assertTrue(open_checkin_items(at))
                self.assertTrue(open_checkin_items(at + timedelta(minutes=15)))


class DataRegisterAckModelTests(TestCase):
    def test_singleton_row_str_and_user(self):
        user = get_user_model().objects.create_user(username="ack")
        ack = DataRegisterAck.objects.create(
            pk=1, snapshot={"k": {"category": "C", "hash": "h"}}, acknowledged_by=user
        )
        ack.refresh_from_db()
        self.assertEqual(ack.acknowledged_by, user)
        self.assertEqual(ack.snapshot["k"]["category"], "C")
        self.assertTrue(str(ack))
