# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Management of door displays: pair, rename, move, revoke, preview."""
import io

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdmin
from accounts.models import AccessGroup
from catalog.models import Resource, ResourcePool

from . import board_view, displays, door_render, door_session, item_board_view, rights
from .door_view import build_door_view
from .models import Display, Room
from .serializers import DisplaySerializer
from .views import IsDeskAdminOrAppAdmin  # room preview only


def _png(image) -> HttpResponse:
    buf = io.BytesIO()
    image.convert("L").save(buf, "PNG")
    response = HttpResponse(buf.getvalue(), content_type="image/png")
    response["Cache-Control"] = "no-store"
    return response


def _visible(user):
    """All paired displays (room, item or board); management is for app admins."""
    return (
        Display.objects.filter(
            Q(room__isnull=False) | Q(resource__isnull=False)
            | Q(kind=Display.Kind.BOARD, paired_at__isnull=False)
        )
        .select_related("room__floor__building", "room__pool", "resource__product", "resource__resource_pool")
    )


def _given(data, key) -> bool:
    return data.get(key) not in (None, "")


# Resource.objects hides trashed units; their product or pool may be trashed too.
LIVE_TARGET = {"product__deleted_at__isnull": True, "resource_pool__deleted_at__isnull": True}


def _target_resource(value) -> Resource:
    try:
        pk = int(value)
    except (TypeError, ValueError):
        raise ValidationError({"resource": "An item is required."})
    resource = (
        Resource.objects.select_related("product", "resource_pool")
        .filter(pk=pk, **LIVE_TARGET)
        .first()
    )
    if resource is None:
        raise ValidationError({"resource": "Unknown item."})
    if resource.status == Resource.Status.RETIRED:
        raise ValidationError({"resource": "This item is retired."})
    if not resource.product.is_self_service:
        raise ValidationError(
            {"resource": "Only on-site items without hand-out can have a display."}
        )
    return resource


def _resolve_target(user, data):
    """The ``(room, resource)`` pair requested; exactly one is set."""
    has_room, has_resource = _given(data, "room"), _given(data, "resource")
    if has_room == has_resource:
        raise ValidationError({"target": "Give exactly one of room or resource."})
    if has_room:
        return _target_room(user, data.get("room")), None
    return None, _target_resource(data.get("resource"))


def _target_room(user, value) -> Room:
    try:
        pk = int(value)
    except (TypeError, ValueError):
        raise ValidationError({"room": "A room is required."})
    room = Room.objects.select_related("floor__building", "pool").filter(pk=pk).first()
    if room is None:
        raise ValidationError({"room": "Unknown room."})
    if not rights.can_admin_room(user, room):
        raise PermissionDenied("You may not administer this room.")
    return room


def _wrong_kind(detail="This display is of a different kind."):
    return Response({"detail": detail, "code": "wrong_kind"}, status=400)


def _id_list(value, detail, code) -> list[int]:
    if not isinstance(value, list) or not value or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in value
    ):
        raise ValidationError({"detail": detail, "code": code})
    return list(dict.fromkeys(value))


def _board_content(value) -> str:
    if value not in Display.BoardContent.values:
        raise ValidationError({"detail": "Invalid content.", "code": "invalid_content"})
    return value


def _board_pools(value, content=Display.BoardContent.STAFF):
    ids = _id_list(value, "Give a list of pool ids.", "invalid_pools")
    if content == Display.BoardContent.ITEMS:
        pools = list(ResourcePool.objects.filter(pk__in=ids, is_active=True))
        detail = "Pick active lending pools only."
    else:
        pools = list(ResourcePool.objects.filter(pk__in=ids, desk_settings__enabled=True))
        detail = "Pick desk departments only."
    if len(pools) != len(ids):
        raise ValidationError({"detail": detail, "code": "invalid_pools"})
    return pools


