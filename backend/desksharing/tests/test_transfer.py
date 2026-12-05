# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Desksharing structure in the admin ZIP export."""

import datetime
import io
import json
import zipfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from accounts.models import AccessGroup
from catalog.transfer import build_archive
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
from desksharing.tests.test_rights import make_pool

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
