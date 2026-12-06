---
title: Door signs and boards
description: For admins — pair e-ink door signs for rooms and items and browser-based info boards, what they show, how they handle names and privacy, and where the hardware guide is.
---

# Door signs and boards

Ausleihbar can show its status on screens on site: on battery-powered
**e-ink door signs** at rooms and items, and on **info boards**, large
color screens in the hallway. Everything runs through one page:
Administration → **Connections** → **Door displays** (`/admin/displays`).
The page is **for admins only**; lenders of the pools see the preview of a
room sign but pair nothing.

![The “Door displays” page: at the top the buttons “Refresh” and “Pair display”, below the paired displays — the item sign “Item sign voice-over booth”, the info board “Staff board office” and a door sign for a room — with pool, panel size, last contact and firmware](../bilder/admin-anzeigen.png)

Door signs and boards belong to [desks](desk-setup.md): a sign for a room
needs a pool with desksharing. Signs at items and info boards for items
belong instead to [on-site use](products.md#lending-terms) without
handout and need no desksharing.

## Pairing

1. Switch the sign on. It shows an eight-character **pairing code** (valid
   for ten minutes). Switch new signs on only when you want to pair them:
   an unpaired sign asks the server every 30 seconds.
2. Click **Pair display**, enter the code, choose the **Target** (a
   **Room**, an **Item** or **Board overview**) and optionally a name. After
   about a minute the sign shows its content.
3. The eye gives you a **preview** without hardware, the pencil changes
   name, target and settings, and the trash can (**Remove**) revokes a sign
   immediately: it shows a pairing code again. You replace a broken sign
   by removing it and assigning the new one to the same room.

The list shows per sign the pool, the size of the **Panel**, the **Last
contact**, the firmware and the battery (not measured at present, shown as
“—”). You spot a silent sign by its last contact.

## Door signs at rooms

The server draws the sign's image; the device only displays it. The
2.1-inch sign suits single offices, the 5.79-inch sign meeting rooms and
offices with several desks.

![Preview of a door sign in black and white (the sign text itself is German): the room is occupied until 14:00 (“BELEGT bis 14:00”) by “Team meeting”, booked by Jona Muster and checked in, with a “Meeting beenden” button (end meeting) at the top right, below it “Keine weiteren Buchungen” (no further bookings) and “Stand 13:02”](../bilder/tuerschild-vorschau.png)

- **Content:** who is checked in or booked at the room's desks today,
  what is free in a meeting room and when the next booking starts; outside
  business hours “closed” and the next opening. A QR code appears only
  when something can be booked. The sign texts are rendered in German.
- **Names:** the sign hangs in the hallway and shows names to everyone.
  People who have [hidden their name](../guide/desks.md#privacy-hiding-your-name)
  never appear — the desk shows as occupied. Meeting rooms show
  the booking's comment, otherwise the holder's name. A voluntary personal status appears in one line under
  the name.
- **Buttons:** the buttons on the sign check a booking in and out, and a
  free meeting room is taken on the spot (“Spontan belegt”). These actions
  act **as the sign, never as a person**: access groups do not limit them,
  checking out sends **no email**, and the spontaneous booking has no
  person. The log records sign, room, place, booking and time, never the
  acting person. You book desks for yourself with the QR code.

## Signs at items

A sign can hang at an **item** instead of a room, one that is booked for
on-site use without handout (self-service, e.g. a speaker booth or a 3D
printer). When pairing, pick the item by searching for inventory number or
product.

- **States:** free, reserved, late (slot has started, not checked in yet, deadline still running),
  in use, closed or out of service, plus the **booking code**. Like the
  rest of the sign, they are shown in German (Frei, Reserviert,
  Verspätet, In Benutzung, Geschlossen, Außer Betrieb).
- **Never a name.** The sign shows times and booking code, never the
  borrower. The buttons only refresh the image.
- A pool without opening hours counts as open except on its closed
  weekdays. A block day on the item shows “out of service”; when the item
  is retired, the sign is unpaired again.
- Checking in happens on the phone with the item's QR sticker
  ([Check-in](products.md#check-in-for-self-service)).

## Info boards

An info board is no e-ink sign but a **browser in kiosk mode** (Raspberry
Pi, tablet, info screen) that opens the page `/board`, in landscape and
without signing in.

![Info board “Who is here today?”: on the left a letter bar for paging, in the middle the list with name, place and status, on the right the timeline “Meeting rooms today” from 7 to 19 with the current meeting as a yellow bar at the red current-time line](../bilder/infotafel.png)

On first start the page creates a random secret in the browser's local
storage and shows the pairing code. The browser must keep its site data
(no private mode, no clearing on exit), otherwise the board has to be
paired again. You pair it like a sign with the target **Board overview** and set:

**Content**
:   **Staff** shows who works where today — **Items** shows “What is
    free?”.

**Staff**
:   Choose the **Departments** (pools with desksharing), the **Groups**
    and the **Colour scheme** (**Light**, **Dark**, **Automatic**). The
    board shows surname and first name of the members of these groups who
    have booked a desk today or have a fixed desk and are not absent all
    day, with place, start and optional status, pageable by initial
    letter. On the right is the meeting rooms' timeline with the comment;
    only members of the chosen groups see the name there, otherwise it
    says “occupied”. “Alle Angemeldeten” cannot be chosen as a group.

**Items**
:   Choose the **Lending pools**. The board lists all items of these pools
    that are used on site without handout, with the same states as the
    item signs and today's time slots with booking code. It never shows
    names and does not filter by access groups: like a sign, it is public
    in the room.

The board polls every minute, the clock runs locally and always shows
Berlin time. The management page has a preview without hardware. If you
remove the board, it shows the pairing code again after about a minute at
the latest.

## Privacy

- **Item signs and boards for items** **never show names** or other
  details about borrowers.
- **Door signs at rooms and boards for staff** **never show the names of
  people who have hidden them**.
- The **staff board shows bookings, never presence**: whether somebody
  is actually there (check-in) is not shown.
- Item signs and boards store no data of their own; they show the current
  state of the bookings. Only button actions at a room sign are logged,
  without the acting person, and deleted after the department's retention
  period.
- Image, names and texts are produced without signing in and are visible
  to everyone standing in front of the sign. Choose the location and, for
  boards, the groups accordingly.

These statements are also in the
[data register](settings.md#data-register-and-privacy-page) of the privacy
page.

## Hardware and operation

Which panels, firmware and network rules (TCP 443 only) are needed, and
how to flash, mount and change batteries, is in the
[door signs guide in the repository](https://github.com/virtUOS/ausleihbar/blob/main/docs/door-displays.md).
The server needs no new service, no new environment variable and no new
cron job for this.
