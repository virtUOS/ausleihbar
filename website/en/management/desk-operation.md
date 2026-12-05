---
title: Running desks
description: Steering desksharing day to day — business hours, releasing unused bookings, booking window, assistants, absences, QR labels, statistics, retention and privacy.
---

# Running desks

Once the structure is [set up](desk-setup.md), you steer operations in
**Desks** → **Desk administration**. What staff see is described under
[Booking desks](../guide/desks.md). Who may do what: the **settings**, the
**statistics** and the **QR labels** are for the lenders of the pool and
admins; **absences** and booking for others are also open to
**assistants**.

## A pool's settings

![The Settings tab: “Desksharing in this department” with the checkbox ticked, the assistant group and business hours per weekday](../bilder/arbeitsplaetze-einstellungen.png)

On the **Settings** tab every value applies **per pool**. Changes take
effect after **Save settings**.

### Business hours

Under **Business hours** you set per weekday whether the pool is **Open**
and from when to when — in **whole hours between 06:00 and 20:00**.
Default: Monday to Friday 06:00 to 20:00, weekend closed. Closed days
cannot be booked. Public holidays and
[block days](settings.md#block-days-and-public-holidays) that apply to the
whole system or to the pool also close the desks and release existing
bookings.

### Releasing unused bookings

So that reserved but unused places don't stay blocked, staff check in
([how](../guide/desks.md#checking-in)). What happens without a check-in you
set **separately for desks and meeting rooms**:

**Grace period, scarce (minutes)**
:   Default **15**. After this time a booking without check-in is
    **released**, but only if places of that kind are scarce.

**Grace period, normal (minutes)**
:   Default **60**. If places are not scarce, the booking counts as
    **Potentially free** after this time: the person keeps the place, gets a
    reminder, and it is released as soon as places become scarce.

**Scarce when fewer than … are free**
:   Default **2**. With fewer free places of that kind in the pool, places
    count as scarce.

A booking released this way or never checked in counts once as a "no-show"
in the statistics — only as a total, never per person. Someone who is
**late** postpones the check with "I'll be late"; someone using
their **own fixed desk** needn't check in.

!!! note "Runs in the background"
    A regular background job (`desks_tick`, every 5 minutes) does the
    release. Without it bookings are neither released nor marked "Potentially
    free"; setup is in the [installation guide](../installation.md).

### Booking window and advance booking

So that nobody blocks places for a whole year, staff book within a
**booking window** (section **Booking window**):

**Cycle length (months)**
:   1, 2, 3, 4, 6 or 12; default **3**. Cycles start on 1 January, so the
    default gives quarters. Bookings are possible **until the end of the
    current cycle**.

**Transition before the next cycle (weeks)**
:   Default **4**, at most 26 and shorter than a cycle. This many weeks
    before a cycle ends, the **next cycle** opens too. There is no quantity
    limit within it.

**Advance booking up to (months ahead)**
:   Default **12** (1 to 24, at least the cycle length). Beyond the window
    each person may still book single days — up to this horizon, further
    limited by the pool's **Max booking horizon**
    ([Pools](catalog.md#pools)).

**Advance booking: days per person** / **places per day**
:   Default **15** days (1 to 366) and **10** places per day (1 to 50), per
    person and pool, desks and meeting rooms together. Upcoming bookings and
    open release requests are counted.

Ausleihbar checks window and quota on **every** booking path (single,
multi-day, series and quick booking), not only in the form. **Exempt** are
moving, swapping and rebookings by the system (e.g. after a defect).
Existing bookings beyond the window, such as old series, stay but count
too. **Series** reach only to the end of the open window and can be
extended once the window has moved on; staff get an email reminder 28 and 7
days before a series ends.

When **assistants or lenders book for others**, exceeding the window or
quota gives a **warning** instead of a refusal. The advance-booking horizon
always applies.

### Assistant group and status texts

**Assistant group**
:   Choose the group whose members may book for others and enter absences
    ("No assistants" turns it off). Ordinary access groups and the lender
    groups of other active pools are offered, such as the lending team of a
    secretariat. "Everyone signed in" and course groups can't be chosen;
    the pool's own group would add nothing since its members administer the
    pool anyway.

**Status texts**
:   The list to choose from for the voluntary
    [status](../guide/desks.md#status) ("At lunch" …), at
    most 20 texts of up to 30 characters each. Whoever has a place today
    can pick from it or type their own text.

## Assistants and administration in daily use

The three roles in operation:

| | Admin | Lenders of the pool | Assistants |
| --- | --- | --- | --- |
| Book for another person | yes | yes | yes |
| Enter and delete absences | yes | yes | yes |
| Move or cancel others' bookings | yes | yes | no |
| See past days in the overview | yes | yes | no |
| Settings, statistics, QR labels | yes | yes | no |

Whoever booked for another person can change or cancel that booking or
series only while still an assistant or admin of the pool; the person is
notified.

Lenders and admins see the **Manage reservations** button on a day in the
overview. With it they **move** a booking to a free place of the same kind
that the person may book, or, as an exception, **cancel** it with a
**mandatory reason**; a booking already under way is released from the
current hour. The person is notified by email each time. Administration
acts on the booking and doesn't see hidden names (see
[Privacy](#privacy-and-retention)).

## Entering absences for others

On the **Absences** tab (also for assistants), **Mark someone absent**
takes a **Person** and a period. The person's bookings in that period are
released, and their fixed desk is open to others. **No reason is stored** —
only the period. The **Current and upcoming absences** list shows running
and future entries; past ones no longer appear here.

Deleting an absence does **not restore** places that were already released.
If others booked the person's fixed desk in the meantime, those bookings
stay valid; Ausleihbar reports how many there are.

## QR labels

Every place has a QR code. Scanning it checks the person into their booking
or books a free place spontaneously
([how](../guide/desks.md#checking-in)). On the **QR labels** tab you print
the labels: choose the **Pool** and the **Format** — label tape (Brother
P-touch, 24 or 36 mm), rolls (Brother QL, DYMO) or an **A4 sheet (cut out)** — and print all places of the pool. Each label reads "Scan to book or
check in".

If you regenerate a place's code (menu on the place on the **Places** tab),
the printed sticker becomes invalid and must be replaced.

## Statistics

![The statistics: period selection and CSV download, figures for desks and meeting rooms, below an occupancy heatmap by weekday and hour for each](../bilder/arbeitsplaetze-statistik.png)

The **Statistics** show how many places are actually needed. **Only the
lenders of the pool and admins** see them. Period: **30 days**, **90
days**, **12 months** or **Custom period** (up to five years); **Download
CSV** exports the same figures.

For each kind (**Desks**, **Meeting rooms**) you see:

- **Booked (h)**, **Checked in (h)**, **No-shows** (count and hours),
- **Released (h)** and **Rebooked after release (h)**,
- **Assigned (h, fixed desks)**: the target hours of fixed desks,
- the **Occupancy by weekday and hour** as a heatmap in percent.

!!! info "What the statistics never show"
    They read **no people**: there are no figures per person and no
    attendance list, and a booking's holder isn't even queried. **Standard**
    desks and meeting rooms appear only as a **quota per kind**, never per
    single place. Only places flagged as a **Special place** are listed
    individually in the **Special places** table — so the pool can decide on
    an expansion. **Fixed desks** are never special and count only toward
    the quota.

    For long-past periods the assigned hours are overestimated, because
    absences are deleted after the retention period and can no longer be
    subtracted.

## Privacy and retention

Desksharing is built so that it allows **no performance or behavior
monitoring**. The rules in plain words:

**Who sees whom.** Members of a pool see who booked **desks**. Everyone can
switch that off for themselves
([hiding your name](../guide/desks.md#privacy-hiding-your-name)). Name and
comment at desks are then hidden from **everyone else**, including
assistants, lenders and admins; they see "Booked" or "Person (hidden)" and
act on the booking without seeing the name. You choose a person in the
**For another person** and **Mark someone absent** forms by typing their name
yourself. **Meeting rooms** always show holder and comment. Whoever reaches
a place only through "Everyone signed in" sees only the occupancy. A
voluntary status follows the name. Door signs and info displays don't show
hidden names either.

**What is not stored.** No absence reason, no location tracking, no
automatic presence detection — presence arises only through a deliberate
action (check-in) or the booking. Absences are seen only by the person
themselves, the assistants and the administration of the pool, never by
colleagues.

**Retention.** The value **Anonymise reservation holders after (days)** in
the **Retention** section applies per pool; default **90 days**. A daily
background job (`desks_daily`) tidies up:

- For bookings and series, **person, booker and comment** are removed that
  many days after the end; the booking remains without personal reference
  for the statistics. For **desks of people who hide their name** this
  happens right after the end.
- **Absences** are deleted after the end plus the retention period (the
  shortest applies if the person belongs to several pools), swap and release
  requests as soon as their booking ended longer ago than that.
- A **status** disappears at the end of the day at the latest.
- The statistics totals remain, without personal reference.

The daily tidy-up and the daily summary email (from `DESKS_SUMMARY_HOUR`,
default 7 a.m.) run in the same job; without it, personal data of past
bookings is not removed. Setup: [installation guide](../installation.md).

!!! note "Privacy page and register"
    Ausleihbar's privacy page draws its statements about desksharing from the
    register of personal data; the administration confirms changes to it
    under **Administration**. For the conversation with the staff council,
    the repository has the summary `docs/desksharing-personalrat.md`
    (German).