def _board_groups(value):
    ids = _id_list(value, "Give a list of group ids.", "invalid_groups")
    groups = list(AccessGroup.objects.filter(pk__in=ids, system_all=False))
    if len(groups) != len(ids):
        raise ValidationError({
            "detail": "Pick existing groups other than 'all signed-in users'.",
            "code": "invalid_groups"})
    return groups


def _board_theme(value) -> str:
    if value not in Display.BoardTheme.values:
        raise ValidationError({"detail": "Invalid theme.", "code": "invalid_theme"})
    return value


def _normalise(code) -> str:
    return "".join(str(code or "").upper().replace("-", "").split())


class DisplayListView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        qs = _visible(request.user).order_by("name", "pk")
        pool = request.query_params.get("pool")
        if pool:
            try:
                pool = int(pool)
                qs = qs.filter(
                    Q(room__pool_id=pool) | Q(resource__resource_pool_id=pool)
                    | Q(board_pools=pool)
                ).distinct()
            except ValueError:
                raise ValidationError({"pool": "Invalid pool."})
        return Response(DisplaySerializer(qs.prefetch_related("board_pools", "board_groups"),
                                          many=True).data)


class BoardOptionsView(APIView):
    """What a board can be configured with."""

    permission_classes = [IsAdmin]

    def get(self, request):
        pools = ResourcePool.objects.filter(desk_settings__enabled=True).order_by("name", "pk")
        groups = AccessGroup.objects.filter(system_all=False).order_by("name", "pk")
        lending = ResourcePool.objects.filter(
            is_active=True,
            pk__in=Resource.objects.filter(
                product__use_type="onsite", product__requires_handout=False,
                **LIVE_TARGET,
            ).exclude(status=Resource.Status.RETIRED).values("resource_pool_id"),
        ).order_by("name", "pk")
        return Response({
            "pools": [{"id": p.pk, "name": p.name} for p in pools],
            "lending_pools": [{"id": p.pk, "name": p.name} for p in lending],
            "groups": [{"id": g.pk, "name": g.name} for g in groups],
        })


class DisplayResourceSearchView(APIView):
    """Items a sign can be paired with: on-site, no hand-out, not retired."""

    permission_classes = [IsAdmin]

    def get(self, request):
        qs = (
            Resource.objects.filter(
                product__use_type="onsite", product__requires_handout=False,
                **LIVE_TARGET,
            )
            .exclude(status=Resource.Status.RETIRED)
            .select_related("product", "resource_pool")
        )
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(product__title__icontains=search) | Q(inventory_number__icontains=search)
            )
        qs = qs.order_by("product__title", "inventory_number")[:50]
        return Response([
            {
                "id": r.pk, "inventory_number": r.inventory_number,
                "product_title": r.product.title, "pool_name": r.resource_pool.name,
            }
            for r in qs
        ])


class DisplayClaimView(APIView):
    permission_classes = [IsAdmin]

    def post(self, request):
        code = _normalise(request.data.get("code"))
        want_board = request.data.get("kind") == "board"
        peek = displays._pending(timezone.now()).filter(pairing_code=code).first() if code else None
        if peek is not None and (peek.kind == Display.Kind.BOARD) != want_board:
            return _wrong_kind()
        if want_board:
            content = _board_content(
                request.data.get("content", Display.BoardContent.STAFF))
            pools = _board_pools(request.data.get("pools"), content)
            groups = ([] if content == Display.BoardContent.ITEMS
                      else _board_groups(request.data.get("groups")))
            theme = _board_theme(request.data.get("theme", Display.BoardTheme.AUTO))
            room = resource = None
        else:
            room, resource = _resolve_target(request.user, request.data)
        name = str(request.data.get("name") or "").strip()[:100]
        now = timezone.now()
        with transaction.atomic():
            displays._lock()
            display = (
                displays._pending(now).select_for_update().filter(pairing_code=code).first()
                if code else None
            )
            if display is None:
                return Response({"detail": "Unknown or expired code.", "code": "unknown_code"},
                                status=404)
            if (display.kind == Display.Kind.BOARD) != want_board:
                return _wrong_kind()
            display.room = room
            display.resource = resource
            display.name = name or display.name
            if want_board:
                display.board_theme = theme
                display.board_content = content
            display.paired_at = now
            display.pairing_code = ""
            display.pairing_expires_at = None
            display.ui_state = {}
            display.last_etag = ""
            display.save()
            if want_board:
                display.board_pools.set(pools)
                display.board_groups.set(groups)
        return Response(DisplaySerializer(display).data)


