# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Desksharing structure in the admin ZIP export/import (see ``docs/data-transfer.md``).

Only structure travels: buildings, floors (plan + template), rooms, places,
equipment and the per-department settings. Never people or bookings: no
reservations, series, absences, requests, fixed owners, profiles, preferences,
favourites, personal status or displays. Access groups are carried by key
(``accounts.transfer_groups.group_key``); LTI course groups are dropped.
"""

import copy

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import serializers as drf_serializers

from accounts.transfer_groups import group_key
from catalog import rich_images

from . import place_groups
from .models import (
    Building,
    DeskAdminSetting,
    DeskSettings,
    Feature,
    FeatureImage,
    Floor,
    FloorTemplate,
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


def _live_pool_id(pool):
    """``pool``'s archive key, or ``None`` when it is unset or in the trash
    (the archive leaves trashed pools out, so nothing may refer to them)."""
    if pool is None or pool.deleted_at is not None:
        return None
    return pool.pool_id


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
    # Never ``select_related("template")``: the blob is fetched per floor.
    floor_qs = Floor.objects.select_related("building").order_by(
        "building__code", "position", "name", "pk"
    )
    for index, floor in enumerate(floor_qs):
        building = floor.building.code if floor.building_id else None
        template_path = None
        template = FloorTemplate.objects.filter(floor_id=floor.pk).first()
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
                    "pool": _live_pool_id(room.pool),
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
                        "pool": _live_pool_id(place.pool),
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
    for s in (
        DeskSettings.objects.filter(pool__deleted_at__isnull=True)
        .select_related("pool", "assistant_group")
        .order_by("pool__pool_id")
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


# --------------------------------------------------------------------------- #
# Import
# --------------------------------------------------------------------------- #

def _label(*parts):
    return " / ".join(str(p) for p in parts if p not in (None, ""))


def _match(qs, what):
    """The one row of ``qs`` (or None); more than one is an ambiguous key."""
    from catalog.transfer import ImportError_

    rows = list(qs[:2])
    if len(rows) > 1:
        raise ImportError_(
            f"Desk import is ambiguous: {what} matches several entries in this "
            "system; rename them so the name is unique."
        )
    return rows[0] if rows else None


def _unique_keys(rows, key, kind):
    """Abort on two archive rows with the same (case-insensitive) key."""
    from catalog.transfer import ImportError_

    seen = set()
    for row in rows:
        k = key(row)
        if k in seen:
            raise ImportError_(f"Desk import is ambiguous: duplicate {kind} {k!r} in the archive.")
        seen.add(k)


def _lower(value):
    return (value or "").lower()


def _set_names(obj, row):
    """Translations plus a never-empty canonical name (the natural key)."""
    from catalog.transfer import _set_translations

    _set_translations(obj, row)
    if not obj.name:
        obj.name = row["name"]


def _check_unique_name(obj, scope, what):
    """The API's name rule (``serializers.UniqueNameMixin``): no other row of
    ``scope`` may use any of ``obj``'s names in any name column (ignoring case)."""
    from catalog.transfer import ImportError_

    from .serializers import NAME_COLUMNS

    names = {v.strip() for v in (getattr(obj, c) for c in NAME_COLUMNS) if v and v.strip()}
    if not names:
        return
    clash = Q()
    for value in names:
        for col in NAME_COLUMNS:
            clash |= Q(**{f"{col}__iexact": value})
    qs = scope.rewrite(False).filter(clash)
    if obj.pk:
        qs = qs.exclude(pk=obj.pk)
    if qs.exists():
        raise ImportError_(f"{what}: the name is already used by another entry in this system.")


def _kind(model, value, current, what):
    from catalog.transfer import ImportError_

    if not value:
        return current
    if value not in model.Kind.values:
        raise ImportError_(f"{what} has an unknown kind '{value}'.")
    return value


def _pool(pool_id, what):
    from catalog.models import ResourcePool
    from catalog.transfer import ImportError_

    if pool_id is None:
        return None
    pool = ResourcePool.objects.filter(pool_id=pool_id).first()
    if pool is None:
        raise ImportError_(f"{what} refers to unknown pool '{pool_id}'.")
    return pool


def _floor_of(building, name):
    from catalog.transfer import _canon

    qs = _canon(Floor).filter(name__iexact=name)
    return qs.filter(building=building) if building else qs.filter(building__isnull=True)


