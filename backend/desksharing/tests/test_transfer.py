# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Desksharing structure in the admin ZIP export and import."""

import datetime
import io
import json
import zipfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone, translation

from accounts import roles
from accounts.models import AccessGroup
from catalog.transfer import ImportError_, build_archive, import_archive
from desksharing.models import (
    Building,
    DeskAdminSetting,
    DeskSettings,
    Feature,
    FeatureImage,
    Floor,
    FloorTemplate,
    Place,
    Reservation,
    Room,
)
from desksharing.tests.test_admin_rights import png
from desksharing.tests.test_rights import make_pool, new_pool

User = get_user_model()


def manifest_of(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        files = {n: zf.read(n) for n in zf.namelist()}
    return json.loads(files["manifest.json"]), list(files), files


class DeskExportTests(TestCase):
    def setUp(self):
        self.group = AccessGroup.objects.create(name="Dept A")
        self.assistants = AccessGroup.objects.create(name="Helpers")
        self.pool = make_pool("PoolA", self.group, assistant=self.assistants)
        self.owner = User.objects.create_user(
            "secret_owner", email="owner@example.org", password="x"
        )
        self.building = Building.objects.create(code="15", description="Main", address="X")
        self.floor = Floor.objects.create(
            building=self.building, name="EG", scale_px_per_m=10.0
        )
        self.room = Room.objects.create(floor=self.floor, pool=self.pool, name="15/101")
        self.room.access_groups.set([self.group])
        self.floor.plan = {
            "shapes": [
                {"id": "s1", "type": "room", "points": [[0, 0], [1, 0], [1, 1]],
                 "room_id": self.room.pk},
            ]
        }
        self.floor.save()
        FloorTemplate.objects.create(
            floor=self.floor, data=b"\x89PNG-bytes", content_type="image/png"
        )
        self.feature = Feature.objects.create(
            name="Monitor", name_de="Monitor", name_en="Screen"
        )
        image = FeatureImage(feature=self.feature, position=0)
        image.image.save("f.png", ContentFile(png().read()), save=True)
        self.place = Place.objects.create(
            room=self.room, name="15/101 A", fixed_owner=self.owner
        )
        self.place.features.add(self.feature)
        start = timezone.now().replace(minute=0, second=0, microsecond=0)
        Reservation.objects.create(
            place=self.place, pool=self.pool, holder=self.owner, booked_by=self.owner,
            period=(start, start + datetime.timedelta(hours=1)),
            comment="private-comment",
        )
        DeskAdminSetting.load()

    def export(self):
        return manifest_of(build_archive("full"))

    def test_export_contains_structure(self):
        manifest, _, _ = self.export()
        desks = manifest["desks"]
        self.assertEqual(desks["admin_setting"]["place_name_pattern"], "letter")
        self.assertEqual([b["code"] for b in desks["buildings"]], ["15"])
        self.assertEqual(len(desks["floors"]), 1)
        self.assertEqual(len(desks["rooms"]), 1)
        self.assertEqual(len(desks["places"]), 1)
        floor = desks["floors"][0]
        self.assertEqual(floor["building"], "15")
        shape = floor["plan"]["shapes"][0]
        self.assertEqual(shape["room_name"], "15/101")
        self.assertNotIn("room_id", shape)
        room = desks["rooms"][0]
        self.assertEqual(room["pool"], self.pool.pool_id)
        self.assertEqual(
            room["access_groups"], [{"name": "Dept A", "kind": "plain"}]
        )
        place = desks["places"][0]
        self.assertEqual(place["room"], "15/101")
        self.assertEqual(place["features"], ["Monitor"])
        self.assertEqual(place["qr_token"], self.place.qr_token)
        feature = desks["features"][0]
        self.assertEqual(feature["name_en"], "Screen")
        self.assertEqual(len(feature["images"]), 1)
        settings_ = desks["settings"][0]
        self.assertEqual(settings_["pool"], self.pool.pool_id)
        self.assertTrue(settings_["enabled"])
        self.assertEqual(
            settings_["assistant_group"], {"name": "Helpers", "kind": "plain"}
        )

    def test_export_has_no_person_data(self):
        manifest, _, _ = self.export()
        text = json.dumps(manifest)
        for forbidden in ("secret_owner", "owner@example.org", "private-comment"):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("fixed_owner", text)

    def test_course_groups_are_dropped(self):
        from lti.services import create_link
        from lti.tests import make_platform

        link, _ = create_link(
            platform=make_platform(), context_id="c1", pool=self.pool, title="Course"
        )
        course = AccessGroup.objects.get(system_course=link)
        self.room.access_groups.add(course)
        manifest, _, _ = self.export()
        names = [k["name"] for k in manifest["desks"]["rooms"][0]["access_groups"]]
        self.assertEqual(names, ["Dept A"])

    def test_template_written_to_archive(self):
        manifest, names, files = self.export()
        path = manifest["desks"]["floors"][0]["template"]
        self.assertEqual(path, "desk/templates/0.png")
        self.assertIn(path, names)
        self.assertEqual(files[path], b"\x89PNG-bytes")

    def test_floor_without_template_has_null(self):
        FloorTemplate.objects.all().delete()
        manifest, _, _ = self.export()
        self.assertIsNone(manifest["desks"]["floors"][0]["template"])

    def test_pool_scope_has_no_desks(self):
        manifest, names, _ = manifest_of(build_archive("pool", self.pool))
        self.assertNotIn("desks", manifest)
        self.assertFalse([n for n in names if n.startswith("desk/")])


def rewrite_manifest(data, fn):
    """The archive ``data`` with its manifest passed through ``fn``."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            if name == "manifest.json":
                manifest = json.loads(src.read(name))
                fn(manifest)
                dst.writestr(name, json.dumps(manifest))
            else:
                dst.writestr(name, src.read(name))
    return out.getvalue()


def run_import(data, dry_run=False):
    return import_archive(io.BytesIO(data), dry_run=dry_run)


def wipe_desks():
    """Delete the desk structure and every plain access group."""
    Reservation.objects.all().delete()
    Place.objects.all().delete()
    Room.objects.all().delete()
    Floor.objects.all().delete()
    Building.objects.all().delete()
    Feature.objects.all().delete()
    DeskSettings.objects.all().delete()
    AccessGroup.objects.filter(
        system_all=False, system_admin=False,
        system_pool__isnull=True, system_course__isnull=True,
    ).delete()


class DeskImportBase(TestCase):
    def setUp(self):
        self.group = AccessGroup.objects.create(name="Dept A")
        self.helpers = AccessGroup.objects.create(name="Helpers")
        self.pool = make_pool("PoolA", self.group, assistant=self.helpers)
        self.building = Building.objects.create(code="15", description="Main")
        self.floor = Floor.objects.create(
            building=self.building, name="EG", name_de="EG", scale_px_per_m=10.0
        )
        self.room = Room.objects.create(
            floor=self.floor, pool=self.pool, name="15/101", name_de="15/101"
        )
        self.room.access_groups.set([self.group])
        self.floor.plan = {
            "shapes": [
                {"id": "s1", "type": "room", "points": [[0, 0], [1, 0], [1, 1]],
                 "room_id": self.room.pk},
                {"id": "s2", "type": "label", "points": [[2, 2]], "text": "Hall"},
            ]
        }
        self.floor.save()
        FloorTemplate.objects.create(
            floor=self.floor, data=png().read(), content_type="image/png"
        )
        # As the app writes it: the bare column holds the default language.
        with translation.override("de"):
            self.feature = Feature.objects.create(
                name="Monitor", name_de="Monitor", name_en="Screen"
            )
        image = FeatureImage(feature=self.feature, position=0)
        image.image.save("f.png", ContentFile(png().read()), save=True)
        self.place = Place.objects.create(
            room=self.room, name="15/101 A", name_de="15/101 A"
        )
        self.place.features.add(self.feature)
        self.place.access_groups.set([self.group])
        DeskAdminSetting.load()

    def export(self):
        return build_archive("full")


class DeskImportTests(DeskImportBase):
    def test_round_trip_into_empty_db(self):
        data = self.export()
        token = self.place.qr_token
        wipe_desks()
        summary = run_import(data)
        self.assertEqual(Building.objects.count(), 1)
        self.assertEqual(Floor.objects.count(), 1)
        self.assertEqual(Room.objects.count(), 1)
        self.assertEqual(Place.objects.count(), 1)
        self.assertEqual(Feature.objects.count(), 1)
        self.assertEqual(FeatureImage.objects.count(), 1)
        self.assertEqual(FloorTemplate.objects.count(), 1)
        for key in ("buildings", "floors", "rooms", "places", "features", "desk_settings"):
            self.assertEqual(summary["created"][key], 1, key)
        room = Room.objects.get()
        floor = Floor.objects.get()
        shapes = {s["id"]: s for s in floor.plan["shapes"]}
        self.assertEqual(shapes["s1"]["room_id"], room.pk)
        self.assertNotIn("room_name", shapes["s1"])
        self.assertNotIn("room_id", shapes["s2"])
        self.assertEqual(floor.building.code, "15")
        place = Place.objects.get()
        self.assertEqual(place.qr_token, token)
        self.assertEqual(place.pool, self.pool)
        self.assertEqual([f.name_de for f in place.features.all()], ["Monitor"])
        self.assertEqual([g.name for g in place.access_groups.all()], ["Dept A"])
        self.assertEqual([g.name for g in room.access_groups.all()], ["Dept A"])
        self.assertEqual(Feature.objects.get().name_en, "Screen")
        settings_ = DeskSettings.objects.get(pool=self.pool)
        self.assertTrue(settings_.enabled)
        self.assertEqual(settings_.assistant_group.name, "Helpers")
        self.assertNotIn("desk_settings_disabled", summary)

    def test_reimport_is_idempotent(self):
        data = self.export()
        ids = (self.building.pk, self.floor.pk, self.room.pk, self.place.pk)
        token = self.place.qr_token
        summary = run_import(data)
        for key in ("buildings", "floors", "rooms", "places", "features", "desk_settings"):
            self.assertEqual(summary["updated"][key], 1, key)
            self.assertNotIn(key, summary["created"])
        self.assertNotIn("access_groups_created", summary)
        self.assertEqual(
            (Building.objects.get().pk, Floor.objects.get().pk,
             Room.objects.get().pk, Place.objects.get().pk),
            ids,
        )
        self.assertEqual(Place.objects.get().qr_token, token)
        self.assertEqual(FeatureImage.objects.count(), 1)
        self.assertEqual(FloorTemplate.objects.count(), 1)
        shape = Floor.objects.get().plan["shapes"][0]
        self.assertEqual(shape["room_id"], self.room.pk)

    def test_clashing_qr_token_not_applied(self):
        other = Place.objects.create(room=self.room, name="15/101 B", name_de="15/101 B")
        own = self.place.qr_token

        def clash(manifest):
            for row in manifest["desks"]["places"]:
                if row["name"] == "15/101 A":
                    row["qr_token"] = other.qr_token

        run_import(rewrite_manifest(self.export(), clash))
        self.place.refresh_from_db()
        self.assertEqual(self.place.qr_token, own)

    def test_new_place_with_clashing_token_keeps_default(self):
        data = self.export()
        token = self.place.qr_token
        self.place.qr_token = "moved"
        self.place.save()
        self.place.name = self.place.name_de = "15/101 Z"
        self.place.save()
        Place.objects.create(room=self.room, name="X", name_de="X", qr_token=token)
        run_import(data)
        created = Place.objects.get(name="15/101 A")
        self.assertNotEqual(created.qr_token, token)
        self.assertTrue(created.qr_token)

    def test_ambiguous_floor_without_building_aborts(self):
        Floor.objects.create(building=None, name="OG", name_de="OG")
        data = self.export()
        Floor.objects.create(building=None, name="og", name_de="og")
        with self.assertRaisesMessage(ImportError_, "mbiguous"):
            run_import(data)

    def test_ambiguous_place_aborts(self):
        data = self.export()
        Place.objects.create(room=self.room, name="15/101 a", name_de="15/101 a")
        with self.assertRaisesMessage(ImportError_, "mbiguous"):
            run_import(data)

    def test_settings_disabled_when_pool_lacks_own_group(self):
        pool = make_pool("PoolC", roles.all_users_group())
        data = self.export()
        summary = run_import(data)
        self.assertFalse(DeskSettings.objects.get(pool=pool).enabled)
        self.assertEqual(summary["desk_settings_disabled"], [pool.pool_id])
        self.assertTrue(DeskSettings.objects.get(pool=self.pool).enabled)

    def test_settings_all_users_assistant_aborts(self):
        def bad(manifest):
            manifest["desks"]["settings"][0]["assistant_group"] = {
                "name": "Alle Angemeldeten", "kind": "all"
            }

        with self.assertRaises(ImportError_):
            run_import(rewrite_manifest(self.export(), bad))

    def test_assistant_pool_group_maps_to_target_pool_group(self):
        pool_b = new_pool("PoolB")
        lenders = roles.ensure_pool_lender_group(pool_b)
        settings_ = DeskSettings.for_pool(self.pool)
        settings_.assistant_group = lenders
        settings_.save()
        data = self.export()
        DeskSettings.objects.all().delete()
        AccessGroup.objects.filter(pk=lenders.pk).update(name="Renamed lenders")
        run_import(data)
        self.assertEqual(
            DeskSettings.objects.get(pool=self.pool).assistant_group_id, lenders.pk
        )

    def test_place_pool_differing_from_room_kept(self):
        other = make_pool("PoolB", self.group)
        moved = Place.objects.create(
            room=self.room, name="15/101 B", name_de="15/101 B",
            pool=other, pool_overridden=True,
        )
        unassigned = Place.objects.create(
            room=self.room, name="15/101 C", name_de="15/101 C",
        )
        # Not overridden, so ``Place.save`` would hand it the room's pool.
        Place.objects.filter(pk=unassigned.pk).update(pool=None)
        data = self.export()
        wipe_desks()
        run_import(data)
        moved = Place.objects.get(name="15/101 B")
        self.assertEqual(moved.pool, other)
        self.assertTrue(moved.pool_overridden)
        unassigned = Place.objects.get(name="15/101 C")
        self.assertIsNone(unassigned.pool)
        self.assertEqual(Place.objects.get(name="15/101 A").pool, self.pool)

    def test_inactive_room_reactivated_by_archive(self):
        data = self.export()
        Room.objects.filter(pk=self.room.pk).update(is_active=False)
        run_import(data)
        self.room.refresh_from_db()
        self.assertTrue(self.room.is_active)

    def test_trashed_pool_left_out(self):
        """A pool in the trash isn't exported, so nothing may refer to it:
        its desk settings are dropped, rooms/places assigned to it travel
        unassigned and its lender group is left out of group lists."""
        old = make_pool("Old", self.group)
        lenders = AccessGroup.objects.get(system_pool=old)
        room = Room.objects.create(floor=self.floor, pool=old, name="15/102", name_de="15/102")
        room.access_groups.set([self.group, lenders])
        Place.objects.create(room=room, pool=old, name="15/102 A", name_de="15/102 A")
        old.soft_delete()
        data = self.export()
        manifest, _, _ = manifest_of(data)
        self.assertNotIn(old.pool_id, json.dumps(manifest["desks"]))
        summary = run_import(data, dry_run=True)
        self.assertTrue(summary["dry_run"])
        run_import(data)
        room.refresh_from_db()
        self.assertIsNone(room.pool)
        self.assertEqual([g.name for g in room.access_groups.all()], ["Dept A"])

    def test_dry_run_writes_nothing(self):
        data = self.export()
        wipe_desks()
        summary = run_import(data, dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["created"]["rooms"], 1)
        self.assertFalse(Room.objects.exists())
        self.assertFalse(Place.objects.exists())
        self.assertFalse(FloorTemplate.objects.exists())

    def test_archive_without_desks_unchanged(self):
        def drop(manifest):
            del manifest["desks"]

        data = rewrite_manifest(self.export(), drop)
        Room.objects.filter(pk=self.room.pk).update(is_active=False)
        summary = run_import(data)
        self.room.refresh_from_db()
        self.assertFalse(self.room.is_active)
        for key in ("buildings", "floors", "rooms", "places", "features", "desk_settings"):
            self.assertNotIn(key, summary["created"])
            self.assertNotIn(key, summary["updated"])

    def test_unknown_plan_room_aborts(self):
        def bad(manifest):
            manifest["desks"]["floors"][0]["plan"]["shapes"][0]["room_name"] = "nope"

        with self.assertRaisesMessage(ImportError_, "nope"):
            run_import(rewrite_manifest(self.export(), bad))

    def test_invalid_template_is_skipped(self):
        FloorTemplate.objects.update(data=b"not-an-image", content_type="text/plain")
        data = self.export()
        wipe_desks()
        summary = run_import(data)
        self.assertEqual(Floor.objects.count(), 1)
        self.assertFalse(FloorTemplate.objects.exists())
        self.assertTrue(
            any("desk/templates/0.bin" in s for s in summary["skipped_media"])
        )

    def test_templates_counted_also_in_dry_run(self):
        data = self.export()
        wipe_desks()
        summary = run_import(data, dry_run=True)
        self.assertEqual(summary["created"]["floor_templates"], 1)
        summary = run_import(data)
        self.assertEqual(summary["created"]["floor_templates"], 1)
        summary = run_import(data, dry_run=True)
        self.assertEqual(summary["updated"]["floor_templates"], 1)
        self.assertNotIn("floor_templates", summary["created"])

    def test_skipped_template_not_counted(self):
        FloorTemplate.objects.update(data=b"not-an-image", content_type="text/plain")
        data = self.export()
        wipe_desks()
        for dry_run in (True, False):
            summary = run_import(data, dry_run=dry_run)
            self.assertNotIn("floor_templates", summary["created"])
            self.assertNotIn("floor_templates", summary["updated"])

    def test_plain_group_clashing_with_admin_group_aborts(self):
        data = self.export()
        wipe_desks()
        AccessGroup.objects.create(name="Dept A", is_admin=True)
        with self.assertRaises(ImportError_):
            run_import(data)
        self.assertFalse(Room.objects.exists())
        self.assertFalse(Place.objects.exists())
        self.assertFalse(Floor.objects.exists())
        self.assertFalse(AccessGroup.objects.filter(name="Helpers").exists())


class DeskImportValidationTests(DeskImportBase):
    """Import rows go through the same rules as the API."""

    def edit(self, fn):
        return rewrite_manifest(self.export(), fn)

    def test_place_name_clash_in_building_aborts(self):
        data = self.export()
        self.place.delete()
        other = Room.objects.create(floor=self.floor, name="15/102", name_de="15/102")
        with translation.override("de"):
            Place.objects.create(room=other, name="X", name_de="X", name_en="15/101 a")
        with self.assertRaisesMessage(ImportError_, "15/101 A"):
            run_import(data)

    def test_place_rename_via_translation_clash_aborts(self):
        other = Room.objects.create(floor=self.floor, name="15/102", name_de="15/102")
        Place.objects.create(room=other, name="Taken", name_de="Taken")

        def rename(manifest):
            manifest["desks"]["places"][0]["name_en"] = "taken"

        with self.assertRaisesMessage(ImportError_, "15/101 A"):
            run_import(self.edit(rename))

    def test_floor_name_clash_in_building_aborts(self):
        data = self.export()
        Floor.objects.rewrite(False).filter(pk=self.floor.pk).update(name="Old", name_de="Old")
        with translation.override("de"):
            Floor.objects.create(building=self.building, name="OG", name_de="OG", name_en="eg")
        with self.assertRaisesMessage(ImportError_, "EG"):
            run_import(data)

    def test_room_name_clash_on_floor_aborts(self):
        data = self.export()
        Room.objects.rewrite(False).filter(pk=self.room.pk).update(name="Old", name_de="Old")
        with translation.override("de"):
            Room.objects.create(floor=self.floor, name="R", name_de="R", name_en="15/101")
        with self.assertRaisesMessage(ImportError_, "15/101"):
            run_import(data)

    def test_feature_name_clash_aborts(self):
        data = self.export()
        Feature.objects.rewrite(False).filter(pk=self.feature.pk).update(
            name="Old", name_de="Old", name_en="Old"
        )
        with translation.override("de"):
            Feature.objects.create(name="Bildschirm", name_de="Bildschirm", name_en="monitor")
        with self.assertRaisesMessage(ImportError_, "Monitor"):
            run_import(data)

    def test_follower_places_take_room_pool_and_groups(self):
        data = self.export()
        group_b = AccessGroup.objects.create(name="Dept B")
        pool_b = make_pool("PoolB", group_b)
        Room.objects.filter(pk=self.room.pk).update(pool=pool_b)
        self.room.access_groups.set([group_b])
        follower = Place.objects.create(room=self.room, name="15/101 F", name_de="15/101 F")
        follower.access_groups.set([group_b])
        overridden = Place.objects.create(
            room=self.room, name="15/101 O", name_de="15/101 O",
            pool=pool_b, pool_overridden=True, groups_overridden=True,
        )
        overridden.access_groups.set([group_b])
        run_import(data)
        follower.refresh_from_db()
        overridden.refresh_from_db()
        self.assertEqual(follower.pool, self.pool)
        self.assertEqual([g.name for g in follower.access_groups.all()], ["Dept A"])
        self.assertEqual(overridden.pool, pool_b)
        self.assertEqual([g.name for g in overridden.access_groups.all()], ["Dept B"])

    def test_invalid_business_hours_aborts(self):
        def bad(manifest):
            manifest["desks"]["settings"][0]["business_hours"] = {"0": [5, 30]}

        with self.assertRaisesMessage(ImportError_, "poola"):
            run_import(self.edit(bad))

    def test_invalid_status_presets_aborts(self):
        def bad(manifest):
            manifest["desks"]["settings"][0]["status_presets"] = ["x" * 31]

        with self.assertRaisesMessage(ImportError_, "poola"):
            run_import(self.edit(bad))

    def test_status_presets_normalised(self):
        def dup(manifest):
            manifest["desks"]["settings"][0]["status_presets"] = [" Home ", "Home"]

        run_import(self.edit(dup))
        self.assertEqual(DeskSettings.objects.get(pool=self.pool).status_presets, ["Home"])

    def test_room_with_system_group_aborts(self):
        self.room.access_groups.add(roles.ensure_pool_lender_group(self.pool))
        with self.assertRaisesMessage(ImportError_, "15/101"):
            run_import(self.export())

    def test_place_with_admin_group_aborts(self):
        self.place.access_groups.add(roles.admin_group())
        self.place.groups_overridden = True
        self.place.save()
        with self.assertRaisesMessage(ImportError_, "15/101 A"):
            run_import(self.export())

    def test_invalid_plan_symbol_aborts(self):
        def bad(manifest):
            manifest["desks"]["places"][0]["plan_symbol"] = {"x": "a"}

        with self.assertRaisesMessage(ImportError_, "15/101 A"):
            run_import(self.edit(bad))

    def test_plan_symbol_extra_keys_dropped(self):
        def extra(manifest):
            manifest["desks"]["places"][0]["plan_symbol"] = {
                "x": 1, "y": 2, "rotation": 0, "evil": "x"
            }

        run_import(self.edit(extra))
        self.place.refresh_from_db()
        self.assertEqual(self.place.plan_symbol, {"x": 1, "y": 2, "rotation": 0})

    def test_unknown_room_kind_aborts(self):
        def bad(manifest):
            manifest["desks"]["rooms"][0]["kind"] = "kitchen"

        with self.assertRaisesMessage(ImportError_, "kitchen"):
            run_import(self.edit(bad))

    def test_unknown_place_kind_aborts(self):
        def bad(manifest):
            manifest["desks"]["places"][0]["kind"] = "sofa"

        with self.assertRaisesMessage(ImportError_, "sofa"):
            run_import(self.edit(bad))


class DeskExportQueryTests(DeskImportBase):
    def test_floor_query_does_not_join_template(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            self.export()
        joined = [
            q["sql"] for q in ctx.captured_queries
            if "floortemplate" in q["sql"].lower() and "join" in q["sql"].lower()
        ]
        self.assertEqual(joined, [])
