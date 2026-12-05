---
title: Setting up desks
description: Switch desksharing on for a pool and build the structure — buildings, floors, floor plans, rooms, places, assignment to a pool, access and equipment.
---

# Setting up desks

Besides lending, Ausleihbar has a **Desks** area: desks and meeting rooms
are booked by the hour ([how staff book them](../guide/desks.md)). This
page describes how to switch it on for a **pool** and build the structure.
For day-to-day running, see the settings and reports on
[Running desks](desk-operation.md). In this area the user interface calls a
pool a *department*; the German interface uses **Pool** throughout.

## Who may do what

Desks have three roles with different rights:

**Admin**
:   May do everything: switch desksharing on, edit buildings, floors and
    floor plans, create and delete rooms, assign rooms and places to a
    pool, change the name pattern.

**Lenders of the pool** (department admins)
:   Manage their pool: edit the settings and the rooms and places of their
    pool, add places in their rooms, access groups, equipment, statistics,
    QR labels, absences. They create neither floors nor rooms and assign
    nothing.

**Assistants**
:   One group per pool (e.g. the secretariat). They book for others and
    enter absences but manage nothing. More under
    [Running desks](desk-operation.md#assistants-and-administration-in-daily-use).

Whoever looks after a pool as a lender is automatically its department
admin; the administration grants that role as in lending, through the
"Verleiher ‹Pool›" (lender group) [access group](people.md#access-groups).

## Switching desksharing on

Desksharing is set **per pool** and is off at first. A pool may switch it
on only if it has at least one **access group**: only its members (and the
pool's lenders) can then book desks and meeting rooms. There is no
campus-wide list of names.

1. Create the pool and give it an access group under
   [Pools](catalog.md#pools). The **Everyone signed in** group and LMS
   course groups don't count: "Everyone signed in" opens only lending on a
   pool, never the desks.
2. As an admin, open **Desks** in the area switcher. If no pool has
   desksharing yet, you land on the **Set up desksharing** page
   (`/desks/setup`): choose the **Pool** and switch desksharing on. For
   further pools, the **Settings** tab later offers **Enable desksharing for
   another pool**.
3. Then set up buildings, floors and rooms (see below).

Lenders can also switch desksharing on for their own pool on the
**Settings** tab with **Desksharing is enabled**. Without an access group
the page says: "Enabling needs at least one access group on the department
(pool)." The first assignment of a room to a pool also switches desksharing
on if the pool has an access group; otherwise it is refused. A pool with
desksharing never stays without an access group.

The **Desk administration** has the tabs **Places**, **Settings**,
**Absences**, **Statistics** and **QR labels**. Lenders and admins see all
of them; assistants only **Absences**. If you look after several pools,
choose the **Pool** at the top.

## The structure: building, floor, room, place

Everything hangs in a hierarchy: **building** → **floor** → **room** →
**place**. Buildings and floors belong to the whole university, not to one
pool: if two pools share a floor, it exists once, with one floor plan.
Pools get **rooms** in it, or single **places**
(see [Assigning to a pool](#assigning-to-a-pool)).

![The Places tab: building “D” and floor “1. OG”, the “Floor plan” card with “Edit plan” and rooms D/1.01 and D/1.02 with their places and pool badges](../bilder/arbeitsplaetze-plaetze.png)

On the **Places** tab you choose the **Building** and **Floor** at the top;
below are the **Floor plan** card and the floor's **Rooms**, each room
expandable to its places. **+ Setting** creates buildings and floors.

### Buildings

**+ Setting** → **New building**: enter a short **Building code** (e.g. "15"
or "AX", unique regardless of case), optionally a **Description** and the
**Address**.

Lenders may add buildings too. Only admins may change and delete them, and
only a building without floors can be deleted. For lenders, a new building
appears only once it has a floor with rooms of their pool.

### Floors

**+ Setting** → **New floor** (admins only): choose the building, name the
floor (unique per building, e.g. "1. OG") and, if needed, set a **Position
(order)**. The floor's actions menu lets you edit, **deactivate** or delete
it.

!!! warning "Deactivating has consequences"
    **Deactivating** a floor retires its places and **cancels upcoming
    bookings**. Deleting works only for a floor without rooms. Lenders see
    only floors where their pool has rooms or places.

### Drawing the floor plan

Every floor has exactly one floor plan, shared by all pools. The **Floor
plan** card says whether a plan is drawn, how many places are already on it
and whether a scale is set. **Create plan** or **Edit plan** opens the
editor. It needs a larger screen (computer or tablet).

![The plan editor: drawing tools on top, three rooms with round place symbols, doors and windows, template and scale on the right](../bilder/arbeitsplaetze-plan.png)

The drawing tools at the top:

- **Select and move**,
- **Rectangular room** (drag diagonally; corners dock onto neighboring
  rooms) and **Room outline** (click the corners, double-click to close),
- **Insert corner** on a room edge, **Wall**, **Door** and **Window** (on
  room edges or, for doors, by clicking both ends of the opening),
- **Text label** and **Place symbol**: choose a place, then click its
  position on the plan,
- **Set scale**: click the two ends of a known distance and enter its
  length in meters.

There are also **Undo**, **Redo** and zoom. **Save** stores the plan. On
the right you can **Upload template** (e.g. a scanned evacuation plan) to
trace over; the template is visible only in the editor, staff see the drawn
plan. **Snap to 10 cm grid** helps while drawing; hold Alt to place
elements freely.

Shapes, scale and template can be edited **by admins only**. Lenders can
open the editor too but can only move the **symbols of their own places**.

### Creating rooms

Admins create rooms: **Add** → **Add rooms**.

- **How many rooms**: **One room** or **Several rooms**. For several, give a
  **Name prefix** (e.g. "Room ") and the number range **From** … **To**.
- **Kind**: **Office** or **Meeting room area**.
- **Department (optional)**: the pool the room's places belong to by
  default, or **No department**.

**Preview** shows what will be created and what is skipped because the name
already exists on the floor (regardless of case). **Create** creates the
rooms.

The room's menu lets you edit it (**Edit room**: name, kind, access groups,
**Active (bookable)**) or delete it. A room without booking history is
removed for good; otherwise it is only **deactivated**: its places are
retired and upcoming bookings are cancelled.

### Creating places

Lenders create places in the rooms of their pool, admins in all rooms:
**Add** → **Add places**.

- Choose the **Rooms**, the **Places per room** (1 to 50), the **Kind**
  (**Desk** or **Meeting room**) and, for meeting rooms, the **Capacity
  (persons)**.
- **Preview** shows the names, **Create** creates the places.
- With **Single place with its own name** you choose the name yourself.

Ausleihbar suggests names by the **Place name pattern** (**Settings** tab,
admins only, applies to all pools): **Letters** (`15/201 A`, `15/201 B` …,
the default) or **Numbers** (`15/201-1`, `15/201-2` …). New places continue
the room's name; existing names are skipped. Place names are unique per
building.

**Edit place** (menu on the place) lets you set:

- **Room**, **Kind** and **Capacity (persons)**,
- **Equipment** (see below),
- **Who may book** (see [Access](#access-who-may-book)),
- **Special place**: it is reported individually in the
  [statistics](desk-operation.md#statistics) instead of only as a quota.
  Meant for scarce special places, e.g. a video editing station.
- **Fixed owner (optional)**: a fixed desk is reserved for this person
  whenever they are present; during an
  [absence](desk-operation.md#entering-absences-for-others) others can book
  it. They must be a member of the pool; meeting rooms have no fixed owner.
- **Active (bookable)**.

!!! note "Fixed desks are never special places"
    "A fixed desk cannot be a special place" — and vice versa. Otherwise the
    place's individual figures would reveal the owner's absence days. The
    database prevents the combination.

**Delete place** removes a place without booking history for good;
otherwise it is only retired, upcoming bookings are cancelled and the
people informed. **Regenerate QR code** gives a place a new code; the
**printed sticker stops working** and must be replaced
([QR labels](desk-operation.md#qr-labels)).

## Assigning to a pool

A room or place without a pool is **unassigned**: it can't be booked, is
invisible to members and missing from every statistic. Only admins may
assign.

- A **room** has a default pool and passes it on to all its places that
  follow it. A **place** may deliberately **differ** (badge **differs**); it
  then keeps its own pool. New places inherit their room's pool.
- Select rooms or places and choose **Assign department** in the selection
  bar (or **Assign department…** in a room's menu). Badges on the rows show
  the state: the pool, **without department**, **mixed** or **Other
  department**.
- In the dialog you choose the **Department** or **No department (remove
  assignment)**. **Places follow their room again** removes deviations. You
  can also create a new pool.
- The dialog can optionally add **Access groups of the pool** and **Admin
  groups of the pool**. Both are **only added here, never removed**
  (removing is done in the pool form because lending uses the same groups).
  Members of an admin group also become lenders of the pool.

!!! info "Running bookings"
    If a place is moved or its assignment removed, **existing bookings and
    series run on until they end** — nothing is canceled or emailed.
    Statistics and retention always count a booking for the pool it was made
    in. A fixed owner stays assigned until an admin deliberately removes
    them.

## Access: who may book

Which people see a pool and its places is set by its **access groups**. For
single rooms and places you can be more specific:

- **Rooms** have default groups (room menu → **Access groups…**). Their
  places **follow** them as long as they have none of their own ("Like the
  room"). Lenders change this for rooms and places of their pool, admins
  also for many at once through the selection bar.
- A **place** can have its own groups (**Who may book** in the place form).
  **Places follow their room again** resets it.
- Without a group every member of the pool may book; with groups only their
  members — **also people outside the pool**.

!!! warning "Removing groups can end bookings"
    "Removing groups can end bookings of people who lose access." Check who
    is affected first.

**Guests.** Whoever reaches a place only through its own group but doesn't
belong to the pool sees exactly that place — no other places and no room
neighbors — and assistants don't book for them. This suits, for example, a
place shared with another institute.

**"Everyone signed in" on a room or place** opens it to everyone signed
in. These people see only the occupancy ("Occupied"), never names, comments
or fixed owners. On the pool itself the same group opens only lending,
never the desks. The group is offered in the pickers but never
preselected.

## Equipment

Equipment (sockets, second monitor, height adjustment …) is a **shared
catalog for all pools**. You maintain it at the bottom of the **Settings**
tab, section **Equipment**, with **New equipment**, and assign it to places
in the place form. Staff filter by it in the overview.

Lenders add new equipment. **Description and pictures** are maintained,
changed and deleted by admins only, and only equipment that no place uses
any more can be deleted ("This equipment is still in use.").

## Next

- [Running desks](desk-operation.md): business hours, release, booking
  window, assistants, statistics and privacy.
- [Booking desks](../guide/desks.md): the staff view.
