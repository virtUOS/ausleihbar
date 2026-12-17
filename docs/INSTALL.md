# Installation & configuration guide

This guide covers running Ausleihbar locally and what to configure for a real
deployment. For a 60-second local start see the README; this document is the
full reference.

## 1. Architecture

Ausleihbar runs as four services (see `docker-compose.yml`):

| Service    | What it is                          | Dev port |
|------------|-------------------------------------|----------|
| `db`       | PostgreSQL 16                       | 5432     |
| `backend`  | Django 5 + DRF API + Django admin   | 8000     |
| `frontend` | React + Vite SPA                    | 5173     |
| `keycloak` | OIDC provider (local dev only)      | 8080     |

- Backend / Django admin: http://localhost:8000/django-admin/
- Frontend (shop): http://localhost:5173
- Keycloak admin: http://localhost:8080 (dev `admin`/`admin`)

> If host port 8000 is already taken on your machine, set `BACKEND_PORT` (and a
> matching `VITE_API_BASE_URL`) in `.env` to publish the backend elsewhere.

## 2. Prerequisites

- Docker + Docker Compose.
- On macOS without Docker Desktop: [colima](https://github.com/abiosoft/colima)
  (`colima start`, then `docker compose …`).

## 3. Quick start (development)

```bash
cp .env.example .env                 # 1. environment file
docker compose up --build            # 2. start db + backend + frontend + keycloak
docker compose exec backend python manage.py migrate          # 3. database schema
docker compose exec backend python manage.py createsuperuser  # 4. break-glass admin
# optional:
docker compose exec backend python manage.py seed_demo        #    demo catalog & data
docker compose exec backend python manage.py refresh_holidays #    load public holidays
```

The bundled Keycloak imports a realm `ausleihbar` with a demo user
(`demo`/`demo`); OIDC login works out of the box in dev. Migrations run inside
the container, never on the host.

## 4. Configuration reference

All configuration is via environment variables (read in
`backend/config/settings.py`; defaults target local dev). Set them in `.env`
(read by Docker Compose) or your deployment's secret store. **Never commit real
secrets** — `.env` is git-ignored; keep production secrets out of
`docker-compose.yml`.

### 4.1 PostgreSQL

| Variable            | Default      | Notes |
|---------------------|--------------|-------|
| `POSTGRES_DB`       | `ausleihbar` | |
| `POSTGRES_USER`     | `ausleihbar` | |
| `POSTGRES_PASSWORD` | `ausleihbar` | **Change for production.** |
| `POSTGRES_HOST`     | `db`         | Set when using an external DB. |
| `POSTGRES_PORT`     | `5432`       | |

### 4.2 Django core

| Variable               | Default (dev)                                   | Production |
|------------------------|-------------------------------------------------|------------|
| `DJANGO_SECRET_KEY`    | insecure placeholder                            | **Set a long random secret.** |
| `DJANGO_DEBUG`         | `1`                                             | **`0`** |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1,0.0.0.0,backend`           | Your real host name(s). |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173`   | The SPA's public origin(s). |
| `CSRF_TRUSTED_ORIGINS` | `http://localhost:5173,http://localhost:8000`   | The SPA + API public origins. |
| `CONTENT_DEFAULT_LANGUAGE` | `de`                                        | Canonical content language (`de` or `en`). See §4.4. |
| `LOG_LEVEL`            | `WARNING`                                       | Level of the app's own log messages on stderr (`DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`). See below. |

The SPA calls the API with the session cookie, so the API and SPA origins must
be listed in CORS/CSRF and credentials are allowed.

#### Logging (`LOG_LEVEL`)

The backend logs to stderr, so everything shows up in
`docker compose logs backend`. Unhandled exceptions (HTTP 500) are always
logged with their full traceback, independent of `LOG_LEVEL`. `LOG_LEVEL` sets the threshold for the app's own
loggers (default `WARNING`; `INFO` for more detail while troubleshooting).
Django's request warnings (4xx) are not written to the log. Recreate the
backend after changing it.

#### Content language (translatable catalog content)

Catalog content (product, product type, section, set, page and pool text) is
translatable into every language in `LANGUAGES` (German and English). The
**canonical language** set by `CONTENT_DEFAULT_LANGUAGE` is the one that is

- **required** when an editor creates content, and
- the **first fallback** the shop shows when another language has no value.

It is read once at start-up, so change it in `.env` and restart the backend
(`docker compose up -d backend`); an unsupported value stops the backend with a
clear error. The SPA learns the value from the backend (via `whoami`), so set it
in **one place** only. Default is German, matching the seeded data; an
institution publishing this software can set `CONTENT_DEFAULT_LANGUAGE=en` to
make English canonical instead.

##### Optional: machine-translation pre-fill

The editor can offer a one-click "Translate from <language>" button that
pre-fills an empty translation from the canonical value (an editable draft — it
never overwrites a human translation). It is **off by default** and uses a
pluggable, self-hostable provider.

To enable with the bundled [LibreTranslate](https://libretranslate.com)
(Apache-2.0) service:

```bash
# start the optional service (first run downloads the de/en model)
docker compose --profile translation up -d libretranslate
```

and set in `.env`:

```dotenv
CONTENT_TRANSLATION_PROVIDER=libretranslate
LIBRETRANSLATE_URL=http://libretranslate:5000   # or an external instance
# LIBRETRANSLATE_API_KEY=...                     # if your instance requires one
```

The backend proxies translation requests (`POST /api/manage/translate/`,
lender/admin only) so the URL and key stay server-side. With the provider unset
the button is hidden and the endpoint returns `503`.

| Variable                       | Default                     | Notes |
|--------------------------------|-----------------------------|-------|
| `CONTENT_TRANSLATION_PROVIDER` | `none`                      | `libretranslate` to enable. |
| `LIBRETRANSLATE_URL`           | `http://libretranslate:5000`| The (self-hosted) instance. |
| `LIBRETRANSLATE_API_KEY`       | empty                       | If the instance requires a key. |

#### Secret encryption at rest (`TOKEN_ENCRYPTION_KEY`)

Some optional features store a third-party secret per pool — currently the
**GitLab access token** used to open a defect ticket (see §4.7). These secrets
are **encrypted at rest** with [Fernet](https://cryptography.io/en/latest/fernet/)
(AES-128 + HMAC): the database column and any backup hold only ciphertext, and
the API never returns the value (write-only; it only reports whether one is
set).

The encryption key comes from `TOKEN_ENCRYPTION_KEY`. If you leave it unset, a
key is **derived from `DJANGO_SECRET_KEY`** so the feature works out of the box —
but then rotating `DJANGO_SECRET_KEY` makes the stored secrets undecryptable
(they degrade to "not set" and must be re-entered). For production, set a
**dedicated, stable key** and keep it in your backups alongside the database:

```bash
# generate a key
docker compose exec backend \
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```dotenv
TOKEN_ENCRYPTION_KEY=PASTE-THE-GENERATED-KEY-HERE
```

Read at start-up — change it in `.env` and recreate the backend
(`docker compose -f docker-compose.prod.yml up -d backend`). Rotating this key
invalidates already-stored tokens, so plan to re-enter them afterwards.

| Variable                | Default                       | Notes |
|-------------------------|-------------------------------|-------|
| `TOKEN_ENCRYPTION_KEY`  | derived from `DJANGO_SECRET_KEY` | A dedicated Fernet key for encrypting stored secrets at rest. |

#### Creation caps (`MAX_RESOURCES` / `MAX_PRODUCTS` / `MAX_USERS`)

Optional per-deployment ceilings on how many of each entity may be created.
**Leave a variable unset (or blank) for no limit** — the default. They are read
at start-up, so change them in `.env` and recreate the backend.

When a cap is reached, the next creation is refused with a clear message:

- `MAX_RESOURCES` / `MAX_PRODUCTS` — adding a resource/product via the API
  (admin/lender UI) returns a 400 explaining the cap.
- `MAX_USERS` — a *new* identity is turned away at first OIDC login; existing
  users keep logging in. Anonymized (deleted) accounts don't count toward the
  total, so removing one frees a slot.

Caps guard the interactive flows; **bulk operations are not capped** — the
data/leihs imports and the management shell can still exceed them (they are
trusted admin operations).

Current usage against these caps is shown on the lending desk's statistics page
(**Verleih → Auswertung → Statistik**, "Inventory & limits"): each metric shows
the count and, when a cap is set, the limit with a usage bar.

| Variable        | Default     | Notes |
|-----------------|-------------|-------|
| `MAX_RESOURCES` | unlimited   | Max physical resources (inventory units). |
| `MAX_PRODUCTS`  | unlimited   | Max catalogue products. |
| `MAX_USERS`     | unlimited   | Max (non-anonymized) user accounts. |

#### 4.7 Defect tickets in GitLab (per pool)

A pool can link a GitLab project so that marking one of its devices defective
opens an issue there. It is **opt-in and configured per pool** in the lending
area (Defects → **Connect GitLab**), not via environment variables — most pools
leave it off. Each pool stores the full project URL (server included) and an
access token (encrypted at rest, see above).

The token needs only **minimal rights**: a **Project Access Token** with the
lowest role that can create issues — **Reporter** — and **only the `api`
scope** (leave every other scope unchecked; `read_api` is not enough because
creating an issue is a write). Give it an expiry and renew it in time. Each
created issue links back to the device's page so it can be returned to service
after the repair.

#### Optional AI features

Some features can call out to an external large-language-model endpoint (e.g.
to suggest catalog attributes). This is **off by default** and only enabled by
configuring a provider — with no configuration the app behaves exactly as
before. The endpoint must be **OpenAI-compatible** (e.g. a self-hosted
[LiteLLM](https://www.litellm.ai) proxy):

```dotenv
AI_PROVIDER=litellm
AI_BASE_URL=https://litellm.example.org/v1
AI_API_KEY=...
AI_MODEL=qwen-3.5
AI_TIMEOUT=30
```

| Variable      | Default | Notes |
|---------------|---------|-------|
| `AI_PROVIDER` | `none`  | `litellm` to enable. |
| `AI_BASE_URL` | empty   | OpenAI-compatible base URL (e.g. `https://…/v1`). |
| `AI_API_KEY`  | empty   | API key/token for the endpoint. |
| `AI_MODEL`    | empty   | Model name to request, e.g. `qwen-3.5`. |
| `AI_TIMEOUT`  | `30`    | Request timeout in seconds. |
| `AI_MAX_TOKENS` | `2000` | Max reply length. Reasoning models need headroom for the answer after any hidden thinking. |
| `AI_DISABLE_THINKING` | `1` | Ask the backend to disable a reasoning model's hidden "thinking" (`chat_template_kwargs.enable_thinking=false`), so it doesn't spend the whole token budget reasoning and return an empty answer. Set `0` if your model/endpoint rejects the flag. |

When a feature that uses this is enabled, whatever text it sends (e.g. a
product's title/description) is transmitted to the configured endpoint — no
personal data about users is included. With product extraction from a PDF
manual enabled, the **extracted text of the uploaded manual** is also sent to
the configured endpoint (non-personal manual text; the PDF file itself is not
sent, and neither the file nor the extracted text is persisted). The category
suggestion in the product form sends the product's title, short description,
product details (as plain text), product type name and the list of category
names to the endpoint (catalog data only; nothing is persisted). Read at
start-up: change these in `.env` and recreate the backend
(`docker compose up -d`) for them to take effect.

#### Prometheus metrics (`METRICS_TOKEN`)

| Variable        | Default | Notes |
|-----------------|---------|-------|
| `METRICS_TOKEN` | empty   | Bearer token for the Prometheus scrape endpoint `/metrics`; unset = endpoint off (`404`). Generate with `openssl rand -hex 32`. Read at start-up — recreate the backend after changing it. See `docs/monitoring.md`. |

### 4.3 Frontend

| Variable            | Default                                                       | Notes |
|---------------------|----------------------------------------------------------------|-------|
| `VITE_API_BASE_URL` | same-origin (relative) in production; `http://localhost:8000` for `vite`/`vite build` outside docker compose | Baked into the SPA at build time, not read at container runtime — has no effect in `docker-compose.prod.yml`, whether pulling the released image or building it locally (its `Dockerfile` takes no build args). Only relevant when building the frontend yourself outside Docker. |
| `BACKEND_PORT`      | `8000`                                                          | Dev only: host port the backend is published on. |

### 4.4 Shop URL & email (notifications, QR codes)

| Variable              | Default                              | Notes |
|-----------------------|--------------------------------------|-------|
| `SHOP_BASE_URL`       | `http://localhost:5173`              | **Public URL of the shop.** Used in email links, the pickup-QR deeplink and the device-QR stickers. Set before printing QR stickers. |
| `EMAIL_BACKEND`       | console (prints to log)              | Production: `django.core.mail.backends.smtp.EmailBackend`. |
| `EMAIL_HOST`          | `localhost`                          | SMTP host. |
| `EMAIL_PORT`          | `25`                                 | |
| `EMAIL_HOST_USER`     | empty                                | |
| `EMAIL_HOST_PASSWORD` | empty                                | Keep in the secret store. |
| `EMAIL_USE_TLS`       | `0`                                  | `1` to enable TLS. |
| `DEFAULT_FROM_EMAIL`  | `Ausleihbar <noreply@ausleihbar.local>` | **Must be a sender your relay accepts.** |
| `DESKS_SUMMARY_HOUR`  | `7`                                  | Desksharing: local hour (Europe/Berlin) from which `desks_daily` sends the daily summary mails (once per person and day, only for people with reservations that day). Run `desks_daily` at or after this hour (§6, §7.2). Links in desk mails use `SHOP_BASE_URL`. |

### 4.5 Authentication (OIDC)

OIDC is the primary login (`mozilla-django-oidc`); Django's local password login
stays as a break-glass fallback for the `createsuperuser` account.

| Variable                          | Default (dev → Keycloak)            | Notes |
|-----------------------------------|-------------------------------------|-------|
| `OIDC_RP_CLIENT_ID`               | `ausleihbar-backend`                | Client ID registered at the IdP. |
| `OIDC_RP_CLIENT_SECRET`           | `ausleihbar-dev-secret`             | **Secret** — secret store in prod. |
| `OIDC_OP_AUTHORIZATION_ENDPOINT`  | local Keycloak auth URL             | Browser-facing (must be reachable by the user's browser). |
| `OIDC_OP_TOKEN_ENDPOINT`          | …/token                             | Back-channel (reachable by the backend). |
| `OIDC_OP_USER_ENDPOINT`           | …/userinfo                          | Back-channel. |
| `OIDC_OP_JWKS_ENDPOINT`           | …/certs                             | Back-channel. |
| `OIDC_OP_LOGOUT_ENDPOINT`         | …/logout                            | Browser-facing. |
| `OIDC_OP_ISSUER`                  | empty                               | **Shortcut:** set only this and leave the endpoints empty to auto-derive them from the provider's discovery document. |
| `OIDC_CLAIM_USERNAME`             | `preferred_username`                | Per-provider claim mapping. |
| `OIDC_CLAIM_EMAIL`                | `email`                             | |
| `OIDC_CLAIM_FIRST_NAME`           | `given_name`                        | |
| `OIDC_CLAIM_LAST_NAME`            | `family_name`                       | |
| `OIDC_GROUPS_CLAIM`               | `groups`                            | Claim carrying the user's groups/roles. |
| `OIDC_ADMIN_GROUP`                | `ausleihbar-admins`                 | Members of this IdP group get Django admin on login (empty = disabled; manage admins manually). |
| `OIDC_LOGIN_REDIRECT_URL`         | `http://localhost:5173/`            | Where the browser lands after login (the SPA). |
| `OIDC_LOGOUT_REDIRECT_URL`        | `http://localhost:5173/`            | After logout. |

> **Browser vs. back-channel split:** the authorization/logout endpoints are
> opened in the user's browser, while token/userinfo/JWKS are fetched by the
> backend. In the dev compose, the browser uses `localhost:8080` and the backend
> uses `host.docker.internal:8080` for the same Keycloak — keep that distinction
> when your browser and backend reach the IdP via different hostnames.

At the IdP, register the backend's redirect URI **`<API base>/oidc/callback/`**
(dev: `http://localhost:8000/oidc/callback/`) and a post-logout redirect to the
SPA. Verify the available claims (especially the groups claim) before go-live.

#### Keycloak: sending groups to Ausleihbar

Keycloak does **not** put group memberships into tokens by default. Without a
mapper, `OIDC_ADMIN_GROUP` and access groups with a claim rule on the groups
claim never match. Add a *Group Membership* mapper to the client:

1. Admin console → your realm → **Clients** → the Ausleihbar client →
   tab **Client scopes** → `<client-id>-dedicated`.
2. **Add mapper** → **By configuration** → **Group Membership**.
3. Settings:
   - **Name:** anything, e.g. `groups`
   - **Token Claim Name:** `groups` (must equal `OIDC_GROUPS_CLAIM`)
   - **Full group path:** off recommended (see below)
   - **Add to ID token**, **Add to access token**, **Add to userinfo:** on
4. Save.

Groups themselves are created under **Groups** and assigned to users there
(tab *Members*) or on the user (tab *Groups*). The bundled dev realm
(`keycloak/realm-export.json`) already contains this mapper.

**Using the claim in Ausleihbar** — in an access group (*Administration →
Zugriffsgruppen*), set the claim key to the *Token Claim Name* (`groups`) and
the claim values to the group names exactly as they appear in the token:

| Full group path | Group `Physik` below `Fakultät 4` | Claim value to enter |
|-----------------|-----------------------------------|----------------------|
| off             | `Physik`                          | `Physik`             |
| on              | `/Fakultät 4/Physik`              | `/Fakultät 4/Physik` |

Access-group claim values match exactly (case-sensitive); only
`OIDC_ADMIN_GROUP` also accepts the full path or the last path segment. With
*Full group path* off, equally named subgroups in different branches become
indistinguishable — turn it on if your group tree has such duplicates.

**Claims are a login snapshot:** they are stored on the user at sign-in.
After adding the mapper or changing someone's groups, the person has to sign
out and in again before the change takes effect. To check, open the user in
the app (*Administration → Benutzer*, section *Anmeldedaten (SSO)*): it lists
every key and value the identity provider sent at the last sign-in. The access
group's member list shows who matches (source "per Regel").

**Other fields** (e.g. status or organizational unit) work the same way: add a
*User Attribute* mapper per field (same place as above) with the attribute's
internal name from *Realm settings → User profile*, a *Token Claim Name* of
your choice, *Claim JSON Type* `String` and **Add to userinfo** on. That claim
name is the claim key of the access group.

Claim rules may grant pool access and lender rights, never app admin rights
(an access group with a claim rule cannot be an admin group). Make sure users
cannot edit the claim themselves — e.g. do not map a user attribute that the
account console lets them change (see also the note on upgrading to roles via
groups below).

### 4.6 Keycloak (dev only)

| Variable                  | Default | Notes |
|---------------------------|---------|-------|
| `KEYCLOAK_ADMIN`          | `admin` | Dev Keycloak bootstrap admin. |
| `KEYCLOAK_ADMIN_PASSWORD` | `admin` | Dev only. |

The bundled Keycloak runs in `start-dev` mode and imports
`keycloak/realm-export.json`. In production you typically point OIDC at the
university IdP instead and drop this service.

## 5. Post-install / first run

1. **Migrate** the database and create a **superuser** (steps 3–4 above).
2. **Sign in via OIDC** at least once so your account exists, then grant roles:
   admins via Django admin or the `OIDC_ADMIN_GROUP`; lenders via pool
   memberships under *Admin → People & access → Users*.
3. **Create a resource pool** (Admin → Catalog → Resource pools):
   address, opening hours, lead time, booking horizon.
4. **Build the catalog**: product types (with attribute schema) → products →
   resources (each gets an inventory number + QR id), plus product types/sections.
5. **Public holidays**: set the region under *Admin → Block days / holiday
   setting*, then run `refresh_holidays` (and schedule it — see §6).
6. **QR stickers**: once `SHOP_BASE_URL` is the final public URL, print device
   labels under *Lending desk → Inventory → QR labels*.

## 6. Scheduled jobs (cron)

> ⚠️ **Ausleihbar does not run these for you.** There is no built-in scheduler
> (no Celery/beat, no cron container in the compose stack). Each command only
> does something when it is invoked, so **an admin must register them on the
> host** — via cron (`crontab -e`), a systemd timer, or a Kubernetes CronJob —
> each calling `docker compose exec -T backend python manage.py <cmd>`.
> Ready-to-paste crontab lines are in **§7.2**.

**Schedule these on every install:** `release_cart_holds`,
`send_confirmation_mails`, `send_overdue_reminders`, `send_pickup_reminders`, `expire_uncollected_bookings`, `refresh_holidays`,
`purge_trash`, `clearsessions`. The remaining ones only matter once you use that feature.

| Command | Cadence | Purpose | If you don't schedule it |
|---|---|---|---|
| `release_cart_holds` | every 5–10 min | Free resources from expired carts (tidiness pass). | Availability already treats expired carts as free, but abandoned carts linger as open carts. |
| `send_confirmation_mails` | every 10 min | Send held (partial) confirmation mails of multi-pool orders at the configured send time. | Partial confirmations stay unsent until another pool of the order confirms. |
| `send_overdue_reminders` | daily | Email borrowers about missed pickups and overdue returns — two separate mails, counted per item (defaults: 1 pickup reminder, 3 return reminders, daily; count, interval and text under *Administration → Notifications*). After an item's last return reminder plus one interval, the pool's contact address is told once per item (items due together share one mail per booking and pool; switchable per pool). Products can opt out or in (*Overdue reminders*: automatic = day loans only, always, never). | No overdue reminders are ever sent. |
| `send_pickup_reminders` | hourly | Email borrowers the day before pickup (once per appointment of a confirmed booking, never before its confirmation mail), with the pool's address, opening hours, directions and contact. Sent only from the configured send time (default 09:00) on the day before, so no mail goes out at night; later runs still catch late confirmations. Switched off/on, timed and given an optional note under *Administration → Notifications*. | No pickup reminders are ever sent. |
| `expire_uncollected_bookings` | daily | Cancel never-collected reservations whose lending period has fully passed (`--dry-run` to preview). Also releases missed item check-ins first, as a fallback for `release_unstarted_items`. | No-show reservations keep blocking their slots until a lender cancels them by hand. |
| `refresh_holidays` | monthly | Keep public-holiday blocks current across the booking horizon. | Holiday blocks aren't extended into newly-reachable future dates. |
| `review_defects` | daily/weekly | Nudge lenders about long-standing defective units. | Lenders get no defect-review reminders. |
| `notify_missing_products` | hourly | For an upcoming pickup whose unit is overdue (not returned), rebook it to a free unit or warn the borrower ahead of time (`--dry-run` to preview). Only fires for products with a `missing_notice_lead` set. | Borrowers aren't warned in advance when a device won't be back in time; no automatic rebooking of overdue units. |
| `purge_trash` | daily | Hard-delete catalog objects (products, resources, pools, …) that have sat in the trash past the retention window (default 30 days; configurable via `GET/PUT /api/manage/trash-setting/`; `--dry-run` to preview). | Soft-deleted objects stay restorable in the trash indefinitely and are never permanently removed. |
| `clearsessions` | daily | Django's built-in command: delete expired login sessions from the database (a session row holds the ID token of the SSO login with name, e-mail and claims; sessions expire after 14 days without logout). | Expired session rows — including that personal data — stay in the database (and backups) indefinitely. |
| `cleanup_rich_images` | weekly | Delete uploaded rich-text images no longer referenced anywhere (incl. trashed rows and all language columns) and older than `--days` (default 7, protects fresh uploads; `--dry-run` to preview). | Orphaned rich-text images stay in media storage indefinitely. |
| `release_unstarted_items` | every 5 min | Item check-in (self-service hourly products with *check-in required*): release items whose borrower has not checked in by the deadline (start or submission time + the product's release minutes, at most the period end) as "Nicht wahrgenommen", cancel bookings whose items are all released and mail the borrower. No automatic strike. Only needed once a product requires check-in. | Items that require a check-in and missed it keep blocking their slots until the nightly `expire_uncollected_bookings` run releases them (door signs and the QR page already show them as not taken up after the deadline). |
| `desks_tick` | every 5 min | Desksharing: release reservations without check-in after the short grace while places of their kind are scarce, otherwise mark them "potentially free" after the normal grace (grace and scarcity per department and kind). Only needed when desksharing is enabled. | Unused desk and meeting room reservations are never released or marked potentially free. |
| `desks_daily` | daily, **at or after `DESKS_SUMMARY_HOUR`** (default 07:00) | Desksharing: sends the daily summary mails and the series extension reminders (28 and 7 days before the end; re-runs never duplicate them); retention — anonymize reservations and series (holder, booker, comment) once they ended the department's retention period ago (default 90 days; opted-out desk holders right after the end), delete absences and ended swap/release requests after the retention; cancel future reservations whose holders no longer have the right to book the place (e.g. group membership by claim changed; changes made in the app are applied immediately). Only needed when desksharing is enabled. | Personal data of past reservations and absences is kept indefinitely; reservations of people who lost access (via claim changes) stay until they pass. |
| `lti_purge_cache` | daily | LMS (LTI 1.3): delete expired rows (launch data with names/e-mail, hand-off tokens) from the database cache table `django_cache`. Only needed when LMS course pools are used (§6.3). | Expired launch data stays in the table (and backups) until the table is culled at 50 000 entries. |
| `anonymize_inactive_users` | weekly | Anonymize accounts past the retention window (GDPR). Off until enabled — see below. | No automatic anonymization (only relevant once retention is switched on). |

**Data retention (`anonymize_inactive_users`).** Accounts that have had no
activity for a configurable window (default **3 years**) and have no open
lending process are anonymized: all personal data is scrubbed and the record is
kept only as a neutral placeholder (“Gelöschter Nutzer”) so device/booking
history survives. **Administrators are never touched; inactive lenders are.**
The feature is **off by default** — an admin turns it on (and sets the window)
under **Admin → People & access → Data retention**. The command no-ops while
disabled; run it manually with `--dry-run` (and `--force` to ignore the switch)
to preview:

```bash
docker compose exec backend python manage.py anonymize_inactive_users --dry-run --force
```

Other commands: `seed_demo` (demo data), `import_holidays` (one country/year).

### 6.1 Other things an admin must switch on

Besides the cron jobs, a few capabilities are **inactive until someone turns
them on**. None of these happen automatically:

| Feature | State out of the box | How to activate |
|---|---|---|
| **Email sending (SMTP)** | Off — mails only print to the backend log | Set `EMAIL_BACKEND`/`EMAIL_HOST…` (§4.4). Until then, reservation, confirmation, overdue and cancellation notices reach no one. |
| **Back-channel logout** | Off | Enter the *Backchannel logout URL* `<API base>/oidc/backchannel-logout/` in the Keycloak client (§4.5); otherwise signing out of the SSO doesn't drop the local Ausleihbar session. |
| **Data retention (GDPR)** | Off | Enable it and set the window under *Admin → People & access → Data retention*, and schedule `anonymize_inactive_users` (§6). |
| **GitLab defect tickets** | Off | Opt-in **per pool** in the lending area (§4.7); leave blank to keep it off. |
| **Machine-translation pre-fill** | Off | Set `CONTENT_TRANSLATION_PROVIDER` (+ LibreTranslate URL/key) (§4.2). |
| **AI features** | Off | Set `AI_PROVIDER=litellm` (+ base URL/key/model) (§4.2). |
| **Desksharing** | Off per department | Switch it on per department (pool) in the desks settings (§6.2) and schedule `desks_tick` and `desks_daily` (§6). |
| **LMS course pools (LTI 1.3)** | Off until a platform is registered | Register the LMS under *Administration → Verbindungen → LMS-Plattformen* (§6.3) and schedule `lti_purge_cache` (§6). |
| **Prometheus metrics** | Off | Set `METRICS_TOKEN` and scrape `/metrics` — see `docs/monitoring.md`. |
| **Public holidays** | Off | Pick the region under *Admin → Block days / holiday setting*, then run and schedule `refresh_holidays` (§5, §6). |

Per-pool notification toggles (**defect** and **cancellation** emails) are *on*
by default, but only actually send once SMTP is configured **and** the pool has
a contact email address.

### 6.2 Desksharing

Desksharing (desks and meeting rooms, see `docs/desksharing-personalrat.md`
and ADR-0014) is a separate area next to lending and is **off until switched
on per department**:

1. As an app admin, open *Arbeitsplätze* in the area switcher (before the
   first department it leads straight to *Desksharing einrichten*,
   `/desks/setup`; later via *Einstellungen → Desksharing für einen weiteren
   Pool einschalten*), choose a pool and enable desksharing. It
   requires at least one access group on the pool (so there is never a
   university-wide name list); the department's lenders are its desksharing
   admins, app admins can do everything. Places, rooms, business hours,
   grace/scarcity rules and the retention period (default 90 days) are set
   there too.
2. Schedule `desks_tick` (every 5 min) and `desks_daily` (daily, at or after
   `DESKS_SUMMARY_HOUR`) — §6, example lines in §7.2. Without them unused
   reservations are never released, no summary or reminder mails are sent
   and personal data is never anonymized.
3. Mails need SMTP (§4.4); links in them use `SHOP_BASE_URL`.
4. Review the privacy page (it is hand-written) before going live.
5. Optional: battery-powered e-ink door signs for the rooms — see
   [`door-displays.md`](door-displays.md) (network, flashing, pairing).

`seed_desks_demo` creates demo data for **development only**; never run it on
a production instance.

### 6.3 LMS course pools (LTI 1.3)

Ausleihbar is an LTI 1.3 tool (no 1.1 fallback): a lecturer links an LMS
course to one of their pools, and everyone who opens the tool from that course
may see and book the pool (ADR-0020, `docs/concept.md` §3.10). Nothing happens
until an admin registers the LMS.

1. **Deploy the update.** The backend gained a dependency (`basicbar-lti`), so
   the image must be **rebuilt** — a plain `restart` or `pip install` in the
   running container is not enough (`docker compose up -d --build`, §7.3; for
   released images simply pull the new tag). The migrations run on start and
   also create the cache table `django_cache` (`lti/0002_cache_table`); it holds
   the OIDC state/nonce of a launch, so all gunicorn workers share it. No new
   table setup is needed by hand.
2. **Caddy.** The `Caddyfile` of this release routes `/lti/*` to the backend
   (login, launch and JWKS would otherwise fall through to the web app). After
   `git pull`, recreate Caddy (§7.3: `up -d --force-recreate caddy`).
3. **Register the tool in the LMS — with a registration link (recommended
   for Moodle).** Open **Administration → Verbindungen → LMS-Plattformen**
   (`/admin/lms`) and click **Registrierungs-Link erzeugen** (optionally with
   a note). The page shows the one-time link
   (`https://<host>/lti/register/?token=…`) **once**; it is valid for 7 days
   and usable once, and can be revoked in the list below it as long as it is
   open. The Moodle admin enters it under *Site administration → Plugins →
   External tool → Manage tools* as the tool URL ("Add LTI Advantage"), then
   **activates** the tool and sets its default launch container to **New
   window** (Moodle fixes it to "Embedded" on dynamic registration; see step
   4). Under the tool's *Privacy* settings, share the launcher's **name and
   e-mail** ("Always"). To offer the tool in *Add an activity or resource*,
   set *Tool configuration usage* to "Show in activity chooser and as a
   preconfigured tool"; since Moodle 4.3 each course must also switch it on
   under *More → LTI External tools* ("Show in activity chooser"). The platform entry (issuer, client ID, deployment ID, endpoints) is
   created automatically, so step 5 is not needed. This works for **new**
   course links only: registering again creates a new platform with a new
   client ID; courses already linked through an existing platform stay with
   the old one. Other LMS (Stud.IP, ILIAS, …) use the manual path below.

   Prerequisite: the tool URLs must be `https://`. Behind the production
   Caddy that holds: the backend trusts `X-Forwarded-Proto` and
   `X-Forwarded-Host` when `DJANGO_DEBUG` is off (`SECURE_PROXY_SSL_HEADER`,
   `USE_X_FORWARDED_HOST` in `settings.py`), and the `Caddyfile` sets no
   override for those headers (Caddy's `reverse_proxy` sends them by
   default). For **local development** without HTTPS the registration refuses
   `http://` URLs; set `LTI_REGISTRATION_ALLOW_HTTP=1` in `.env` (forwarded in
   `docker-compose.yml` only; development only — the system check
   `basicbar_lti.W001` warns when `DJANGO_DEBUG` is off). The endpoint
   `/lti/register/` is reachable only with a valid one-time link.

   **Manual registration** (any LMS). Open **Administration → Verbindungen →
   LMS-Plattformen** (`/admin/lms`); the page shows the three tool URLs with
   copy buttons (and the public key):

   | Purpose | URL |
   |---|---|
   | Initiate login URL | `https://<host>/lti/login/` |
   | Launch / redirect URI (tool URL) | `https://<host>/lti/launch/` |
   | Public keyset (JWKS) | `https://<host>/lti/jwks/` |
   | Dynamic Registration | `https://<host>/lti/register/` — only via a one-time link (see above), not to be entered by hand |

   In Moodle: *Site administration → Plugins → External tool → Manage tools →
   Configure a tool manually* with LTI version 1.3, public key type "Keyset
   URL" and the URLs above. Let the LMS pass the user's **name and e-mail**
   ("always"). Deep linking and grade services are not used.
4. **Open in a new window.** Set the tool's default launch container to
   **new window** (embedding is not recommended): the booking
   UI is not meant for an LMS iframe. A launch that does happen inside a frame
   shows a button "In Ausleihbar öffnen" that opens a new tab and signs in
   there directly through a one-time token (valid 120 seconds), so it works
   even when the browser blocks third-party cookies. Only if the request
   can't be verified as coming from Ausleihbar itself, or someone else is
   already signed in in that browser, the tab asks "Weiter als ‹Name›" first.
   Lecturers land on "Kurs verknüpfen" only while the course has no active
   link; afterwards they go straight to the pool, which links back to the
   course page ("Kurs-Verknüpfung bearbeiten").
5. **Enter the platform data.** After saving, the LMS shows issuer (platform
   ID), client ID and deployment ID plus its auth-login, auth-token and
   key-set URLs; enter them as a new platform on the same admin page. Several
   LMS instances get one platform each. Optionally tick "link by e-mail" to
   attach a launching person to an existing SSO account with the same e-mail
   (only if the LMS verifies e-mail addresses).
6. **Decide who may create pools.** The switch "Lehrende dürfen eigene Pools
   anlegen" on the same page is **off by default**: then an admin creates the
   pool and makes the lecturer its lender; the lecturer only links courses.
7. **`SESSION_COOKIE_SAMESITE`** (backend env var, default `Lax`, forwarded in
   both compose files): leave it at `Lax` when the LMS opens the tool in a new
   window — the normal case. Set it to `None` only if the LMS must show the
   tool inside an iframe *and* keep the session there; this makes the session
   and CSRF cookies `Secure` (HTTPS required) and widens cross-site cookie
   exposure, so avoid it where a new window is possible. Allowed values are
   `Lax`, `Strict` and `None` (any case); anything else stops the backend at
   startup.
8. Schedule `lti_purge_cache` daily (§6, §7.2), and review the hand-written
   privacy page: LTI account links, course titles, course group memberships
   and launch data in the cache table are new stored data.

## 7. Production deployment on Rocky Linux — step by step

This is a complete walk-through for a fresh **Rocky Linux 9** server, written so
you can follow it without prior Linux experience. Copy each command exactly.

**How it fits together (read once):** you install just one thing on the server —
**Docker**. Docker then downloads and runs all the moving parts as
*containers*: the database (**PostgreSQL**), the application (**Django**) and the
web server with HTTPS (**Caddy**). You do **not** install PostgreSQL or Caddy
yourself, and Caddy gets the HTTPS certificate automatically. Everything is
reached under one address, e.g. `https://ausleihbar.example.org`.

**Before you start you need:**

- A server running Rocky Linux 9 and a user that can run `sudo` (or the `root`
  user — then leave out the `sudo` in front of each command).
- A **domain name** (e.g. `ausleihbar.example.org`) you can create a DNS record
  for. HTTPS needs a real domain.
- The server's **public IP address**.

> Notation: lines starting with `sudo` are run in the server's terminal. In the
> `nano` text editor, save with **Ctrl+O** then **Enter**, and exit with
> **Ctrl+X**.

### Step 1 — Log in to the server

From your own computer:

```bash
ssh your-user@SERVER-IP        # e.g. ssh admin@203.0.113.10
```

### Step 2 — Update the system and install basic tools

```bash
sudo dnf -y update
sudo dnf -y install git nano dnf-plugins-core
```

### Step 3 — Install Docker

```bash
sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
sudo dnf -y install docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
sudo docker --version            # should print a version → Docker works
```

(Optional, so you can drop the `sudo` before `docker`: run
`sudo usermod -aG docker $USER`, then log out and back in. This guide keeps
`sudo` so it works either way.)

### Step 4 — Open the firewall for web traffic

Caddy needs port **80** (to obtain the certificate and redirect to HTTPS) and
**443** (HTTPS).

Rocky uses **firewalld**, but a minimal install may not have it. First install,
enable and start it (this is a no-op if it's already there):

```bash
sudo dnf -y install firewalld
sudo systemctl enable --now firewalld
```

Then open the two web ports and reload:

```bash
sudo firewall-cmd --permanent --add-service=http
sudo firewall-cmd --permanent --add-service=https
sudo firewall-cmd --reload
```

Confirm both services are now allowed:

```bash
sudo firewall-cmd --list-services      # should include 'http' and 'https'
```

> **Note:** Some servers (especially cloud VMs) don't run a host firewall at all
> and instead filter traffic with an external **security group / network
> firewall**. If `firewall-cmd` reports `FirewallD is not running` after the
> steps above — or you intentionally don't use firewalld — skip this step and
> make sure ports **80** and **443** are opened in your provider's firewall
> instead.

### Step 5 — Point your domain at the server (DNS)

At your DNS provider, create an **A record** for your domain pointing to the
server's public IP (and an **AAAA record** if you have IPv6). Then verify from
the server:

```bash
sudo dnf -y install bind-utils      # provides the 'dig' command
dig +short ausleihbar.example.org   # must print your server's IP
```

Do not continue until this returns the right IP — Let's Encrypt checks it.

### Step 6 — Download the application

```bash
sudo mkdir -p /opt && cd /opt
sudo git clone https://github.com/virtUOS/ausleihbar.git
cd ausleihbar
sudo git checkout release/1.0
```

(The repository is public — no SSH key or credentials needed.)

Production installations follow a **release line** (`release/1.0` for all
1.0.x versions); `main` carries development of the next major version and
is not meant for production. When a new major version appears, switch to
its line (`release/2.0`) deliberately, after reading its release notes.

### Step 7 — Create the configuration file

```bash
sudo cp .env.example .env
openssl rand -base64 48              # copy this output — it's your secret key
sudo nano .env
```

In `nano`, set at least the values below (replace every `...` and the example
domain; paste the secret key you just generated). Lines starting with `#` are
comments.

```dotenv
# Django
DJANGO_SECRET_KEY=PASTE-THE-GENERATED-SECRET-HERE
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=ausleihbar.example.org
# Optional: app log level on stderr (500 tracebacks are always logged).
# LOG_LEVEL=WARNING
CSRF_TRUSTED_ORIGINS=https://ausleihbar.example.org

# Pins the released image when pulling from GHCR instead of building from
# source (see Step 9): the release tag name; the images also exist without
# the leading "v". Leave unset to use `latest`.
# AUSLEIHBAR_VERSION=v1.0.0

# Public address of the site
SHOP_BASE_URL=https://ausleihbar.example.org

# VITE_API_BASE_URL is NOT needed here: it's baked into the SPA at build
# time only, and the production image/build never sets it, so the SPA
# always calls the API on its own origin (see §4.3) — correct behind Caddy.

# Canonical content language ("de" or "en"); leave at "de" for German-first.
CONTENT_DEFAULT_LANGUAGE=de

# Encrypts stored secrets at rest (e.g. the per-pool GitLab token). Optional but
# recommended: a dedicated, stable key kept in your backups. Generate one with
# `docker compose exec backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
# If omitted, a key is derived from DJANGO_SECRET_KEY (see §4.2).
# TOKEN_ENCRYPTION_KEY=PASTE-A-GENERATED-FERNET-KEY-HERE

# Optional creation caps; leave unset for unlimited (see §4.2).
# MAX_RESOURCES=
# MAX_PRODUCTS=
# MAX_USERS=

# Optional machine-translation pre-fill (issue #6). Leave provider unset to keep
# it off. To enable with an external LibreTranslate instance:
# CONTENT_TRANSLATION_PROVIDER=libretranslate
# LIBRETRANSLATE_URL=https://translate.example.org
# LIBRETRANSLATE_API_KEY=...
# After changing these, recreate the backend: docker compose -f docker-compose.prod.yml up -d backend

# Optional Prometheus scrape endpoint /metrics (see docs/monitoring.md);
# unset = off (404). Generate with: openssl rand -hex 32
# METRICS_TOKEN=

# Database — pick a long random password
POSTGRES_PASSWORD=change-this-to-a-strong-password

# Email (ask your mail admin for these; the From address must be allowed)
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.org
EMAIL_PORT=587
EMAIL_USE_TLS=1
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...
DEFAULT_FROM_EMAIL=Ausleihbar <ausleihbar@example.org>

# Login (OIDC) — your university identity provider. Either set OIDC_OP_ISSUER
# and let the app discover the rest, or set the individual endpoints (see §4.5).
# Register the redirect URI  https://ausleihbar.example.org/oidc/callback/  there.
OIDC_RP_CLIENT_ID=...
OIDC_RP_CLIENT_SECRET=...
OIDC_OP_ISSUER=https://idp.example.org/realms/your-realm
OIDC_ADMIN_GROUP=ausleihbar-admins

# Web server (Caddy, Step 8): the hostname(s) it serves and gets certificates
# for — several comma-separated, e.g. "ausleihbar.example.org, ausleihbar.example.com"
# (no https://, no path) — and the Let's Encrypt contact address. Both required.
PUBLIC_HOSTS=ausleihbar.example.org
ACME_EMAIL=admin@example.org

# Networks that may open the Django admin (/django-admin/), space-separated
# IPs/CIDRs. Unset or empty = blocked for everyone (see §7.5 "Django admin access").
ADMIN_ALLOWED_CIDRS=131.173.0.0/16
```

Save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**.

### Step 8 — Configure the web server (Caddy)

**How Caddy gets installed:** you don't install it with `dnf`. Caddy runs as a
Docker container from the official `caddy:2` image, which Docker downloads
automatically when you start the stack (Step 11). Its definition lives in
`docker-compose.prod.yml` (the `caddy` service), where it also opens ports 80
and 443 and stores its certificates in the `caddy_data` volume.

**Where the Caddyfile is:** the web server's config is the file `Caddyfile` in
the project root you cloned in Step 6 — i.e. `/opt/ausleihbar/Caddyfile`. The
compose file mounts it **read-only into the container** at
`/etc/caddy/Caddyfile`. It is maintained in git and needs **no local edits**:
everything installation-specific comes from `.env` (Step 7), which the compose
file passes to the `caddy` service:

| Variable | Meaning |
| --- | --- |
| `PUBLIC_HOSTS` | The hostname(s) Caddy serves and requests certificates for — the site address. Several names comma-separated, e.g. `ausleihbar.example.org, ausleihbar.example.com`; no `https://`, no path. Every name's DNS must point to this server (Step 5). Required. |
| `ACME_EMAIL` | Contact address Let's Encrypt sends certificate expiry notices to. Required. |
| `ADMIN_ALLOWED_CIDRS` | Networks that may open `/django-admin/` — see §7.5 "Django admin access". |

`docker compose -f docker-compose.prod.yml …` refuses to run while
`PUBLIC_HOSTS` or `ACME_EMAIL` is missing. Check the configuration — this
command reads `.env` just like the real service (`--no-deps` starts nothing
else; the running Caddy, if any, keeps serving):

```bash
cd /opt/ausleihbar
# SELinux (Rocky Linux): let the container read both bind-mounted files (Step 10)
sudo chcon -t container_file_t Caddyfile deploy/caddy/security-headers.caddy
sudo docker compose -f docker-compose.prod.yml run --rm --no-deps caddy \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
```

It ends with `Valid configuration`. An empty `PUBLIC_HOSTS` that slipped
through (e.g. `PUBLIC_HOSTS=" "`) fails here with `server block without any
key is global configuration, and if used, it must be first`.

You do **not** configure certificates by hand — Caddy requests and renews a free
HTTPS certificate for every name in `PUBLIC_HOSTS` automatically once DNS and
ports are correct. After the stack is running, apply a changed variable with
`sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy`
(a plain `restart` does not pick up `.env` or file changes).

**Security headers.** The Caddyfile imports
`deploy/caddy/security-headers.caddy` (mounted read-only into the container by
the compose file), which adds the security headers (`X-Content-Type-Options`,
`Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`), a report-only
Content-Security-Policy for the web app and a sandboxing policy for uploaded
media, except PDFs (see ADR-0009), plus the `/django-admin/` allowlist (§7.5).
`X-Frame-Options: DENY` is enforced on the web app: if you embed Ausleihbar in
an iframe (LMS, portal), that embedding does not work — except the `/lti/` launch pages, which Django lets the registered LMS frame (§6.3). Do **not** edit the
Caddyfile or the snippet on the server — both are maintained in git and arrive
with updates (§7.3).

Because the Caddyfile and the snippet are single-file bind mounts, Caddy only
sees a changed file once its container is recreated — after a `git pull` that
changes either of them, run the `--force-recreate caddy` command above (a
`restart` or `caddy reload` is not enough).

### Step 9 — Choose how to get the app image

The `backend` image bakes in the built frontend (a multistage build — see
`Dockerfile`), so there's no separate frontend build step. Pick one:

- **Build from source** — Docker builds the SPA and the Django image itself:

  ```bash
  sudo docker compose -f docker-compose.prod.yml up -d --build
  ```

- **Pull a released image** — no local build, faster; set `AUSLEIHBAR_VERSION`
  in `.env` to the release tag name, e.g. `v1.0.0` (the images also exist
  under the same name without the leading "v"), otherwise `latest` is used:

  ```bash
  sudo docker compose -f docker-compose.prod.yml pull
  sudo docker compose -f docker-compose.prod.yml up -d
  ```

Neither option needs `VITE_API_BASE_URL` set: the SPA calls its own origin by
default, which is correct since Caddy always serves the SPA and proxies the
API from the same domain (see §4.3).

Either way, Caddy ends up serving the SPA from the shared `frontend_data`
volume that the `backend` container populates on start. (Re-run whichever of
these you chose whenever you deploy a new version — see §7.3.)

### Step 10 — Allow the files under SELinux

Rocky Linux ships with SELinux enabled, which can stop a container from reading
files mounted from the host. Label both files the `caddy` service mounts —
the Caddyfile and the security-headers snippet (Step 8):

```bash
sudo chcon -t container_file_t Caddyfile deploy/caddy/security-headers.caddy
```

Without the label Caddy cannot read the file and fails to load its
configuration (`permission denied` in `docker compose … logs caddy`).

### Step 11 — Start everything

If you haven't already run one of the two commands from Step 9, run it now —
that both builds/pulls the image and starts every service in one go:

```bash
sudo docker compose -f docker-compose.prod.yml up -d --build   # build from source
# or: sudo docker compose -f docker-compose.prod.yml up -d     # after `pull`
```

This downloads PostgreSQL and Caddy, prepares the application image, runs the
database migrations, and starts all services. Caddy fetches the HTTPS
certificate (takes up to a minute). Watch the logs and look for Caddy obtaining
the certificate:

```bash
sudo docker compose -f docker-compose.prod.yml logs -f      # Ctrl+C to stop watching
```

Then open `https://ausleihbar.example.org` in a browser.

### Step 12 — Create the first administrator

```bash
sudo docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
```

Follow the prompts (username, email, password). You can now sign in at
`https://ausleihbar.example.org/django-admin/` — from a network listed in
`ADMIN_ALLOWED_CIDRS` (Step 7); from anywhere else Caddy answers 403. Next: sign in via your university login
(OIDC) once, grant roles, and create your first resource pool and catalog as in
§5. Schedule the maintenance jobs from §6 (example crontab in §7.2 below).

### Does it survive a server reboot?

Yes — the setup is reboot-safe by design:

- Docker starts at boot (`systemctl enable docker`, Step 3).
- Every service is set to `restart: unless-stopped`, so Docker brings the
  database, backend and Caddy back up automatically after a reboot (unless you
  had deliberately stopped them with `… down`).
- All state lives in persistent Docker volumes that survive reboots: the
  database (`postgres_data`), uploaded files (`media_data`) and the HTTPS
  certificates (`caddy_data`). On each start the backend re-applies migrations
  and re-collects static files automatically.
- The firewall rules were saved with `--permanent` (Step 4).

After a reboot the services may take a few seconds to settle (the backend waits
for the database via Docker's restart policy). To verify:

```bash
sudo reboot
# log back in once it returns, then:
cd /opt/ausleihbar
sudo docker compose -f docker-compose.prod.yml ps     # every service shows "running"
```

If you intentionally stopped the stack with `… down`, it stays down after a
reboot by design — start it again with `… up -d`.

### 7.1 Everyday commands

Run these from the `/opt/ausleihbar` folder:

```bash
P="sudo docker compose -f docker-compose.prod.yml"
$P ps                 # what is running
$P logs -f            # live logs (Ctrl+C to stop)
$P restart            # restart the app
$P down               # stop everything
$P up -d --build      # start / apply changes
```

### 7.2 Scheduled maintenance (cron)

The app does **not** schedule anything itself (see §6) — you set this up once on
the server. Install the periodic jobs with `sudo crontab -e` and add, for
example (these cover a normal install):

```cron
30 6 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py send_overdue_reminders
15 * * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py send_pickup_reminders
0  3 1 * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py refresh_holidays
*/10 * * * *  cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py release_cart_holds
*/10 * * * *  cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py send_confirmation_mails
15 3 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py expire_uncollected_bookings
*/5 * * * *   cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py release_unstarted_items
30 3 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py purge_trash
45 3 * * 0    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py cleanup_rich_images
0  4 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py clearsessions
```

(`release_unstarted_items` is harmless without check-in products: it only
releases items whose product requires a check-in and that were not checked in
by their deadline; it needs no new environment variable.)

(`send_pickup_reminders` runs hourly but only mails from the pickup-reminder
send time set under *Administration → Notifications* (default 09:00) on the day
before pickup; the hourly runs after it pick up bookings confirmed later that
day.)

(`cleanup_rich_images` deletes rich-text images that no text references **and**
whose file age — the file's modification time in storage — exceeds `--days`
(default 7, must be ≥ 0). That grace period protects fresh uploads that sit in
an editor but haven't been saved in a text yet; it is not "unreferenced for N
days". Append `--dry-run` once to preview what it would remove. It needs a
relative `MEDIA_URL` and refuses to run otherwise.)

Add `review_defects`, `notify_missing_products`, `desks_tick`, `desks_daily`,
`lti_purge_cache` and/or `anonymize_inactive_users` (see §6) only if you use those features — e.g. for an
hourly missing-product check and desksharing:

```cron
0  * * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py notify_missing_products
*/5 * * * *   cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py desks_tick
15 7 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py desks_daily
50 3 * * *    cd /opt/ausleihbar && docker compose -f docker-compose.prod.yml exec -T backend python manage.py lti_purge_cache
```

`desks_daily` must run at or after `DESKS_SUMMARY_HOUR` (default 7, §4.4) so the daily summary goes out in the morning (once per person and day; schedule it once daily).

Check that a job ran with `grep CRON /var/log/cron` (Rocky Linux).
Also review the one-time activation steps in **§6.1** (email/SMTP, back-channel
logout, holidays, …) — several features stay off until you enable them.

### 7.3 Updating to a new version

Build from source (`git pull` fetches the newest version of your release
line, e.g. 1.0.x; `git branch` shows it):

```bash
cd /opt/ausleihbar
sudo git pull
sudo docker compose -f docker-compose.prod.yml up -d --build    # build + migrations + restart automatically
```

Or pull a released image (no local build; set `AUSLEIHBAR_VERSION` in `.env`
to the release tag name you want, e.g. `v1.1.0`):

```bash
cd /opt/ausleihbar
sudo docker compose -f docker-compose.prod.yml pull
sudo docker compose -f docker-compose.prod.yml up -d             # migrations + restart automatically
```

With the released-image flow (`pull` + `up -d`) you still need a `git pull`
first, so that changes to the `Caddyfile`, the Caddy snippet and the compose file
arrive too. None of them is edited locally (settings live in `.env`), so a plain
`git pull` applies cleanly. After pulling, check whether Caddy's files changed:

```bash
sudo git diff --stat ORIG_HEAD HEAD -- Caddyfile deploy/caddy docker-compose.prod.yml
```

If that lists anything, also recreate Caddy so it reads the new files:
`sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy`.

**Upgrading to 2.0 (from 1.0.x):** 2.0 adds desksharing, LMS course pools,
door signs/boards and item check-in. All new features stay **off** until an
admin switches them on, but the update needs a few operator steps. Do them in
this order:

1. **Back up first** — a ZIP export is *not* a rollback backup (it carries
   no bookings, users or history). In `/opt/ausleihbar`:
   ```bash
   # database (custom-format dump; uses the db container's POSTGRES_USER/POSTGRES_DB)
   sudo docker compose -f docker-compose.prod.yml exec -T db \
     sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > ausleihbar-before-2.0.dump
   # uploaded files (the media_data volume)
   sudo docker compose -f docker-compose.prod.yml exec -T backend \
     tar -C /app/media -czf - . > ausleihbar-media-before-2.0.tar.gz
   # note the version you are coming from (to go back to it)
   git rev-parse --short HEAD; grep AUSLEIHBAR_VERSION .env
   sudo docker compose -f docker-compose.prod.yml images backend
   ```
   Going back means: check out / pin that version again, restore the dump
   (`pg_restore --clean --if-exists -U … -d …`) and the media archive. Keep
   the files safe (§7.5).
2. **Switch to the 2.0 line and update.** Source build:
   ```bash
   cd /opt/ausleihbar
   sudo git fetch origin
   sudo git checkout release/2.0
   sudo docker compose -f docker-compose.prod.yml up -d --build
   ```
   Released images: set `AUSLEIHBAR_VERSION=v2.0.0` in `.env`, then update
   the repository (so the `Caddyfile` and compose file arrive too) and the
   images:
   ```bash
   cd /opt/ausleihbar
   sudo git fetch origin
   sudo git checkout release/2.0
   sudo git pull
   sudo docker compose -f docker-compose.prod.yml pull
   sudo docker compose -f docker-compose.prod.yml up -d
   ```
   The backend image must be rebuilt or pulled (new dependency
   `basicbar-lti`); a plain `restart` is not enough.
   If your `Caddyfile` is still the old locally edited copy, do the one-time
   "env-configured Caddyfile" procedure below first.
3. **Migrations run automatically** on start (`accounts` 0012–0014, `catalog`
   0071–0076, `desksharing` 0001–0029, `lending` 0018–0019, `lti` 0001–0002).
   None of them deletes 1.0 data, and none of the new 2.0 steps is marked
   irreversible, but several data steps have no reverse (e.g. `catalog` 0072
   marks owned pools as personal) — **going back to 1.0 means restoring the
   backup** from step 1, not migrating down.
4. **New environment variables** (both optional; both are already forwarded
   in `docker-compose.prod.yml`):
   - `DESKS_SUMMARY_HOUR` — default `7`; hour from which `desks_daily` sends
     the desk summary mails (§4.4, §6.2).
   - `SESSION_COOKIE_SAMESITE` — default `Lax`; leave it unless an LMS must
     show the tool in an iframe (§6.3 step 7).
5. **New cron jobs** — add the lines from §7.2: `release_unstarted_items`
   (every 5 min; harmless without check-in products), and only if you use the
   feature `desks_tick` (every 5 min), `desks_daily` (daily, at or after
   `DESKS_SUMMARY_HOUR`) and `lti_purge_cache` (daily). Each is explained in §6.
6. **Caddy changed** (`/lti/*` is routed to the backend; `X-Frame-Options` is
   no longer set on `/lti/*`). After the update, check and recreate Caddy as
   described above:
   `sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy`
   (re-label the files for SELinux if `git` rewrote them, Step 10).
7. **Decisions and checks after the update:**
   - **Pools and "Alle Angemeldeten":** migration `accounts` 0014 attaches the
     system group "Alle Angemeldeten" to every pool that was open before (no
     ordinary access group, not a personal pool), so **existing pools keep
     their visibility**; pools restricted by groups stay restricted. New pools
     get the group by default; review each pool's groups in the pool form.
   - Open `/admin` and **confirm the data register** (new stored data is
     listed there); then **review the hand-written privacy page**.
   - Desksharing (§6.2), LMS course pools (§6.3) and door signs/boards
     (`docs/door-displays.md`) are off until switched on; nothing to do if you
     don't use them.

**Moving the desk setup from a test instance:** to carry buildings, floors,
rooms, places, equipment, desk settings and pool groups from a test server to
production, use the whole-system archive (details and caveats:
[`data-transfer.md`](data-transfer.md)):

1. Update production to 2.0 first (above).
2. On the **test** instance: *Admin → Import / Export* → **Export whole
   system** (`ausleihbar-export.zip`). Treat the file like a database backup.
3. On **production**: *Import / Export*, choose that file and run the **dry
   run** first. Read the summary:
   - `access_groups_created` — groups created **empty**; add their members;
   - `pools_with_extra_groups` — existing pools that keep additional groups;
   - `pools_not_opened` — existing pools that were *not* opened to "Alle
     Angemeldeten"; open them in the pool form if wanted;
   - `desk_settings_disabled` — departments that arrive switched **off**
     (no suitable access group yet); enable them after adding groups.
4. Run the real **Import**. Re-importing **replaces** the access groups of
   every room and place in the archive; future desk bookings whose holders
   lose the right to book a place through that are cancelled — so check the
   dry run on a live system.
5. Fill the members of the listed empty groups and enable the listed
   departments (§6.2).
6. **Re-pair door signs and boards** on `/admin/displays` (devices pair
   against the new server; see `docs/door-displays.md`).
7. **Reprint labels:** place QR labels at `/desks/manage/qr` and item labels at
   `/manage/qr-labels` — printed codes encode the shop URL of the server that
   printed them.

**Upgrading to the env-configured Caddyfile (one-time, existing installs):**
earlier versions shipped the `Caddyfile` as a template that you copy-edited on
the server (domain, `email`, `import` lines — kept across updates with
`git stash`). It is now configured from `.env` and needs no local edits; the
1.0 hardening line `import admin_allowlist` and the other imports are built in.
`git pull` refuses this update ("local changes would be overwritten") as long
as your edited copy is in place, and afterwards **every**
`docker compose -f docker-compose.prod.yml …` command (including the cron jobs,
§7.2) refuses to run until both new variables are set in `.env`. Do this once,
in this order:

```bash
cd /opt/ausleihbar
# 1. note your current values and any custom lines of your own
sudo git diff -- Caddyfile
# 2. put them into .env (several hostnames comma-separated, as on the site line):
#      PUBLIC_HOSTS=ausleihbar.example.org, ausleihbar.example.com
#      ACME_EMAIL=admin@example.org
sudo nano .env
# 3. drop the local copy and update
sudo git checkout -- Caddyfile
sudo git stash list            # an old stash from the former procedure? drop it: sudo git stash drop
sudo git pull
# 4. git rewrote the file: label it again for SELinux (Step 10)
sudo chcon -t container_file_t Caddyfile deploy/caddy/security-headers.caddy
# 5. check, then switch (the running Caddy keeps serving until the recreate)
sudo docker compose -f docker-compose.prod.yml run --rm --no-deps caddy \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy
```

Then continue with the regular update above. Custom lines beyond the domain
and `email` (e.g. a `tls` line for your own certificate, or `tls internal`)
have no place in the committed file any more — see §7.4 for that case. The
existing certificates stay in the `caddy_data` volume and are reused as long
as the hostnames are unchanged. The leftover mount
`/etc/ausleihbar/certs:/etc/caddy/certs:ro` is gone from the compose file;
installations using their own certificate re-add it via an override (§7.4).

**Upgrading to 1.0 (deploy hardening):** three changes need attention.

1. **Set `ADMIN_ALLOWED_CIDRS` in `.env` before updating.** Without it the
   Django admin answers 403 to everyone. (The matching `import admin_allowlist`
   line is part of the committed `Caddyfile`; installs that still edit the file
   locally follow the env-configured Caddyfile note above.) Details in §7.5
   "Django admin access".
2. Caddy now sends **HSTS** (`Strict-Transport-Security`, one year, including
   subdomains). Make sure every subdomain of your site's host serves HTTPS
   before updating (§7.5 "HSTS").
3. The backend runs **gunicorn as the unprivileged user `app`** (uid 1000)
   instead of root. Nothing to do: the start command hands the `media_data`
   volume to `app` on every start (§7.5 "Non-root backend").

Recreate Caddy after the update (`up -d --force-recreate caddy`) and check:
`curl -sI https://<domain>/ | grep -i strict-transport` shows the header and
`curl -s -o /dev/null -w '%{http_code}' https://<domain>/django-admin/` gives
403 from outside your allowed networks and 302 (login redirect) from inside.

**Upgrading to the email package (#81–#83):** the per-pool email language is
gone (migration `catalog` 0060). Mails to a pool's contact address — defect
notice, cancellation notice, defect review — now use the instance default
content language (`CONTENT_DEFAULT_LANGUAGE`); mails to people keep using their
own language. A rollback re-adds the column with `de`, so a pool previously
set to English loses that setting.

**Upgrading to roles via groups (#80, ADR 0012):** lender and admin rights
now come from access groups. The migrations `accounts` 0007–0009 run on
start-up and move every lender assignment (`PoolMembership`) automatically
into the pool's system group "Verleiher ‹Pool›" (manual members), create the
system group "Administratoren" and then drop the old table. Existing admins
(`is_staff`/`is_superuser`, including the `OIDC_ADMIN_GROUP` mapping) stay
unchanged; nothing to do for them.

1. **Back up before updating** exactly as in step 1 of the product-types
   note below (database dump with `pg_dump`, media volume, the version you
   come from). The rollback of 0009/0008 is **lossy**: it rebuilds lender
   assignments only from the manual members of the pool system groups, so
   members of "Administratoren" and rights granted through other groups are
   lost. Going back means restoring the dump.
2. Update as above; the migrations run on start-up.
3. **Check the IdP before using claims for lender rights:** a group's
   `claim_key` attribute must **not** be editable by users themselves
   (otherwise anyone could grant themselves lender rights). Admin rights are
   never granted via claims; admin groups cannot have a claim rule.

**Upgrading to inherited lending durations (#109):** from this version on,
lending durations — including minimum durations and the pools' default
min/max durations — are **enforced** in the shop (cart and sets); the walk-in
desk only warns (before, a product's values only shaped the booking calendar). Limits are inherited device → product → pool default. Before
updating, check the default durations of every pool (Admin → Pools) and the
min/max values of your products, and clear values that should not apply.
Existing bookings are not affected; only new cart items and sets are
checked (walk-in lendings are never blocked; outside the limits they are
flagged on the booking).

**Upgrading past #48 (Django admin moved):** the Django admin now lives at
`/django-admin/`; `/admin/…` belongs to the app. The committed `Caddyfile`
already proxies `handle /django-admin/* {`; recreate Caddy after the update
(`sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy`).

**Upgrading to product types (#20, ADR 0010):** this version removes the
catalog level "category"; products are grouped by product type instead. The
catalog migration (`catalog` 0048–0050) converts categories into product types
and section assignments automatically and **cannot be rolled back**.

1. **Back up before updating** — a ZIP export is *not* a rollback backup (it
   carries no bookings, users or history). In `/opt/ausleihbar`:
   ```bash
   # database (custom-format dump; uses the db container's POSTGRES_USER/POSTGRES_DB)
   sudo docker compose -f docker-compose.prod.yml exec -T db \
     sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > ausleihbar-before-<version>.dump
   # uploaded files (the media_data volume)
   sudo docker compose -f docker-compose.prod.yml exec -T backend \
     tar -C /app/media -czf - . > ausleihbar-media-before-<version>.tar.gz
   # note the version you are coming from (to go back to it)
   git rev-parse --short HEAD; grep AUSLEIHBAR_VERSION .env
   sudo docker compose -f docker-compose.prod.yml images backend
   ```
   Going back means: check out / pin that version again, restore the dump
   (`pg_restore --clean --if-exists -U … -d …`) and the media archive.
2. Optionally also make a ZIP export (Admin → Data): it keeps the texts and
   images of categories that held several product types (those are not copied
   to any type), for manual recovery.
3. Update as above; the migration runs on start-up.
4. **Save the migration summary right away** (sections → types, copied images
   and descriptions, categories nothing was copied from) — container logs do
   not survive a recreate:
   ```bash
   sudo docker compose -f docker-compose.prod.yml logs backend \
     | grep -A60 "Product types replace categories" > product-types-migration.txt
   ```
5. **Check every section afterwards.** A section now shows *all* live products
   of each product type derived for it — including products that were in no
   category or in other categories before. Remove types from a section or
   move products to another type where that is not wanted.

Category image files stay under `media/categories/`; some are now referenced by
product types. (Obsolete since #78: do **not** delete the remaining files by
hand — after the categories upgrade below, category images are referenced from
`media/categories/` as well; see there.) Old ZIP archives containing categories
can still be imported (see `docs/data-transfer.md`).

**Upgrading to categories as shop navigation (#78, ADR 0011):** categories
(with subcategories) are the shop navigation again; product types become pure
attribute templates. The catalog migrations (`catalog` 0051–0056) create one
top-level category per product type that sits in a section (name, description,
image, order, products, section order), rename duplicate category names
(0054), and then **remove** the product types' image, order and section
assignments (0056). This **cannot be rolled back** — the removed columns come
back empty.

1. **Back up before updating** exactly as in step 1 above (database dump +
   `media_data` volume + the version you come from). A ZIP export is *not* a
   rollback backup.
2. Update as above; the migrations run on start-up.
3. **Save the migration summary right away** (sections → categories, created
   and reused categories, renamed duplicates):
   ```bash
   sudo docker compose -f docker-compose.prod.yml logs backend \
     | sed -n '/Categories from product types/,/Applying catalog.0056/p' \
     > categories-migration.txt
   ```
   This captures everything from the 0052 summary up to migration 0056,
   including the 0054 block "Duplicate category names renamed".
4. Check the shop's sections; arrange categories and subcategories under
   Admin → Categories.

The image files stay where they are, and the migrated categories reference
them in place: images uploaded for product types live under
`media/product_types/`, while types that got their image from an old category
in the #20 migration (0049) still point into `media/categories/`. So migrated
category images can sit in **both** folders — do **not** clean up either
`media/product_types/` or `media/categories/` by hand. New category image
uploads go to `media/categories/`.
Old ZIP archives of both earlier formats can still be imported (see
`docs/data-transfer.md`).

### 7.4 HTTPS certificates (Caddy), in plain terms

- Caddy obtains and **auto-renews** a free Let's Encrypt certificate for every
  hostname in `PUBLIC_HOSTS` (`.env`). Nothing to do by hand. Requirements:
  ports **80 and 443** reachable from the internet, correct **DNS** for each
  name (Step 5), and a valid `ACME_EMAIL`.
- The certificates live in the `caddy_data` Docker volume — **back it up** so
  they survive a rebuild (otherwise Caddy just re-issues them, which is subject
  to Let's Encrypt rate limits).
- No public domain (internal-only host)? Add a line `tls internal` inside the
  site block — Caddy then uses its own local certificate authority instead of
  Let's Encrypt. Like your own certificate below, this needs a local Caddyfile
  copy (same steps, without the certs mount).

#### Bring your own certificate (e.g. HARICA) instead of Let's Encrypt

If your institution issues the certificate (HARICA, DFN, an internal CA …),
point Caddy at the files instead of using automatic HTTPS. This is the one case
where Caddy needs a **local copy** of the `Caddyfile`; keep it next to the
committed one and point the container at it with a compose override, so
`git pull` keeps working:

1. Put the two PEM files on the host, outside the repo so the **private key is
   never committed**, e.g. `/etc/ausleihbar/certs/`:
   - `ausleihbar.pem` — the server certificate **with its intermediate(s)**
     (leaf first, then the CA chain), PEM format; it must list **every name in
     `PUBLIC_HOSTS`** as a SAN.
   - `ausleihbar.key` — the matching **private key**, PEM, **without a
     passphrase** (Caddy can't prompt for one).
2. Copy the Caddyfile (`sudo cp Caddyfile /etc/ausleihbar/Caddyfile`) and add,
   inside its site block, a `tls` line with the **container** paths (cert
   first, key second):
   ```
   tls /etc/caddy/certs/ausleihbar.pem /etc/caddy/certs/ausleihbar.key
   ```
3. Create `/opt/ausleihbar/docker-compose.override.yml` (untracked) that mounts
   both into the container:
   ```yaml
   services:
     caddy:
       volumes:
         - /etc/ausleihbar/Caddyfile:/etc/caddy/Caddyfile:ro
         - /etc/ausleihbar/certs:/etc/caddy/certs:ro
   ```
   and from now on pass it with every command:
   `sudo docker compose -f docker-compose.prod.yml -f docker-compose.override.yml …`
   (with `-f`, Compose does not pick up the override on its own).
4. Label the files for SELinux (Rocky) so the container may read them:
   ```bash
   sudo chcon -t container_file_t /etc/ausleihbar/Caddyfile
   sudo chcon -Rt container_file_t /etc/ausleihbar/certs
   ```
5. Validate and apply with the same two files (`run --rm --no-deps caddy caddy
   validate …`, then `up -d --force-recreate caddy`). Renewal is **manual**:
   replace the PEM files before they expire, then recreate Caddy again.
   `ACME_EMAIL` is unused in this mode but still required by the compose file.
   After an update that changed the committed `Caddyfile`
   (`git diff --stat ORIG_HEAD HEAD -- Caddyfile`), carry the change into your
   copy.

### 7.5 Backups & security checklist

- [ ] `DJANGO_DEBUG=0`, a strong `DJANGO_SECRET_KEY`, real `DJANGO_ALLOWED_HOSTS`.
- [ ] `SHOP_BASE_URL`, `CSRF_TRUSTED_ORIGINS` and the OIDC redirect URL all on
      the real `https://` domain (`VITE_API_BASE_URL` is not needed — §4.3).
- [ ] Strong `POSTGRES_PASSWORD`; keep all secrets in `.env` (never commit it).
- [ ] Working SMTP with a `DEFAULT_FROM_EMAIL` your relay accepts.
- [ ] OIDC pointed at the institutional IdP; `/oidc/callback/` registered there.
- [ ] Regularly back up the `postgres_data`, `media_data` and `caddy_data`
      Docker volumes.
- [ ] Only ports 80/443 are open; the database and backend are not published.
- [ ] Security headers active: `curl -sI https://<domain>/ | grep -i -E 'strict-transport|content-security|x-content-type|x-frame-options|referrer-policy|permissions-policy'` shows them.
- [ ] `ADMIN_ALLOWED_CIDRS` set to your admin networks; `/django-admin/` answers
      403 from elsewhere (see "Django admin access" below).
- [ ] Confirmed the stack comes back automatically after `sudo reboot`.

#### Content-Security-Policy reports

The web app is currently served with a **report-only** Content-Security-Policy:
nothing is blocked, but browsers report every violation to
`/api/csp-report/`. Admins see them aggregated in the Django admin under
**Common → CSP violations** (directive, blocked source, page, count, first and
last seen). No personal data is stored (no IP address, user or query string; at
most 1000 rows). Delete the rows once you have fixed a cause. Issue #45 will
switch the policy to enforcing once the list stays clean. Reports are sent via
`report-uri` only; `report-to` is deliberately left out for now (Chromium then
ignores `report-uri`) and is revisited in #45.

#### Request size limits

Caddy caps request bodies before they reach Django (#122). The limits live in
the `(security_headers)` snippet in `deploy/caddy/security-headers.caddy`, so
they arrive with `git pull`:

| Path | Limit |
| --- | --- |
| `/api/manage/import/` (admin ZIP import) | 2GB |
| every other `/api/*` request (image/PDF uploads, JSON) | 30MB |

A larger body is answered with **413 Request Entity Too Large**; the web app
shows "The file is too large to upload." Caddy stops forwarding once the limit
is reached, so Django sees at most that many bytes of an aborted request and
never processes it. The app's own per-file limits (5–25 MiB depending on the
upload) stay in force underneath. Only `/api/*` is capped; `/django-admin/`
and `/oidc/` are not.

To change a limit, edit `max_size` in the snippet (units like `MB`/`GB` are
decimal, `MiB`/`GiB` binary). Keep the two matchers mutually exclusive: every
matching `request_body` applies, so an `/api/*` limit that also matched the
import path would cap the import too. Then recreate Caddy (the snippet is a
single-file bind mount, so `caddy reload` or `restart` does not see an updated
file):

```bash
sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy
```

#### Django admin access (`ADMIN_ALLOWED_CIDRS`)

The Django admin (`/django-admin/`) is the password login of the break-glass
superuser. Caddy only lets it through from the networks in
`ADMIN_ALLOWED_CIDRS` (`.env`, space-separated IPs or CIDRs, IPv4 and IPv6,
e.g. `131.173.0.0/16 2001:638:508::/48`); every other address gets **403**
before Django sees the request. The rule is the `(admin_allowlist)` snippet in
`deploy/caddy/security-headers.caddy`, imported by the committed `Caddyfile`
as the first line of its `handle /django-admin/*` block; both arrive with
`git pull`.

- **Unset or empty variable = blocked for everyone.** This is deliberate (secure
  default). Set the variable before deploying, otherwise you lock yourself out
  of the Django admin. The web app — including its admin area `/admin/` — and the
  OIDC login (`/oidc/`) are not affected.
- Caddy checks the address of the connecting client directly (it is the edge
  proxy). If another proxy or load balancer sits in front of Caddy, all
  requests arrive from that proxy's address and this check needs a
  `trusted_proxies` setup instead — the allowlist does not work in that setup; configure `trusted_proxies` and use `client_ip` instead of `remote_ip`.
- Never allow the Docker network (`172.16.0.0/12`, or whatever `docker network
  inspect` shows): connections Docker forwards itself — e.g. IPv6 clients when
  Docker has no IPv6 enabled — arrive from its gateway address and would then
  all be let in.
- The value is space-separated — no commas. A malformed value (a comma,
  an invalid CIDR) makes Caddy fail to start and takes the whole site down
  (it fails closed, but it fails). So validate first — this command sees the
  `.env` value:

  ```bash
  sudo docker compose -f docker-compose.prod.yml run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  ```

- After changing the variable, recreate Caddy:
  `sudo docker compose -f docker-compose.prod.yml up -d --force-recreate caddy`.

Additionally, Django throttles the password login at `/django-admin/login/`:
after `ADMIN_LOGIN_MAX_ATTEMPTS` (default 5) failed attempts per client IP and
username — or 4× that many per IP — within `ADMIN_LOGIN_WINDOW_SECONDS`
(default 900 s), further attempts are refused with HTTP 429 until the window
ends; a successful login resets the counters. The counters live in each
gunicorn worker's memory (with 3 workers up to 3× the budget, reset on
restart), so the IP allowlist `ADMIN_ALLOWED_CIDRS` remains the primary
protection. The OIDC login is not affected.

#### HSTS

The `(security_headers)` snippet sends
`Strict-Transport-Security: max-age=31536000; includeSubDomains`: after the first
visit, browsers use only HTTPS for the site for a year, so a plain-HTTP request
cannot be intercepted and downgraded. It is set in Caddy only (TLS terminates
there); Django's `SECURE_HSTS_SECONDS` stays off so there is no second header.
`includeSubDomains` also covers every subdomain of the site's host name — they
must all serve HTTPS. There is no `preload`. Once browsers have seen the header
it cannot be withdrawn early; to shorten it, lower `max-age` in the snippet.

#### Non-root backend

The backend image contains an unprivileged user `app` (uid/gid 1000). The start
command in `docker-compose.prod.yml` does its setup as root (copy the web app
into `frontend_data`, migrations, translations, `collectstatic`), then hands the
`media_data` volume to `app` (`chown -R`, on every start — this also converts
volumes created by older versions) and starts gunicorn as `app` via `gosu`.
The code, the static files and the web app served by Caddy stay root-owned, so
the app process can only write uploads. Commands you run with
`docker compose … exec backend …` still run as root; files they create under
`/app/media` are handed to `app` at the next start. An image started without
the compose file (`docker run`) runs gunicorn as `app` by default, never the
development server.

Django's own settings are left at their defaults:
`DATA_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB) only limits non-file request data (form
fields, JSON), and `FILE_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB) only decides when an
uploaded file is spooled to a temporary file on disk instead of kept in memory —
large uploads such as the import ZIP therefore don't fill the backend's memory.