def _import_features(rows, bump, media):
    from catalog.transfer import _canon

    _unique_keys(rows, lambda r: _lower(r["name"]), "feature")
    by_name = {}
    for row in rows:
        obj = _match(_canon(Feature).filter(name__iexact=row["name"]), f"feature '{row['name']}'")
        created = obj is None
        if created:
            obj = Feature()
        _set_names(obj, row)
        _check_unique_name(obj, Feature.objects.all(), f"Feature '{row['name']}'")
        obj.save()
        bump("created" if created else "updated", "features")
        # Gallery matched by position, so a re-import doesn't duplicate.
        for img in row.get("images", []):
            saved = media.save_image(img.get("file"))
            if not saved:
                continue
            position = img.get("position", 0)
            existing = obj.images.filter(position=position).order_by("pk").first()
            if existing is None:
                FeatureImage.objects.create(feature=obj, position=position, image=saved)
            elif existing.image.name != saved:
                existing.image = saved
                existing.save(update_fields=["image"])
        by_name[_lower(row["name"])] = obj
    return by_name


def _import_buildings(rows, bump):
    from catalog.transfer import _canon

    _unique_keys(rows, lambda r: _lower(r["code"]), "building")
    by_code = {}
    for row in rows:
        code = row["code"]
        obj = _match(_canon(Building).filter(code__iexact=code), f"building '{code}'")
        created = obj is None
        if created:
            obj = Building(code=code)
        obj.description = row.get("description", obj.description) or ""
        obj.address = row.get("address", obj.address) or ""
        obj.save()
        bump("created" if created else "updated", "buildings")
        by_code[_lower(code)] = obj
    return by_code


def _building(by_code, code, what):
    """Building of an archive row by code; ``None`` for a building-less floor."""
    from catalog.transfer import ImportError_, _canon

    if code is None:
        return None
    building = by_code.get(_lower(code)) or _match(
        _canon(Building).filter(code__iexact=code), f"building '{code}'"
    )
    if building is None:
        raise ImportError_(f"{what} refers to unknown building '{code}'.")
    return building


def _import_floors(rows, bump, by_code):
    _unique_keys(rows, lambda r: (_lower(r.get("building")), _lower(r["name"])), "floor")
    floors = {}
    for row in rows:
        building = _building(by_code, row.get("building"), f"Floor '{row['name']}'")
        label = _label(row.get("building"), row["name"])
        obj = _match(_floor_of(building, row["name"]), f"floor '{label}'")
        created = obj is None
        if created:
            obj = Floor(building=building)
        _set_names(obj, row)
        obj.position = row.get("position", obj.position)
        obj.scale_px_per_m = row.get("scale_px_per_m")
        obj.is_active = row.get("is_active", True)
        _check_unique_name(obj, Floor.objects.filter(building=building), f"Floor '{label}'")
        obj.save()  # plan follows once its rooms exist
        bump("created" if created else "updated", "floors")
        floors[(_lower(row.get("building")), _lower(row["name"]))] = obj
    return floors


def _floor(floors, row, what):
    from catalog.transfer import ImportError_

    floor = floors.get((_lower(row.get("building")), _lower(row.get("floor"))))
    if floor is None:
        raise ImportError_(
            f"{what} refers to unknown floor '{_label(row.get('building'), row.get('floor'))}'."
        )
    return floor


def _groups(resolver, keys, obj, what):
    """Resolved archive groups plus the target's LTI course groups (never exported).

    Only ordinary groups may restrict a room or place, as in the API."""
    from catalog.transfer import ImportError_

    groups = [resolver.resolve(key) for key in keys or []]
    current = obj.access_groups.all() if obj.pk else []
    for group in groups:
        if not place_groups.is_ordinary(group):
            raise ImportError_(
                f"{what}: access group '{group.name}' is a system or admin group, "
                "which cannot restrict a room or place."
            )
    return groups + [g for g in current if g.system_course_id is not None]


def _import_rooms(rows, bump, resolver, floors):
    from catalog.transfer import _canon

    _unique_keys(
        rows,
        lambda r: (_lower(r.get("building")), _lower(r.get("floor")), _lower(r["name"])),
        "room",
    )
    rooms = {}
    for row in rows:
        label = _label(row.get("building"), row.get("floor"), row["name"])
        floor = _floor(floors, row, f"Room '{label}'")
        obj = _match(
            _canon(Room).filter(floor=floor, name__iexact=row["name"]), f"room '{label}'"
        )
        created = obj is None
        if created:
            obj = Room(floor=floor)
        _set_names(obj, row)
        obj.kind = _kind(Room, row.get("kind"), obj.kind, f"Room '{label}'")
        obj.pool = _pool(row.get("pool"), f"Room '{label}'")
        obj.is_active = row.get("is_active", True)
        _check_unique_name(obj, Room.objects.filter(floor=floor), f"Room '{label}'")
        groups = _groups(resolver, row.get("access_groups"), obj, f"Room '{label}'")
        obj.save()
        obj.access_groups.set(groups)
        bump("created" if created else "updated", "rooms")
        rooms[(_lower(row.get("building")), _lower(row.get("floor")), _lower(row["name"]))] = obj
    return rooms


