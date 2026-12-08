# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Read-only catalog API for the borrower-facing shop, plus admin management."""
import html
import os
import re
import uuid
from collections.abc import Mapping

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models.fields.json import KeyTextTransform
from django.db.models import Count, F, Func, Max, OuterRef, Prefetch, Q, Subquery, TextField, Value
from django.db.models.functions import NullIf, Upper
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from modeltranslation.utils import build_localized_fieldname
from modeltranslation.utils import get_language as mt_get_language
from django.utils.dateparse import parse_date
from rest_framework import mixins, permissions, serializers as drf_serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.eligibility import admin_only_pool_ids, eligible_pool_ids, visible_products
from accounts import roles
from lending.services import can_end_self_service_use
from accounts.models import AccessGroup
from accounts.permissions import IsAdmin, IsLenderOrAdmin
from basicbar_integrations import ai
from basicbar_integrations.views import TranslateView as BaseTranslateView
from common.limits import check_create_allowed
from .ai_prompts import (
    RESERVED_ATTRIBUTE_KEYS,
    build_attribute_prompt,
    build_category_prompt,
    build_product_extraction_prompt,
)
from . import images, rich_images
from .pdf_extract import PdfTextError, extract_pdf_text
from .richtext import html_to_text, text_to_rich
from .serializers import (
    _normalize_attr_value,
    is_web_url,
    device_attributes,
    normalize_attribute,
    product_attributes,
)


def _is_admin(user):
    """Admins are unscoped; lenders are limited to their pools."""
    return roles.is_app_admin(user)


def _managed_pool_ids(user):
    """Ids of the pools a lender manages (via access groups)."""
    return roles.managed_pool_ids(user)


from .navigation import CategoryTree, daily_first, product_category_groups
from .product_access import can_edit_product, editable_products
from .models import (
    Category,
    DataRegisterAck,
    Favorite,
    NotificationSetting,
    Page,
    Product,
    ProductImage,
    ProductSet,
    ProductSetImage,
    ProductType,
    Resource,
    ResourcePool,
    Section,
    ShopSetting,
    TrashSetting,
    WelcomeSetting,
)
from .serializers import (
    NotificationSettingSerializer,
    PageDetailSerializer,
    PageLinkSerializer,
    PageManageSerializer,
    PoolLenderSerializer,
    PoolLendersUpdateSerializer,
    ProductBriefSerializer,
    ProductImageSerializer,
    ProductDetailSerializer,
    ProductManageSerializer,
    ProductSetImageSerializer,
    ProductSetManageSerializer,
    ProductTypeSerializer,
    CategoryManageSerializer,
    category_group,
    shop_navigation,
    SetDetailSerializer,
    ResourceDetailManageSerializer,
    ResourceManageSerializer,
    PoolCardSerializer,
    PoolDetailSerializer,
    PoolDefectTicketSerializer,
    ResourcePoolSerializer,
    SectionDetailSerializer,
    SectionListSerializer,
    SectionManageSerializer,
    ShopSettingSerializer,
    TrashSettingSerializer,
    WelcomeSettingSerializer,
)


def _narrow_to_admin_scope(request, queryset, field="id"):
    """Narrow a lending-area list to an admin's own pools ("My pools").

    A view filter only (``lending.scope``): no-op for lenders (already scoped),
    admins without lender assignments and the ``X-Pool-Scope: all`` support
    view. Never use it for authorization checks.
    """
    from lending.scope import admin_scope_pool_ids

    scope = admin_scope_pool_ids(request)
    if scope is None:
        return queryset
    return queryset.filter(**{f"{field}__in": scope})


class SectionViewSet(viewsets.ReadOnlyModelViewSet):
    """Sections ("Sparten") — the top-level grouping shown on the start page.

    Both list and detail navigate by categories (#78); counts and groups come
    from one per-request ``ShopNavigation`` (no per-section queries, #63).
    """

    queryset = Section.objects.all()

    def get_queryset(self):
        if self.action == "retrieve":
            return self.queryset.prefetch_related(
                "categories", "sets__items__product", "sets__images"
            )
        return self.queryset.prefetch_related("categories", "sets")

    def get_serializer_class(self):
        if self.action == "retrieve":
            return SectionDetailSerializer
        return SectionListSerializer


class CategoryViewSet(viewsets.GenericViewSet):
    """GET /api/categories/<id>/ — a shop category page (#78).

    The category with ``ancestors`` (root → parent, for breadcrumbs), the
    ``sections`` of its root category, its ordered ``children`` (each with the
    visible product count and ids of its subtree, and likewise ``set_count``
    / ``set_ids``), the visible products of its whole subtree in shop order
    (own ``product_order`` first, then the subcategories in order,
    deduplicated; daily before hourly) and the visible ``sets`` of the
    subtree (live, pool active and eligible; deduplicated, by name — #93
    follow-up). 404 for a trashed category or one below a trashed parent.
    No list route.
    """

    permission_classes = []

    def retrieve(self, request, pk=None):
        context = {"request": request}
        nav = shop_navigation(context)
        try:
            category = nav.tree.nodes[int(pk)]
        except (KeyError, TypeError, ValueError):
            return Response({"detail": "Not found."}, status=404)
        if not nav.is_shown(category.id):
            return Response({"detail": "Not found."}, status=404)
        ancestors = nav.tree.ancestors(category.id)
        root = ancestors[0] if ancestors else category
        nav.preload([category.id])
        data = category_group(category, context, nav)
        data["parent"] = category.parent_id
        data["ancestors"] = [{"id": c.id, "name": c.name} for c in ancestors]
        data["sections"] = [
            {"id": s.id, "title": s.title}
            for s in root.sections.order_by("position", "title")
        ]
        data["children"] = [
            {
                **category_group(nav.tree.nodes[cid], context, nav, with_products=False),
                "product_ids": sorted(nav.product_ids(cid)),
                "set_ids": sorted(nav.set_ids(cid)),
            }
            for cid in nav.shown_children(category.id)
        ]
        return Response(data)


def product_text_search(queryset, query):
    """Products whose title or *visible* description text contains ``query``
    (#98). The description is rich HTML: tags are stripped in SQL so a search
    for "br"/"ul" doesn't hit markup, and the query is also tried in its
    HTML-escaped form so "R&D" finds the stored "R&amp;D". Uses the active
    language's column, like modeltranslation's rewrite of ``description``."""
    column = build_localized_fieldname("description", mt_get_language())
    queryset = queryset.annotate(
        desc_text=Func(
            F(column), Value("<[^>]*>"), Value(" "), Value("g"),
            function="regexp_replace", output_field=TextField(),
        )
    )
    condition = Q(title__icontains=query) | Q(desc_text__icontains=query)
    escaped = html.escape(query, quote=False)
    if escaped != query:
        condition |= Q(desc_text__icontains=escaped)
    return queryset.filter(condition)


class SearchView(APIView):
    """GET /api/search/?q= — shop search across products, categories and
    sections.

    Products match by title/description (visibility-filtered, as on the product
    list). Categories (any depth) and sections match by their own name and are
    returned with their content (categories → the visible products of their
    subtree plus their ``path`` of ancestors; sections → their top-level
    categories with products), so searching a grouping's name surfaces it and
    what's inside it. Categories with no visible product are left out (top
    level and inside sections), so names used only in restricted pools don't
    leak.
    """

    permission_classes = []

    def get(self, request):
        query = (request.query_params.get("q") or "").strip()
        if not query:
            return Response({"sections": [], "categories": [], "products": []})
        context = {"request": request}
        nav = shop_navigation(context)
        sections = list(
            Section.objects.filter(title__icontains=query)
            .prefetch_related("categories", "sets__items__product", "sets__images")
            .order_by("position", "title")
        )
        matched = sorted(
            (
                cid for cid in Category.objects.filter(
                    name__icontains=query
                ).values_list("id", flat=True)
                # Like ``ShopNavigation.is_shown``: products or sets.
                if cid in nav.tree and (nav.count(cid) or nav.set_count(cid))
            ),
            key=nav.tree.index,
        )
        products = visible_products(
            product_text_search(
                Product.objects.select_related("product_type").prefetch_related("images"),
                query,
            ).distinct(),
            request.user,
            pool_ids=context["_eligible_pool_ids"],
        )
        # One product query for every matched section and category (#63).
        roots = [cid for section in sections for cid in nav.section_roots(section)]
        nav.preload(roots + matched)
        section_data = SectionDetailSerializer(sections, many=True, context=context).data
        for section in section_data:
            section["categories"] = [
                g for g in section["categories"]
                if g["product_count"] or g["set_count"]
            ]
        categories = []
        for cid in matched:
            group = category_group(nav.tree.nodes[cid], context, nav)
            group["path"] = [
                {"id": c.id, "name": c.name} for c in nav.tree.ancestors(cid)
            ]
            categories.append(group)
        return Response(
            {
                "sections": section_data,
                "categories": categories,
                "products": ProductBriefSerializer(
                    products, many=True, context=context
                ).data,
            }
        )


class TranslateView(BaseTranslateView):
    """POST /api/manage/translate/ — machine-translate a snippet for the editor.

    The canonical basicbar contract (``{text, source, target, format?}`` →
    ``{translated}``), here restricted to lenders/admins because only they
    author content.
    """

    permission_classes = [IsLenderOrAdmin]


