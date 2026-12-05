# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Desksharing structure in the admin ZIP export (see ``docs/data-transfer.md``).

Only structure travels: buildings, floors (plan + template), rooms, places,
equipment and the per-department settings. Never people or bookings: no
reservations, series, absences, requests, fixed owners, profiles, preferences,
favourites, personal status or displays. Access groups are carried by key
(``accounts.transfer_groups.group_key``); LTI course groups are dropped.
"""

import copy

from accounts.transfer_groups import group_key

from .models import (
    Building,
    DeskAdminSetting,
    DeskSettings,
    Feature,
    Floor,
    Place,
    Room,
)

TEMPLATE_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}

SETTINGS_FIELDS = (
    "enabled", "business_hours",
    "desk_grace_normal_min", "desk_grace_short_min", "desk_scarcity_free_below",
    "room_grace_normal_min", "room_grace_short_min", "room_scarcity_free_below",
    "retention_days", "cycle_months", "transition_weeks",
    "advance_months", "advance_days", "advance_places", "status_presets",
)


def _group_keys(groups):
    """Sorted keys of ``groups``; course groups (no key) are dropped."""
    keys = [k for k in (group_key(g) for g in groups) if k is not None]
    return sorted(keys, key=lambda k: (k["kind"], k["name"], k.get("pool_id") or ""))


def _plan(floor, room_names):
    """The floor's plan with each shape's ``room_id`` replaced by ``room_name``."""
    plan = copy.deepcopy(floor.plan or {})
    for shape in plan.get("shapes", []):
        if not isinstance(shape, dict) or "room_id" not in shape:
            continue
        room_id = shape.pop("room_id")
        if room_id in room_names:
            shape["room_name"] = room_names[room_id]
    return plan


def export_desks(zf, media) -> dict:
    """Write the desksharing structure; returns the manifest's ``desks`` block."""
    from catalog.transfer import _dump_translations

    admin_setting = DeskAdminSetting.objects.first() or DeskAdminSetting()
    features = [
        {
            "name": f.name,
            **_dump_translations(f),
            "images": [
                {"position": img.position, "file": media.add(img.image)}
                for img in f.images.order_by("position", "pk")
                if img.image
            ],
        }
        for f in Feature.objects.prefetch_related("images").order_by("name", "pk")
    ]
    buildings = [
        {"code": b.code, "description": b.description, "address": b.address}
        for b in Building.objects.order_by("code")
    ]

    floors, rooms, places = [], [], []
    floor_qs = Floor.objects.select_related("building", "template").order_by(
        "building__code", "position", "name", "pk"
    )
    for index, floor in enumerate(floor_qs):
        building = floor.building.code if floor.building_id else None
        template_path = None
        template = getattr(floor, "template", None)
        if template is not None:
            ext = TEMPLATE_EXTENSIONS.get(template.content_type, "bin")
            template_path = f"desk/templates/{index}.{ext}"
            zf.writestr(template_path, bytes(template.data))
        floor_rooms = list(
            floor.rooms.select_related("pool").prefetch_related("access_groups")
            .order_by("name", "pk")
        )
        floors.append(
            {
                "building": building,
                "name": floor.name,
                "position": floor.position,
                "scale_px_per_m": floor.scale_px_per_m,
                "is_active": floor.is_active,
                "plan": _plan(floor, {r.pk: r.name for r in floor_rooms}),
                "template": template_path,
                **_dump_translations(floor),
            }
        )
        for room in floor_rooms:
            rooms.append(
                {
                    "building": building,
                    "floor": floor.name,
                    "name": room.name,
                    "kind": room.kind,
                    "pool": room.pool.pool_id if room.pool_id else None,
                    "is_active": room.is_active,
                    "access_groups": _group_keys(room.access_groups.all()),
                    **_dump_translations(room),
                }
            )
            room_places = (
                room.places.select_related("pool")
                .prefetch_related("features", "access_groups")
                .order_by("name", "pk")
            )
            for place in room_places:
                places.append(
                    {
                        "building": building,
                        "floor": floor.name,
                        "room": room.name,
                        "name": place.name,
                        "kind": place.kind,
                        "capacity": place.capacity,
                        "pool": place.pool.pool_id if place.pool_id else None,
                        "pool_overridden": place.pool_overridden,
                        "groups_overridden": place.groups_overridden,
                        "is_special": place.is_special,
                        "is_active": place.is_active,
                        "plan_symbol": place.plan_symbol,
                        "qr_token": place.qr_token,
                        "features": sorted(f.name for f in place.features.all()),
                        "access_groups": _group_keys(place.access_groups.all()),
                        **_dump_translations(place),
                    }
                )

    desk_settings = []
    for s in DeskSettings.objects.select_related("pool", "assistant_group").order_by(
        "pool__pool_id"
    ):
        desk_settings.append(
            {
                "pool": s.pool.pool_id,
                "assistant_group": (
                    group_key(s.assistant_group) if s.assistant_group_id else None
                ),
                **{f: getattr(s, f) for f in SETTINGS_FIELDS},
            }
        )

    return {
        "admin_setting": {
            "place_name_pattern": admin_setting.place_name_pattern
        },
        "features": features,
        "buildings": buildings,
        "floors": floors,
        "rooms": rooms,
        "places": places,
        "settings": desk_settings,
    }