def _import_places(rows, bump, resolver, rooms, features):
    from catalog.transfer import ImportError_, _canon

    from .serializers import clean_plan_symbol

    def key(r):
        return (
            _lower(r.get("building")), _lower(r.get("floor")),
            _lower(r.get("room")), _lower(r["name"]),
        )

    _unique_keys(rows, key, "place")
    imported = set()
    for row in rows:
        label = _label(row.get("building"), row.get("floor"), row.get("room"), row["name"])
        room = rooms.get(key(row)[:3])
        if room is None:
            raise ImportError_(f"Place '{label}' refers to an unknown room.")
        obj = _match(
            _canon(Place).filter(room=room, name__iexact=row["name"]), f"place '{label}'"
        )
        created = obj is None
        if created:
            obj = Place(room=room)
        _set_names(obj, row)
        obj.kind = _kind(Place, row.get("kind"), obj.kind, f"Place '{label}'")
        obj.capacity = row.get("capacity")
        pool = _pool(row.get("pool"), f"Place '{label}'")
        obj.pool = pool
        obj.pool_overridden = bool(row.get("pool_overridden"))
        obj.groups_overridden = bool(row.get("groups_overridden"))
        obj.is_special = bool(row.get("is_special"))
        obj.is_active = row.get("is_active", True)
        try:
            obj.plan_symbol = clean_plan_symbol(row.get("plan_symbol"))
        except drf_serializers.ValidationError as exc:
            raise ImportError_(f"Place '{label}' has an invalid plan symbol.") from exc
        floor = room.floor
        _check_unique_name(
            obj,
            Place.objects.filter(room__floor__building_id=floor.building_id)
            if floor.building_id else Place.objects.filter(room__floor=floor),
            f"Place '{label}'",
        )
        groups = _groups(resolver, row.get("access_groups"), obj, f"Place '{label}'")
        if obj.is_special and obj.fixed_owner_id:
            raise ImportError_(
                f"Place '{label}' is special in the archive but has a fixed owner "
                "in this system; remove the fixed owner first."
            )
        # Printed QR labels encode the token: a stored one is never replaced by
        # a blank or clashing archive value.
        token = str(row.get("qr_token") or "").strip()
        taken = token and Place.objects.filter(qr_token=token).exclude(pk=obj.pk).exists()
        if token and not taken and len(token) <= Place._meta.get_field("qr_token").max_length:
            obj.qr_token = token
        obj.save()
        if obj.pool_id != (pool.pk if pool else None):
            # ``Place.save`` hands a new place its room's pool; the archive wins.
            Place.objects.filter(pk=obj.pk).update(pool=pool)
            obj.pool = pool
        names = [_lower(n) for n in row.get("features") or []]
        missing = [n for n in names if n not in features and not _canon(Feature).filter(
            name__iexact=n).exists()]
        if missing:
            raise ImportError_(f"Place '{label}' refers to unknown equipment {missing}.")
        obj.features.set([
            features.get(n) or _canon(Feature).get(name__iexact=n) for n in names
        ])
        obj.access_groups.set(groups)
        imported.add(obj.pk)
        bump("created" if created else "updated", "places")
    return imported


def _hand_down(rooms, imported):
    """Places of the target that the archive doesn't list but that follow
    their room take its (possibly new) department and groups, as after an
    assignment (``assignment.assign_rooms``)."""
    for room in rooms.values():
        Place.objects.filter(room=room, pool_overridden=False).exclude(
            pk__in=imported
        ).exclude(pool=room.pool).update(pool=room.pool)
        place_groups.hand_down(room)


def _import_plans(rows, floors):
    """Store each floor's plan with ``room_name`` mapped to the target room id."""
    from catalog.transfer import ImportError_, _canon

    from .serializers import validate_plan

    for row in rows:
        floor = floors[(_lower(row.get("building")), _lower(row["name"]))]
        label = _label(row.get("building"), row["name"])
        plan = copy.deepcopy(row.get("plan") or {"shapes": []})
        room_ids = {
            _lower(name): pk
            for pk, name in _canon(Room).filter(floor=floor).values_list("pk", "name")
        }
        shapes = plan.get("shapes") if isinstance(plan, dict) else None
        for shape in shapes if isinstance(shapes, list) else []:
            if not isinstance(shape, dict):
                continue
            # A raw id is a source pk: never meaningful here.
            shape.pop("room_id", None)
            if "room_name" not in shape:
                continue
            name = shape.pop("room_name")
            if not isinstance(name, str) or _lower(name) not in room_ids:
                raise ImportError_(
                    f"The plan of floor '{label}' refers to unknown room '{name}'."
                )
            shape["room_id"] = room_ids[_lower(name)]
        try:
            floor.plan = validate_plan(plan, set(room_ids.values()))
        except drf_serializers.ValidationError as exc:
            raise ImportError_(f"Invalid plan of floor '{label}': {exc.detail}") from exc
        floor.save(update_fields=["plan", "updated_at"])