class ExportDataView(APIView):
    """GET /api/manage/export/ — download the catalog data set as a ZIP.

    ``?pool=<id>`` exports a single pool (its resources + the products/types/
    images they need); otherwise the whole system. Admin only.
    """

    permission_classes = [IsAdmin]

    def get(self, request):
        from . import transfer

        pool_id = request.query_params.get("pool")
        if pool_id:
            pool = get_object_or_404(ResourcePool, pk=pool_id)
            data = transfer.build_archive("pool", pool=pool)
            name = f"ausleihbar-pool-{pool.pool_id}.zip"
        else:
            data = transfer.build_archive("full")
            name = "ausleihbar-export.zip"
        response = HttpResponse(data, content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response


class ImportDataView(APIView):
    """POST /api/manage/import/ — merge an export archive into the database.

    Multipart: ``file`` (the ZIP) and optional ``dry_run``. Returns a summary of
    created/updated counts. Existing rows are matched by natural key and
    updated; missing ones are created. Admin only.
    """

    permission_classes = [IsAdmin]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        from . import transfer

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "No file uploaded."}, status=400)
        dry_run = str(request.data.get("dry_run", "")).lower() in ("1", "true", "on")
        try:
            summary = transfer.import_archive(upload, dry_run=dry_run)
        except transfer.ImportError_ as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response(summary)


class ResourceByQrView(APIView):
    """GET /api/resources/by-qr/<qr_id>/ — resolve a device QR to its product.

    Public: a device QR sticker encodes ``<shop>/r/<qr_id>``; a normal QR reader
    lands on this so the SPA can redirect to the product page (manuals etc.).
    """

    permission_classes = []

    def get(self, request, qr_id):
        resource = get_object_or_404(
            Resource.objects.select_related("product"), qr_code_id=qr_id
        )
        return Response(
            {
                "product": resource.product_id,
                "product_title": resource.product.title,
                "inventory_number": resource.inventory_number,
                "checkin_required": resource.product.checkin_required,
            }
        )


from lending.checkin import CHECKIN_MESSAGES as _CHECKIN_MESSAGES  # noqa: E402


def checkin_item_payload(item, now):
    from lending import checkin

    state = checkin.state(item, now)
    error = checkin.checkin_error(item, now)
    return {
        "id": item.id,
        "booking_id": item.booking_id,
        "booking_status": item.booking.status,
        # Whether a check-in would succeed now, else the refusal key (the QR
        # page shows a hint, e.g. for an unconfirmed booking).
        "can_check_in": error is None,
        "checkin_error": error,
        "code": item.booking.code,
        "start": item.period.lower.isoformat(),
        "end": item.period.upper.isoformat() if item.period.upper else None,
        "checkin_state": state,
        "checkin_deadline": checkin.deadline(item).isoformat(),
        "late_minutes": checkin.late_minutes(item, now) if state == "late" else None,
        "can_end_use": can_end_self_service_use(item),
    }


class ResourceCheckinView(APIView):
    """GET/POST /api/resources/by-qr/<qr_id>/checkin/ — the signed-in user's
    check-in for the item on this device (QR sticker, spec §6.4)."""

    permission_classes = [permissions.IsAuthenticated]

    def _payload(self, request, resource):
        from lending import checkin
        from lending.models import BookingItem

        now = timezone.now()
        base = BookingItem.objects.filter(
            booking__borrower=request.user,
            booking__status__in=checkin.HOLDING_STATUSES,
            checkin_required=True,
            is_active=True,
            released_at__isnull=True,
            # Ended items (checked in or never checked in) must not shadow
            # the next booking; the release job closes them separately.
            period__endswith__gt=now,
        ).select_related("booking", "resource__product")
        # "expired" (deadline passed, not yet released) last: a later open
        # booking wins, a lone one still shows "not taken up" without a button.
        rank = {"checked_in": 0, "late": 1, "open": 2, "expired": 3}
        found = []
        for item in base.filter(resource=resource).order_by("period"):
            state = checkin.state(item, now)
            if state in rank:
                found.append((rank[state], item.period.lower, item))
        item_data = None
        other = None
        if found:
            found.sort(key=lambda t: (t[0], t[1]))
            item_data = checkin_item_payload(found[0][2], now)
        else:
            for cand in base.filter(resource__product=resource.product).exclude(
                resource=resource
            ).order_by("period"):
                if checkin.state(cand, now) in ("open", "late"):
                    other = {"inventory_number": cand.resource.inventory_number}
                    break
        return {
            "product": resource.product_id,
            "product_title": resource.product.title,
            "inventory_number": resource.inventory_number,
            "item": item_data,
            "other_unit": other,
        }

    def _resource(self, qr_id):
        return get_object_or_404(
            Resource.objects.select_related("product"), qr_code_id=qr_id
        )

    def get(self, request, qr_id):
        return Response(self._payload(request, self._resource(qr_id)))

    def post(self, request, qr_id):
        from lending import checkin
        from lending.models import BookingItem

        resource = self._resource(qr_id)
        raw = request.data.get("item")
        try:
            if isinstance(raw, bool):
                raise TypeError
            item_id = int(raw)
        except (TypeError, ValueError):
            return Response({"detail": "Provide an 'item' id."}, status=400)
        item = get_object_or_404(
            BookingItem.objects.select_related("booking"),
            pk=item_id, resource=resource,
        )
        if item.booking.borrower_id != request.user.id:
            return Response({"detail": "This is not your booking."}, status=403)
        try:
            checkin.check_in(item)
        except ValueError as exc:
            key = str(exc)
            return Response(
                {"detail": _CHECKIN_MESSAGES.get(key, "Check-in failed."), "code": key},
                status=409,
            )
        return Response(self._payload(request, resource))


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    """Products with filters ``?category=`` (subtree), ``?section=`` (its
    categories' subtrees), ``?product_type=``, ``?pool=`` and ``?search=``."""

    def get_serializer_class(self):
        if self.action == "retrieve":
            return ProductDetailSerializer
        return ProductBriefSerializer

    def get_queryset(self):
        queryset = Product.objects.select_related("product_type").prefetch_related("images").all()
        params = self.request.query_params
        for key in ("product_type", "category", "section"):
            value = params.get(key)
            if value and not value.isdigit():
                return queryset.none()
        if params.get("product_type"):
            queryset = queryset.filter(product_type_id=params["product_type"])
        # Category navigation (#78): ?category= is the category's subtree,
        # ?section= the subtrees of the section's top-level categories.
        if params.get("category") or params.get("section"):
            tree = CategoryTree()
            if params.get("category"):
                ids = tree.subtree(int(params["category"]))
                if not ids:
                    return queryset.none()
                queryset = queryset.filter(categories__in=ids)
            if params.get("section"):
                # Section.objects hides trashed sections.
                roots = Category.objects.filter(
                    sections__in=Section.objects.filter(pk=params["section"]),
                    parent__isnull=True,
                ).values_list("id", flat=True)
                queryset = queryset.filter(
                    categories__in=tree.subtree_of_all(roots)
                )
        if params.get("pool"):
            queryset = queryset.filter(resources__resource_pool_id=params["pool"])
        search = params.get("search")
        if search:
            queryset = product_text_search(queryset, search)
        return visible_products(queryset.distinct(), self.request.user)

    @action(detail=False, methods=["get"])
    def featured(self, request):
        """Featured rows for the start page: most popular and newest products.

        Both are limited to products the requester may see (concept §3.4).
        Popularity is the number of real (non-cart, non-cancelled) booking items
        across a product's resources.
        """
        setting = ShopSetting.load()
        visible = visible_products(
            Product.objects.select_related("product_type").prefetch_related("images"), request.user
        )
        active_statuses = ["pending", "confirmed", "handed_out", "returned"]
        popular = (
            visible.annotate(
                lend_count=Count(
                    "resources__booking_items",
                    filter=Q(
                        resources__booking_items__booking__status__in=active_statuses
                    ),
                )
            )
            .filter(lend_count__gt=0)
            .order_by("-lend_count", "title")[:8]
            if setting.show_popular
            else []
        )
        newest = (
            visible.order_by("-created_at", "-id")[:8]
            if setting.show_new_arrivals
            else []
        )
        context = self.get_serializer_context()
        return Response(
            {
                "popular": ProductBriefSerializer(popular, many=True, context=context).data,
                "newest": ProductBriefSerializer(newest, many=True, context=context).data,
            }
        )


class ImageUploadMixin:
    """Adds an ``image`` sub-resource for uploading/clearing the model image.

    ``POST   .../<id>/image/``  (multipart, field ``image``) stores the file.
    ``DELETE .../<id>/image/``  removes the current image.

    The image field is read-only in the JSON serializer; this is the only way
    to change it. Returns the full serialized object so the client can refresh.
    The upload is validated and re-encoded (#119, ``catalog.images``); a
    replaced or cleared file is deleted unless another row references it.
    """

    @action(
        detail=True,
        methods=["post", "delete"],
        url_path="image",
        parser_classes=[MultiPartParser, FormParser],
    )
    def image(self, request, *args, **kwargs):
        obj = self.get_object()
        old_name = obj.image.name if obj.image else None
        if request.method == "DELETE":
            if old_name:
                obj.image = None
                obj.save()
                images.delete_file_if_unreferenced(old_name)
            return Response(self.get_serializer(obj).data)

        upload = request.FILES.get("image")
        if upload is None:
            return Response({"detail": "No image file provided."}, status=400)
        try:
            data, ext = images.process_upload(upload)
        except images.InvalidImage as exc:
            return Response({"detail": str(exc)}, status=400)
        images.save_processed(obj.image, data, ext)
        images.delete_file_if_unreferenced(old_name)
        return Response(self.get_serializer(obj).data)


