---
title: Course pools (LMS)
description: For admins and lecturers — connect an LMS such as Moodle, link courses to a pool, what participants get and how non-public pools show up on the start page.
---

# Course pools (LMS)

Lecturers often own items that they only want to lend to the participants
of their courses. For this, Ausleihbar is an **LTI 1.3 tool**: whoever
opens Ausleihbar from a linked course in the learning management system
(LMS, e.g. Moodle, Stud.IP or ILIAS) can see and book the course's pool.
Nothing happens until an LMS is registered. The participants' side is
described under [Signing in](../guide/sign-in.md#from-a-course-in-your-lms).

## Connecting an LMS (admins)

Administration → **Connections** → **LMS platforms** (`/admin/lms`).

![The “LMS platforms” page: at the top the switch “Lecturers may create their own pools”, below it the tool endpoints login URL, launch/redirect URL and keyset URL with copy buttons, and the public key](../bilder/admin-lms.png)

- **Tool endpoints:** initiate login URL, launch/redirect URL, keyset URL
  (JWKS) and the public key — you enter these values when registering the
  tool in the LMS. Every value has a copy button.
- **Create registration link:** the most convenient way for Moodle. The
  link is shown **once**, is valid for seven days and can be used once;
  the LMS administrator enters it as the tool URL and the platform is
  created automatically. You can revoke open links in the list.
- **Platforms:** without a registration link you create the platform with
  **New platform** (issuer, client ID, deployment IDs and the URLs the LMS
  names after registration). With **Link accounts by email**, Ausleihbar
  attaches a launching person to an existing SSO account with the same
  email address — only sensible if the LMS verifies addresses.
- **Lecturers may create their own pools:** the switch is **off** by
  default. Then an admin creates the pool and makes the lecturer a lender
  ([People and access](people.md)); the lecturer only links courses. When
  it is on, a lecturer can create a pool of their own when opening
  Ausleihbar from the course.

The steps in the LMS — registering the tool, launching in a **new
window**, passing on the launcher's name and email — and the server setup
are in the [installation guide](../installation.md), section “LMS course
pools (LTI 1.3)” (§ 6.3).

## Linking a course (lecturers)

When a lecturer opens Ausleihbar from a course that is not linked yet,
they land on the **Link course** page.

![The “Courses of Media practice seminar” page in the lending desk: the pool is marked “Personal”, the table shows the course “Media practice, winter term 2026/27” with platform, member count, date and an “Active” switch](../bilder/kurs-pool.png)

- **Link one of your pools:** choose a pool you are a lender of and click
  **Link**.
- **Create your own pool:** only if the administration has allowed it.
  Enter the **Name of the pool** and click **Create pool and link it**.
  Afterwards enter office hours in the pool — without them nobody can
  book.
- **Continue to the lending desk** takes you to your pools.

If the course is already linked, the launch goes straight to the pool, as
for participants; there you see **Edit course link** while you are signed
in from the course. A pool that a lecturer creates themselves is a
**personal pool**. They are its lender and change only the pool's
settings (name, texts, address, contact, opening hours, lead time, booking
horizon, lending durations, notifications); active status, access groups
and deleting stay with the administration.

Under Lending desk → Bookings & handout → **Pools & courses** (and on the
pool under **Courses**) you see per course the **Platform**, the number of
**Members** and the date it was linked. The **Active** switch takes a
course's access away: a switched-off course keeps its members, and when you
switch it on again they have access again. Deleting removes the link and
its course group.

## What participants get

- Whoever opens the course gets an account if needed and becomes a member
  of the **course group**, so course participants can book the pool.
  Membership comes only from a launch from the course; the participant
  list is not synchronized. When the link ends, access ends; existing
  bookings stay.
- A course group gives **additional** access only. It never opens a pool
  to everyone and never closes one: a pool that is open to all signed-in
  people stays open.
- A launch never makes anyone a lender or admin, and information from the
  LMS never feeds the [claim rules](access-groups.md) of access groups.
- A course that is not linked, or only inactively, gets no account:
  participants see **This course is not linked to Ausleihbar yet**.

## Personal pools and the start page

Personal pools do not automatically get the group **“Alle Angemeldeten”**
(“all signed-in users”, a system group whose name is not translated); they
are visible only to the course groups, lenders and admins. An admin can add
the group in the pool form ([Pools](catalog.md#pools)).

Pools that an admin reaches only through their role — such as lecturers'
course pools — appear on their start page separately under **Restricted
pools**, not in the pool switcher. For everyone else nothing changes.

!!! note "Privacy"
    On launch the LMS sends name, email address and course details;
    Ausleihbar stores them on the account, plus the link to the platform
    and the course group. Launch data sits briefly in the cache and is
    cleaned up daily. Exactly what is stored is listed in the
    [data register](settings.md#data-register-and-privacy-page) of the
    privacy page.
