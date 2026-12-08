# Importing & exporting the data set

Admins can export the catalog data set as a portable ZIP archive and import
such an archive back, from **Admin → Einstellungen →
Import / Export** (`/admin/data`). It is meant for backups, seeding a fresh
deployment, and moving structure/inventory between instances.

Unlike the one-way [leihs importer](leihs-import.md), this is a round-trip:
the same archive Ausleihbar writes is the one it reads.

## What is included

A ZIP with a natural-key `manifest.json` plus a `media/` folder holding the
referenced images and the welcome logo. Images embedded in rich text
(pool descriptions/directions, product details and return info, set
descriptions, CMS pages, welcome text) are part of the archive too; a single-pool export carries only
the rich images of the exported **pool's** description and directions and of
its products. Plain-text product details/return info and set descriptions
from an older archive are converted to HTML on import. Two scopes:

- **Whole system** — product types (attribute templates), categories (the
  tree, incl. image, position among siblings and the product order within the
  category), products (incl. lending type, use type `use_type` — `loan`/`onsite` — `requires_handout`, `overdue_reminders` — `auto`/`always`/`never` — and item check-in `checkin_required` / `checkin_release_minutes` (5–240; the flag only applies to self-service products lent by the hour; older archives without the keys keep the current values), attributes, images and categories), sections
  (with their top-level categories and sets, each in the section's order),
  sets, all pools and resources, plus the CMS pages and the shop/welcome
  settings. Trashed categories, and categories below a trashed one, are left
  out.
- **Single pool** — the pool, its resources, and just the structure those
  resources need (the referenced products, their product types, their
  categories **plus all ancestors** of those, and images). Sections, category
  positions and the product order within a category are **not** included,
  because they are system-wide; importing a pool archive never changes them
  for a category that already exists, and it only fills in that category's
  image if it has none yet (an existing image is kept). A category the pool
  import creates is placed after its existing siblings.

Relations are written as natural keys: a section lists its `categories` and
`category_order` by name (sections hold top-level categories only), a
product lists its `categories` as paths, a category's `product_order` lists
product titles.

### Categories in the manifest

A category's natural key is its **path**: the list of names from the root
down to the category, e.g. `["Kameras", "Video"]`. The names are the
default-language names (the bare `name` column, i.e. `name_de`), at most
255 characters each. Root names are unique among the live roots and sibling
names among the live children of a parent — the database enforces this
(migration 0055; 0054 renamed existing duplicates to "Name (2)", …), and the
import rejects an archive that breaks it.
Rows are written parents first, in tree order:

```json
"categories": [
  {"path": ["Kameras"], "image": "media/categories/kameras.png",
   "position": 0, "product_order": ["Sony Alpha 7 IV", "GoPro"],
   "name_de": "Kameras", "name_en": "Cameras",
   "description_de": "…", "description_en": "…"},
  {"path": ["Kameras", "Video"], "image": null, "position": 0,
   "product_order": [], "name_de": "Video", "name_en": "Video",
   "description_de": "", "description_en": ""}
],
"products": [{"title": "GoPro", "categories": [["Kameras"], ["Kameras", "Video"]], …}],
"sections": [{"title": "Aufnahmetechnik", "categories": ["Kameras"],
              "category_order": ["Kameras"], …}]
```

### Sets in the manifest

A set (#93) is keyed by its `name` and lists its products as `items` — each
product title with the number of units the set needs, in the set's order —
plus its pool (`pool_id`), its image gallery (`images`, like a product's),
its shop `categories` (name paths, like a product's) and its rich-text
description. `products` repeats the titles and `image` the cover for older
importers:

```json
"product_sets": [
  {"name": "Podcast-Set", "resource_pool": "digilab",
   "items": [{"product": "Rode NT", "quantity": 2},
             {"product": "Zoom H6", "quantity": 1}],
   "products": ["Rode NT", "Zoom H6"],
   "images": [{"position": 0, "file": "media/sets/podcast.png"},
              {"position": 1, "file": "media/sets/podcast-2.png"}],
   "image": "media/sets/podcast.png",
   "categories": [["Audio", "Podcast"]],
   "name_de": "Podcast-Set", "description_de": "<p>…</p>", …}
]
```

Importing a set replaces its items and categories (paths missing from the
target are skipped); gallery images are matched by position, so a re-import
doesn't duplicate them. An archive from before #93 has only `products`: each
product gets quantity 1, in the listed order. Titles that do not exist in the
target are skipped. An archive from before the set gallery carries a single
`image` — it becomes the set's cover (position 0).

The import does not enforce the quantity cap: a quantity above the units the
set's pool holds in the target (e.g. when its resources were not imported) is
stored as-is. Such a set can't be booked in full; the set form flags the
over-cap items and blocks saving until the quantities are reduced.

Product-type schemas are applied from the archive as-is: importing one never
seeds device values when a property's scope differs from the existing type (the
product-to-device value copy only happens when editing a type in the UI).

`position` and `product_order` are missing from pool archives. On import a
category is matched by its path (parent first, then the name among that
parent's children; a live row wins over a trashed one, which is restored);
its last path element becomes its default-language name. A category is
never moved: a category with the same name elsewhere in the tree is a
different one. A full archive replaces a product's categories by those listed
in its row; a pool archive only **adds** them (the product keeps its other
categories) and never changes an existing category's name or description. The import refuses (nothing is written) an archive with a malformed,
too long or duplicate path or a row whose parent row is missing; any other
malformed or conflicting data also aborts the import with an error instead of
writing half of it. A section entry that
names no top-level category is skipped.

Translatable text is carried in both languages (`*_de` / `*_en`).

Personal-pool owners (`ResourcePool.owner`) and LMS course links (with their
course groups and members) belong to a specific instance and its LMS
registrations; they are **not** part of the archive, so an imported pool never
arrives as a personal pool. A whole-system archive does carry the pools'
visibility groups and the desksharing structure — see
[Desksharing and access groups](#desksharing-and-access-groups).

## Desksharing and access groups

Only the **whole-system** archive carries these; the single-pool archive is
unchanged — it carries no groups at all (no `access_groups` on its pool rows),
so importing it never touches a pool's groups. The manifest keys are additive (`VERSION` stays `2`); an archive
without them imports exactly as before. The target must run **2.0** —
desksharing does not exist in 1.0.

**Access groups** are written by name (no members, no claim rules, no ids):

- Each pool lists the groups that gate it (`access_groups`). A group missing on
  the target is created **empty** (no members, no claim rule, not admin, no
  lender pools) and listed in the summary (`access_groups_created`) — add the
  members by hand afterwards.
- System groups map to the target's own ("Alle Angemeldeten", "Administratoren",
  "Verleiher ‹Pool›"). LTI course groups are never exported.
- Plain groups match by their exact name (case-sensitive): "Team" and "team"
  are different groups, so a differently cased name creates a new empty group.
- A name that the archive uses for a plain group but that matches an admin,
  lender, system or course group on the target aborts the whole import.
- A pool lender group reference ("Verleiher ‹Pool›") resolves to the target
  pool's own lender group; an unknown `pool_id` aborts the import.
- A department's assistants group travels by name too; an assistants group that
  is "Alle Angemeldeten" or a course group aborts the import.
- A pool the import **creates** gets exactly the archive's groups; an archive
  row without the key gets the default "Alle Angemeldeten", an empty list means
  no group. An **existing** pool only gains missing groups, never loses one;
  pools that still have additional groups on the target are listed
  (`pools_with_extra_groups`, by `pool_id`) so you can check them.
- An import **never opens an existing pool** to "Alle Angemeldeten": when the
  archive lists that group for a pool that exists on the target without it, the
  group is not added and the pool is listed (`pools_not_opened`, by `pool_id`)
  — open it by hand in the pool form if wanted.

**Desksharing structure** (buildings, floors, rooms, places, equipment
features, per-pool desk settings) is matched case-insensitively by name keys:
building `code`; floor = building + name; room = floor + name; place = room +
name; feature `name`. A key that matches more than one entry on either side
aborts the import ("ambiguous").

- Floor plans keep their shapes; room references in the plan are written by
  room name and mapped back to the target's rooms. The floor's scan template is
  re-encoded like an upload and stored in the database (not in media storage);
  one that fails re-processing is skipped and listed under `skipped_media`.
- Rooms and places carry their groups, equipment, department (pool), override
  flags and active state as in the archive (the sets are replaced).
  **Caution on a live system:** re-importing replaces the access groups of every
  room and place in the archive. Future desk bookings whose holders lose the
  right to book a place through that are cancelled (as when an admin changes
  the groups by hand) — use the dry run and check the groups first.
- A place's `qr_token` is kept when no other place holds it. Printed labels
  encode the shop URL (`SHOP_BASE_URL`) at print time, so **reprint the labels
  on the new server**. The archive's token is applied whenever no *other*
  place holds it — also to an existing place whose stored token differs, so
  labels already printed for that place stop working (a blank or clashing
  archive token never replaces a stored one).
- A department's desk settings keep `enabled` unless the pool has no access
  group other than "Alle Angemeldeten" or a course group (desksharing can't be
  enabled then): they arrive switched **off** and are listed (`desk_settings_disabled`, by `pool_id`).
- Pools in the trash are not exported, so nothing in the archive refers to
  them: their desk settings are left out, rooms and places assigned to them
  arrive without a department, and their lender group is dropped from group
  lists.
- A place that was moved to a different room on the source is matched by its
  new key, so it is created anew in the new room on re-import; the old one
  stays — deactivate it by hand.
- Translations (`*_de` / `*_en`) of features, floors, rooms and places travel
  along.

New count keys in the summary: `access_groups`, `buildings`, `floors`, `rooms`,
`places`, `features`, `desk_settings`, `floor_templates` (templates counted
also in a dry run; skipped ones are not counted).

**Never exported:** group members and claim rules, reservations, series,
absences, swap and release requests, fixed owners of places, desk profiles and
notification preferences, favourites, personal status, door signs and staff
boards (`Display`, `DisplayEvent`) — pair door signs and boards again on the
new server.

## Never included

- **Personal & operational data:** users, bookings, blocks (Sperrtage),
  strikes — none of it is exported.
- **The per-pool GitLab token.** It is an encrypted, instance-bound secret (see
  [INSTALL §4.7](INSTALL.md)); it would not decrypt elsewhere. After importing a
  pool that used the defect→GitLab integration, re-enter its token under
  **Defekte → GitLab verbinden**.

Treat export archives as sensitive anyway — they contain your full catalogue
and contact details. Store them like a database backup.

## Export

1. Open **Import / Export**.
2. **Export whole system** downloads `ausleihbar-export.zip`.
3. To export one pool, pick it from the dropdown and **Export pool** →
   `ausleihbar-pool-<pool_id>.zip`.

## Import (merge)

Import is a **merge / upsert**, never a wipe: existing rows are matched by their
natural key and updated, missing ones are created. Nothing in the target that
is absent from the archive is deleted.

Resources also carry their `attributes` (values of the product type's
device-scope properties, #106; a row without them yields none, keys not
device-scope in the product's type are dropped); a product's `attributes`
never carry device-scope keys.

Natural keys: pool `pool_id`, resource `inventory_number`, category path (see
above), and `name` / `title` / `slug` for the rest. (A resource's `qr_code_id` is taken from the archive
when it is free. IDs are applied row by row; a value still held by another unit at that moment is skipped (the unit keeps its ID). A blank or clashing value never replaces an existing unit's
stored ID — printed labels depend on it; a new unit without a usable ID gets
`QR-<inventory number>`, as in the inventory API.)

Steps:

1. **Choose file** — select an archive exported as above.
2. **Dry run (preview)** first: it runs the whole import in a transaction, rolls
   it back, and reports what *would* change (created / updated counts per
   entity). Nothing is saved, and no media files are written to storage.
3. Review the summary, then **Import** for real.

The whole import runs in one transaction — if anything fails, nothing is
written. Re-importing the same archive is idempotent (everything shows up as
"updated", never duplicated).

## Older archives

Archives from earlier versions are converted on import; the import summary
reports the conversion under `converted`, and the resulting categories are
counted as created/updated `categories` like any others.

**Before #20 (flat categories).** These archives contain a `categories` list
whose rows have a `title` (no `path`), and sections that list `categories`.
Each category becomes a **top-level** category with its translations,
description, image, position, products (`products`) and product order;
sections get their categories and category order directly. Product types are
not touched. Summary: `{"converted": {"categories": N}}`.

**ADR-0010 era (product types as navigation, #20 until #78).** These archives
have no `categories`; sections list `product_types` and
`product_type_order`, and types carry an image, a position and a product
order. They are converted with the rules of the upgrade migration (0052):

- every product type that sits in at least one of the archive's sections
  becomes a top-level category with the type's name and description (per
  language), image, position and product order; the archive's products of
  that type are added to it;
- each section gets the categories of its types, in the section's type
  order; types missing from that order follow in type position order.

Unlike the migration, an existing top-level category with the same name is
**updated** from the archive (import semantics: texts, image, product order)
— but, like the migration, it **keeps its position**; only a newly created
category takes the type's position. The
types' own image, position and product order are not applied (product types
are attribute templates now). A pool archive of that era has no sections, so
nothing is converted and its products get no categories. Summary:
`{"converted": {"product_types": N}}`.

## Notes & limits

- Export and import run **in memory**; very large media libraries may need a lot
  of RAM. (Streaming is a possible later improvement.)
- Media are de-duplicated by SHA-256, compared only with the file at the
  **same target name**: if that name already exists with identical content, the
  file is reused (not written again). So a re-import of the same archive into
  the same instance doesn't create new files. If the name is taken by
  *different* content, a renamed copy is stored and the rich-text HTML that
  references it is rewritten to the new name. (Identical content under another
  name is not detected.)
- The `media` count in the import summary is the number of files written (in a
  dry run: that would be written); reused files are not counted.
- Archive media names that are unsafe (absolute paths, `..` traversal, `.`,
  bare folder names such as `media/products`) are ignored, as are files that
  can't be written to storage.
- Rich-image references are resolved like the browser does (HTML entities,
  percent-escapes, `.`/`..` segments, doubled slashes), so e.g.
  `/media/./rich/a.png` and `/media/rich/%61.png` both count as `rich/a.png`
  (export, import rewrite and `cleanup_rich_images` share this logic).
- Uploaded rich images are re-encoded without EXIF/GPS/XMP/comments (the ICC
  colour profile is kept); an animated PNG (APNG) is stored as its first frame
  only, animated GIF/WebP keep all frames.
- Rich images in an imported archive (`media/rich/…`) go through the **same
  validation and re-encode** as an upload (the size is checked from the ZIP
  header *before* decompression) (`catalog/rich_images.py`
  `process_rich_image`: format allowlist, 5 MB / pixel / frame limits, metadata
  stripped), so a hand-edited archive can't smuggle in EXIF/GPS or oversized
  images. The re-encoded file is stored under the detected format's extension
  (e.g. PNG content named `x.jpg` becomes `rich/x.png`; `.jpeg` stays) and the
  HTML is rewritten accordingly. De-dup reuses an existing file that equals
  either the archive bytes or the re-encoded ones. A file that is no valid
  image is skipped — the import continues, its references are left as they
  are, and its name is listed under `skipped_media` in the summary (also in a
  dry run, which processes the images but writes nothing).
- Gallery and single images (products, sets, pools, sections, categories) get
  the same validation and re-encode on import as on upload (#119,
  `catalog/images.py` `process_bytes`: 15 MB, 64 MP, downscaled to a 4096 px
  long edge); an invalid one is skipped and listed under `skipped_media`, and
  an existing row keeps its current image. A raster logo is processed the
  same way; an SVG logo is stored as is (media is served with a sandboxing
  CSP).
- The feature is **admin-only** (`GET /api/manage/export/`,
  `POST /api/manage/import/`). The transfer logic lives in
  `backend/catalog/transfer.py`.