class GalleryImagesMixin:
    """Image gallery actions for a model with an ordered ``images`` relation
    (``ProductImage`` / ``ProductSetImage``; the lowest position is the
    cover):

    ``POST   .../<id>/images/``             multipart ``image`` — append one
                                            (validated/re-encoded, #119)
    ``DELETE .../<id>/images/<image_id>/``  remove one image (and its file)
    ``POST   .../<id>/images/reorder/``     ``{"order": [id, …]}`` — every id once

    Subclasses set ``gallery_model`` (the image model), ``gallery_owner``
    (its FK field name) and ``gallery_serializer``.
    """

    gallery_model = None
    gallery_owner = None
    gallery_serializer = None

    @action(
        detail=True,
        methods=["post"],
        url_path="images",
        parser_classes=[MultiPartParser, FormParser],
    )
    def images(self, request, pk=None):
        """Append one uploaded image (field ``image``) to the gallery."""
        owner = self.get_object()
        upload = request.FILES.get("image")
        if upload is None:
            return Response({"detail": "No image file provided."}, status=400)
        try:
            data, ext = images.process_upload(upload)
        except images.InvalidImage as exc:
            return Response({"detail": str(exc)}, status=400)
        last = owner.images.aggregate(m=Max("position"))["m"]
        image = self.gallery_model(
            **{self.gallery_owner: owner},
            position=(last + 1) if last is not None else 0,
        )
        images.save_processed(image.image, data, ext)
        return Response(
            self.gallery_serializer(image, context={"request": request}).data,
            status=201,
        )

    @action(
        detail=True,
        methods=["delete"],
        url_path="images/(?P<image_id>[0-9]+)",
    )
    def delete_image(self, request, pk=None, image_id=None):
        """Delete one gallery image."""
        owner = self.get_object()
        image = get_object_or_404(owner.images, pk=image_id)
        name = image.image.name
        image.delete()
        images.delete_file_if_unreferenced(name)
        return Response(status=204)

    @action(detail=True, methods=["post"], url_path="images/reorder")
    def reorder_images(self, request, pk=None):
        """Set the gallery order (and thereby the cover) to ``{"order": [id…]}``."""
        owner = self.get_object()
        order = request.data.get("order")
        if not isinstance(order, list):
            return Response({"detail": "Provide an 'order' list of ids."}, status=400)
        try:
            ids = [int(value) for value in order]
        except (TypeError, ValueError):
            return Response({"detail": "Ids must be integers."}, status=400)
        existing = set(owner.images.values_list("id", flat=True))
        if set(ids) != existing or len(ids) != len(existing):
            return Response(
                {"detail": "'order' must list every image id exactly once."},
                status=400,
            )
        by_id = owner.images.in_bulk(ids)
        updated = []
        for position, image_id in enumerate(ids):
            image = by_id[image_id]
            image.position = position
            updated.append(image)
        self.gallery_model.objects.bulk_update(updated, ["position"])
        # Fresh query: get_object() may carry a stale prefetched gallery.
        fresh = self.gallery_model.objects.filter(**{self.gallery_owner: owner})
        return Response(
            self.gallery_serializer(fresh, many=True, context={"request": request}).data
        )


class SetViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Borrower-facing set detail with products + pools. Only live sets whose
    pool is active and eligible for the requester (404 otherwise) — the rule
    the shop's set cards follow. Sets are listed on category/section pages,
    so there is no list route."""

    serializer_class = SetDetailSerializer

    def get_queryset(self):
        return (
            ProductSet.objects.filter(
                resource_pool_id__in=eligible_pool_ids(self.request.user)
            )
            .select_related("resource_pool")
            .prefetch_related(
                "items__product__product_type", "items__product__images", "images"
            )
        )


class PositionOrderedMixin:
    """Adds manual ordering: new rows append at the end, plus a reorder action.

    The model must have an integer ordering field named by ``position_field``
    (default ``position``). ``POST <list>/reorder/`` accepts ``{"order": [id,
    ...]}`` listing every id exactly once and rewrites that field to the given
    order. Used by the admin drag-and-drop / arrow controls.
    """

    position_field = "position"

    def reorder_scope(self, request):
        """The rows one reorder call covers (every id must be listed once).
        Override to reorder within a subset, e.g. among siblings."""
        return self.get_queryset().model.objects.all()

    def perform_create(self, serializer):
        model = self.get_queryset().model
        field = self.position_field
        last = model.objects.order_by(f"-{field}").values_list(
            field, flat=True
        ).first()
        serializer.save(**{field: (last + 1) if last is not None else 0})

    @action(detail=False, methods=["post"])
    def reorder(self, request):
        order = request.data.get("order")
        if not isinstance(order, list):
            return Response({"detail": "Provide an 'order' list of ids."}, status=400)
        try:
            ids = [int(value) for value in order]
        except (TypeError, ValueError):
            return Response({"detail": "Ids must be integers."}, status=400)
        model = self.get_queryset().model
        try:
            scope = self.reorder_scope(request)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        existing = set(scope.values_list("id", flat=True))
        if set(ids) != existing or len(ids) != len(existing):
            return Response(
                {"detail": "'order' must list every id exactly once."}, status=400
            )
        field = self.position_field
        by_id = model.objects.in_bulk(ids)
        updated = []
        for position, obj_id in enumerate(ids):
            obj = by_id[obj_id]
            setattr(obj, field, position)
            updated.append(obj)
        model.objects.bulk_update(updated, [field])
        return Response({"status": "ok", "count": len(updated)})


class ManageResourcePoolViewSet(PositionOrderedMixin, ImageUploadMixin, viewsets.ModelViewSet):
    """Resource pools (the lending locations).

    Admins have full CRUD. Lenders may only *read* — and only the pools they
    manage — so the pool pickers on the lender-facing inventory / QR-label pages
    work without exposing other pools or letting a lender edit a location.

    LTI course pools: the owner of a personal pool (``ResourcePool.owner``,
    also its lender) may update it, but only ``OWNER_EDITABLE_FIELDS``. A
    full-form save may resend the other fields with their current values;
    changing one of them is refused (403, ``fields`` lists them). Everything
    else (create, delete, reorder, image, lenders) stays admin-only.
    """

    queryset = ResourcePool.objects.all()
    serializer_class = ResourcePoolSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "pool_id"]

    # What a personal pool's owner may change (LTI course pools spec, goal 1):
    # name, description/contact, opening hours, booking rules, notify switches.
    OWNER_EDITABLE_FIELDS = frozenset(
        {
            *(
                f"{base}{suffix}"
                for base in (
                    "name", "description", "address", "room", "directions",
                    "email_note",
                )
                for suffix in ("", *(f"_{code}" for code in settings.MODELTRANSLATION_LANGUAGES))
            ),
            "phone", "email",
            "notify_on_defect", "notify_on_cancellation", "notify_on_overdue_return",
            "require_booking_note",
            "opening_hours", "closed_weekdays",
            "lead_time_hours", "max_booking_months",
            "default_min_days", "default_max_days",
            "default_min_hours", "default_max_hours",
        }
    )

    def get_permissions(self):
        if self.action == "lenders":
            return [IsAdmin()]
        if self.request.method in permissions.SAFE_METHODS:
            return [IsLenderOrAdmin()]
        if self.action in ("update", "partial_update"):
            # Owners of personal pools; checked per object in update().
            return [IsLenderOrAdmin()]
        return [IsAdmin()]

    def update(self, request, *args, **kwargs):
        if _is_admin(request.user):
            return super().update(request, *args, **kwargs)
        pool = self.get_object()  # managed pools only (404 otherwise)
        if pool.owner_id != request.user.pk:
            return Response(
                {"detail": "Only admins and the pool's owner may edit a pool."},
                status=403,
            )
        if not isinstance(request.data, Mapping):
            return super().update(request, *args, **kwargs)  # 400 from the serializer
        fields = self.get_serializer(pool).fields
        changed = sorted(
            key
            for key in request.data
            if (field := fields.get(key)) is not None
            and not field.read_only
            and key not in self.OWNER_EDITABLE_FIELDS
            and self._owner_value_changed(pool, key, field, request.data[key])
        )
        if changed:
            return Response(
                {
                    "detail": "The pool's owner may not change these fields.",
                    "fields": changed,
                },
                status=403,
            )
        # Admin-only fields left in the data carry their current values.
        return super().update(request, *args, **kwargs)

    @staticmethod
    def _owner_value_changed(pool, key, field, value) -> bool:
        """Whether ``value`` (request data) differs from the pool's current
        value of an admin-only field. Unparseable counts as changed."""
        if key == "access_group_ids":
            # Course groups never appear here (the form keeps them).
            current = set(
                pool.access_groups.filter(system_course__isnull=True)
                .values_list("pk", flat=True)
            )
            try:
                return {int(v) for v in value} != current
            except (TypeError, ValueError):
                return True
        try:
            return field.to_internal_value(value) != getattr(pool, field.source)
        except (drf_serializers.ValidationError, AttributeError, TypeError, ValueError):
            return True

    def _lenders(self, pool):
        # The manual members of the pool's system lender group; lenders via
        # other groups are managed on the groups page.
        # Read-only: no group (yet) means no lenders.
        group = AccessGroup.objects.filter(system_pool=pool).first()
        if group is None:
            return []
        users = group.members.all()
        return PoolLenderSerializer(
            users.order_by("last_name", "first_name", "username"), many=True
        ).data

    @action(detail=True, methods=["get", "put"], url_path="lenders")
    def lenders(self, request, pk=None):
        """List (GET) or sync (PUT) the pool's lenders. Admin only."""
        pool = self.get_object()
        if request.method == "GET":
            return Response(self._lenders(pool))

        serializer = PoolLendersUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wanted = set(serializer.validated_data["user_ids"])

        with transaction.atomic():
            group = roles.ensure_pool_lender_group(pool)
            users = {
                u.id: u for u in get_user_model().objects.filter(pk__in=wanted)
            }
            missing = wanted - users.keys()
            if missing:
                return Response(
                    {"detail": f"Unknown user id(s): {sorted(missing)}."},
                    status=400,
                )
            # Deactivated users who are already lenders stay; only newly
            # added inactive users are rejected.
            existing = set(group.members.values_list("id", flat=True))
            inactive = sorted(
                uid
                for uid, u in users.items()
                if not u.is_active and uid not in existing
            )
            if inactive:
                return Response(
                    {"detail": f"Inactive user id(s): {inactive}."}, status=400
                )
            group.members.set(users.values())
        return Response(self._lenders(pool))

    def get_queryset(self):
        queryset = ResourcePool.objects.select_related("owner").prefetch_related(
            "access_groups"
        )
        if not _is_admin(self.request.user):
            queryset = queryset.filter(id__in=_managed_pool_ids(self.request.user))
            return queryset.order_by("position", "name")
        # Lending-area pool pickers opt in with ?scope=lending to get an admin's
        # own pools by default; the admin area's pool management stays complete.
        if (
            self.action == "list"
            and self.request.query_params.get("scope") == "lending"
        ):
            queryset = _narrow_to_admin_scope(self.request, queryset)
        return queryset.order_by("position", "name")

    def destroy(self, request, *args, **kwargs):
        pool = self.get_object()
        if pool.resources.exists():
            return Response(
                {"detail": "Cannot delete a pool that still has items."},
                status=400,
            )
        pool.soft_delete(request.user)
        return Response(status=204)