def _import_templates(rows, floors, summary, bump, zf, dry_run):
    """Floor templates, re-encoded like an upload; an invalid one is skipped.

    Counted also in a dry run (what would be written)."""
    from .views import IMAGE_CONTENT_TYPES

    for row in rows:
        path = row.get("template")
        if not path:
            continue  # keep a template the target already has
        floor = floors[(_lower(row.get("building")), _lower(row["name"]))]
        skipped = f"{path} (floor {_label(row.get('building'), row['name'])})"
        if not isinstance(path, str) or not path.startswith("desk/templates/"):
            summary["skipped_media"].append(skipped)
            continue
        try:
            if zf.getinfo(path).file_size > rich_images.RICH_IMAGE_MAX_BYTES:
                summary["skipped_media"].append(skipped)
                continue
            data, ext = rich_images.process_rich_image(zf.read(path))
        except (KeyError, ValueError):
            summary["skipped_media"].append(skipped)
            continue
        exists = FloorTemplate.objects.filter(floor=floor).exists()
        bump("updated" if exists else "created", "floor_templates")
        if dry_run:
            continue
        FloorTemplate.objects.update_or_create(
            floor=floor,
            defaults={
                "data": data,
                "content_type": IMAGE_CONTENT_TYPES.get(ext, "application/octet-stream"),
            },
        )


def _import_settings(rows, summary, bump, resolver):
    from catalog.transfer import ImportError_

    from .serializers import DeskSettingsSerializer, validate_business_hours

    for row in rows:
        pool = _pool(row["pool"], "Desk settings")
        obj, created = DeskSettings.objects.get_or_create(pool=pool)
        for field in SETTINGS_FIELDS:
            if field in row:
                setattr(obj, field, row[field])
        # The API's field validators (``DeskSettingsSerializer``).
        try:
            if "business_hours" in row:
                obj.business_hours = validate_business_hours(row["business_hours"])
            if "status_presets" in row:
                obj.status_presets = DeskSettingsSerializer().validate_status_presets(
                    row["status_presets"]
                )
        except drf_serializers.ValidationError as exc:
            raise ImportError_(
                f"Invalid desk settings of pool '{pool.pool_id}': {exc.detail}"
            ) from exc
        key = row.get("assistant_group")
        obj.assistant_group = resolver.resolve(key) if key else None
        try:
            try:
                obj.full_clean(exclude=["pool"], validate_unique=False,
                               validate_constraints=False)
            except ValidationError as exc:
                if set(getattr(exc, "error_dict", {})) != {"enabled"}:
                    raise
                # ``clean`` stops at the first error: check the rest again.
                obj.enabled = False
                obj.full_clean(exclude=["pool"], validate_unique=False,
                               validate_constraints=False)
                summary.setdefault("desk_settings_disabled", []).append(pool.pool_id)
        except ValidationError as exc:
            raise ImportError_(
                f"Invalid desk settings of pool '{pool.pool_id}': {exc.messages}"
            ) from exc
        obj.save()
        bump("created" if created else "updated", "desk_settings")


def import_desks(data: dict, summary: dict, bump, media, resolver, zf) -> None:
    """Merge the archive's ``desks`` block (written by ``export_desks``).

    Runs inside the import transaction, after pools and their groups. Rows
    match by natural key (building code; floor = building + name; room =
    floor + name; place = room + name; feature = name; all ignoring case);
    several target matches abort the whole import. Room/place pool, groups,
    features and flags are applied as the archive has them.
    """
    pattern = (data.get("admin_setting") or {}).get("place_name_pattern")
    if pattern in DeskAdminSetting.PlaceNamePattern.values:
        admin_setting = DeskAdminSetting.load()
        admin_setting.place_name_pattern = pattern
        admin_setting.save()

    features = _import_features(data.get("features", []), bump, media)
    by_code = _import_buildings(data.get("buildings", []), bump)
    floor_rows = data.get("floors", [])
    floors = _import_floors(floor_rows, bump, by_code)
    rooms = _import_rooms(data.get("rooms", []), bump, resolver, floors)
    imported = _import_places(data.get("places", []), bump, resolver, rooms, features)
    _hand_down(rooms, imported)
    _import_plans(floor_rows, floors)
    _import_templates(floor_rows, floors, summary, bump, zf, media.dry_run)
    _import_settings(data.get("settings", []), summary, bump, resolver)
