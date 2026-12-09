# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project
**Ausleihbar** — a university device lending system (catalog of products,
physical resources, lending rules, locations).

## Language convention
The codebase is written in **English**: all variables, models, database
tables, API endpoints and comments use English names. (User-facing UI text
may be localized later.) Keep this consistent in all new code.

## Tech stack
- **Database:** PostgreSQL 16
- **Backend:** Django 6 (Python 3.12) + Django REST Framework. Apps: `accounts`
  (custom `User`, roles via groups in `accounts.roles`, `AccessGroup`), `catalog` (products, resources,
  grouping), `lending` (the heart — booking engine: cart, bookings, lending
  desk, blocks, notifications, stats), `tenancy` (skeleton), `common` (shared
  base models, CSP reports). `AUTH_USER_MODEL = accounts.User`.
- **Shared library [basicbar](https://github.com/virtUOS/basicbar):**
  `@basicbar/ui` (frontend, pinned as a release-tarball URL in
  `frontend/package.json`) and `basicbar-integrations` / `basicbar-auth`
  (backend, tag-archive URLs in `backend/requirements.txt`). Upgrade steps are
  in basicbar's `CHANGELOG.md`. After bumping `@basicbar/ui`, run
  `docker compose exec frontend npm install`, delete
  `frontend/node_modules/.vite` and restart the frontend — otherwise Vite
  serves a stale pre-bundle (white page on a new export, while `tsc` stays
  green). After a `requirements.txt` change, reinstall inside the backend
  container and restart it.
- **Frontend:** React 19 + Vite 8 + TypeScript 7 + Tailwind CSS v3
- **Auth:** OIDC via Keycloak (`mozilla-django-oidc`); local dev Keycloak runs
  in Compose. Django `ModelBackend` stays as a local fallback (admin superuser).
- **Runtime:** Docker Compose, run via **colima** (no Docker Desktop on this machine)

## Running the project
```bash
colima start                  # start the container VM (needed after a reboot)
docker compose up -d          # start db + backend + frontend
docker compose logs -f backend
docker compose down           # stop everything
```
Ports:
- Frontend: http://localhost:5173
- Backend / Django admin: **http://localhost:8001**/django-admin/ (host 8001 → container 8000)
- Keycloak (OIDC): http://localhost:8080 (admin/admin; realm `ausleihbar`, demo user `demo`/`demo`)
- PostgreSQL: localhost:5432

OIDC login flow: visit `http://localhost:8001/oidc/authenticate/`. The browser
reaches Keycloak at `localhost:8080`; the backend reaches it via
`host.docker.internal:8080` (keeps the issuer consistent). Check session with
`GET /api/whoami/`.

Back-channel logout: when a user signs out of the SSO, the IdP POSTs a signed
`logout_token` to `POST /oidc/backchannel-logout/` (`accounts.oidc`), which
verifies it and drops that user's local sessions. Enable it in the Keycloak
client's "Backchannel logout URL" (e.g. `http://host.docker.internal:8001/oidc/backchannel-logout/`).

> Host port 8000 is occupied by an unrelated local process, so the backend is
> mapped to host port **8001**. Do not change this without checking.

### Common backend commands (run inside the container)
```bash
docker compose exec backend python manage.py makemigrations
docker compose exec backend python manage.py migrate
docker compose exec backend python manage.py createsuperuser
docker compose exec backend python manage.py test
```

## Domain model
Catalog models live in `backend/catalog/models.py`; users in `backend/accounts/models.py`.
- **accounts.User** — custom user (`AbstractUser`); OIDC `subject`,
  `verified_at`, `claims` (login claim snapshot). Roles:
  admin = `is_staff`/`is_superuser` (user toggle — only staff/superusers may
  change it — or the OIDC `OIDC_ADMIN_GROUP` mapping) **or** manual member of
  an `is_admin` access group; lender = effective member of a group whose
  `lender_pools` contain the pool; borrower = any authenticated user
  (ADR-0002, ADR-0012). Every check goes through `accounts.roles`
  (`is_app_admin`, `managed_pool_ids`, `is_lender`, `pool_lender_ids`; cached
  per request). Admin role/pool management under `/api/manage/users/`
  (`?active=1` for active accounts; `managed_pools[].via` names the granting
  groups, `PUT …/pools/` toggles only the pools' system groups) and per pool
  via `GET|PUT /api/manage/pools/<id>/lenders/` (admin only; manual members of
  the pool's system group; edited in the pool form). An admin who is also a
  lender of some pools sees only those in the lending area (`/manage/*`) by
  default — a view filter on lending-area lists/counters, not a permission
  (`lending.scope`; detail, QR and walk-in pool actions stay unscoped). The
  switch "Meine Pools | Alle Pools" in `ManageTabs` (shown when
  `whoami.lending_scope_pool_ids` is set) sends `X-Pool-Scope: all` to widen
  it; lending-area pool pickers call `GET /api/manage/pools/?scope=lending`.
- **accounts.AccessGroup** — manual `members` + claim matching
  (`claim_key`/`claim_values`). Grants (1) pool eligibility via `pools`
  (ADR-0007, ADR-0021, concept §3.4): a pool is open to all signed-in users
  (and visible to anonymous shop visitors) **iff** it has the system group
  "Alle Angemeldeten" (`system_all`); a pool without any group is reachable
  only by its lenders/admins; otherwise only members (plus the pool's
  lenders/admins) may see and book it — enforced via
  `accounts.eligibility.eligible_pool_ids` / `visible_products`. New pools get
  the group by default (`catalog.services.apply_default_access`: pool API
  without `access_group_ids`, ZIP/leihs import, demo data); personal LTI pools
  don't (`is_personal` only steers the default); course groups only add
  access; (2) lender
  rights via `lender_pools`; (3) admin rights via `is_admin` — manual members
  only, never claims (a group with a claim rule can't be admin; serializer,
  model and DB constraint). System groups (ADR-0012, #80): one "Verleiher
  ‹Pool›" per pool (`system_pool`, created/renamed with the pool, replaced the
  former `PoolMembership`) and "Administratoren" (`system_admin`); both are
  undeletable and only `members`/`description`/`pools` are editable. Also
  "Alle Angemeldeten" (`system_all`, ADR-0021): exactly one, created on demand
  (`roles.all_users_group()`); every signed-in user is an implicit member via
  `eligibility.user_group_ids`, nothing stored; undeletable, only
  `description`/`pools` editable, never grants roles; group lists show no
  member list (`implicit_members`). Groups API
  `/api/manage/access-groups/` (admin) plus `…/<id>/members/` (effective
  members with source manual / claim / system_admin). Self-lockout of the
  requesting admin is refused on every path (`roles.would_be_admin`). A
  pool's visibility groups are also chosen in the pool form
  (`access_group_ids`, write-only on the pool serializer, replaces the set).
  Lenders maintain the manual members of the *pure* access groups of their
  pools (#171): groups without `lender_pools`, `is_admin` or system flags that
  gate at least one managed pool (`roles.maintainable_group_ids`); claim
  members are display-only. Lending-desk page `/manage/access-groups`
  (`ManageAccessGroupsPage`) via `GET /api/manage/access-groups/maintainable/`,
  `POST …/<id>/members/` and `DELETE …/<id>/members/<user_id>/`
  (`IsLenderOrAdmin`; 404 for non-maintainable groups).
- **accounts.Strike / StrikeSetting** — strikes (concept §7.3): lenders issue
  with a reason (via a booking they manage), admins delete; pool-wide, expire
  after `strike_expiry_days`. Reaching a configurable `thresholds` step suspends
  the account (`User.blocked_until` / `blocked_permanently`, `is_blocked()`);
  blocked users can't add to cart or submit. Logic in `accounts.strikes`;
  endpoints `/api/manage/strikes/`, `…/users/<id>/unblock/`, `…/strike-setting/`.
  Issued via `StrikeDialog` (#139/#140): reason + optional personal `note`
  (mail only; lenders/admins see it, never `GET /api/strikes/mine/`; cleared
  on anonymization) with a live preview `POST /api/manage/strikes/preview/`
  (same permissions, saves nothing, `will_send`). Preview and mail share
  `strikes.strike_mail` (block projection `projected_block`, next step).
  Blocked borrowers (#141) get 403 `{detail, code: "account_blocked"}`
  (localized), whoami `blocked_until` / `blocked_permanently` /
  `active_strikes`, and see `BlockedNotice` + disabled booking buttons.
- **ProductType** — pure attribute template: a JSON `attribute_schema`
  (dynamic attributes with type + default + `visible` / `required` flags).
  No shop navigation since #78 (ADR-0011). Each entry has a `scope` (#106):
  `"product"` (default) is filled in on the product; `"device"` on each
  `Resource` — only short/long text, date, time, number, url; never visible
  in the shop; keys may not equal a fixed `Resource` field (e.g.
  `serial_number`). Product-side code (product form/cleaning, shop, AI/PDF
  fill) uses `catalog.serializers.product_attributes(schema)`, device code
  `device_attributes(schema)`. Switching a key product → device seeds the
  devices' empty values from their product (same type only) and removes it
  from the products.
- **Product** — catalog entry; FK to `ProductType`; `title`, `LendingType`
  (hours/days), optional `min_duration` / `max_duration`, optional `return_info`
  (lender-only guidance shown in the return dialog, concept §6.3). See ADR-0001
  for why this is an FK and not model inheritance. `use_type` (#116, ADR-0013):
  `loan` (default) or `onsite` ("Nutzung vor Ort" — same booking logic, other
  wording); `requires_handout` (default true, only meaningful for on-site).
  **Self-service** = on-site without hand-out (`Product.is_self_service`,
  `BookingItem.is_self_service`, `lending.models.SELF_SERVICE_ITEM`): never
  handed out (desk, QR, walk-in), no overdue/no-show; borrowers may cancel only
  until it starts. Mails/ICS switch to "Nutzung vor Ort" wording when every item
  is on-site; mixed bookings label each position. `complementary_products`
  (#23) is a symmetric self-M2M of curated "complementary devices"
  ("Ergänzende Gegenstände"; linking A to B also links B to A), ordered per-product
  via `complementary_order`; managed in the Verleihtheke product form, shown
  on the product page with each complement's eligible pools.
  **Check-in** (ADR-0023): `checkin_required` (self-service, hourly only —
  serializer, `Product.clean` and the item snapshot enforce it) and
  `checkin_release_minutes` (default 30); `BookingItem.checkin_required` is a
  snapshot at creation (switching the product off clears it on not-yet-started
  items), `checked_in_at`, `released_at`; `Booking.submitted_at`. Logic in
  `lending.checkin`: opens 15 min before start, refused at/after period end,
  deadline = min(max(start, submitted, item `created_at`)+minutes, end); past it the state is
  `expired` (`is_expired`: no check-in, shown as released by bookings, QR page
  and door sign) until `release_unstarted_items` (cron, 5 min; nightly
  `expire_uncollected_bookings` as fallback) releases the item ("Nicht
  wahrgenommen": inactive, never handed out, payload `dropped` + `released`;
  all released → booking cancelled; mail, no strike). QR page
  `/r/<qr_id>`: `GET|POST /api/resources/by-qr/<qr_id>/checkin/` (item carries
  `can_check_in` / `checkin_error`); lender
  `POST /api/manage/bookings/<id>/check-in/`.
  `description` ("Product details") and `return_info` are sanitized rich HTML
  (`RichHtmlModelMixin`; migration 0057 converted the old plain text); shop and
  manage search match the tag-stripped text. Optional AI endpoint
  `POST /api/manage/products/suggest-categories/` suggests up to 3 existing
  categories (nothing persisted); triggered after "Fill from PDF" or by a button.
  Products are a shared catalog every lender may *read*; lenders may only
  *change* (fields, gallery, PDFs, delete) products with an item in a pool
  they manage or without any item (`catalog.product_access`, #312; 403
  otherwise, `can_edit` on the manage serializer); the items page lists only
  those. Admins are unrestricted.
- **Resource** — one physical device/room; FK to `Product` + `ResourcePool`;
  `Status` (available/blocked/defective/retired), human-readable pool-scoped
  `inventory_number`, `qr_code_id`. Marking defective (concept §3.6) runs
  `lending.services.mark_resource_defective`: upcoming bookings are rebooked to
  free units of the same product/pool, else the borrower is notified; the
  `review_defects` command nudges lenders about long-standing defects. Also
  carries `serial_number`, `storage_location`, procurement/warranty/value fields,
  plus `attributes` — values of its product type's device-scope properties
  (e.g. last maintenance), validated like product attributes (required on
  create and full edits). The device details page shows them and edits the
  device via a pencil (shared `components/ResourceForm.tsx`).
  The lending-desk page "Gegenstände" (`/manage/items`, #88) lists products
  that expand to their items; it replaced the Resources and Products tabs
  (old routes redirect). Summaries come from
  `GET /api/manage/inventory/by-product/`; the item list takes `product`,
  `attr` + `attr_before`/`attr_empty`, `ordering=attr:<key>` and returns
  `lent_until` (exclusive period end — show the last covered day) and
  `overdue` (same rule as the day overview).
  Optional `min_duration` / `max_duration` override the product's. Effective
  limits are resolved per bound: device → product → pool default → none, in
  the product's unit (#109, `lending.durations`; days count start-inclusive,
  hours by local wall-clock). They are enforced on cart/set adds (409);
  walk-in lending (#87) only warns — a period outside the limits never blocks
  and sets `Booking.duration_override`.
  System rebookings prefer units whose limits fit.
  Rich-text image uploads (`RichImageUploadView`) detect the real format, apply
  EXIF orientation and re-encode (metadata stripped) within size/pixel/frame
  limits; `cleanup_rich_images [--days N] [--dry-run]` removes unreferenced
  ones (weekly cron). The ZIP export/import carries them (SHA-256 de-dup).
  The `import_leihs` command (catalog) imports inventory from a leihs CSV export
  (models→Product, items→Resource); inventory-only, never reads personal columns
  (see `docs/leihs-import.md`).
- **ResourcePool** — physical location with `opening_hours`, lead time,
  `max_booking_months` (booking horizon, default 24), default min/max durations
  (`default_(min|max)_(days|hours)`, the last fallback of the duration chain;
  only active pools count), contact info, `is_active`.
- **Category** — the shop navigation (#78, ADR-0011, supersedes ADR-0010's):
  tree via `parent` (PROTECT; any depth, cycle-checked), `position` among
  siblings, `image`, `product_order`, translatable `name`/`description`; live
  names are unique per level. `Product.categories` is M2M (a product may sit in
  several). Shop: `GET /api/categories/<id>/` lists the whole subtree's
  products and `sets` (deduplicated; children carry `set_ids`/`set_count`,
  categories holding only sets are shown) with breadcrumbs
  (`catalog.navigation`); manage via
  `/api/manage/categories/` (flat pre-order list, sibling reorder, image).
- **Section** — M2M to top-level `Category` (`categories`, ordered via
  `category_order`) and `ProductSet` ("Sparte"; renamed from `Department`,
  ADR-0003). Hierarchy: Section → Category → Subcategory … → Product. Migrations
  `0051`–`0056` turn the ADR-0010 type navigation into categories (one per
  type in a section, reusing the type image files) and then drop it; they are,
  like the earlier `0048`–`0050` (#20), **irreversible** — back up the database (`pg_dump`) and the `media_data`
  volume first; a ZIP export is no rollback backup (`docs/INSTALL.md` §7.3).
  The ZIP export keys categories by their name path and still imports both
  older archive formats (`docs/data-transfer.md`).
- **ProductSet** — products often lent together (#93): `products` through
  `ProductSetItem` (quantity ≥ 1, position; quantity capped by the pool's
  non-retired units), required `resource_pool` (lenders may only choose
  pools they manage; legacy sets without one are unbookable), gallery
  `ProductSetImage` (cover = lowest position; `images/` actions via the
  shared `GalleryImagesMixin`, like products), sanitized rich `description`,
  `categories` M2M. Visibility follows pool eligibility everywhere. Booking:
  availability counts whole sets (units // quantity, min over items);
  `add_set_to_cart` reserves `quantity` distinct units per product, all or
  nothing. Set form picker data: `GET /api/manage/product-sets/pool-products/?pool=`.
- **lending.Block** — a blocked time range (Sperrtag), scoped system-wide or to
  a pool/product/resource; managed via `/api/manage/blocks/` (admins see all,
  lenders their pools; `?when=upcoming|past`, #136 — the manager shows
  upcoming ones, past on request; `start_date`/`end_date` are local days). **lending.HolidaySetting** — singleton region (country +
  subdivision); `refresh_holidays` loads public holidays as system-wide blocks
  across the longest booking horizon (concept §3.5; `manage/holiday-setting/` +
  `refresh_holidays` command).
- **lending.Booking / BookingItem** — a `Booking` with status `cart` is the
  shopping cart: adding a product allocates a free `Resource` and holds it via
  an active `BookingItem` until `expires_at`. The hold (renewed on every cart
  action) lasts `CartSetting.hold_minutes` (singleton, default 30, configurable
  via `manage/cart-setting/`). Availability treats expired carts as free; the
  `release_cart_holds` command cancels them as a periodic tidiness pass. The
  `expire_uncollected_bookings` command cancels never-collected reservations
  once their whole lending period has passed (frees the held slots; keeps
  history) — `lending.services.cancel_uncollected_bookings`; the same command
  then closes ended self-service items as used
  (`complete_self_service_items`: handed out/returned = period start/end).
  In a booking with used positions, never-collected desk items are only
  *dropped* (`BookingItem.is_dropped`: inactive, never handed out; shown as
  "Storniert", ignored by status rollup, day view and overdue). The desk day
  overview lists self-service bookings in its own `onsite` bucket
  ("Vor-Ort-Nutzungen heute"), never as pickups/returns. On submit, every
  reservation is single-pool (`resource_pool`); multi-pool carts are split
  (shared `checkout_id`), lenders act only on their pools' reservations, and
  confirmation mails are combined per order or held until
  `NotificationSetting.confirmation_send_time` and sent as partial confirmations
  (`lending.confirmations`, `send_confirmation_mails`).
  `duration_override` is set automatically on a walk-in booking made outside
  the duration limits (badge in the lending lists). Walk-in lending
  (`/manage/walk-in`, modes "hand out now" / "booking for later") enforces
  the pool's `require_booking_note` and lists products grouped by section ›
  category (`groups` on `GET /api/manage/walkin/products/`, built by
  `catalog.navigation.product_category_groups`). Borrower bookings carry
  `overdue` (`{returns, pickups, since}` or null, desk rule
  `services.overdue_items`); `GET /api/bookings/overdue/` lists them
  unpaginated for the start page card and the "Überfällig" section (#133).
- **LTI course pools** (`backend/lti`, ADR-0020; plus `basicbar-lti`) — an LMS
  course links to a lecturer's pool (`lti.LtiCourseLink`: platform, context,
  pool, `is_active`); each link owns a system access group
  (`AccessGroup.system_course`; undeletable, only `description` editable, never
  admin/lender/claim). Launch `POST /lti/launch/` (`/lti/login/`, `/lti/jwks/`,
  `/lti/course/`, `/lti/continue/<token>/`): instructors link courses / create a
  personal pool (only if `LtiSetting.instructors_create_pools`, default off) —
  the course page only while the course has no active link, else straight to
  the pool (whoami `lti_course` → "Kurs-Verknüpfung bearbeiten" on the pool
  page); learners join the group of each active link, unlinked courses get no
  account. A framed launch's button POSTs the hand-off into a new tab and
  signs in directly when `Origin` is this site (`lti_continue`), otherwise it
  asks "Weiter als ‹Name›".
  **Course groups never open or close a pool** — they only add access
  (`eligibility.eligible_pool_ids`, desksharing ignores them too); personal
  pools (`ResourcePool.is_personal`) don't get "Alle Angemeldeten" by default
  (an admin may add it, ADR-0021); pools an admin reaches only through the
  admin role (not open to everyone: personal or group-restricted) are
  flagged `admin_only` on `GET /api/pools/` (`eligibility.admin_only_pool_ids`)
  and shown in a separate "Nicht öffentliche Pools" list on the start page,
  outside the pool switcher; `owner` = display/edit
  rights — the owner edits `OWNER_EDITABLE_FIELDS` only (`can_edit_settings`). LMS claims never match
  claim rules (`idp_claims` empty for `lti:` subjects). Launch state/hand-off
  tokens live in the shared `DatabaseCache` (`django_cache`; `lti_purge_cache`
  cron); `SESSION_COOKIE_SAMESITE` env (`None` only for framed launches). UI:
  `/admin/lms` (admin group "Verbindungen" with `/admin/displays`), `/manage/pools` (+ `/<id>/courses`, `/<id>/settings`). Ops: `docs/INSTALL.md` §6.3.
- **Desksharing** (`backend/desksharing`, frontend `frontend/src/desks/`;
  ADR-0014, staff-council summary `docs/desksharing-personalrat.md`) — second
  area next to lending, own app; lending behaviour stays untouched.
  The overview (`/desks`) also holds what "Jetzt frei" offered (search, filters,
  quick booking from now); `/desks/free` redirects there, keeping `?room=`.
  A department = `ResourcePool` with `DeskSettings` (`enabled` only with ≥1
  access group; business hours within 06–20, per-kind grace/scarcity,
  `retention_days` default 90; app admins switch it on at `/desks/setup`,
  `whoami.desk_setup_pools` — also before the first department). Department admins = pool lenders; per-pool
  assistants group (book for others, mark absent; an ordinary group or another active pool's lender group via `?purpose=assistants` on `manage/access-groups/`). Hierarchy `Building` →
  `Floor` → `Room` → `Place` (ADR-0017): floors are campus-wide (building +
  name, unique per building ignoring case; one redrawn plan JSON, scan
  template in `FloorTemplate`); `Room.pool` is the room's default department,
  `Place.pool` the place's effective department (stored, handed down by
  `desksharing.assignment`; `pool_overridden` = place deliberately differs;
  null = unassigned, not bookable/visible). Every query and rights check uses
  `Place.pool`; `Reservation.pool` / `Series.pool` record the department a
  booking was made in (stats, retention, lost rights, admin actions, quota) —
  reassigning a place lets existing bookings run. App admins create
  floors/rooms, edit plan shapes/scale/template and assign
  (`/api/desks/manage/rooms/batch/`, `places/batch/`, `assign/`,
  `places/name-suggestions/`, `admin-setting/` place-name pattern
  "letter" `15/201 A` | "number" `15/201-1`); department admins edit their
  rooms/places, add places to their rooms and move their places' plan
  symbols (`PUT …/floors/<id>/plan/` `symbols`). Admin UI = the "Plätze"
  workspace (`frontend/src/desks/admin/`: building/floor bar, "+ Einstellung",
  rooms (collapsed by default) / places with department badges, batch add
  with preview, "Pool zuordnen" / "Zuordnung aufheben" — groups add-only,
  pool-wide incl. lending); German UI calls the department "Pool". Name
  pattern (app admins) and equipment sit in the "Einstellungen" tab. Place (desk |
  meeting room, `is_special`, fixed owner — never both, DB constraint —
  `qr_token`, optional access groups, `Feature`s; place names unique per
  building). Place access groups decide who may book it — also non-members
  ("guests", ADR-0018: `rights.guest_place_ids` / `visible_pool_ids`); guests
  see only those places, no room neighbours, and assistants don't book for
  them. "Alle Angemeldeten" on a *pool* opens lending only, never desks (no
  department membership, doesn't count for enabling desksharing, never an
  assistant group); rooms/places open to everyone only via their own groups
  (offered in the pickers, never preselected). Whoever reaches a place only
  through it sees occupancy without person data (`rights.sees_people`,
  `people_visible` in place payloads: no names, comments, fixed owners) and
  gets 403 `no_people_access` on swap/release requests. Rooms carry default groups (`Room.access_groups`, ADR-0019) that
  their places of the same department follow unless `groups_overridden`
  (`desksharing.place_groups`; bulk `POST /api/desks/manage/place-groups/`;
  read-only in the Django admin). Group pickers use
  `components/AccessGroupPicker` (assigned list + searchable "add" dropdown). `Feature` is campus-wide (description, picture gallery;
  department admins add names, app admins edit/delete, 409 in use).
  `Floor.building` → `Building` (ADR-0015): campus-wide, short `code`
  ("15", "AX"; unique ignoring case) + `description` + `address`; department
  admins read/add, app admins change/delete (`/api/desks/manage/buildings/`,
  409 while floors use it). Payloads keep `building` = code string
  (`Floor.building_code`, null-safe; select_related `…floor__building`).
  Member pages pick building (searchable `BuildingSelect`) + floor pills via
  `LocationPicker` / `GET /api/desks/floors/?pool=`; the floor is remembered
  per pool in localStorage (`desks/location.ts`), fallback `last_floor_id`.
  `Reservation` (full-hour grid, DB exclusion constraint against double
  booking, `group` for bulk, `Series` up to the end of the open booking
  window — extendable once the window has moved on, reminders wait until
  extension is possible, can request taken occurrences),
  **booking window** (ADR-0016): per-department cycles (`cycle_months`,
  aligned to 1 Jan), `transition_weeks`, open window and an advance quota
  beyond it (`advance_months`/`advance_days`/`advance_places`, per holder,
  checked in the booking engine on every path; warnings instead of refusals
  when booking for others; moves, swaps and system rebookings exempt);
  multi-day booking `POST /api/desks/reservations/days/` (`on_taken`
  fail|request); release requests carry wanted hours and auto-book on
  acceptance (whole reservation of that day handed over),
  check-in (button/QR; QR on a free place books spontaneously: desks until the
  next taken/closed hour or business end, meeting rooms one hour), `Absence`
  (no reason or kind stored; own absences under "Meine Buchungen", others via
  `/desks/manage/absences`; deleting one keeps others' bookings on the owner's
  fixed desk and reports them as `kept_bookings`), `SwapRequest` /
  `ReleaseRequest`, `DeskProfile.hide_name` (opt-out),
  `NotificationPreference`, `FavoritePlace` (personal favourites; heart
  toggle, "Favoriten" filter chip next to the equipment chips, listed on the
  shop's `/favorites` page; favourites of places the person may no longer
  book are dropped when read — `desksharing.favorites`). Desks use the
  `LampDesk` icon; the area switcher lists "Arbeitsplätze" right after
  "Verleih".
  **Privacy rules** live only in `desksharing.privacy`: opt-out hides desk
  holder names (and desk comments) from everyone incl. admins/assistants;
  meeting rooms always show holder and comment; `Reservation.holder_hidden`
  snapshot; admins act on reservation ids. Retention (`anonymize_due`):
  holder/booker/comment cleared after `retention_days` (hidden desk holders
  and series right after the end), absences deleted after end + retention
  (shortest among the person's departments), ended requests' user links
  cleared then deleted; `owner_use` survives anonymization. Past overview days
  only for department admins.
  **Personal status:** voluntary one-line `PersonalStatus` (rules in `desksharing.personal_status`; `GET|PUT|DELETE /api/desks/status/`, `PUT …/status/own/`, admin `DELETE /api/desks/manage/status/<user_id>/`) shown wherever the name is (`privacy.holder_status`; opt-out → only the person) and on door signs; purged by `desks_tick` and on anonymization.
  **Release/stats:** `desks_tick` (cron, 5 min) releases or marks "potentially
  free" per scarcity; unchecked ended reservations count as no-show once.
  Statistics (`desksharing.stats`) only for department/app admins, never read
  the holder; standard places only as quota, special places individually.
  `desks_daily` (cron, daily at/after `DESKS_SUMMARY_HOUR`): daily summary
  mails, series reminders (28/7 days), retention, lost-right cancellations.
  Notifications via one service (`desksharing.notify`), mail only (push
  registers later via `register_channel`), per-event preferences. Public
  holidays/blocks reuse `lending.Block` (system/pool blocks also release desk
  reservations). Backend messages are static English strings translated in
  the frontend (`check-desk-details` in `check:i18n`). `seed_desks_demo` =
  dev only. Terminology: "Arbeitsplatz" / "Besprechungsraum" / "Buchung".
  **Door displays (spec 3, ADR-0022, `docs/door-displays.md`):** e-ink door
  signs per room. `Display` (room null until paired, `panel` 2.1 | 5.79,
  `secret_hash`, pairing code, `last_seen_at`, `ui_state`) and `DisplayEvent`
  (audit: action, room, place, time — no person; deleted after the
  department's retention in `privacy.anonymize_due`). The **server renders**
  1-bit frames (`door_view` state → `door_render` Pillow; `viewer=None`, so
  opt-out names stay hidden); the device (firmware `firmware/door-display/`,
  PlatformIO) only shows them. Device API, bearer secret, no session/CSRF
  (`displays`, `views_display`): `GET
  /api/displays/frame/` (an unknown secret registers a pending display and
  gets the pairing frame; ETag over the *stamp-free* frame → 304),
  `POST /api/displays/event/` (button → next frame; key sessions in
  `door_session`, 20 s select / 10 s confirm). Wake `X-Next-Wake` 300 s in
  business hours, up to 4 h outside. Door actions (`door_actions`) act as the
  display, never a person: check-in/out without holder check and **no mail**;
  anonymous meeting booking (`holder=None`, `Reservation.display`) ignores
  access groups; check-out releases with `ReleaseReason.DISPLAY`. Desks are
  only booked for a person via QR. Pairing by 8-char code (10 min), claimed
  by app admins; secret scoped to its room, revoke is immediate; unpaired
  frame requests have a per-IP throttle (12/min, `common.net.client_ip`)
  and a pending cap; events are rate-limited per display. Management page
  `/admin/displays` ("Türschilder" under "Verbindungen", `views_display_admin`;
  `/desks/manage/displays` redirects), room preview without hardware
  `GET /api/desks/manage/rooms/<id>/door-preview.png`.
  **Item signs (ADR-0023, amends 0022):** `Display.resource` (exactly one of
  room/resource; self-service items only; retired item → unpaired); states
  Frei / Reserviert / Verspätet / In Benutzung / Geschlossen / Außer Betrieb,
  no names, booking code shown; a pool without opening hours is open except its
  closed weekdays; a block on the item → Außer Betrieb; buttons only refresh.
  Management **only for app admins** (pairing, rename, revoke; API
  `/api/desks/manage/displays/` + `resources/` search); department admins keep
  the room preview.
  **Staff board (ADR-0024, `docs/door-displays.md` §4c):** `Display.kind`
  `door` | `board`; a kiosk browser opens `/board` (`frontend/src/board/`),
  keeps a self-made secret in localStorage and polls
  `GET /api/displays/board/` (JSON from `desksharing.board_view`, ETag/304;
  config `board_pools`/`board_groups`/`board_theme`, claimed by app admins
  like door signs). Name visibility via `privacy.board_member_ids` /
  `board_slot_text`; shows bookings, never presence.
  `board_content` `staff|items`: item boards (`desksharing.item_board_view`)
  list the self-service units of the board's active lending pools, states
  from `item_view`, today's slots with booking codes, no names or filtering.

## Documentation
- **Full product concept:** `docs/concept.md` — read it when working on
  features, business rules, or workflows.
- **Design decisions:** `docs/decisions/` (ADRs) — read the relevant ADR
  before changing an established design; add a new ADR for new decisions.
- **Privacy data register:** ADR-0025 (`docs/decisions/0025-privacy-data-register.md`)
  — entries per app in `data_register.py`, public `GET /api/data-register/`,
  admin confirmation via `catalog.DataRegisterAck`.
- **Data import/export:** `docs/data-transfer.md` — the admin ZIP round-trip
  (structure + inventory + media) implemented in `catalog/transfer.py`; the
  whole-system archive also carries pool visibility groups (by name, created
  empty) and the desksharing structure (`desksharing/transfer.py`).
- **Design context:** `PRODUCT.md` (strategy: users, personality,
  anti-references, a11y target) and `DESIGN.md` (visual contract: honey-gold
  accent on warm neutrals, component vocabulary, motion & a11y rules) — read
  both before styling UI; tokens live in `frontend/tailwind.config.js`.

## UI conventions
- **Terminology:** the lendable unit is "Gegenstand/Gegenstände" in all German
  UI and mail texts — never "Gerät" or "Ressource" (code keeps `resource`).
- **Reuse UI elements wherever possible and sensible.** Before building a new
  widget, check for an existing component and extend it (e.g. with optional
  props) instead of duplicating. Established building blocks include the
  booking calendars (`BookingCalendar` / `HourlyBookingCalendar`, both accept
  data-source props so they work for products, sets and the lending desk),
  `MonthCalendar`, `ReorderControls`, `SortToggle`, `ImageCropField`,
  `ProductImagesField` (gallery with drag & drop; `applyGalleryPlan`),
  `CategoryPicker`, `GroupedProductPicker`, `ProductCard` / `SetCard` and the
  `Status` helpers, plus `SegmentedControl` from `@basicbar/ui` (one-of-few
  switch with a sliding thumb, e.g. the kind filter in the overview's filter menu — not for
  multi-select filter chips). New shared widgets belong in
  `frontend/src/components/`.
- **No native browser dialogs** (`window.prompt/alert/confirm`, #140): use
  `useConfirm` (`ConfirmDialog`), `usePrompt` (`PromptDialog`), `useToast`
  (`success` / `error`; `warning` never auto-dismisses — for partial failures
  that must not be missed) or the inline `WarningNotice`. Menu tabs that lead
  into another area carry that area's icon (`TabItem.icon` / `areaHint`).
- **CSP (ADR-0009):** no inline `<script>`/`<style>` or `style="…"` markup in
  the SPA — put scripts/CSS in files (`frontend/public/` for static ones);
  React `style={{}}` is fine. Security headers live in
  `deploy/caddy/security-headers.caddy`; CSP reports are aggregated in
  `common.CspViolation` (admin, `POST /api/csp-report/`).

## Workflow expectations
- Code changes go on a feature branch and land via a pull request on GitHub
  (`origin` = `virtUOS/ausleihbar`; the `gitlab` remote is an old backup with
  unrelated history — never push or pull across it).
- **Release lines (since 1.0, as in abstimmbar):** `main` is the development
  line for the next major (2.0); features and refactors go there, specs
  first. `release/1.0` is the maintenance line of 1.0.x: bug fixes, security
  and dependency patches, doc corrections — fix there first (PR against
  `release/1.0`), then merge `release/1.0` into `main` ("merge up"); switch
  to cherry-picks only once `main` has diverged. Tags `v1.0.x` go on
  `release/1.0`, `v2.0.0` later on `main`; the release workflow publishes
  `X.Y.Z`, `vX.Y.Z` and `latest` for every `v*` tag (pre-releases like
  `v2.0.0-beta.1` without `latest`). The website (GitHub Pages) deploys from
  `release/*` pushes only, so it always describes the stable line; `main`
  and PRs build it (strict) without deploying.
- After a code change, run `/code-review` and verify the behavior in the
  running app (`/run`, or the browser preview of the dev frontend) before
  considering it done.
- A new backend env var (read in `backend/config/settings.py`) must be
  forwarded in **both** `docker-compose.yml` and `docker-compose.prod.yml`
  (explicit `environment:` blocks, no `env_file`) — otherwise it silently
  falls back to its default in production.
- When a change adds, removes or alters stored personal data (user fields,
  free texts, logs, emails), update the data register (`<app>/data_register.py`;
  the `common.data_register` guard test fails otherwise) — admins then confirm
  the change on `/admin`. The privacy page text itself stays hand-written
  (intro, rights, retention/erasure).
- New models should come with a migration, an admin registration in the
  owning app's `admin.py` and at least a basic test in its `tests.py`.
- Migrations run inside the container (see commands above), not on the host.