class ManageDefectTicketViewSet(viewsets.ModelViewSet):
    """Per-pool defect → GitLab issue settings.

    Lenders manage this for the pools they manage (admins: all). Only the
    integration fields are editable here — full pool CRUD stays in the admin
    pool management. List/retrieve + patch only; never create or delete.
    """

    serializer_class = PoolDefectTicketSerializer
    permission_classes = [IsLenderOrAdmin]
    pagination_class = None
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        queryset = ResourcePool.objects.all().order_by("name")
        if not _is_admin(self.request.user):
            queryset = queryset.filter(id__in=_managed_pool_ids(self.request.user))
        elif self.action == "list":
            queryset = _narrow_to_admin_scope(self.request, queryset)
        return queryset


class ManageProductTypeViewSet(viewsets.ModelViewSet):
    """Admin CRUD for product types — templates with a dynamic attribute
    schema. Since #78 (ADR-0011) they no longer take part in the shop
    navigation (no image, order or sections); categories do."""

    queryset = ProductType.objects.prefetch_related("products").all()
    serializer_class = ProductTypeSerializer
    permission_classes = [IsAdmin]
    filter_backends = [SearchFilter]
    search_fields = ["name"]

    def get_permissions(self):
        # Lenders need to read the types for the product form's type select;
        # every write (incl. suggest-attributes) stays admin-only.
        if self.action in ("list", "retrieve"):
            return [IsLenderOrAdmin()]
        return [IsAdmin()]

    def destroy(self, request, *args, **kwargs):
        product_type = self.get_object()
        if product_type.products.exists():
            return Response(
                {"detail": "Cannot delete a product type that still has products."},
                status=400,
            )
        product_type.soft_delete(request.user)
        return Response(status=204)

    @action(detail=False, methods=["post"], url_path="suggest-attributes")
    def suggest_attributes(self, request):
        """Propose attribute-schema entries for a product type (AI feature),
        using its name/description plus optional extra hints. AI-optional;
        returns 503 when disabled."""
        if not ai.is_enabled():
            return Response({"detail": "AI is not configured."}, status=503)
        name = str(request.data.get("name", "")).strip()
        description = str(request.data.get("description", "")).strip()
        hints = str(request.data.get("hints", "")).strip()
        if not (name or description or hints):
            return Response(
                {"detail": "Provide a product type name, description or hints."},
                status=400,
            )
        if any(len(value) > 2000 for value in (name, description, hints)):
            return Response({"detail": "Input is too long."}, status=400)
        existing_keys = request.data.get("existing_keys") or []
        if not isinstance(existing_keys, list):
            existing_keys = []
        existing = {
            str(k).strip()
            for k in existing_keys
            if str(k).strip()
        }
        system, user = build_attribute_prompt(name, description, hints, existing)
        try:
            payload = ai.chat_json(system, user)
        except ai.AIError:
            return Response({"detail": "AI request failed."}, status=502)
        raw = payload.get("attributes", []) if isinstance(payload, dict) else []
        if not isinstance(raw, list):
            raw = []
        attributes = []
        # Seed with keys the system already tracks per unit/product, so a
        # suggestion that duplicates a built-in field (e.g. inventory_number)
        # is dropped even if the model ignores the prompt instruction.
        seen = set(existing) | RESERVED_ATTRIBUTE_KEYS
        for attr in raw:
            try:
                entry = normalize_attribute(attr)
            except (ValueError, TypeError):
                continue
            if entry["key"] in seen:
                continue
            seen.add(entry["key"])
            attributes.append(entry)
            if len(attributes) >= 12:
                break
        return Response({"attributes": attributes})

    @action(detail=True, methods=["get"], url_path="attribute-usage")
    def attribute_usage(self, request, pk=None):
        """Per-attribute count of this type's products (product scope) or
        devices (device scope) that carry a non-empty, non-default value — to
        warn before removing a schema attribute (§5.2)."""
        product_type = self.get_object()
        empty = (None, "", [], {})
        counts = {}
        sources = (
            (product_attributes(product_type.attribute_schema),
             product_type.products.values_list("attributes", flat=True)),
            (device_attributes(product_type.attribute_schema),
             Resource.objects.filter(product__product_type=product_type)
             .values_list("attributes", flat=True)),
        )
        for schema, rows in sources:
            defaults = {a["key"]: a.get("default") for a in schema if a.get("key")}
            counts.update({key: 0 for key in defaults})
            for attrs in rows:
                attrs = attrs or {}
                for key, default in defaults.items():
                    value = attrs.get(key)
                    if value in empty or value == default:
                        continue
                    counts[key] += 1
        return Response(counts)


class ManageProductSetViewSet(GalleryImagesMixin, viewsets.ModelViewSet):
    """Lender/admin CRUD for sets — products sensibly lent together (§5.5).

    Sets are part of the shared catalog, so any lender may manage them, like
    products. Each set is lent from one pool (#93); its image gallery is
    managed via the ``images`` actions (``GalleryImagesMixin``).
    """

    queryset = ProductSet.objects.select_related("resource_pool").prefetch_related(
        "items__product", "images", "categories"
    )
    serializer_class = ProductSetManageSerializer
    permission_classes = [IsLenderOrAdmin]
    gallery_model = ProductSetImage
    gallery_owner = "product_set"
    gallery_serializer = ProductSetImageSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]

    def destroy(self, request, *args, **kwargs):
        self.get_object().soft_delete(request.user)
        return Response(status=204)

    @action(detail=False, methods=["get"], url_path="pool-products")
    def pool_products(self, request):
        """``GET pool-products/?pool=<id>[&set=<id>]`` — the products a set
        in that pool may contain (#93): live products with at least one
        non-retired unit there, with ``unit_count`` (the form's "M im Pool")
        and the "Sparte › Kategorie" ``groups`` for the picker. Lenders may
        ask for pools they manage and the current pool of ``set``; an unknown
        pool yields ``[]``."""
        try:
            pool_id = int(request.query_params.get("pool"))
        except (TypeError, ValueError):
            return Response({"detail": "Provide a 'pool' id."}, status=400)
        if not roles.is_app_admin(request.user):
            # Lenders: their pools, plus the current pool of the set being
            # edited (``?set=<id>``) — they may keep it, not choose it.
            allowed = roles.managed_pool_ids(request.user)
            set_id = request.query_params.get("set")
            if set_id and set_id.isdigit():
                current = (
                    ProductSet.objects.filter(pk=int(set_id))
                    .values_list("resource_pool_id", flat=True)
                    .first()
                )
                if current is not None:
                    allowed.add(current)
            if pool_id not in allowed:
                return Response({"detail": "You don't manage this pool."}, status=403)
        counts = dict(
            Resource.objects.filter(resource_pool_id=pool_id)
            .exclude(status=Resource.Status.RETIRED)
            .values("product_id")
            .annotate(n=Count("id"))
            .values_list("product_id", "n")
        )
        products = list(
            Product.objects.filter(id__in=counts.keys()).order_by("title")
        )
        groups = product_category_groups([p.id for p in products])
        return Response(
            {
                "products": [
                    {
                        "id": p.id,
                        "title": p.title,
                        "lending_type": p.lending_type,
                        "groups": groups.get(p.id, []),
                        "unit_count": counts[p.id],
                    }
                    for p in products
                ]
            }
        )


class ManageSectionViewSet(
    PositionOrderedMixin, ImageUploadMixin, viewsets.ModelViewSet
):
    """Admin CRUD for sections ("Sparten") — groupings of top-level
    categories (#78) and sets."""

    queryset = Section.objects.prefetch_related(
        "categories", "sets"
    ).all()
    serializer_class = SectionManageSerializer
    permission_classes = [IsAdmin]
    filter_backends = [SearchFilter]
    search_fields = ["title"]

    def destroy(self, request, *args, **kwargs):
        self.get_object().soft_delete(request.user)
        return Response(status=204)


