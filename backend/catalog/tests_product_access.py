# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Lenders may only change products of their own pools (#312)."""

import io

from django.contrib.auth import get_user_model
from PIL import Image
from rest_framework.test import APITestCase

from accounts.testing import make_lender

from .models import Product, ProductImage, ProductType, Resource, ResourcePool

User = get_user_model()


def png():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    buf.seek(0)
    buf.name = "x.png"
    return buf


class LenderProductScopeTests(APITestCase):
    def setUp(self):
        self.ptype = ProductType.objects.create(name="Thing", attribute_schema=[])
        self.mine_pool = ResourcePool.objects.create(name="Mine", pool_id="MINE")
        self.other_pool = ResourcePool.objects.create(name="Other", pool_id="OTHER")
        self.lender = make_lender(User.objects.create_user("lender"), self.mine_pool)
        self.admin = User.objects.create_user("boss", is_staff=True, is_superuser=True)

        self.own = Product.objects.create(product_type=self.ptype, title="Own")
        self.foreign = Product.objects.create(product_type=self.ptype, title="Foreign")
        self.shared = Product.objects.create(product_type=self.ptype, title="Shared")
        self.fresh = Product.objects.create(product_type=self.ptype, title="Fresh")
        for n, (product, pool) in enumerate([
            (self.own, self.mine_pool), (self.foreign, self.other_pool),
            (self.shared, self.mine_pool), (self.shared, self.other_pool),
        ]):
            Resource.objects.create(
                product=product, resource_pool=pool, inventory_number=f"I-{n}", qr_code_id=f"Q-{n}"
            )

    def url(self, product, suffix=""):
        return f"/api/manage/products/{product.id}/{suffix}"

    def test_lender_cannot_change_foreign_product(self):
        self.client.force_login(self.lender)
        r = self.client.patch(self.url(self.foreign), {"title": "Hacked"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.title, "Foreign")

    def test_lender_cannot_delete_or_touch_gallery_of_foreign_product(self):
        image = ProductImage.objects.create(product=self.foreign, position=0)
        self.client.force_login(self.lender)
        self.assertEqual(self.client.delete(self.url(self.foreign)).status_code, 403)
        self.assertEqual(
            self.client.post(self.url(self.foreign, "images/"), {"image": png()}).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(self.url(self.foreign, f"images/{image.id}/")).status_code, 403
        )
        self.assertEqual(
            self.client.post(self.url(self.foreign, "images/reorder/"),
                             {"order": [image.id]}, format="json").status_code,
            403,
        )
        self.foreign.refresh_from_db()
        self.assertIsNone(self.foreign.deleted_at)
        self.assertTrue(ProductImage.objects.filter(pk=image.pk).exists())

    def test_lender_may_change_own_shared_and_itemless_products(self):
        self.client.force_login(self.lender)
        for product in (self.own, self.shared, self.fresh):
            r = self.client.patch(self.url(product), {"title": product.title + "!"}, format="json")
            self.assertEqual(r.status_code, 200, product.title)

    def test_lender_reads_all_products_with_can_edit_flag(self):
        self.client.force_login(self.lender)
        r = self.client.get("/api/manage/products/")
        self.assertEqual(r.status_code, 200)
        rows = r.json()
        rows = rows.get("results", rows)
        flags = {row["title"]: row["can_edit"] for row in rows}
        self.assertEqual(
            flags, {"Own": True, "Foreign": False, "Shared": True, "Fresh": True}
        )
        self.assertEqual(self.client.get(self.url(self.foreign)).status_code, 200)

    def test_items_page_lists_only_lender_products(self):
        self.client.force_login(self.lender)
        r = self.client.get("/api/manage/inventory/by-product/")
        rows = r.json()
        rows = rows.get("results", rows)
        self.assertEqual(sorted(row["title"] for row in rows), ["Fresh", "Own", "Shared"])

    def test_admin_unrestricted(self):
        self.client.force_login(self.admin)
        r = self.client.patch(self.url(self.foreign), {"title": "Renamed"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["can_edit"])
        r = self.client.get("/api/manage/inventory/by-product/", HTTP_X_POOL_SCOPE="all")
        rows = r.json()
        rows = rows.get("results", rows)
        self.assertEqual(len(rows), 4)
