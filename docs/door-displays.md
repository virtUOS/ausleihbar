# E-ink door displays (desksharing) — deployment guide

Battery-powered e-ink door signs for desksharing rooms (design: ADR-0022,
`docs/superpowers/specs/2026-11-19-door-displays-design.md`). The server
renders every frame; the device only shows it and reports button presses.
Firmware build details:
[`firmware/door-display/README.md`](../firmware/door-display/README.md)
(not repeated here). Privacy summary: `docs/desksharing-personalrat.md` §10.

## 1. What you need
- Elecrow CrowPanel ESP32-S3 e-paper boards: **2.1"** (single offices) and
  **5.79"** (meeting rooms, multi-desk offices).
- A department with desksharing enabled (INSTALL §6.2) and rooms set up in the
  "Plätze" workspace. A display belongs to the room's department.
- Nothing new on the server: no service, no environment variable, no cron job
  (`desks_tick` / `desks_daily` of §6.2 already apply; `desks_daily` also
  deletes old display event rows).

## 2. Network prerequisites
- The displays are pure HTTPS clients (no open port, Bluetooth off). They must
  reach the production host on **TCP 443** — nothing else. Recommended: a
  separate device Wi-Fi/VLAN that allows only DNS and 443 to the Ausleihbar
  server. No eduroam / WPA2-Enterprise support yet (Wi-Fi SSID and password are
  compiled in).
- The endpoints `/api/displays/frame/` and `/api/displays/event/` must be
  reachable from that network (there is no separate pairing endpoint: an
  unknown device is registered by its first frame request). Caddy needs no
  special configuration.
- Frame requests from unknown/unpaired devices are throttled **per client IP
  (12 requests/min)** using `common.net.client_ip`, i.e. the last
  `X-Forwarded-For` entry set by Caddy. One IP may register at most 10 new
  (pending) displays per 10 minutes; paired displays are limited to 60 frame
  requests/min each (429 with `Retry-After`).
  Keep the proxy setup as in INSTALL §7 (backend reachable only through Caddy);
  behind an extra load balancer or NAT all displays share one bucket.
- Certificates: the firmware validates the server chain against the bundled
  roots **ISRG Root X1 and X2** (Let's Encrypt, Caddy's default). If the
  server's chain ends in another CA, add its PEM to
  `firmware/door-display/src/root_ca.h` and reflash every display (see the
  firmware README). Certificate dates are not checked (the device has no
  clock).

## 3. Flashing (per panel)
1. Copy `firmware/door-display/secrets.ini.example` to `secrets.ini`
   (git-ignored): Wi-Fi SSID/password and `server_url = https://<host>`. They
   are compiled in; changing them means reflashing.
2. Build and flash with PlatformIO over USB (works even in deep sleep):
   `pio run -e small_jd -t upload` (2.1"), `-e wide` (5.79").
3. **2.1" boards exist with two display controllers.** The boards tested so
   far (2026-11) have the JD79661: env `small_jd`. `small` is for the SSD1680
   variant; on a JD79661 board it leaves the panel blank (serial log
   `draw full FAILED`) — then flash `small_jd`.
4. **USB on macOS** (the flashing computer, not the server):
   - Confirm macOS's "Allow accessory to connect?" prompt when plugging a
     board in. Without it the board only gets power, no data.
   - The 5.79" uses a CH340 (`1a86:7523`); macOS's own driver handles it
     (`/dev/cu.usbserial-*`).
   - The 2.1" uses a **CH340K (`1a86:7522`) that macOS has no driver for**:
     install WCH's *CH34xVCPDriver* (Homebrew cask or Mac App Store), open
     the app once, then enable it under *System Settings → General → Login
     Items & Extensions → Driver Extensions* and replug the board. No reboot
     needed; the port is `/dev/cu.wchusbserial*`.
   - If no port appears, `ioreg -p IOUSB` still lists the board as
     "USB Serial". A "Google Chrome" client below it only means no driver
     took the device (Chrome attaches to every unclaimed USB device) — it is
     a symptom, not the cause.
5. Plain HTTP is only possible in dev builds (`-DDOOR_DEV_INSECURE=1`); never
   for production.

## 4. Pairing
1. Power the display. It shows an **8-character pairing code** (valid 10
   minutes). Power displays only when you are about to pair them: an unpaired
   display polls the server **every 30 s**.
2. In the app: *Administration → Verbindungen → Türschilder*
   (`/admin/displays`), enter the code, pick the target (a room or an item,
   see §4a), optionally a name. The display shows it within about a minute.
   `/desks/manage/displays` redirects there.
3. Only **app admins** can pair, rename, reassign and revoke (ADR-0023,
   amends ADR-0022). Department admins (pool lenders) keep the room preview. The page also shows last contact and firmware
   per display. A **room preview** (PNG of what the sign would show) works
   without hardware.