class ManageCategoryViewSet(
    PositionOrderedMixin, ImageUploadMixin, viewsets.ModelViewSet
):
    """Admin CRUD for categories — the shop navigation tree (#78, ADR-0011).

    The list is unpaginated and flat, in tree order (pre-order; siblings by
    ``position``, then name), each row with ``parent``, ``depth`` and
    ``path``; ``?search=`` filters by name and keeps the tree order. New
    categories are appended among their siblings, a moved one at the end of
    its new siblings. ``reorder`` takes ``{"parent": id|null, "order": [...]}``
    and must list every live child of that parent once. ``destroy`` is refused
    (400) while the category has live children; products and sections keep
    their assignment until the category is purged from the trash.
    Lenders may read (product form); every write is admin-only, as for
    sections and product types.
    """

    queryset = Category.objects.prefetch_related("products", "sections", "children")
    serializer_class = CategoryManageSerializer
    pagination_class = None
    filter_backends = [SearchFilter]
    search_fields = ["name"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsLenderOrAdmin()]
        return [IsAdmin()]

    def list(self, request, *args, **kwargs):
        rows = list(self.filter_queryset(self.get_queryset()))
        # One query for every category (trashed too): tree order for live
        # reachable rows, and in-memory paths even below a trashed parent.
        everything = list(Category.all_objects.all())
        tree = CategoryTree([c for c in everything if not c.is_trashed])
        far = len(tree.order)
        rows.sort(key=lambda c: (tree.index(c.id) if c.id in tree else far, c.id))
        context = {
            **self.get_serializer_context(),
            "category_nodes": {c.id: c for c in everything},
        }
        return Response(self.get_serializer_class()(rows, many=True, context=context).data)

    def _next_position(self, parent):
        last = (
            Category.objects.filter(parent=parent)
            .order_by("-position")
            .values_list("position", flat=True)
            .first()
        )
        return (last + 1) if last is not None else 0

    @staticmethod
    def _save(serializer, **kwargs):
        """Save; a live sibling with the same name (DB constraint) is a 400."""
        try:
            with transaction.atomic():
                serializer.save(**kwargs)
        except IntegrityError:
            raise drf_serializers.ValidationError(
                {"name": ["A category with this name already exists at this level."]}
            )

    def perform_create(self, serializer):
        parent = serializer.validated_data.get("parent")
        self._save(serializer, position=self._next_position(parent))

    def perform_update(self, serializer):
        instance = serializer.instance
        if "parent" in serializer.validated_data:
            parent = serializer.validated_data["parent"]
            if (parent.pk if parent else None) != instance.parent_id:
                self._save(serializer, position=self._next_position(parent))
                return
        self._save(serializer)

    def reorder_scope(self, request):
        parent = request.data.get("parent")
        if parent in (None, ""):
            return Category.objects.filter(parent__isnull=True)
        try:
            return Category.objects.filter(parent_id=int(parent))
        except (TypeError, ValueError):
            raise ValueError("'parent' must be a category id or null.")

    def destroy(self, request, *args, **kwargs):
        category = self.get_object()
        if category.children.exists():
            return Response(
                {"detail": "Cannot delete a category that still has subcategories."},
                status=400,
            )
        category.soft_delete(request.user)
        return Response(status=204)


def _normalize_extraction(payload, schema):
    """Shape a model reply into {title:{de,en}, description:{de,en},
    short_description:{de,en}, attributes:{key:value}} — attributes limited to
    the schema's keys, coerced by type, empties dropped."""
    payload = payload if isinstance(payload, dict) else {}

    def loc(value):
        if isinstance(value, dict):
            return {"de": str(value.get("de") or "").strip(),
                    "en": str(value.get("en") or "").strip()}
        return {"de": str(value or "").strip(), "en": ""}

    raw = payload.get("attributes")
    raw = raw if isinstance(raw, dict) else {}
    attributes = {}
    for attr in schema:
        key = attr.get("key")
        if not key or key not in raw:
            continue
        value = raw[key]
        if value in (None, "", [], {}):
            continue
        atype = attr.get("type")
        # Files are only set by upload, never by the model's reply; url
        # values must be web links (same rule as the serializer).
        if atype in ("pdf", "image", "media"):
            continue
        if atype == "url":
            if not is_web_url(value):
                continue
            value = value.strip()
        elif atype == "number":
            try:
                num = float(value)
            except (TypeError, ValueError):
                continue
            value = int(num) if num.is_integer() else num
        elif atype in ("short_text", "long_text"):
            value = _normalize_attr_value(attr, value)
            if not any((value.get(lang) or "").strip() for lang in value):
                continue
        else:
            value = str(value).strip()
            if not value:
                continue
        attributes[key] = value
    return {
        "title": loc(payload.get("title")),
        # #98: "Product details" is rich HTML — the model's plain text is
        # escaped and wrapped in paragraphs (HTML replies are sanitized).
        "description": {
            lang: text_to_rich(text)
            for lang, text in loc(payload.get("description")).items()
        },
        # 200 = Product.short_description max_length.
        "short_description": {
            lang: text[:200]
            for lang, text in loc(payload.get("short_description")).items()
        },
        "attributes": attributes,
    }


# Input caps for suggest-categories (#98): raw HTML size, plain-text length
# of the product details, title/short description.
_SUGGEST_MAX_HTML = 100_000
_SUGGEST_MAX_TEXT = 4000
_SUGGEST_MAX_FIELD = 300


def _normalize_category_suggestions(payload, paths):
    """Keep only well-formed suggestions of known categories (``paths``:
    ``{id: path}``), deduplicated, at most 3, in the model's order. Anything
    malformed is dropped silently — a bad reply yields an empty list."""
    raw = payload.get("suggestions") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        if isinstance(cid, bool):
            continue
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid not in paths or cid in seen:
            continue
        seen.add(cid)
        reason = item.get("reason")
        reason = reason.strip()[:300] if isinstance(reason, str) else ""
        out.append({"id": cid, "path": paths[cid], "reason": reason})
        if len(out) >= 3:
            break
    return out