class DisplayDetailView(APIView):
    permission_classes = [IsAdmin]

    def _get(self, request, pk, *, lock=False):
        qs = _visible(request.user)
        if lock:
            qs = qs.select_for_update(of=("self",))
        display = qs.filter(pk=pk).first()
        if display is None:
            raise NotFound()
        return display

    def patch(self, request, pk):
        with transaction.atomic():
            display = self._get(request, pk, lock=True)
            is_board = display.kind == Display.Kind.BOARD
            data = request.data
            if is_board and not {"room", "resource"}.isdisjoint(data):
                return _wrong_kind()
            if not is_board and not {"pools", "groups", "theme", "content"}.isdisjoint(data):
                return _wrong_kind()
            content = display.board_content
            if "content" in data:
                content = _board_content(data["content"])
            changed = content != display.board_content
            if changed and "pools" not in data:
                raise ValidationError({
                    "detail": "Give the pools together with a new content.",
                    "code": "invalid_pools"})
            pools = _board_pools(data["pools"], content) if "pools" in data else None
            items = content == Display.BoardContent.ITEMS
            groups = (_board_groups(data["groups"])
                      if "groups" in data and not items else None)
            if changed:
                display.board_content = content
                display.last_etag = ""
            if "theme" in data:
                display.board_theme = _board_theme(data["theme"])
            if "name" in request.data:
                display.name = str(request.data.get("name") or "").strip()[:100]
            if "room" in request.data or "resource" in request.data:
                room, resource = _resolve_target(request.user, request.data)
                new = (room.pk if room else None, resource.pk if resource else None)
                if new != (display.room_id, display.resource_id):
                    display.room, display.resource = room, resource
                    display.ui_state = {}
                    display.last_etag = ""
            display.save()
            if pools is not None:
                display.board_pools.set(pools)
            if items and changed:
                display.board_groups.clear()
            elif groups is not None:
                display.board_groups.set(groups)
        return Response(DisplaySerializer(display).data)

    def delete(self, request, pk):
        self._get(request, pk).delete()
        return Response(status=204)


class DisplayPreviewView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request, pk):
        display = _visible(request.user).filter(pk=pk).first()
        if display is None:
            raise NotFound()
        if display.kind == Display.Kind.BOARD:
            raise NotFound()
        screen = door_session.current_screen(display, timezone.now())
        return _png(door_render.render(screen, display.panel))


class BoardPreviewView(APIView):
    """The board model as the kiosk would get it now (admin preview)."""

    permission_classes = [IsAdmin]

    def get(self, request, pk):
        display = _visible(request.user).filter(pk=pk, kind=Display.Kind.BOARD).first()
        if display is None:
            raise NotFound()
        build = (
            item_board_view.build_item_board_view
            if display.board_content == Display.BoardContent.ITEMS
            else board_view.build_board_view
        )
        return Response(build(display, timezone.now()))


class RoomDoorPreviewView(APIView):
    permission_classes = [IsDeskAdminOrAppAdmin]

    def get(self, request, pk):
        room = get_object_or_404(Room, pk=pk)
        if not rights.can_admin_room(request.user, room):
            raise PermissionDenied()
        panel = request.query_params.get("panel", "5.79")
        if panel not in displays.PANELS:
            raise ValidationError({"panel": "Invalid panel."})
        view = build_door_view(room, panel=panel, now=timezone.now())
        screen = door_session.Screen(
            view=view, mode="normal", selected=None, hours=1, confirm_text=None,
            message=None, session_timeout=0,
        )
        return _png(door_render.render(screen, panel))