### 4a. Item signs
A display can hang at a single **item** (a unit of a self-service product,
ADR-0023) instead of a room; exactly one of room and item is set. Pick the
item in the same pairing dialog (search by inventory number or product). The
sign shows the state **Frei**, **Reserviert**, **Verspätet** (check-in
missed, not yet released), **In Benutzung**, **Geschlossen** or
**Außer Betrieb**, never a name, plus the booking code. A pool without opening
hours counts as open except on its closed weekdays; a block on the item itself
shows "Außer Betrieb"; retiring the item unpairs the display. The buttons only
refresh the image. Check-in happens on the phone via the item's QR sticker
(`/r/<qr_id>`).

### 4b. Personal status line
If a person has set a voluntary personal status (`desksharing.personal_status`,
max. 30 characters), the sign shows it as **one line**: on the 2.1" single-office
layout under the name (the name then gets one line), on the 5.79" office tiles
in the tile under the name. The 2.1" multi-desk summary shows no names and no
status. Opt-out holders stay "belegt" without a status. A status change changes
the frame (and its ETag), so it appears on the next refresh.

### 4c. Staff boards (colour screens)
A third display kind (`kind=board`, ADR-0024) is no e-ink sign but a **kiosk
browser** (Raspberry Pi, tablet, signage player) opened at
`https://<host>/board`, landscape, no login. On first start the page creates a
random secret and keeps it in the browser's **local storage**
(`ausleihbar.board.secret`); it is sent as bearer token, never in the URL. The
kiosk browser must therefore **keep site data** (no private mode, no clearing
on exit), otherwise the board must be paired again.

Unpaired, the page shows the 8-character code and polls every 15 s; an app
admin claims it under *Administration → Verbindungen → Türschilder* (target
"Übersicht"), picks name, departments (desk departments), access groups (only
their members appear by name; "Alle Angemeldeten" is not offered) and theme
(light / dark / auto). Paired, the page polls `GET /api/displays/board/`
every 60 s (ETag/304) and pages the people list every 15 s; the clock runs
locally. Revoking or unpairing takes effect on the board's next poll (after
about a minute at the latest) and shows the pairing screen again. A pending
board can only be claimed as a board (claim answers 400 `wrong_kind`
otherwise); the device endpoints answer 409 `wrong_kind` when a display of
the other kind calls them. The board always shows **Europe/Berlin** time
(clock, date, "until"/"from" times, timeline), whatever time zone the device
is set to. A person's status appears only while their listed place is
running now. The admin page has a preview of the board without hardware. It shows bookings, never
presence; opt-out persons never appear.

**Item boards.** A board's *content* is either "Mitarbeitende" (staff, above)
or "Gegenstände": the same kiosk page then shows "Was ist frei?" for the
self-service units (on-site use without hand-out, not retired) of the chosen
**lending pools** (active pools with at least one such unit; no access groups
are chosen). Each unit shows its state as on an item sign (Frei, Reserviert,
Verspätet, In Benutzung, Geschlossen, Außer Betrieb) and today's slots with
the booking code, never a name. Setup is the same as for a staff board; the
content can be switched later in the admin form (switching to staff needs
groups again). Like item door signs, the screen is public in the room and is
not filtered by access groups or eligibility.

## 5. Mounting
- Mount the sign at the door so the **USB port is not reachable** (housing,
  adhesive cover). The device secret sits unencrypted in NVS: whoever reads
  the flash over USB can impersonate the display for its room (and only that
  room). Flash encryption and secure boot come with a later setup mode — never
  enabled on test boards (eFuses are irreversible).
- Place the QR code readable for phones; the sign shows a QR only when
  something is bookable.

## 6. Operation
- **Refresh:** 300 s in business hours; outside until shortly before opening
  (at most 4 h). A button press wakes the display at once. An unchanged state
  is not redrawn, except once an hour: the ETag includes the local hour, so
  "Stand HH:MM" shows the last refresh and is at most about an hour old while
  the sign is healthy in business hours (outside them, up to the 4 h wake).
- **Battery:** the boards have no battery voltage divider on a GPIO, so the
  level cannot be measured; the management page shows "—". Replace/charge on a
  fixed schedule.
- **Revoke / replace:** revoking a display invalidates its secret immediately;
  the device shows the pairing screen again. To replace a broken one, revoke
  it, pair the new board to the same room. A full flash erase (`pio run -t
  erase`) deletes the secret too, requiring a new pairing. Revoking deletes
  the display record: still-running meeting bookings made anonymously at that
  sign lose their door marker and then look like anonymized bookings.
- **Error screens:**
  - *"Keine Verbindung"* box bottom-left — Wi-Fi/network/server error; the
    last image stays, the device retries after 300 s. The "Stand HH:MM" stamp
    shows when the image was last refreshed. Check Wi-Fi, firewall (443),
    certificate chain.
  - **Pairing screen** (code) — not paired, or revoked, or the secret was
    erased.
  - *Silent display* — "last seen" on the management page shows it.
- **Check-in/out at the door:** anyone at the door can check in/out and take a
  free meeting room anonymously ("Spontan belegt"); access groups do not limit
  this. Check-out at the door sends no mail.