class ManageProductViewSet(GalleryImagesMixin, viewsets.ModelViewSet):
    """Lender/admin CRUD for products (catalog entries from a product type).

    Products are the shared catalog (not pool-bound): every lender may read
    them, but changes (fields, gallery, PDFs, deletion) are limited to the
    products a lender is responsible for (``product_access``, #312). Physical
    units are scoped per pool on the inventory endpoint. The product gallery
    is managed via the ``images`` actions below.
    """

    queryset = Product.objects.select_related("product_type").prefetch_related("images").all()
    serializer_class = ProductManageSerializer
    permission_classes = [IsLenderOrAdmin]
    gallery_model = ProductImage
    gallery_owner = "product"
    gallery_serializer = ProductImageSerializer
    # ``?search=`` is handled in get_queryset (product_text_search per term,
    # like SearchFilter's AND of terms) — the description is HTML (#98).

    def perform_create(self, serializer):
        check_create_allowed(
            settings.MAX_PRODUCTS, Product.objects.count(), "products"
        )
        serializer.save()

    def get_object(self):
        """Every write on one product (update, delete, gallery, PDFs) goes
        through here: lenders may only change products they're responsible
        for (#312); reading stays open."""
        product = super().get_object()
        if self.request.method not in permissions.SAFE_METHODS and not can_edit_product(
            self.request.user, product
        ):
            raise PermissionDenied(
                "This product belongs to pools you don't manage."
            )
        return product

    def get_queryset(self):
        queryset = (
            Product.objects.select_related("product_type")
            .prefetch_related(
                "images", "complementary_products", "categories",
                # Live units + their pools for resource_count and the pool
                # duration defaults (#109), one query for the whole page.
                Prefetch(
                    "resources",
                    queryset=Resource.objects.select_related("resource_pool"),
                ),
            )
            .all()
        )
        # ?product_type=<id> narrows to the products of one product type.
        product_type = self.request.query_params.get("product_type")
        if product_type:
            if not (product_type.isascii() and product_type.isdigit()):
                return queryset.none()
            queryset = queryset.filter(product_type_id=product_type)
        search = (self.request.query_params.get("search") or "").replace(",", " ")
        for term in search.split():
            queryset = product_text_search(queryset, term)
        return queryset

    def destroy(self, request, *args, **kwargs):
        product = self.get_object()
        if product.resources.exists():
            return Response(
                {"detail": "Cannot delete a product that still has items."},
                status=400,
            )
        product.soft_delete(request.user)
        return Response(status=204)

    @action(
        detail=True,
        methods=["post", "delete"],
        url_path="attribute-pdf",
        parser_classes=[MultiPartParser, FormParser],
    )
    def attribute_pdf(self, request, *args, **kwargs):
        """Upload (POST) or remove (DELETE) the PDF for a ``pdf`` attribute.

        The attribute value in ``Product.attributes[key]`` holds the file's
        media URL. ``?key=`` selects the attribute; it must be a ``pdf``-typed
        attribute in the product's type schema.
        """
        product = self.get_object()
        key = request.query_params.get("key") or request.data.get("key")
        schema = product.product_type.attribute_schema or []
        attr = next(
            (a for a in schema if a.get("key") == key and a.get("type") == "pdf"),
            None,
        )
        if attr is None:
            return Response(
                {"detail": "No such PDF attribute on this product's type."},
                status=400,
            )

        attributes = dict(product.attributes or {})

        # Only ever delete a file this action itself stored for this product
        # and key (the name pattern below); the stored value is not trusted,
        # so a forged one can't delete other media files (security review #1).
        own_doc = re.compile(
            rf"product-docs/{product.id}-{re.escape(key)}-[0-9a-f]{{32}}\.pdf"
        )

        def _delete_existing():
            old = attributes.get(key) or ""
            if not isinstance(old, str):
                return
            prefix = settings.MEDIA_URL.rstrip("/")
            if old.startswith(prefix + "/"):
                name = old[len(prefix) + 1 :]
                if own_doc.fullmatch(name) and default_storage.exists(name):
                    default_storage.delete(name)

        if request.method == "DELETE":
            _delete_existing()
            attributes[key] = ""
            product.attributes = attributes
            product.save(update_fields=["attributes", "updated_at"])
            return Response(ProductManageSerializer(product, context=self.get_serializer_context()).data)

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "No file provided."}, status=400)
        if upload.content_type != "application/pdf" and not upload.name.lower().endswith(".pdf"):
            return Response({"detail": "File must be a PDF."}, status=400)
        if upload.size > 25 * 1024 * 1024:
            return Response({"detail": "PDF must be at most 25 MB."}, status=400)

        _delete_existing()
        name = f"product-docs/{product.id}-{key}-{uuid.uuid4().hex}.pdf"
        saved = default_storage.save(name, upload)
        url = default_storage.url(saved)
        if not url.startswith(("http://", "https://", "/")):
            url = "/" + url
        attributes[key] = url
        product.attributes = attributes
        product.save(update_fields=["attributes", "updated_at"])
        return Response(ProductManageSerializer(product, context=self.get_serializer_context()).data)

    @action(
        detail=False,
        methods=["post"],
        url_path="extract-from-pdf",
        parser_classes=[MultiPartParser, FormParser],
    )
    def extract_from_pdf(self, request):
        """Extract product fields from an uploaded PDF manual to pre-fill the
        form (AI feature 2). AI-optional; nothing is persisted."""
        if not ai.is_enabled():
            return Response({"detail": "AI is not configured."}, status=503)
        product_type = get_object_or_404(
            ProductType, pk=request.data.get("product_type")
        )
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "No PDF file provided."}, status=400)
        if upload.size and upload.size > 20 * 1024 * 1024:
            return Response({"detail": "PDF is too large (max 20 MB)."}, status=400)
        is_pdf = (upload.content_type == "application/pdf") or upload.name.lower().endswith(".pdf")
        if not is_pdf:
            return Response({"detail": "Uploaded file must be a PDF."}, status=400)
        try:
            text = extract_pdf_text(upload)
        except PdfTextError:
            return Response({"detail": "No readable text in the PDF."}, status=422)
        system, user = build_product_extraction_prompt(product_type, text)
        try:
            payload = ai.chat_json(system, user)
        except ai.AIError:
            return Response({"detail": "AI request failed."}, status=502)
        return Response(_normalize_extraction(payload, product_attributes(product_type.attribute_schema)))

    @action(detail=False, methods=["post"], url_path="suggest-categories")
    def suggest_categories(self, request):
        """Suggest up to 3 existing (live, reachable) shop categories for the
        product being edited (#98, AI feature). Nothing is persisted.
        AI-optional; returns 503 when disabled."""
        if not ai.is_enabled():
            return Response({"detail": "AI is not configured."}, status=503)
        data = request.data if isinstance(request.data, dict) else {}
        raw_description = str(data.get("description") or "")
        if len(raw_description) > _SUGGEST_MAX_HTML:
            return Response({"detail": "Input is too long."}, status=400)
        # Over-long input is cut, not rejected: the start carries the gist.
        product = {
            "title": str(data.get("title") or "").strip()[:_SUGGEST_MAX_FIELD],
            "short_description": str(data.get("short_description") or "").strip()[
                :_SUGGEST_MAX_FIELD
            ],
            "description": html_to_text(raw_description).strip()[:_SUGGEST_MAX_TEXT],
        }
        if not any(product.values()):
            return Response(
                {"detail": "Provide a title, short description or product details."},
                status=400,
            )
        type_id = data.get("product_type")
        # A JSON boolean is no id (``int(True)`` would be 1) — reject it.
        if isinstance(type_id, bool):
            return Response({"detail": "Unknown product type."}, status=400)
        if type_id not in (None, ""):
            try:
                product_type = ProductType.objects.filter(pk=int(type_id)).first()
            except (TypeError, ValueError):
                product_type = None
            if product_type is None:
                return Response({"detail": "Unknown product type."}, status=400)
            product["product_type"] = product_type.name
        tree = CategoryTree()
        paths = {cid: " › ".join(tree.path_names(cid)) for cid in tree.order}
        if not paths:
            return Response({"suggestions": []})
        system, user = build_category_prompt(
            product, list(paths.items()), translation.get_language()
        )
        try:
            payload = ai.chat_json(system, user)
        except ai.AIError:
            return Response({"detail": "AI request failed."}, status=502)
        return Response({"suggestions": _normalize_category_suggestions(payload, paths)})


