# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Data migration 0076: the privacy draft's hand-written inventory is replaced
by a short intro. The seeded body is a fixture: the draft as produced by the
seeding migrations 0019 + 0028 + 0046 + 0074 (dumped from the dev database)."""
import importlib
from pathlib import Path

from django.apps import apps
from django.test import TestCase

from catalog.models import Page

migration = importlib.import_module("catalog.migrations.0076_privacy_data_register")
SEEDED = (Path(__file__).parent / "tests_privacy_register_fixture.html").read_text()


class PrivacyRegisterMigrationTests(TestCase):
    def setUp(self):
        Page.objects.filter(slug="privacy").delete()

    def _page(self, body=SEEDED, published=False):
        return Page.objects.create(
            slug="privacy", title="Datenschutz", body=body, body_de=body,
            is_published=published,
        )

    def _forward(self):
        migration.replace_inventory(apps, None)
        return Page.objects.get(slug="privacy")

    def test_replaces_inventory_on_seeded_draft(self):
        self._page()
        page = self._forward()
        for body in (page.body, page.body_de):
            self.assertIn("Übersicht unten auf dieser Seite", body)
            self.assertIn("<h2>Rechte der Betroffenen</h2>", body)
            self.assertIn("Aufbewahrungsfristen und Löschung inaktiver Konten", body)
            self.assertIn("Gelöschter Nutzer", body)
            self.assertNotIn("<h3>Benutzerkonto</h3>", body)
            self.assertNotIn("Türschilder an Gegenständen", body)
            self.assertNotIn("Zweck, Rechtsgrundlage, Aufbewahrung", body)

    def test_tolerates_whitespace_variants(self):
        body = SEEDED.replace("Rückgabe,\nAblauf", "Rückgabe, Ablauf").replace(
            "</h2>\n<h3>", "</h2><h3>"
        )
        self._page(body)
        self.assertNotIn("<h3>Benutzerkonto</h3>", self._forward().body_de)

    def test_idempotent(self):
        self._page()
        once = self._forward().body_de
        self.assertEqual(self._forward().body_de, once)

    def test_skips_published_page(self):
        self._page(published=True)
        self.assertEqual(self._forward().body_de, SEEDED)

    def test_skips_edited_page(self):
        edited = SEEDED.replace(
            "<h2>Welche personenbezogenen Daten werden gespeichert?</h2>",
            "<h2>Gespeicherte Daten</h2>",
        )
        self._page(edited)
        body = self._forward().body_de
        # The inventory is untouched (only the banner sentence changes).
        self.assertIn("<h3>Benutzerkonto</h3>", body)
        self.assertNotIn("Übersicht unten auf dieser Seite", body)

    def test_no_page_is_fine(self):
        migration.replace_inventory(apps, None)
        migration.restore_inventory(apps, None)

    def test_backward_restores(self):
        self._page()
        self._forward()
        migration.restore_inventory(apps, None)
        page = Page.objects.get(slug="privacy")
        self.assertEqual(page.body_de, SEEDED)
        self.assertEqual(page.body, SEEDED)

    def test_backward_skips_changed_replacement(self):
        self._page()
        page = self._forward()
        page.body_de = page.body_de.replace("Übersicht unten", "Übersicht dort")
        page.save()
        migration.restore_inventory(apps, None)
        self.assertIn("Übersicht dort", Page.objects.get(slug="privacy").body_de)

    def test_replaces_banner_sentence_keeps_bold_sentence(self):
        self._page()
        body = self._forward().body_de
        self.assertNotIn("Dieser Text listet", body)
        self.assertIn("wird aus dem System erzeugt; der übrige Text wird von Hand", body)
        self.assertIn("<strong>Entwurf – nicht veröffentlichen", body)

    def test_edited_banner_does_not_block_main_replacement(self):
        edited = SEEDED.replace("Dieser Text listet", "Unser Text listet")
        self._page(edited)
        body = self._forward().body_de
        self.assertIn("Unser Text listet", body)
        self.assertNotIn("<h3>Benutzerkonto</h3>", body)

    def test_edited_main_anchor_still_replaces_banner(self):
        edited = SEEDED.replace(
            "<h2>Welche personenbezogenen Daten werden gespeichert?</h2>",
            "<h2>Gespeicherte Daten</h2>",
        )
        self._page(edited)
        body = self._forward().body_de
        self.assertIn("Gespeicherte Daten", body)
        self.assertIn("Hand gepflegt", body)

    def test_backward_skips_published_page(self):
        self._page()
        self._forward()
        Page.objects.filter(slug="privacy").update(is_published=True)
        migration.restore_inventory(apps, None)
        self.assertIn("Übersicht unten auf dieser Seite", Page.objects.get(slug="privacy").body_de)