class ManageInventoryViewSet(viewsets.ModelViewSet):
    """Lender/admin CRUD for the physical inventory (resources).

    Admins manage every resource; lenders only those in pools they manage —
    list, retrieve, edit, delete, QR and the defects overview are all scoped to
    their pools, and they may not create/move a resource into a pool they don't
    manage. Status-only transitions (defective/repaired) at the lending desk
    live on ``lending.ManageResourceViewSet``. Optional ?pool= / ?status=
    filters narrow the list.
    """

    serializer_class = ResourceManageSerializer
    permission_classes = [IsLenderOrAdmin]
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = ["inventory_number", "serial_number", "product__title"]
    ordering_fields = [
        "inventory_number", "product__title", "resource_pool__name",
        "status", "condition_rating",
    ]
    ordering = ["inventory_number"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return ResourceDetailManageSerializer
        return ResourceManageSerializer

    def _base_queryset(self):
        queryset = Resource.objects.select_related("product", "resource_pool").all()
        if not _is_admin(self.request.user):
            queryset = queryset.filter(
                resource_pool_id__in=_managed_pool_ids(self.request.user)
            )
        return queryset

    def get_queryset(self):
        if self.action in ("list", "by_product"):
            return self._filtered_items()
        return self._base_queryset()

    @staticmethod
    def _valid_attr_key(key):
        from .serializers import _KEY_RE

        if not _KEY_RE.fullmatch(key):
            raise drf_serializers.ValidationError({"attr": "Invalid property key."})
        return key

    def _filtered_items(self):
        """Scoped + filtered items, annotated with ``lent_until``.

        Filters: pool, status, created_after, product and a date device
        property (``attr`` with ``attr_before`` / ``attr_empty``). Admins are
        narrowed to their own pools for list/by_product.
        """
        from lending.models import BookingItem

        params = self.request.query_params
        queryset = self._base_queryset()
        pool = params.get("pool")
        if pool:
            queryset = (
                queryset.filter(resource_pool_id=int(pool))
                if pool.isascii() and pool.isdigit() else queryset.none()
            )
        elif self.action in ("list", "by_product") and _is_admin(self.request.user):
            # Default to an admin's own pools; detail actions stay unscoped.
            queryset = _narrow_to_admin_scope(
                self.request, queryset, "resource_pool_id"
            )
        status_param = params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param)
        # New resources since a date — for printing only the freshly added labels.
        created_after = params.get("created_after")
        if created_after:
            day = parse_date(created_after)
            if day:
                queryset = queryset.filter(created_at__date__gte=day)
        product = params.get("product")
        if product:
            queryset = (
                queryset.filter(product_id=int(product))
                if product.isascii() and product.isdigit() else queryset.none()
            )
        attr = params.get("attr")
        if attr:
            key = self._valid_attr_key(attr)
            before = params.get("attr_before")
            empty = params.get("attr_empty")
            if before or empty:
                # Only items whose product type defines the device property.
                queryset = queryset.filter(
                    product__product_type__attribute_schema__contains=[
                        {"key": key, "scope": "device"}
                    ]
                )
                queryset = queryset.annotate(
                    attr_value=KeyTextTransform(key, "attributes")
                )
            if before:
                try:
                    day = parse_date(before)
                except ValueError:
                    day = None
                if not day:
                    raise drf_serializers.ValidationError(
                        {"attr_before": "Invalid date."}
                    )
                queryset = queryset.filter(
                    attr_value__lt=day.isoformat(), attr_value__gt=""
                )
            if empty:
                queryset = queryset.filter(
                    Q(attr_value__isnull=True) | Q(attr_value="")
                )
        out_items = BookingItem.objects.filter(
            resource=OuterRef("pk"), is_active=True,
            handed_out_at__isnull=False, returned_at__isnull=True,
        ).order_by("-handed_out_at")
        return queryset.annotate(
            lent_until=Subquery(out_items.annotate(end=Upper("period")).values("end")[:1])
        )

    def filter_queryset(self, queryset):
        ordering = self.request.query_params.get("ordering", "")
        desc = ordering.startswith("-")
        name = ordering.lstrip("-")
        if name.startswith("attr:"):
            from .serializers import _KEY_RE

            key = name[len("attr:"):]
            if _KEY_RE.fullmatch(key):
                # Property ordering: filter/search as usual, then sort.
                for backend in self.filter_backends:
                    if backend is not OrderingFilter:
                        queryset = backend().filter_queryset(
                            self.request, queryset, self
                        )
                field = F("attr_sort")
                return queryset.annotate(
                    attr_sort=NullIf(KeyTextTransform(key, "attributes"), Value(""), output_field=TextField())
                ).order_by(
                    field.desc(nulls_last=True) if desc else field.asc(nulls_last=True),
                    "inventory_number",
                )
        return super().filter_queryset(queryset)

    def _check_pool_allowed(self, pool):
        """Lenders may only create/move a resource within pools they manage."""
        if _is_admin(self.request.user):
            return
        pool_id = getattr(pool, "id", pool)
        if pool_id not in _managed_pool_ids(self.request.user):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("You can only manage inventory in pools you manage.")

    def perform_create(self, serializer):
        check_create_allowed(
            settings.MAX_RESOURCES, Resource.objects.count(), "resources"
        )
        self._check_pool_allowed(serializer.validated_data.get("resource_pool"))
        serializer.save()

    def perform_update(self, serializer):
        pool = serializer.validated_data.get("resource_pool") or (
            serializer.instance.resource_pool
        )
        self._check_pool_allowed(pool)
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        resource = self.get_object()
        if resource.booking_items.exists():
            return Response(
                {"detail": "Cannot delete an item with booking history; "
                           "set its status to retired instead."},
                status=400,
            )
        resource.soft_delete(request.user)
        return Response(status=204)

    @action(detail=True, methods=["get"])
    def qr(self, request, pk=None):
        """PNG of the device's QR sticker (encodes the public /r/<qr_id> URL).

        Used by the printable-labels page (concept §6.2, phase 2).
        """
        from lending.qr import device_qr_url, make_qr_png

        resource = self.get_object()
        return HttpResponse(
            make_qr_png(device_qr_url(resource)), content_type="image/png"
        )

    @action(detail=False, methods=["get"], url_path="by-product")
    def by_product(self, request):
        """Per-product item summaries for the items page.

        Counts cover the items visible to the caller (scope + filters). Without
        item-level filters (pool/status/attr) products without items are listed
        too; with one, only products that have matching items.
        """
        from datetime import timedelta

        from django.utils import timezone

        from .serializers import _cover_url

        params = request.query_params
        items = self._filtered_items()
        item_filters_active = any(params.get(p) for p in ("pool", "status", "attr", "product"))

        products = Product.objects.select_related("product_type").prefetch_related(
            "images"
        )
        product_type = params.get("product_type")
        if product_type:
            if product_type.isascii() and product_type.isdigit():
                products = products.filter(product_type_id=int(product_type))
            else:
                products = products.none()
        search = (params.get("search") or "").replace(",", " ")
        for term in search.split():
            by_text = product_text_search(Product.objects.all(), term).values("id")
            by_item = items.filter(
                Q(inventory_number__icontains=term) | Q(serial_number__icontains=term)
            ).values("product_id")
            products = products.filter(Q(id__in=by_text) | Q(id__in=by_item))
        if item_filters_active:
            products = products.filter(id__in=items.values("product_id"))
        else:
            # Lenders: only their products and ones without items (#312).
            products = editable_products(request.user, products)

        page = self.paginate_queryset(products.order_by("title", "id"))
        page_products = list(page)
        stats = {
            p.id: {
                "counts": {s: 0 for s in Resource.Status.values},
                "item_count": 0, "lent_out": 0, "overdue": 0,
                "next_return": None, "overdue_since": None,
            }
            for p in page_products
        }
        today = timezone.localdate()
        micro = timedelta(microseconds=1)
        rows = items.filter(product_id__in=list(stats)).values(
            "product_id", "status", "lent_until"
        )
        for row in rows:
            st = stats[row["product_id"]]
            st["item_count"] += 1
            # Each item lands in exactly one chip: lent out / overdue take
            # precedence over the item's status (a lent unit marked defective
            # is still out).
            end = row["lent_until"]
            if end is None:
                st["counts"][row["status"]] = st["counts"].get(row["status"], 0) + 1
                continue
            if timezone.localtime(end - micro).date() < today:
                st["overdue"] += 1
                if st["overdue_since"] is None or end < st["overdue_since"]:
                    st["overdue_since"] = end
            else:
                st["lent_out"] += 1
                if st["next_return"] is None or end < st["next_return"]:
                    st["next_return"] = end
        data = [
            {
                "id": p.id,
                "title": p.title,
                "product_type": p.product_type_id,
                "product_type_name": p.product_type.name,
                "image": _cover_url(p, request),
                **stats[p.id],
            }
            for p in page_products
        ]
        return self.get_paginated_response(data)

    @action(detail=False, methods=["get"])
    def defects(self, request):
        """Resources that are defective now or have been before, with a count
        of how often each has had a problem (concept §3.6)."""
        resources = (
            Resource.objects.select_related("product", "resource_pool")
            .annotate(defect_count=Count("defects"))
            .filter(defect_count__gt=0)
            .prefetch_related("defects")
            .order_by("-defect_count", "inventory_number")
        )
        if not _is_admin(request.user):
            resources = resources.filter(
                resource_pool_id__in=_managed_pool_ids(request.user)
            )
        else:
            resources = _narrow_to_admin_scope(request, resources, "resource_pool_id")
        rows = []
        for resource in resources:
            defects = list(resource.defects.all())
            open_defect = next((d for d in defects if d.resolved_at is None), None)
            last = max((d.created_at for d in defects), default=None)
            latest_defect = max(
                defects, key=lambda d: d.created_at, default=None
            )
            relevant = open_defect or latest_defect
            rows.append(
                {
                    "id": resource.id,
                    "inventory_number": resource.inventory_number,
                    "product_title": resource.product.title,
                    "pool_name": resource.resource_pool.name,
                    "status": resource.status,
                    "defect_count": resource.defect_count,
                    "currently_defective": (
                        resource.status == Resource.Status.DEFECTIVE
                    ),
                    "defect_note": open_defect.note if open_defect else "",
                    "defective_since": (
                        open_defect.created_at.isoformat() if open_defect else None
                    ),
                    "last_defect": last.isoformat() if last else None,
                    "gitlab_issue_url": relevant.gitlab_issue_url if relevant else "",
                }
            )
        return Response({"resources": rows})

    @action(detail=False, methods=["get"], url_path="suggest-number")
    def suggest_number(self, request):
        """Suggest the lowest free inventory number (and QR id) for a pool.

        Format ``<pool_id>-NNN``. Gaps left by deleted resources are reused,
        so the suggestion is the smallest unused number for that pool. The
        client may freely override it.
        """
        pool = ResourcePool.objects.filter(
            pk=request.query_params.get("pool")
        ).first()
        if pool is None:
            return Response({"detail": "Provide a valid 'pool'."}, status=400)
        if not _is_admin(request.user) and pool.id not in _managed_pool_ids(request.user):
            return Response({"detail": "You don't manage this pool."}, status=403)

        prefix = f"{pool.pool_id}-"
        used = set()
        for number in Resource.objects.filter(resource_pool=pool).values_list(
            "inventory_number", flat=True
        ):
            tail = number.rsplit("-", 1)[-1]
            if tail.isdigit():
                used.add(int(tail))

        inv_taken = set(Resource.objects.values_list("inventory_number", flat=True))
        qr_taken = set(Resource.objects.values_list("qr_code_id", flat=True))
        n = 1
        while True:
            inventory_number = f"{prefix}{n:03d}"
            qr_code_id = f"QR-{prefix}{n:03d}"
            if (
                n not in used
                and inventory_number not in inv_taken
                and qr_code_id not in qr_taken
            ):
                break
            n += 1
        return Response(
            {"inventory_number": inventory_number, "qr_code_id": qr_code_id}
        )


class ShopPoolsView(APIView):
    """GET /api/pools/ — resource pools the requester may access in the shop.

    Lets a borrower browse by location: the active pools they're eligible for
    (concept §3.4), each linking to its bookable stock (``/api/products/?pool=``).
    """

    permission_classes = []

    def get(self, request):
        pool_ids = eligible_pool_ids(request.user)
        pools = ResourcePool.objects.filter(
            is_active=True, id__in=pool_ids
        ).order_by("position", "name")
        context = {
            "request": request,
            "admin_only_pool_ids": admin_only_pool_ids(request.user),
        }
        return Response(PoolCardSerializer(pools, many=True, context=context).data)


class ShopPoolDetailView(APIView):
    """GET /api/pools/<id>/ — public info page for one pool (opening hours,
    address, contact). Limited to pools the requester may access."""

    permission_classes = []

    def get(self, request, pk):
        pool_ids = eligible_pool_ids(request.user)
        pool = get_object_or_404(
            ResourcePool, pk=pk, is_active=True, id__in=pool_ids
        )
        return Response(
            PoolDetailSerializer(pool, context={"request": request}).data
        )


class ShopPoolProductsGroupedView(APIView):
    """GET /api/pools/<id>/products-grouped/ — the pool's bookable products
    clustered by top-level category (#14, #78), for the pool page.

    Same eligibility/visibility rule as ``?pool=`` on the flat product list
    (``ProductViewSet``): a product must have a resource in this pool and pass
    ``visible_products``. Response is a list of
    ``{"category": {"id", "name"} | null, "products": [ProductBrief...]}``:
    top-level categories in tree order (``position``, then name), each with
    the pool's products of its whole subtree in shop order (daily before
    hourly, #19); empty groups omitted. A product in several categories
    appears in each of their groups. Products in no (live) category form a
    last group with ``"category": null`` ("Other"). 404s for a pool the
    requester can't access, same as the other pool endpoints.
    """

    permission_classes = []

    def get(self, request, pk):
        context = {"request": request}
        nav = shop_navigation(context)
        pool = get_object_or_404(
            ResourcePool, pk=pk, is_active=True, id__in=context["_eligible_pool_ids"]
        )
        pool_products = list(
            visible_products(
                Product.objects.prefetch_related("images")
                .filter(resources__resource_pool_id=pool.id)
                .distinct(),
                request.user,
                pool_ids=context["_eligible_pool_ids"],
            )
        )
        nav.add_products(pool_products)
        in_pool = {p.id for p in pool_products}
        grouped = set()
        groups = []
        for root_id in nav.tree.roots:
            products = nav.ordered_products(root_id, restrict=in_pool)
            if not products:
                continue
            grouped.update(p.id for p in products)
            root = nav.tree.nodes[root_id]
            groups.append({"category": {"id": root.id, "name": root.name}, "products": products})
        other = daily_first(
            sorted(
                (p for p in pool_products if p.id not in grouped),
                key=lambda p: (p.title.casefold(), p.id),
            )
        )
        if other:
            groups.append({"category": None, "products": other})
        for group in groups:
            group["products"] = ProductBriefSerializer(
                group["products"], many=True, context=context
            ).data
        return Response(groups)


class FooterPagesView(APIView):
    """Public list of footer links — published pages flagged for the footer.

    No authentication required (the footer shows on the landing page too).
    """

    permission_classes = []

    def get(self, request):
        pages = Page.objects.filter(is_published=True, show_in_footer=True)
        return Response(PageLinkSerializer(pages, many=True).data)


class PageDetailView(APIView):
    """Public read of one published content page by slug (``/pages/<slug>/``)."""

    permission_classes = []

    def get(self, request, slug):
        pages = Page.objects.filter(slug=slug)
        # Admins also read drafts (to review what they confirm).
        if not (request.user.is_authenticated and roles.is_app_admin(request.user)):
            pages = pages.filter(is_published=True)
        page = get_object_or_404(pages)
        return Response(PageDetailSerializer(page).data)


class DataRegisterView(APIView):
    """Public data register for the privacy page (``/data-register/``)."""

    permission_classes = []

    def get(self, request):
        from common.data_register import NOT_COLLECTED, active_entries

        return Response(
            {"collected": active_entries(), "not_collected": NOT_COLLECTED}
        )


class DataRegisterStatusView(APIView):
    """Admin: has the data register changed since it was last confirmed?"""

    permission_classes = [IsAdmin]

    def get(self, request):
        from common.data_register import register_status

        return Response(register_status())


class DataRegisterAcknowledgeView(APIView):
    """Admin: confirm the current register (stores snapshot, user, time)."""

    permission_classes = [IsAdmin]

    def post(self, request):
        from common.data_register import (
            active_entries,
            fingerprint,
            register_status,
            snapshot,
        )

        snap = snapshot(active_entries())
        if request.data.get("fingerprint") != fingerprint(snap):
            return Response(
                {
                    "detail": "The data register has changed in the meantime.",
                    "code": "register_changed",
                    "status": register_status(),
                },
                status=status.HTTP_409_CONFLICT,
            )
        DataRegisterAck.objects.update_or_create(
            pk=1,
            defaults={
                "snapshot": snap,
                "acknowledged_by": request.user,
                "acknowledged_at": timezone.now(),
            },
        )
        return Response(register_status())


class ManagePageViewSet(PositionOrderedMixin, viewsets.ModelViewSet):
    """Admin CRUD for content pages (Imprint, Privacy, …).

    Pages carry a manual ``footer_order`` set by the reorder action; the admin
    reorders them directly in the overview list rather than typing a number.
    """

    queryset = Page.objects.all()
    serializer_class = PageManageSerializer
    permission_classes = [IsAdmin]
    filter_backends = [SearchFilter]
    search_fields = ["title", "slug"]
    position_field = "footer_order"


class WelcomeView(APIView):
    """Public welcome-page content for not-yet-logged-in visitors.

    Returns the admin-defined sanitized rich-HTML text and the active resource
    pools (with images) to present on the landing page. No authentication
    required.
    """

    permission_classes = []

    def get(self, request):
        pools = ResourcePool.objects.filter(is_active=True).order_by("position", "name")
        return Response(
            {
                "text": WelcomeSetting.load().text,
                "pools": PoolCardSerializer(
                    pools, many=True, context={"request": request}
                ).data,
            }
        )


class WelcomeSettingView(APIView):
    """Admin GET/PUT of the welcome page's sanitized rich-HTML text."""

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(
            WelcomeSettingSerializer(
                WelcomeSetting.load(), context={"request": request}
            ).data
        )

    def put(self, request):
        setting = WelcomeSetting.load()
        serializer = WelcomeSettingSerializer(
            setting, data=request.data, partial=True, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class NotificationSettingView(APIView):
    """Admin GET/PUT of the custom reservation-email text (de/en)."""

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(NotificationSettingSerializer(NotificationSetting.load()).data)

    def put(self, request):
        setting = NotificationSetting.load()
        serializer = NotificationSettingSerializer(
            setting, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ShopSettingView(APIView):
    """Admin GET/PUT of the start-page display settings (which featured rows
    show, and how long products are flagged "new")."""

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(ShopSettingSerializer(ShopSetting.load()).data)

    def put(self, request):
        setting = ShopSetting.load()
        serializer = ShopSettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class TrashSettingView(APIView):
    """Admin GET/PUT of the trash retention window (#7): how long soft-deleted
    catalog objects are kept before `purge_trash` hard-deletes them."""

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(TrashSettingSerializer(TrashSetting.load()).data)

    def put(self, request):
        setting = TrashSetting.load()
        serializer = TrashSettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


def _logo_url(setting, request):
    if not setting.logo:
        return None
    return request.build_absolute_uri(setting.logo.url) if request else setting.logo.url


class BrandingView(APIView):
    """GET /api/branding/ — public shop branding (the institution logo).

    Lightweight so the header can fetch it on any page, signed in or not.
    """

    permission_classes = []

    def get(self, request):
        return Response({"logo": _logo_url(WelcomeSetting.load(), request)})


class WelcomeLogoView(APIView):
    """Admin upload/clear of the shop logo (raster image or SVG).

    Only ``LOGO_EXTENSIONS`` are accepted (#119). A raster logo goes through
    the upload image processing (``catalog.images``); an SVG is stored as is
    (media is served with a sandboxing CSP). Either way the file gets a
    random name; the replaced one is deleted unless still referenced."""

    LOGO_EXTENSIONS = {".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}

    permission_classes = [IsAdmin]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        setting = WelcomeSetting.load()
        upload = request.FILES.get("logo")
        if upload is None:
            return Response({"detail": "No logo file provided."}, status=400)
        ext = os.path.splitext(upload.name or "")[1].lower()
        if ext not in self.LOGO_EXTENSIONS:
            return Response(
                {"detail": "The logo must be an image or an SVG file."}, status=400
            )
        if upload.size > 5 * 1024 * 1024:
            return Response({"detail": "The logo must be at most 5 MB."}, status=400)
        if ext == ".svg":
            data = upload.read()
        else:
            try:
                data, ext = images.process_upload(upload)
            except images.InvalidImage as exc:
                return Response({"detail": str(exc)}, status=400)
        old_name = setting.logo.name if setting.logo else None
        images.save_processed(setting.logo, data, ext)
        images.delete_file_if_unreferenced(old_name)
        return Response({"logo": _logo_url(setting, request)})

    def delete(self, request):
        setting = WelcomeSetting.load()
        if setting.logo:
            old_name = setting.logo.name
            setting.logo = None
            setting.save()
            images.delete_file_if_unreferenced(old_name)
        return Response({"logo": None})


class RichImageUploadView(APIView):
    """POST /api/manage/rich-images/ — an image for rich-text fields (#5).

    Admin-only (they edit pages, the welcome text and pools). The image is
    decoded and re-encoded (#43): real format decides the extension, metadata
    such as EXIF/GPS/XMP is dropped (the ICC profile is kept), huge images
    are rejected, an APNG is stored as its first frame. Returns a relative
    /media/ URL: the sanitizer keeps only such image sources."""

    permission_classes = [IsAdmin]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "No file uploaded."}, status=400)
        if upload.size > rich_images.RICH_IMAGE_MAX_BYTES:
            return Response({"detail": "Image is too large (max 5 MB)."}, status=400)
        try:
            data, ext = rich_images.process_rich_image(upload.read())
        except ValueError:
            return Response({"detail": "Uploaded file must be an image."}, status=400)
        name = default_storage.save(f"rich/{uuid.uuid4().hex}{ext}", ContentFile(data))
        media = "/" + settings.MEDIA_URL.strip("/") + "/"
        return Response({"url": media + name}, status=201)


class FavoritesView(APIView):
    """The current borrower's favorite products.

    ``GET`` lists them (only products still visible to the user); ``POST``
    ``{"product": <id>}`` adds one (idempotent).
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        product_ids = Favorite.objects.filter(user=request.user).values_list(
            "product_id", flat=True
        )
        products = visible_products(
            Product.objects.filter(id__in=product_ids), request.user
        ).order_by("title")
        return Response(
            ProductBriefSerializer(
                products, many=True, context={"request": request}
            ).data
        )

    def post(self, request):
        product = get_object_or_404(Product, pk=request.data.get("product"))
        # Only products the user may access can be favorited.
        if not visible_products(
            Product.objects.filter(pk=product.pk), request.user
        ).exists():
            return Response({"detail": "No such product."}, status=404)
        Favorite.objects.get_or_create(user=request.user, product=product)
        return Response({"product": product.pk, "is_favorite": True}, status=201)


class FavoriteDetailView(APIView):
    """Remove a product from the current borrower's favorites."""

    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, product_id):
        Favorite.objects.filter(user=request.user, product_id=product_id).delete()
        return Response(status=204)
