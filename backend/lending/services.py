# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Availability computation and reservation creation (ADR-0006)."""
import calendar
import uuid
from collections import OrderedDict, defaultdict
from datetime import datetime, time, timedelta

import holidays as holidays_lib

from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import F, Max
from django.utils import timezone
from django.utils.translation import gettext as _

from catalog.models import Product, Resource, ResourceDefect, ResourcePool

from .durations import (
    DurationLimitError,
    fits,
    limit_message,
    limits_by_pool,
    limits_for_resources,
    period_length,
)
from .models import (
    SELF_SERVICE_ITEM,
    Block,
    Booking,
    BookingItem,
    CartSetting,
    HolidaySetting,
)
from .opening import WEEKDAY_KEYS
from .opening import within_opening_hours as _within_opening_hours


def _blocks_overlapping(start, end):
    """Block rows overlapping [start, end) as plain dicts."""
    return list(
        Block.objects.filter(period__overlap=DateTimeTZRange(start, end)).values(
            "resource_id", "product_id", "resource_pool_id", "period"
        )
    )


def _blocked_ids(resource_rows, blocks):
    """Resource ids blocked by any of ``blocks``.

    ``resource_rows`` is an iterable of (id, product_id, resource_pool_id).
    A resource is blocked if a system block exists, or its pool/product/itself
    is blocked.
    """
    has_system = False
    blocked_pools, blocked_products, blocked_res = set(), set(), set()
    for block in blocks:
        if block["resource_id"] is not None:
            blocked_res.add(block["resource_id"])
        elif block["product_id"] is not None:
            blocked_products.add(block["product_id"])
        elif block["resource_pool_id"] is not None:
            blocked_pools.add(block["resource_pool_id"])
        else:
            has_system = True
    return {
        rid
        for rid, product_id, pool_id in resource_rows
        if has_system
        or rid in blocked_res
        or product_id in blocked_products
        or pool_id in blocked_pools
    }


def _pool_closed_map(pool_ids):
    """Map pool id -> set of closed weekdays (0=Mon … 6=Sun)."""
    return {
        pid: set(weekdays or [])
        for pid, weekdays in ResourcePool.objects.filter(id__in=pool_ids).values_list(
            "id", "closed_weekdays"
        )
    }


def _pool_lead_map(pool_ids):
    """Map pool id -> required lead time in hours before pickup."""
    return dict(
        ResourcePool.objects.filter(id__in=pool_ids).values_list(
            "id", "lead_time_hours"
        )
    )


def _lead_blocked_ids(resource_rows, pool_lead, start, now):
    """Resource ids whose pool lead time isn't met for a pickup at ``start``.

    A pool with ``lead_time_hours`` requires the pickup to be at least that many
    hours from ``now``; earlier pickups are not bookable for those resources.
    """
    return {
        rid
        for rid, _product_id, pool_id in resource_rows
        if pool_lead.get(pool_id, 0)
        and start < now + timedelta(hours=pool_lead[pool_id])
    }


def add_months(d, months):
    """Add ``months`` calendar months to a date, clamping the day if needed."""
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


def _pool_horizon_map(pool_ids):
    """Map pool id -> max booking horizon in months."""
    return dict(
        ResourcePool.objects.filter(id__in=pool_ids).values_list(
            "id", "max_booking_months"
        )
    )


def _horizon_blocked_ids(resource_rows, pool_horizon, start, now):
    """Resource ids whose pool booking horizon is exceeded by ``start``.

    A pickup further in the future than the pool's ``max_booking_months`` from
    today is not bookable (concept §3.5). A horizon of 0 means no limit.
    """
    today = timezone.localtime(now).date()
    pickup_day = timezone.localtime(start).date()
    blocked = set()
    for rid, _product_id, pool_id in resource_rows:
        months = pool_horizon.get(pool_id) or 0
        if months and pickup_day > add_months(today, months):
            blocked.add(rid)
    return blocked


def _closed_resource_ids(resource_rows, pool_closed, weekdays):
    """Resource ids whose pool is closed on any of ``weekdays``."""
    return {
        rid
        for rid, _product_id, pool_id in resource_rows
        if pool_closed.get(pool_id, set()) & weekdays
    }

# Default hold (minutes) used when no CartSetting row exists yet.
HOLD_MINUTES = 30


def cart_hold_minutes():
    """How long a cart holds its slots before expiring (admin-configurable)."""
    return CartSetting.load().hold_minutes


def release_expired_holds():
    """Free the slots of expired carts.

    A cart holds its slots via active booking items. The no-overlap exclusion
    constraint only looks at ``is_active`` (it cannot join to ``expires_at``),
    while availability already treats an expired cart as free. Cancelling
    expired carts keeps both views consistent. Returns the number released.
    """
    now = timezone.now()
    expired = Booking.objects.filter(
        status=Booking.Status.CART, expires_at__lt=now
    )
    ids = list(expired.values_list("id", flat=True))
    if not ids:
        return 0
    BookingItem.objects.filter(booking_id__in=ids, is_active=True).update(
        is_active=False
    )
    Booking.objects.filter(id__in=ids).update(status=Booking.Status.CANCELLED)
    return len(ids)


def cancel_uncollected_bookings(dry_run=False):
    """Cancel reservations that were never collected and are fully in the past.

    A PENDING/CONFIRMED booking whose items were never handed out and whose
    latest booked period has elapsed is a no-show: it needlessly held its slots
    for the whole period (issue #45). Cancelling frees the slots and marks the
    booking cancelled (history is kept). Open-ended bookings (no end) and
    anything already picked up are left untouched. Idempotent; safe to schedule.

    Self-service on-site items (#116) are never handed out, so in a CONFIRMED
    booking they are no sign of a no-show: only the desk items are judged.
    When such a booking also holds active self-service items, or any item
    was already used and closed (a returned loan item or a self-service item
    closed on an earlier run), only its uncollected desk items are dropped
    (deactivated, never handed out); the booking itself stays and rolls up
    (RETURNED once nothing is left open; open self-service items are closed
    as used by :func:`complete_self_service_items`). A PENDING booking was never
    confirmed, so it is cancelled as a whole either way.

    Returns the number of bookings affected — fully or partly cancelled (or
    that *would* be, for a dry run).
    """
    now = timezone.now()
    candidates = Booking.objects.filter(
        status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED]
    ).prefetch_related("items__resource__product")
    to_cancel = []
    partial = {}  # booking id -> (booking, desk item ids to drop)
    for booking in candidates:
        all_items = list(booking.items.all())
        active = [i for i in all_items if i.is_active]
        if booking.status == Booking.Status.PENDING:
            desk, self_service = active, []
            used = False
        else:
            desk = [i for i in active if not i.is_self_service]
            self_service = [i for i in active if i.is_self_service]
            # Any position already used and closed — a returned loan item or a
            # self-service item closed on an earlier run: the booking was a
            # real lending, so only its uncollected desk items are dropped.
            used = any(i.handed_out_at for i in all_items if not i.is_active)
        if not desk:
            continue
        # Anything already picked up (or returned) is a real lending, not a no-show.
        if any(i.handed_out_at or i.returned_at for i in desk):
            continue
        uppers = [i.period.upper for i in desk if i.period and i.period.upper]
        # Skip open-ended bookings (an item without an end never "expires" here).
        if len(uppers) != len(desk):
            continue
        if max(uppers) <= now:
            if self_service or used:
                partial[booking.id] = (booking, [i.id for i in desk])
            else:
                to_cancel.append(booking.id)
    count = len(to_cancel) + len(partial)
    if not count or dry_run:
        return count
    with transaction.atomic():
        if to_cancel:
            BookingItem.objects.filter(
                booking_id__in=to_cancel, is_active=True
            ).update(is_active=False)
            Booking.objects.filter(id__in=to_cancel).update(
                status=Booking.Status.CANCELLED
            )
        for booking, item_ids in partial.values():
            BookingItem.objects.filter(id__in=item_ids).update(is_active=False)
            # Rolls up to RETURNED when the self-service part is already
            # closed; otherwise unchanged until it is.
            booking._sync_status()
    return count


def complete_self_service_items(now=None, dry_run=False):
    """Close self-service items (#116) whose period has ended.

    On-site items without desk hand-out are never handed out; once their
    booked period is over they count as used: handed out at the period's
    start, returned at its end (so stats see them), and their slot is freed.
    Only confirmed bookings (CONFIRMED/HANDED_OUT); open-ended items are
    skipped. Check-in items count only once checked in (handed out at the
    check-in); unchecked ones are left to the release job
    (:func:`lending.checkin.release_due_items`). Idempotent. Returns the
    number of items closed (or that would be).
    """
    now = now or timezone.now()
    items = [
        item
        for item in BookingItem.objects.filter(
            SELF_SERVICE_ITEM,
            is_active=True,
            handed_out_at__isnull=True,
            booking__status__in=[Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT],
            period__endswith__lte=now,
        )
        # Check-in items nobody checked in belong to the release job.
        .exclude(checkin_required=True, checked_in_at__isnull=True)
        .select_related("booking")
        if item.period and item.period.upper
    ]
    if dry_run or not items:
        return len(items)
    bookings = {}
    with transaction.atomic():
        for item in items:
            _close_self_service_item(item, item.period.upper)
            bookings[item.booking_id] = item.booking
        for booking in bookings.values():
            booking._sync_status()
    return len(items)


def _close_self_service_item(item, end):
    """Close a self-service item as used (#116, #167): handed out at its
    check-in (the real start) or else its period's start, returned at
    ``end``; frees its slot. Shared by the nightly close (``end`` = period
    end) and ending a use early (``end`` = now)."""
    item.handed_out_at = item.checked_in_at or item.period.lower or end
    item.returned_at = end
    item.is_active = False
    item.save(update_fields=["handed_out_at", "returned_at", "is_active"])


_END_USE_STATUSES = (Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT)


def end_self_service_use_error(item, now=None):
    """Why ``item`` can't be ended early (#167), or ``None`` if it can.

    Endable: a self-service item, still open (active, never closed), whose
    period has started, in a confirmed/handed-out booking — and, for a
    check-in item, already checked in. Returns the key
    ``"not_started"`` (before the start — use the cancel flow) or
    ``"not_endable"`` (anything else, including a period that is already
    over).
    """
    now = now or timezone.now()
    if (
        not item.is_self_service
        or not item.is_active
        or item.handed_out_at is not None
        or item.booking.status not in _END_USE_STATUSES
        # A check-in item is only in use once checked in (spec §6.3).
        or (item.checkin_required and item.checked_in_at is None)
        or not item.period
        or item.period.lower is None
        # Over already: the nightly close owns it (returned_at never exceeds
        # the booked end).
        or (item.period.upper is not None and now >= item.period.upper)
    ):
        return "not_endable"
    if item.period.lower > now:
        return "not_started"
    return None


def can_end_self_service_use(item, now=None):
    """True if the running self-service use ``item`` may be ended now (#167)."""
    return end_self_service_use_error(item, now) is None


def end_self_service_use(item, now=None):
    """End a running self-service use early (#167): close ``item`` as used now
    and free the rest of its period. Raises ``ValueError`` with the key from
    ``end_self_service_use_error`` if it isn't endable."""
    now = now or timezone.now()
    with transaction.atomic():
        # Lock the booking first (same order as cancel_items_by_team and the
        # release run, so they cannot deadlock); this also serializes the
        # status rollup of concurrent ends of its last items. Then re-read
        # the item under a row lock so a concurrent end/nightly close can't
        # close it twice.
        booking = Booking.objects.select_for_update().get(pk=item.booking_id)
        item = (
            BookingItem.objects.select_for_update(of=("self",))
            .select_related("booking", "resource__product")
            .get(pk=item.pk)
        )
        error = end_self_service_use_error(item, now)
        if error:
            raise ValueError(error)
        _close_self_service_item(item, now)
        booking._sync_status()
    return item


def _occupying_items(product, start, end):
    """Active booking items of a product overlapping [start, end).

    Items in an expired cart are treated as free (their hold has lapsed).
    """
    now = timezone.now()
    return (
        BookingItem.objects.filter(
            resource__product=product,
            is_active=True,
            period__overlap=DateTimeTZRange(start, end),
        )
        .exclude(
            booking__status=Booking.Status.CART,
            booking__expires_at__lt=now,
        )
    )


def lent_out_resource_ids(resource_ids, exclude_booking_id=None):
    """Ids among ``resource_ids`` that are physically out right now: handed
    out and not returned, whatever their period (overdue ones included)."""
    qs = BookingItem.objects.filter(
        resource_id__in=resource_ids,
        is_active=True,
        handed_out_at__isnull=False,
        returned_at__isnull=True,
    )
    if exclude_booking_id is not None:
        qs = qs.exclude(booking_id=exclude_booking_id)
    return set(qs.values_list("resource_id", flat=True))


def handout_problem(resource, lent_out=frozenset()):
    """Why ``resource`` can't be handed out now (#330): its status
    (``blocked`` / ``defective`` / ``retired``), ``lent_out`` when it is still
    out with someone else, else ``None``."""
    if resource.status != Resource.Status.AVAILABLE:
        return resource.status
    if resource.id in lent_out:
        return "lent_out"
    return None


def swap_options(item):
    """Units of the item's product in its booking's pool that could replace
    its unit for the item's period (#318): available, not booked in the
    period by another item, not out with someone else; inventory order."""
    period = item.period
    busy = set(
        _occupying_items(item.resource.product, period.lower, period.upper)
        .exclude(pk=item.pk)
        .values_list("resource_id", flat=True)
    )
    candidates = Resource.objects.filter(
        product_id=item.resource.product_id,
        resource_pool_id=item.booking.resource_pool_id,
        status=Resource.Status.AVAILABLE,
    ).exclude(id__in=busy | {item.resource_id})
    out = lent_out_resource_ids([r.id for r in candidates], item.booking_id)
    return [r for r in candidates.order_by("inventory_number", "id") if r.id not in out]


def _closed_on_day(rows, date):
    """Resource ids closed on ``date`` (a block or a closed weekday)."""
    day_start = timezone.make_aware(datetime.combine(date, time.min))
    day_end = day_start + timedelta(days=1)
    blocked = _blocked_ids(rows, _blocks_overlapping(day_start, day_end))
    pool_closed = _pool_closed_map({row[2] for row in rows})
    closed_weekday = _closed_resource_ids(rows, pool_closed, {date.weekday()})
    return blocked | closed_weekday


def _lending_unit_delta(product, amount):
    """Turn an integer amount in the product's lending unit into a timedelta."""
    if not amount:
        return timedelta(0)
    if product.lending_type == Product.LendingType.HOURS:
        return timedelta(hours=amount)
    return timedelta(days=amount)


def product_gap_delta(product):
    """The product's minimum gap between bookings as a timedelta (0 -> none)."""
    return _lending_unit_delta(product, product.min_gap or 0)


def _gap_expanded(items, gap):
    """Widen each (resource_id, period) by ``gap`` on both sides so the day/slot
    overlap tests enforce the product's min-gap. A zero gap is a no-op."""
    if not gap:
        return items
    widened = []
    for resource_id, period in items:
        lower = period.lower - gap if period.lower is not None else None
        upper = period.upper + gap if period.upper is not None else None
        widened.append((resource_id, DateTimeTZRange(lower, upper)))
    return widened


def missing_lead_delta(product):
    """The product's 'missing product' notice lead as a timedelta (0 -> none)."""
    return _lending_unit_delta(product, product.missing_notice_lead or 0)


def _available_base(product, pool_ids=None):
    """Available-status resources of ``product``, optionally limited to pools.

    ``pool_ids=None`` means no pool restriction; passing a set restricts to
    those pools (used to enforce pool eligibility, concept §3.4).
    """
    qs = Resource.objects.filter(product=product, status=Resource.Status.AVAILABLE)
    if pool_ids is not None:
        qs = qs.filter(resource_pool_id__in=pool_ids)
    return qs


def available_resources(
    product, start, end, pool_ids=None, ignore_planning=False, check_duration=False
):
    """Return the resources of ``product`` bookable for [start, end).

    A resource is bookable if it is free of overlapping bookings for the whole
    range (widened by the product's ``min_gap`` on both sides, #48 part 2) AND
    its pool is open (no block / closed weekday) on both the pickup day (start)
    and the return day (end) AND the pickup respects the pool's lead time.
    Blocked/closed days *within* the range are bridgeable — the device is
    simply kept over them.

    Results are ordered best condition first, then longest idle (oldest
    ``returned_at``, nulls — i.e. never returned yet — first), then id, so
    allocation picks the best-rated, longest-idle unit (#48 FIFO + #49
    condition).

    ``ignore_planning`` skips the lead-time and booking-horizon limits (lender
    walk-in lending, concept §6.4); overlaps and closed days still apply.

    ``check_duration`` additionally drops units whose effective min/max
    lending duration (device → product → pool, #109) does not admit the length
    of [start, end) — used wherever a concrete period gets allocated/counted.
    """
    base = _available_base(product, pool_ids)
    rows = list(base.values_list("id", "product_id", "resource_pool_id"))
    gap = product_gap_delta(product)
    occupied = set(
        _occupying_items(product, start - gap, end + gap).values_list(
            "resource_id", flat=True
        )
    )
    pickup_day = timezone.localtime(start).date()
    return_day = timezone.localtime(end - timedelta(microseconds=1)).date()
    closed = _closed_on_day(rows, pickup_day) | _closed_on_day(rows, return_day)
    lead_blocked = set()
    horizon_blocked = set()
    if not ignore_planning:
        now = timezone.now()
        pool_lead = _pool_lead_map({row[2] for row in rows})
        lead_blocked = _lead_blocked_ids(rows, pool_lead, start, now)
        pool_horizon = _pool_horizon_map({row[2] for row in rows})
        horizon_blocked = _horizon_blocked_ids(rows, pool_horizon, start, now)
    unfit = set()
    if check_duration:
        unfit = _unfit_ids(product, base, start, end)
    return (
        base.exclude(
            id__in=(occupied | closed | lead_blocked | horizon_blocked | unfit)
        )
        .annotate(last_return=Max("booking_items__returned_at"))
        .order_by("-condition_rating", F("last_return").asc(nulls_first=True), "id")
    )


def _unfit_ids(product, resources, start, end):
    """Ids of ``resources`` whose effective limits reject [start, end) (#109)."""
    length = period_length(product.lending_type, start, end)
    return {
        rid
        for rid, (_pool, low, high) in limits_for_resources(product, resources).items()
        if not fits((low, high), length)
    }


def duration_refusal(product, free, start, end):
    """A :class:`DurationLimitError` for ``free`` units that don't fit the span.

    Names the allowed range of the free units (per pool when they differ).
    """
    length = period_length(product.lending_type, start, end)
    ranges = limits_by_pool(product, free)
    return DurationLimitError(limit_message(product, ranges, length))


def _prefer_fitting(product, candidates, period):
    """The first of ``candidates`` (a queryset; its order kept) whose effective
    duration limits admit ``period`` (#109), else simply the first one.

    For system rebookings (defects, missing units, closures): a fitting unit is
    preferred, but a rebooking is never refused over the limits — the
    borrower's period was accepted already. ``None`` without candidates.
    """
    per_unit = limits_for_resources(product, candidates)
    if not per_unit:
        return None
    length = period_length(product.lending_type, period.lower, period.upper)
    chosen = next(
        (
            rid for rid, (_pool, low, high) in per_unit.items()
            if fits((low, high), length)
        ),
        next(iter(per_unit)),
    )
    return Resource.objects.get(id=chosen)


def allocate_resource(product, start, end, pool_ids=None, exclude_ids=()):
    """The best free unit of ``product`` for [start, end) whose duration limits
    fit (allocation order of :func:`available_resources` kept).

    ``exclude_ids`` skips units already chosen by the caller (e.g. the other
    units of one set line, #93).

    Raises ``ValueError`` when nothing is free, or :class:`DurationLimitError`
    when free units exist but none admits the requested length.
    """
    resource = (
        available_resources(product, start, end, pool_ids, check_duration=True)
        .exclude(id__in=exclude_ids)
        .first()
    )
    if resource is not None:
        return resource
    free = available_resources(product, start, end, pool_ids).exclude(
        id__in=exclude_ids
    )
    if free.exists():
        raise duration_refusal(product, free, start, end)
    raise ValueError(_("This product is not available in the selected period."))


def availability(product, start, end, pool_ids=None):
    """Return total available-status resources and how many are free (and
    admit the period's length, #109)."""
    total = _available_base(product, pool_ids).count()
    free = available_resources(
        product, start, end, pool_ids, check_duration=True
    ).count()
    return {"total": total, "available": free}


def availability_by_pool(product, start, end, pool_ids):
    """Per-pool availability breakdown for [start, end).

    Returns one entry per pool in ``pool_ids`` that holds an available-status
    resource of ``product`` — ``{"pool_id", "total", "available"}`` — ordered by
    the pool's curated position then name. Pools with resources but zero free for
    the range are still included (available=0); pools with no resource for this
    product are omitted. Reuses ``availability()`` per pool so counts match what
    add-to-cart would allocate.
    """
    have = set(
        Resource.objects.filter(
            product=product,
            status=Resource.Status.AVAILABLE,
            resource_pool_id__in=pool_ids,
        ).values_list("resource_pool_id", flat=True)
    )
    if not have:
        return []
    ordered = list(
        ResourcePool.objects.filter(id__in=have)
        .order_by("position", "name")
        .values_list("id", flat=True)
    )
    out = []
    for pid in ordered:
        counts = availability(product, start, end, {pid})
        out.append({"pool_id": pid, "total": counts["total"], "available": counts["available"]})
    return out


def availability_per_day(
    product, start_date, end_date, pool_ids=None, ignore_planning=False
):
    """Available count per day in [start_date, end_date) for a calendar view.

    Fetches the overlapping bookings once and buckets them by day in Python.
    ``ignore_planning`` skips lead time and the booking horizon (walk-in, §6.4).
    """
    rows = list(
        _available_base(product, pool_ids).values_list(
            "id", "product_id", "resource_pool_id"
        )
    )
    available_ids = {row[0] for row in rows}
    total = len(available_ids)

    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    end_dt = timezone.make_aware(datetime.combine(end_date, time.min))
    gap = product_gap_delta(product)
    # Widen the fetch window by the gap so near-boundary bookings just outside
    # [start, end) are returned (mirrors available_resources); _gap_expanded then
    # widens each period so the day bucketing actually counts them (#48 part 2).
    items = list(
        _occupying_items(product, start_dt - gap, end_dt + gap).values_list(
            "resource_id", "period"
        )
    )
    items = _gap_expanded(items, gap)
    blocks = _blocks_overlapping(start_dt, end_dt)
    pool_closed = _pool_closed_map({row[2] for row in rows})
    pool_lead = _pool_lead_map({row[2] for row in rows})
    pool_horizon = _pool_horizon_map({row[2] for row in rows})
    now = timezone.now()

    days = []
    day = start_date
    while day < end_date:
        day_start = timezone.make_aware(datetime.combine(day, time.min))
        day_end = day_start + timedelta(days=1)
        occupied = {
            resource_id
            for resource_id, period in items
            if period.lower < day_end and (period.upper is None or period.upper > day_start)
        }
        day_blocks = [
            b
            for b in blocks
            if b["period"].lower < day_end
            and (b["period"].upper is None or b["period"].upper > day_start)
        ]
        blocked = _blocked_ids(rows, day_blocks)
        closed_today = blocked | _closed_resource_ids(rows, pool_closed, {day.weekday()})
        open_ids = available_ids - closed_today
        # Lead time reduces availability but is not a "closed" day.
        lead_blocked = set()
        horizon_blocked = set()
        if not ignore_planning:
            lead_blocked = _lead_blocked_ids(rows, pool_lead, day_start, now)
            horizon_blocked = _horizon_blocked_ids(rows, pool_horizon, day_start, now)
        free = len(open_ids - occupied - lead_blocked - horizon_blocked)
        # A day beyond every pool's booking horizon is shown as closed (greyed).
        beyond_horizon = bool(available_ids) and available_ids <= horizon_blocked
        days.append(
            {
                "date": day.isoformat(),
                "available": free,
                "total": total,
                "closed": (total > 0 and len(open_ids) == 0) or beyond_horizon,
            }
        )
        day += timedelta(days=1)
    return days


def availability_on_date(product_ids, date, pool_ids=None):
    """Available/total counts for several products on a single day.

    Used by the shop list to show per-product availability for a chosen date.
    One query for resources and one for overlapping bookings.
    """
    day_start = timezone.make_aware(datetime.combine(date, time.min))
    day_end = day_start + timedelta(days=1)

    base = Resource.objects.filter(
        product_id__in=product_ids, status=Resource.Status.AVAILABLE
    )
    if pool_ids is not None:
        base = base.filter(resource_pool_id__in=pool_ids)
    rows = list(base.values_list("id", "product_id", "resource_pool_id"))
    resources_by_product = defaultdict(set)
    for resource_id, product_id, _pool_id in rows:
        resources_by_product[product_id].add(resource_id)

    now = timezone.now()
    gap_by_product = {
        p.id: product_gap_delta(p) for p in Product.objects.filter(id__in=product_ids)
    }
    max_gap = max(gap_by_product.values(), default=timedelta(0))
    occupied_by_product = defaultdict(set)
    overlapping = (
        BookingItem.objects.filter(
            resource__product_id__in=product_ids,
            is_active=True,
            period__overlap=DateTimeTZRange(day_start - max_gap, day_end + max_gap),
        )
        .exclude(booking__status=Booking.Status.CART, booking__expires_at__lt=now)
        .values_list("resource__product_id", "resource_id", "period")
    )
    for product_id, resource_id, period in overlapping:
        gap = gap_by_product.get(product_id, timedelta(0))
        lo = day_start - gap
        hi = day_end + gap
        if period.lower < hi and (period.upper is None or period.upper > lo):
            occupied_by_product[product_id].add(resource_id)

    blocked = _blocked_ids(rows, _blocks_overlapping(day_start, day_end))
    pool_closed = _pool_closed_map({row[2] for row in rows})
    closed = _closed_resource_ids(rows, pool_closed, {date.weekday()})
    pool_lead = _pool_lead_map({row[2] for row in rows})
    lead_blocked = _lead_blocked_ids(rows, pool_lead, day_start, now)
    pool_horizon = _pool_horizon_map({row[2] for row in rows})
    horizon_blocked = _horizon_blocked_ids(rows, pool_horizon, day_start, now)
    unavailable = blocked | closed | lead_blocked | horizon_blocked

    result = {}
    for product_id in product_ids:
        resources = resources_by_product.get(product_id, set())
        occupied = occupied_by_product.get(product_id, set())
        result[product_id] = {
            "total": len(resources),
            "available": len(resources - occupied - unavailable),
        }
    return result


_WEEKDAY_KEYS = WEEKDAY_KEYS


def availability_per_hour(product, date, pool_ids=None, ignore_planning=False):
    """Hourly availability for ``product`` on ``date``, within opening hours.

    Returns one slot per open hour (across the product's pools' opening hours
    for that weekday) with the free/total resource count. Used by the hourly
    booking grid. ``ignore_planning`` skips lead time / horizon (walk-in, §6.4).
    """
    rows = list(
        _available_base(product, pool_ids).values_list(
            "id", "product_id", "resource_pool_id"
        )
    )
    total = len(rows)
    pool_ids = {row[2] for row in rows}
    key = _WEEKDAY_KEYS[date.weekday()]

    ranges = []
    for opening in ResourcePool.objects.filter(id__in=pool_ids).values_list(
        "opening_hours", flat=True
    ):
        ranges.extend((opening or {}).get(key, []) or [])

    slots = {}
    for start_str, end_str in ranges:
        sh, sm = (int(x) for x in start_str.split(":"))
        eh, em = (int(x) for x in end_str.split(":"))
        cur = timezone.make_aware(datetime.combine(date, time(sh, sm)))
        range_end = timezone.make_aware(datetime.combine(date, time(eh, em)))
        while cur + timedelta(hours=1) <= range_end:
            slot_end = cur + timedelta(hours=1)
            iso = cur.isoformat()
            if iso not in slots:
                slots[iso] = {
                    "start": iso,
                    "end": slot_end.isoformat(),
                    "label": cur.strftime("%H:%M"),
                    "available": available_resources(
                        product, cur, slot_end, pool_ids, ignore_planning
                    ).count(),
                    "total": total,
                }
            cur = slot_end
    return [slots[k] for k in sorted(slots)]


def hourly_utilization_per_day(
    product, start_date, end_date, pool_ids=None, ignore_planning=False, quantity=1
):
    """Per-day capacity utilization for an hourly product over [start, end).

    Capacity for a day = open hours × available resources. Returns each day's
    booked percentage (0–100 of capacity) and a ``closed`` flag for days with
    no opening hours. One bookings query is reused across the whole range.
    ``ignore_planning`` skips lead time and the booking horizon (walk-in, §6.4).
    ``quantity`` counts in whole sets (#93): capacity and free units per slot
    are divided by it; with fewer units than ``quantity`` the day is fully
    booked.
    """
    rows = list(
        _available_base(product, pool_ids).values_list(
            "id", "product_id", "resource_pool_id"
        )
    )
    available_ids = {row[0] for row in rows}
    resource_count = len(available_ids)
    pool_ids = {row[2] for row in rows}
    opening_by_pool = dict(
        ResourcePool.objects.filter(id__in=pool_ids).values_list("id", "opening_hours")
    )

    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    end_dt = timezone.make_aware(datetime.combine(end_date, time.min))
    gap = product_gap_delta(product)
    # Widen the fetch window by the gap so near-boundary bookings just outside
    # [start, end) are returned (mirrors available_resources); _gap_expanded then
    # widens each period so the day bucketing actually counts them (#48 part 2).
    items = list(
        _occupying_items(product, start_dt - gap, end_dt + gap).values_list(
            "resource_id", "period"
        )
    )
    items = _gap_expanded(items, gap)
    blocks = _blocks_overlapping(start_dt, end_dt)
    pool_closed = _pool_closed_map(pool_ids)
    pool_lead = _pool_lead_map(pool_ids)
    pool_horizon = _pool_horizon_map(pool_ids)
    now = timezone.now()

    days = []
    day = start_date
    while day < end_date:
        key = _WEEKDAY_KEYS[day.weekday()]
        ranges = []
        for opening in opening_by_pool.values():
            ranges.extend((opening or {}).get(key, []) or [])

        slot_starts = {}
        for start_str, end_str in ranges:
            sh, sm = (int(x) for x in start_str.split(":"))
            eh, em = (int(x) for x in end_str.split(":"))
            cur = timezone.make_aware(datetime.combine(day, time(sh, sm)))
            range_end = timezone.make_aware(datetime.combine(day, time(eh, em)))
            while cur + timedelta(hours=1) <= range_end:
                slot_starts[cur] = cur + timedelta(hours=1)
                cur += timedelta(hours=1)

        day_start = timezone.make_aware(datetime.combine(day, time.min))
        horizon_blocked = (
            set()
            if ignore_planning
            else _horizon_blocked_ids(rows, pool_horizon, day_start, now)
        )
        beyond_horizon = bool(available_ids) and available_ids <= horizon_blocked
        if not slot_starts or resource_count == 0 or beyond_horizon:
            days.append({"date": day.isoformat(), "booked_pct": None, "closed": True})
            day += timedelta(days=1)
            continue

        closed_ids = _closed_resource_ids(rows, pool_closed, {day.weekday()})
        per_slot = resource_count // quantity
        if per_slot == 0:
            days.append({"date": day.isoformat(), "booked_pct": 100, "closed": False})
            day += timedelta(days=1)
            continue
        capacity = len(slot_starts) * per_slot
        free = 0
        for slot_start, slot_end in slot_starts.items():
            occupied = {
                rid
                for rid, period in items
                if period.lower < slot_end
                and (period.upper is None or period.upper > slot_start)
            }
            slot_blocks = [
                b
                for b in blocks
                if b["period"].lower < slot_end
                and (b["period"].upper is None or b["period"].upper > slot_start)
            ]
            blocked = _blocked_ids(rows, slot_blocks)
            lead_blocked = (
                set()
                if ignore_planning
                else _lead_blocked_ids(rows, pool_lead, slot_start, now)
            )
            free += len(
                available_ids - occupied - blocked - lead_blocked - closed_ids
            ) // quantity

        booked = capacity - free
        days.append(
            {
                "date": day.isoformat(),
                "booked_pct": round(booked / capacity * 100),
                "closed": False,
            }
        )
        day += timedelta(days=1)
    return days


def closed_days_for_pools(pool_ids, start_date, end_date):
    """ISO dates in [start_date, end_date) on which *every* given pool is closed.

    A pool is closed on a day if that weekday is in its ``closed_weekdays`` or a
    pool-wide block (system-wide or pool-scoped) covers the day. Used to grey out
    non-working days in the lending calendar.
    """
    pool_ids = set(pool_ids)
    if not pool_ids:
        return []

    pool_closed = _pool_closed_map(pool_ids)
    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    end_dt = timezone.make_aware(datetime.combine(end_date, time.min))
    # Only pool-wide blocks (system or pool-scoped) close a whole pool.
    blocks = [
        b
        for b in _blocks_overlapping(start_dt, end_dt)
        if b["product_id"] is None and b["resource_id"] is None
    ]

    closed = []
    day = start_date
    while day < end_date:
        day_start = timezone.make_aware(datetime.combine(day, time.min))
        day_end = day_start + timedelta(days=1)
        day_blocks = [
            b
            for b in blocks
            if b["period"].lower < day_end
            and (b["period"].upper is None or b["period"].upper > day_start)
        ]
        system_blocked = any(b["resource_pool_id"] is None for b in day_blocks)
        blocked_pools = {
            b["resource_pool_id"] for b in day_blocks if b["resource_pool_id"] is not None
        }
        all_closed = all(
            system_blocked
            or pid in blocked_pools
            or day.weekday() in pool_closed.get(pid, set())
            for pid in pool_ids
        )
        if all_closed:
            closed.append(day.isoformat())
        day += timedelta(days=1)
    return closed


def _assign_code(booking):
    booking.code = f"R-{booking.id:05d}"


def create_reservation(borrower, items, status=Booking.Status.PENDING):
    """Create a booking with the given items and a reservation number.

    ``items`` is an iterable of ``(resource, start, end)`` tuples. A ``cart``
    booking holds its slots and expires; a ``pending`` one is a submitted
    reservation that does not expire. Raises ``django.db.IntegrityError`` if a
    slot overlaps an existing active booking (the exclusion constraint).
    """
    items = list(items)
    booking = Booking.objects.create(
        borrower=borrower, status=status,
        submitted_at=None if status == Booking.Status.CART else timezone.now(),
    )
    _assign_code(booking)
    if status == Booking.Status.CART:
        booking.expires_at = timezone.now() + timedelta(minutes=cart_hold_minutes())
    booking.save(update_fields=["code", "expires_at", "updated_at"])
    for resource, start, end in items:
        BookingItem.objects.create(
            booking=booking,
            resource=resource,
            period=DateTimeTZRange(start, end),
        )
    # A reservation belongs to a single pool (#26); set it when the items
    # created here all share one.
    pool_ids = {resource.resource_pool_id for resource, _start, _end in items}
    if len(pool_ids) == 1:
        booking.resource_pool_id = pool_ids.pop()
        booking.save(update_fields=["resource_pool", "updated_at"])
    return booking


def submit_cart(cart, note=""):
    """Submit a cart as one reservation per pool (#26), linked by ``checkout_id``.

    The first pool (curated order) keeps the cart booking and its number; each
    further pool gets its own booking. Returns the reservations, pool-ordered.

    Raises ``ValueError`` if the cart was already submitted by a concurrent
    request (M1): the whole decision runs under a row lock on the cart
    (``select_for_update``), re-reading its status and items only after the
    lock is held, so two overlapping submits of the same cart can't both
    succeed and create duplicate reservations.
    """
    checkout_id = uuid.uuid4()
    submitted_at = timezone.now()
    bookings = []
    with transaction.atomic():
        locked_cart = Booking.objects.select_for_update().get(pk=cart.pk)
        if locked_cart.status != Booking.Status.CART:
            raise ValueError("This cart was already submitted.")
        active = list(
            locked_cart.items.filter(is_active=True)
            .select_related("resource__resource_pool")
            .order_by(
                "resource__resource_pool__position",
                "resource__resource_pool__name",
                "id",
            )
        )
        groups = OrderedDict()
        for item in active:
            groups.setdefault(item.resource.resource_pool, []).append(item)
        for index, (pool, items) in enumerate(groups.items()):
            if index == 0:
                booking = locked_cart
                booking.resource_pool = pool
                booking.checkout_id = checkout_id
                booking.submitted_at = submitted_at
                booking.save(update_fields=[
                    "resource_pool", "checkout_id", "submitted_at", "updated_at",
                ])
                booking.submit(note)
            else:
                booking = Booking.objects.create(
                    borrower=locked_cart.borrower, status=Booking.Status.PENDING,
                    note=note, resource_pool=pool, checkout_id=checkout_id,
                    submitted_at=submitted_at,
                )
                _assign_code(booking)
                booking.save(update_fields=["code", "updated_at"])
                BookingItem.objects.filter(id__in=[i.id for i in items]).update(
                    booking=booking
                )
            bookings.append(booking)
    # The first reservation is the locked cart object, whose freshly-fetched
    # ``items`` above still lists the items just moved to the other pools'
    # bookings. Re-fetch all of them so the mail and the response see each
    # reservation's own items only.
    return [_hydrated_cart(booking.pk) for booking in bookings]


def pickup_day(item):
    """Local day an item is due for pickup (its period's first day)."""
    return timezone.localtime(item.period.lower).date()


def last_booked_day(item):
    """Local last day an item is booked for (the period end is exclusive)."""
    return timezone.localtime(item.period.upper - timedelta(microseconds=1)).date()


def overdue_since(item, kind):
    """First overdue day of an item for ``kind`` "pickup" (the day after its
    pickup day) or "return" (the day after its last booked day) — the rule of
    :func:`overdue_items`."""
    day = pickup_day(item) if kind == "pickup" else last_booked_day(item)
    return day + timedelta(days=1)


def _is_cancellable_item(item, now):
    """Whether a lender may cancel this single item (#220): active, never
    handed out, not returned; self-service only before its period starts."""
    if not item.is_active or item.handed_out_at or item.returned_at:
        return False
    if item.is_self_service:
        return bool(item.period and item.period.lower and item.period.lower > now)
    return True


def cancel_booking_items(booking, item_ids, message=""):
    """Cancel selected items of a booking (lender side, #220), all or nothing.

    The items become inactive (the "dropped" state) and their slots free up.
    With nothing active left and nothing ever handed out the whole booking is
    cancelled; otherwise the status is rolled up. The borrower gets one mail.
    Raises ``ValueError`` with a code: ``booking_closed``, ``no_items``,
    ``invalid_items`` (unknown id, foreign item, not cancellable).
    """
    from .notifications import (
        send_booking_cancelled_by_team,
        send_booking_items_cancelled_by_team,
    )

    if not item_ids:
        raise ValueError("no_items")
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in item_ids):
        raise ValueError("invalid_items")
    ids = set(item_ids)
    if len(ids) != len(item_ids):
        raise ValueError("invalid_items")
    message = (message or "").strip()[:2000]
    now = timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.status not in (
            Booking.Status.PENDING,
            Booking.Status.CONFIRMED,
            Booking.Status.HANDED_OUT,
        ):
            raise ValueError("booking_closed")
        items = list(
            booking.items.select_for_update(of=("self",))
            .select_related("resource__product", "resource__resource_pool")
        )
        by_id = {i.id: i for i in items}
        if not ids <= by_id.keys():
            raise ValueError("invalid_items")
        cancelled = [by_id[i] for i in sorted(ids)]
        if not all(_is_cancellable_item(i, now) for i in cancelled):
            raise ValueError("invalid_items")
        # Still open after this (returned items are history, not "remaining").
        remaining = [
            i for i in items
            if i.id not in ids and i.is_active and not i.returned_at
        ]
        ever_out = any(i.handed_out_at for i in items)
        full = not remaining and not ever_out
        if full:
            booking.cancel()
        else:
            BookingItem.objects.filter(id__in=ids).update(is_active=False)
            booking._sync_status()
    if booking.borrower.email:
        if full:
            send_booking_cancelled_by_team(booking, cancelled, message)
        else:
            send_booking_items_cancelled_by_team(
                booking, cancelled, remaining, message
            )
    return booking


def overdue_items(booking, today=None):
    """Return (overdue_pickup_items, overdue_return_items) for a booking.

    An overdue pickup is an item still awaiting handout whose start day has
    passed; an overdue return is an item that is out whose last booked day has
    passed.
    """
    today = today or timezone.localdate()
    pickups, returns = [], []
    if booking.status not in (Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT):
        return pickups, returns
    for item in booking.items.all():
        if not item.period or item.returned_at:
            continue
        # Self-service items (#116) are never picked up; dropped items
        # (inactive, never handed out) aren't awaited either.
        if item.is_self_service or item.is_dropped:
            continue
        if item.handed_out_at is None:
            if item.period.lower and overdue_since(item, "pickup") <= today:
                pickups.append(item)
        else:
            if item.period.upper and overdue_since(item, "return") <= today:
                returns.append(item)
    return pickups, returns


def reminds_overdue(product):
    """Whether overdue pickups/returns of ``product`` are reminded (#221):
    ``Product.overdue_reminders`` ``always`` / ``never``, or ``auto`` — only
    when lent by the day (an hourly lending is usually back by closing time,
    whether or not the return was recorded)."""
    mode = product.overdue_reminders
    if mode == Product.OverdueReminders.NEVER:
        return False
    if mode == Product.OverdueReminders.ALWAYS:
        return True
    return product.lending_type == Product.LendingType.DAYS


# Per kind: the guard that an item is still overdue for it (still waiting
# for pickup / still out), re-checked when it is claimed.
_STILL_OVERDUE = {
    "pickup": {"is_active": True, "handed_out_at__isnull": True, "returned_at__isnull": True},
    "return": {"handed_out_at__isnull": False, "returned_at__isnull": True},
}

# Per kind of overdue reminder: the item's counter and last-sent fields.
_OVERDUE_FIELDS = {
    "pickup": ("overdue_pickup_reminders", "overdue_pickup_reminded_at"),
    "return": ("overdue_return_reminders", "overdue_return_reminded_at"),
}


def _overdue_due(reminded_at, interval_days, today):
    """No reminder yet, or the last one is ``interval_days`` (local) days old."""
    return reminded_at is None or (
        timezone.localtime(reminded_at).date() <= today - timedelta(days=interval_days)
    )


def _claim_items(items, kind, guard_field, updates):
    """Claim each item by a guarded update (``guard_field`` still holds the
    value read and the item is still overdue for ``kind``), so overlapping
    runs never mail twice and an item picked up or returned meanwhile is
    left out. ``updates`` maps fields to values or ``item -> value``
    callables. Returns the claimed items with their previous and new values
    (to give a claim back)."""
    claimed = []
    for item in items:
        previous = {f: getattr(item, f) for f in updates}
        values = {f: (v(item) if callable(v) else v) for f, v in updates.items()}
        guard = {guard_field: getattr(item, guard_field), **_STILL_OVERDUE[kind]}
        if BookingItem.objects.filter(pk=item.pk, **guard).update(**values):
            claimed.append((item, previous, values))
    return claimed


def _release_items(claimed):
    for item, previous, values in claimed:
        BookingItem.objects.filter(pk=item.pk, **values).update(**previous)


def _apply_items(claimed):
    for item, _previous, values in claimed:
        for field, value in values.items():
            setattr(item, field, value)


def _send_counted_overdue(booking, kind, items, now, setting):
    """Send one ``kind`` ("pickup" / "return") reminder listing ``items`` and
    count it on exactly those items (counter + 1, timestamp). The items are
    claimed first and given back when the mail could not be sent, to retry
    on the next run. A borrower without an e-mail address can't be mailed:
    the reminder is counted all the same (returns False), so the schedule
    runs out and the pool is told in the end."""
    from .notifications import send_overdue_pickup_reminder, send_overdue_return_reminder

    count_field, at_field = _OVERDUE_FIELDS[kind]
    claimed = _claim_items(
        items, kind, count_field,
        {count_field: lambda item: getattr(item, count_field) + 1, at_field: now},
    )
    if not claimed:
        return False
    if not booking.borrower.email:
        _apply_items(claimed)
        return False
    send = send_overdue_pickup_reminder if kind == "pickup" else send_overdue_return_reminder
    if send(booking, [item for item, _p, _v in claimed], setting=setting):
        _apply_items(claimed)
        return True
    _release_items(claimed)
    return False


def _notify_pools_overdue(booking, items, now):
    """Tell each pool of ``items`` (still out after their last return
    reminder) once per item: one mail per pool listing them. Items are
    stamped (``overdue_pool_notified_at``) only when their pool's mail went
    out, so a pool that turns its notice on (or gets a contact address)
    later is still told while they are out. The only gate for the notice
    (switch and contact address). Returns the mails sent."""
    from .notifications import send_overdue_return_pool_notice

    groups = OrderedDict()
    for item in items:
        groups.setdefault(item.resource.resource_pool, []).append(item)
    sent = 0
    for pool, pool_items in groups.items():
        if not pool.notify_on_overdue_return or not pool.email:
            continue
        claimed = _claim_items(
            pool_items, "return", "overdue_pool_notified_at",
            {"overdue_pool_notified_at": now},
        )
        if not claimed:
            continue
        if send_overdue_return_pool_notice(booking, pool, [i for i, _p, _v in claimed]):
            _apply_items(claimed)
            sent += 1
        else:
            _release_items(claimed)
    return sent


def send_overdue_reminders(now=None):
    """Email borrowers about missed pickups and missed returns (#221).

    Two separate reminders with their own schedule
    (``NotificationSetting.overdue_pickup_*`` / ``overdue_return_*``) and
    per-item counters: an item is first listed on the day after its pickup
    day / last booked day (``overdue_items``), then every ``interval_days``
    (local days), at most ``count`` times. Per booking and kind one mail
    lists the due items whose product qualifies (:func:`reminds_overdue`);
    with none, nothing is sent. An item still out ``interval_days`` after
    its last return reminder is reported once to its pool's contact
    (``ResourcePool.notify_on_overdue_return``; one mail per booking and
    pool). A disabled kind sends nothing (pool notice included);
    re-enabled, it continues from the counters. Daily cron; safe to run
    more often. Returns ``{"pickup": n, "return": n, "pool": n}`` (mails
    sent)."""
    from django.db.models import Q

    from catalog.models import NotificationSetting

    setting = NotificationSetting.load()
    sent = {"pickup": 0, "return": 0, "pool": 0}
    if not (setting.overdue_pickup_enabled or setting.overdue_return_enabled):
        return sent
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    today_start = timezone.make_aware(datetime.combine(today, time.min))
    bookings = (
        Booking.objects.filter(
            Q(status=Booking.Status.CONFIRMED) | Q(status=Booking.Status.HANDED_OUT),
            items__returned_at__isnull=True,
            items__period__startswith__lt=today_start,
        )
        .distinct()
        .select_related("borrower")
        .prefetch_related("items__resource__product", "items__resource__resource_pool")
    )

    def due(item, kind, count, interval):
        count_field, at_field = _OVERDUE_FIELDS[kind]
        return getattr(item, count_field) < count and _overdue_due(
            getattr(item, at_field), interval, today
        )

    for booking in bookings:
        pickups, returns = overdue_items(booking, today)
        pickups = [i for i in pickups if reminds_overdue(i.resource.product)]
        returns = [i for i in returns if reminds_overdue(i.resource.product)]
        if setting.overdue_pickup_enabled:
            items = [
                i for i in pickups
                if due(i, "pickup", setting.overdue_pickup_count,
                       setting.overdue_pickup_interval_days)
            ]
            if items:
                sent["pickup"] += _send_counted_overdue(
                    booking, "pickup", items, now, setting
                )
        if not setting.overdue_return_enabled:
            continue
        count, interval = setting.overdue_return_count, setting.overdue_return_interval_days
        # Decided on the state read before this run's mails, so the pool
        # notice never goes out in the same run as the last reminder.
        remind = [i for i in returns if due(i, "return", count, interval)]
        exhausted = [
            i for i in returns
            if i.overdue_return_reminders >= count
            and i.overdue_pool_notified_at is None
            and _overdue_due(i.overdue_return_reminded_at, interval, today)
        ]
        if remind:
            sent["return"] += _send_counted_overdue(
                booking, "return", remind, now, setting
            )
        if exhausted:
            sent["pool"] += _notify_pools_overdue(booking, exhausted, now)
    return sent


def remind_overdue_now(booking, now=None):
    """A lender's manual reminder (``remind`` action): every overdue pickup
    and return of ``booking`` — whatever the settings and product opt-outs —
    as the same two separate mails (with the ``BookingReminder`` audit row).
    Not counted towards the automatic schedule, but the reminded items'
    ``overdue_*_reminded_at`` is stamped, so their next automatic reminder
    waits one interval. Returns the number of mails sent."""
    from .notifications import send_overdue_pickup_reminder, send_overdue_return_reminder

    now = now or timezone.now()
    pickups, returns = overdue_items(booking, timezone.localtime(now).date())
    sent = 0
    for kind, items, send in (
        ("pickup", pickups, send_overdue_pickup_reminder),
        ("return", returns, send_overdue_return_reminder),
    ):
        if items and send(booking, items):
            _count_field, at_field = _OVERDUE_FIELDS[kind]
            BookingItem.objects.filter(pk__in=[i.pk for i in items]).update(
                **{at_field: now}
            )
            sent += 1
    return sent


def send_pickup_reminders(now=None):
    """Email each borrower whose confirmed booking is to be picked up tomorrow
    (local date of the earliest active, not yet handed-out item).

    Off when ``NotificationSetting.pickup_reminder_enabled`` is unset; sent
    only from ``pickup_reminder_send_time`` (local) on the day before, so no
    mail goes out at night — later hourly runs still catch late
    confirmations. Never before the booking's confirmation mail
    (``confirmation_mailed_at``). Skips inactive, anonymized and mailless
    borrowers (blocked ones are still reminded — they keep their existing
    bookings). Once per appointment: a booking is eligible again when its
    last reminder (``pickup_reminded_at``) was before today, so a later
    appointment or a moved pickup is reminded too. Safe to run hourly.
    Returns the number of reminders sent."""
    from django.db.models import Prefetch, Q

    from catalog.models import NotificationSetting

    from .notifications import send_pickup_reminder

    setting = NotificationSetting.load()
    if not setting.pickup_reminder_enabled:
        return 0
    now = now or timezone.now()
    local_now = timezone.localtime(now)
    if local_now.time() < setting.pickup_reminder_send_time:
        return 0
    today = local_now.date()
    tomorrow = today + timedelta(days=1)
    today_start = timezone.make_aware(datetime.combine(today, time.min))
    day_start = timezone.make_aware(datetime.combine(tomorrow, time.min))
    day_end = timezone.make_aware(
        datetime.combine(tomorrow + timedelta(days=1), time.min)
    )
    # Not yet reminded today (null, or an earlier appointment's reminder).
    not_reminded = Q(pickup_reminded_at__isnull=True) | Q(
        pickup_reminded_at__lt=today_start
    )
    bookings = (
        Booking.objects.filter(
            not_reminded,
            status=Booking.Status.CONFIRMED,
            confirmation_mailed_at__isnull=False,
            borrower__is_active=True,
            borrower__anonymized_at__isnull=True,
            items__is_active=True,
            items__handed_out_at__isnull=True,
            items__period__startswith__gte=day_start,
            items__period__startswith__lt=day_end,
        )
        .exclude(borrower__email="")
        .distinct()
        .select_related("borrower")
        .prefetch_related(
            Prefetch(
                "items",
                queryset=BookingItem.objects.filter(
                    is_active=True, handed_out_at__isnull=True
                )
                .select_related("resource__product", "resource__resource_pool")
                .order_by("period"),
                to_attr="open_items",
            )
        )
    )
    sent = 0
    for booking in bookings:
        items = booking.open_items
        earliest = items[0].period.lower if items else None
        if earliest is None or timezone.localtime(earliest).date() != tomorrow:
            continue  # an earlier pickup is still open (or none at all)
        # Claim before sending (same condition as the selection), so
        # overlapping runs never mail twice; give the claim back if the mail
        # could not be sent, to retry on the next run. A crash between claim
        # and send leaves the claim in place — accepted (fail-soft: at most
        # one missed reminder, never a duplicate).
        previous = booking.pickup_reminded_at
        claimed = Booking.objects.filter(not_reminded, pk=booking.pk).update(
            pickup_reminded_at=now
        )
        if not claimed:
            continue
        due = [i for i in items if timezone.localtime(i.period.lower).date() == tomorrow]
        if send_pickup_reminder(booking, due, setting=setting):
            sent += 1
        else:
            Booking.objects.filter(pk=booking.pk, pickup_reminded_at=now).update(
                pickup_reminded_at=previous
            )
    return sent


def get_active_cart(borrower):
    """The borrower's current cart (reaping expired carts first), or None."""
    release_expired_holds()
    return (
        Booking.objects.filter(borrower=borrower, status=Booking.Status.CART)
        .prefetch_related("items__resource__product", "items__resource__resource_pool")
        .first()
    )


def _hydrated_cart(pk):
    """Re-fetch a cart with its items freshly prefetched.

    ``get_active_cart`` prefetches ``items`` at fetch time; adding a BookingItem
    afterwards does not update that cached list, so serializing the same object
    would miss the just-added item. Re-fetch to return an up-to-date cart.
    """
    return (
        Booking.objects.select_related("resource_pool").prefetch_related(
            "items__resource__product", "items__resource__resource_pool"
        ).get(pk=pk)
    )


def add_to_cart(borrower, product, start, end, pool_ids=None):
    """Allocate a free resource for [start, end) and add it to the borrower's
    cart, creating the cart (with a reservation number) if needed and renewing
    its hold. Returns the cart. Raises ``ValueError`` if nothing is available,
    :class:`DurationLimitError` (a ``ValueError``) if free units exist but
    none admits the period's length (#109).

    ``pool_ids`` (when given) limits allocation to pools the borrower may use.
    """
    cart = get_active_cart(borrower)
    resource = allocate_resource(product, start, end, pool_ids)
    with transaction.atomic():
        if cart is None:
            cart = Booking.objects.create(
                borrower=borrower, status=Booking.Status.CART
            )
            _assign_code(cart)
        cart.expires_at = timezone.now() + timedelta(minutes=cart_hold_minutes())
        cart.save(update_fields=["code", "expires_at", "updated_at"])
        BookingItem.objects.create(
            booking=cart, resource=resource, period=DateTimeTZRange(start, end)
        )
    return _hydrated_cart(cart.pk)


def walkin_available_resources(product, pool_id, start, end):
    """Resources of ``product`` in one pool that are free for [start, end).

    Unlike :func:`available_resources`, a walk-in lending (concept §6.4) ignores
    the pool's lead time and booking horizon — the lender is lending in person —
    but it still respects the no-overlap constraint with existing bookings. The
    product's ``min_gap`` is *not* applied here (walk-in stays unbuffered).
    Ordered the same way as :func:`available_resources`: best condition first,
    then longest idle.
    """
    occupied = set(
        _occupying_items(product, start, end).values_list("resource_id", flat=True)
    )
    return (
        Resource.objects.filter(
            product=product,
            resource_pool_id=pool_id,
            status=Resource.Status.AVAILABLE,
        )
        .exclude(id__in=occupied)
        .annotate(last_return=Max("booking_items__returned_at"))
        .order_by("-condition_rating", F("last_return").asc(nulls_first=True), "id")
    )


def walkin_resource_options(product, pool_id, start, end):
    """The product's lendable units in a pool, each flagged for a time conflict.

    Lets the lender pick the exact unit handed out (concept §6.4); ``conflict``
    marks units already booked in [start, end). Each unit carries its
    effective duration limits (#109).
    """
    occupied = set(
        _occupying_items(product, start, end).values_list("resource_id", flat=True)
    )
    resources = Resource.objects.filter(
        product=product,
        resource_pool_id=pool_id,
        status=Resource.Status.AVAILABLE,
    ).order_by("inventory_number")
    limits = limits_for_resources(product, resources)
    return [
        {
            "id": r.id,
            "inventory_number": r.inventory_number,
            "conflict": r.id in occupied,
            "effective_min_duration": limits[r.id][1],
            "effective_max_duration": limits[r.id][2],
        }
        for r in resources
    ]


class WalkinPeriodError(ValueError):
    """A walk-in reservation period the pool can't serve (closed day / hours)."""


def walkin_period_issues(product, pool_id, start, end):
    """Why the pool can't serve [start, end) for ``product`` (walk-in, #87).

    Returns a list of codes: ``pickup_closed`` / ``return_closed`` when a
    closed weekday or a system-, pool- or product-wide block covers the pickup
    or return day (as for self-service bookings, :func:`available_resources`),
    and — for hourly products of a pool with opening hours —
    ``outside_opening_hours`` when the start or end lies outside that day's
    opening hours (breaks included). Unit-specific blocks are not considered.
    """
    row = [(None, product.id, pool_id)]
    pickup_day = timezone.localtime(start).date()
    return_day = timezone.localtime(end - timedelta(microseconds=1)).date()
    issues = []
    if _closed_on_day(row, pickup_day):
        issues.append("pickup_closed")
    if _closed_on_day(row, return_day):
        issues.append("return_closed")
    if product.lending_type == Product.LendingType.HOURS:
        opening = (
            ResourcePool.objects.filter(id=pool_id)
            .values_list("opening_hours", flat=True)
            .first()
        )
        if opening and not (
            _within_opening_hours(opening, start, is_end=False)
            and _within_opening_hours(opening, end, is_end=True)
        ):
            issues.append("outside_opening_hours")
    return issues


def _period_issue_message(code, title):
    messages = {
        "pickup_closed": _("“%(title)s”: the pool is closed on the pickup day."),
        "return_closed": _("“%(title)s”: the pool is closed on the return day."),
        "outside_opening_hours": _(
            "“%(title)s”: the period lies outside the pool's opening hours."
        ),
    }
    return messages[code] % {"title": title}


def create_walkin_booking(
    borrower, pool_id, items, hand_out=False, note=""
):
    """Lender walk-in lending (concept §6.4): create a booking on a borrower's
    behalf from one pool, bypassing lead time and horizon.

    ``items`` is an iterable of ``(product, start, end, resource)`` where
    ``resource`` is the specific unit the lender hands out, or ``None`` to let
    the system pick a free one. The booking is created ``CONFIRMED`` (a
    reservation held at the desk) or ``HANDED_OUT`` when ``hand_out`` is set.
    Self-service on-site items (#116) are never handed out: with ``hand_out``
    only the other items are, and a booking of self-service items only stays
    ``CONFIRMED``.
    All-or-nothing: a product with no free unit, or a chosen unit that isn't
    free, rejects the whole lending with a ``ValueError``.
    A reservation (not ``hand_out``) must also start and end on days the pool
    is open and, for hourly products, within its opening hours
    (:func:`walkin_period_issues`), else :class:`WalkinPeriodError`; an
    immediate hand-out skips that check (the lender is there, #87).

    Duration limits (#109) only warn at the desk (#87): a period outside the
    unit's effective min/max never raises; the lending proceeds and
    ``Booking.duration_override`` records it. When the system picks the unit it
    prefers one whose limits fit.
    """
    items = list(items)
    if not items:
        raise ValueError("Add at least one item.")
    now = timezone.now()
    with transaction.atomic():
        allocations = []
        chosen = set()
        outside = False
        for product, start, end, resource in items:
            if not hand_out:
                issues = walkin_period_issues(product, pool_id, start, end)
                if issues:
                    raise WalkinPeriodError(
                        _period_issue_message(issues[0], product.title)
                    )
            length = period_length(product.lending_type, start, end)
            if resource is not None:
                conflict = (
                    _occupying_items(product, start, end)
                    .filter(resource_id=resource.id)
                    .exists()
                )
                if (
                    resource.product_id != product.id
                    or resource.resource_pool_id != pool_id
                    or resource.status != Resource.Status.AVAILABLE
                    or resource.id in chosen
                    or conflict
                ):
                    raise ValueError(
                        _("“%(title)s” is not available in the selected period.")
                        % {"title": resource.inventory_number}
                    )
                own = limits_for_resources(
                    product, Resource.objects.filter(id=resource.id)
                )[resource.id]
                if not fits(own[1:], length):
                    outside = True
            else:
                free = walkin_available_resources(
                    product, pool_id, start, end
                ).exclude(id__in=chosen)
                per_unit = limits_for_resources(product, free)
                if not per_unit:
                    raise ValueError(
                        _("“%(title)s” is not available in the selected period.")
                        % {"title": product.title}
                    )
                fitting = [
                    rid for rid, (_p, low, high) in per_unit.items()
                    if fits((low, high), length)
                ]
                if fitting:
                    resource = Resource.objects.get(id=fitting[0])
                else:
                    outside = True
                    # Nothing fits: hand out the unit closest to the request —
                    # the largest effective max (unlimited first); ties keep
                    # the allocation order (condition, longest idle).
                    best = min(
                        per_unit.items(),
                        key=lambda kv: (
                            kv[1][2] is not None, -(kv[1][2] or 0)
                        ),
                    )[0]
                    resource = Resource.objects.get(id=best)
            chosen.add(resource.id)
            # Self-service on-site items (#116) are never handed out.
            out = hand_out and not product.is_self_service
            allocations.append((resource, start, end, out))
        status = (
            Booking.Status.HANDED_OUT
            if any(out for *_rest, out in allocations)
            else Booking.Status.CONFIRMED
        )
        booking = Booking.objects.create(
            borrower=borrower, status=status, note=note or "",
            resource_pool_id=pool_id, confirmed_at=now,
            duration_override=outside, submitted_at=now,
        )
        _assign_code(booking)
        booking.save(update_fields=["code", "updated_at"])
        for resource, start, end, out in allocations:
            BookingItem.objects.create(
                booking=booking,
                resource=resource,
                period=DateTimeTZRange(start, end),
                handed_out_at=now if out else None,
            )
    return booking


def import_holidays(country, subdiv, years, pool=None):
    """Create blocks for public holidays of a country/subdivision.

    Each holiday becomes a one-day block (system-wide, or pool-scoped if
    ``pool`` is given). Idempotent: re-importing the same holidays is a no-op.
    Returns the list of newly created holidays.
    """
    if isinstance(years, int):
        years = [years]
    holiday_calendar = holidays_lib.country_holidays(
        country, subdiv=subdiv or None, years=years
    )

    created = []
    for holiday_date, name in sorted(holiday_calendar.items()):
        start = timezone.make_aware(datetime.combine(holiday_date, time.min))
        period = DateTimeTZRange(start, start + timedelta(days=1))
        _block, was_created = Block.objects.get_or_create(
            period=period,
            reason=f"Holiday: {name}",
            resource_pool=pool,
            product=None,
            resource=None,
        )
        if was_created:
            created.append({"date": holiday_date.isoformat(), "name": name})
    return created


def holiday_horizon_months():
    """Months of public holidays to keep loaded: the longest pool horizon."""
    longest = ResourcePool.objects.aggregate(m=Max("max_booking_months"))["m"]
    return longest or 24


def refresh_holidays():
    """Load public holidays for the configured region across the booking horizon.

    Reads the singleton :class:`HolidaySetting` and ensures system-wide holiday
    blocks exist from this year through the end of the longest pool booking
    horizon. Idempotent. Returns the list of newly created holidays.
    """
    setting = HolidaySetting.load()
    if not setting.country:
        return []
    today = timezone.localdate()
    last_day = add_months(today, holiday_horizon_months())
    years = list(range(today.year, last_day.year + 1))
    return import_holidays(setting.country, setting.subdivision, years)


# Booking statuses that count as real lending demand (cart/cancelled excluded).
_STATS_STATUSES = [
    Booking.Status.PENDING,
    Booking.Status.CONFIRMED,
    Booking.Status.HANDED_OUT,
    Booking.Status.RETURNED,
]


def product_stats(pool_ids, start, end):
    """Per-product lending statistics for [start, end) over the given pools.

    Returns a list (sorted by current bookings desc) of dicts with the product,
    its booking count and reserved hours in the window, the count in the equal
    window immediately before, and the trend (current - previous). Cancelled and
    cart bookings are excluded. Products active only in the previous window are
    included with 0 current bookings so falling trends are visible.
    """
    span = end - start
    base = BookingItem.objects.filter(
        booking__status__in=_STATS_STATUSES,
        resource__resource_pool_id__in=pool_ids,
    )

    # Seed every product with at least one resource in scope, so never-borrowed
    # products are visible too (candidates for retirement).
    products = {
        pid: {
            "id": pid,
            "title": title,
            "lending_type": lending_type,
            "bookings": 0,
            "booked_hours": 0.0,
        }
        for pid, title, lending_type in Product.objects.filter(
            resources__resource_pool_id__in=pool_ids
        )
        .distinct()
        .values_list("id", "title", "lending_type")
    }

    current_rows = base.filter(
        period__overlap=DateTimeTZRange(start, end)
    ).values_list(
        "resource__product_id",
        "resource__product__title",
        "resource__product__lending_type",
        "period",
    )
    previous_rows = base.filter(
        period__overlap=DateTimeTZRange(start - span, start)
    ).values_list(
        "resource__product_id",
        "resource__product__title",
        "resource__product__lending_type",
    )

    for pid, title, lending_type, period in current_rows:
        entry = products.setdefault(
            pid,
            {
                "id": pid,
                "title": title,
                "lending_type": lending_type,
                "bookings": 0,
                "booked_hours": 0.0,
            },
        )
        entry["bookings"] += 1
        lower = max(period.lower, start)
        upper = min(period.upper, end) if period.upper else end
        entry["booked_hours"] += max(0.0, (upper - lower).total_seconds() / 3600)

    previous_counts = defaultdict(int)
    for pid, title, lending_type, *_ in previous_rows:
        previous_counts[pid] += 1
        products.setdefault(
            pid,
            {
                "id": pid,
                "title": title,
                "lending_type": lending_type,
                "bookings": 0,
                "booked_hours": 0.0,
            },
        )

    for pid, entry in products.items():
        entry["booked_hours"] = round(entry["booked_hours"], 1)
        entry["prev_bookings"] = previous_counts.get(pid, 0)
        entry["trend"] = entry["bookings"] - entry["prev_bookings"]

    return sorted(
        products.values(),
        key=lambda e: (-e["bookings"], -e["booked_hours"], e["title"]),
    )


def _bucket_start(day, bucket):
    """Normalise a date to the start of its day/week(Mon)/month bucket."""
    if bucket == "month":
        return day.replace(day=1)
    if bucket == "week":
        return day - timedelta(days=day.weekday())
    return day


def _bucket_next(day, bucket):
    if bucket == "month":
        return add_months(day, 1)
    if bucket == "week":
        return day + timedelta(days=7)
    return day + timedelta(days=1)


def product_timeseries(product_id, pool_ids, start, end, bucket="week"):
    """How often one product was borrowed per day/week/month in [start, end).

    A booking is counted in the bucket of its pickup (period start). Returns a
    continuous, zero-filled series of ``{"start": iso_date, "bookings": n}``.
    """
    from_date = timezone.localtime(start).date()
    end_date = timezone.localtime(end).date()  # exclusive
    rows = BookingItem.objects.filter(
        booking__status__in=_STATS_STATUSES,
        resource__product_id=product_id,
        resource__resource_pool_id__in=pool_ids,
        period__overlap=DateTimeTZRange(start, end),
    ).values_list("period", flat=True)

    counts = defaultdict(int)
    for period in rows:
        pickup = timezone.localtime(period.lower).date()
        if from_date <= pickup < end_date:
            counts[_bucket_start(pickup, bucket)] += 1

    series = []
    cursor = _bucket_start(from_date, bucket)
    last = end_date - timedelta(days=1)
    while cursor <= last:
        series.append({"start": cursor.isoformat(), "bookings": counts.get(cursor, 0)})
        cursor = _bucket_next(cursor, bucket)
    return series


def mark_resource_defective(resource, note=""):
    """Flag a resource defective and rebook its upcoming bookings (concept §3.6).

    Future/ongoing, not-yet-returned bookings on the resource are moved to a
    free unit of the same product in the same pool where stock allows; borrowers
    whose bookings can't be moved are notified. Returns counts of what happened.
    """
    from .notifications import send_defect_notice, send_defect_pool_notice

    now = timezone.now()
    blocking = [
        Booking.Status.CART,
        Booking.Status.CANCELLED,
        Booking.Status.RETURNED,
    ]
    unfulfilled_by_booking = {}
    rebooked = 0
    with transaction.atomic():
        resource.status = Resource.Status.DEFECTIVE
        resource.defect_note = note
        resource.save(update_fields=["status", "defect_note", "updated_at"])

        affected = list(
            resource.booking_items.filter(
                is_active=True,
                returned_at__isnull=True,
                period__overlap=DateTimeTZRange(now, None),
            )
            .exclude(booking__status__in=blocking)
            .select_related("booking__borrower", "resource__resource_pool")
        )
        for item in affected:
            occupied = (
                BookingItem.objects.filter(
                    resource__product=resource.product,
                    resource__resource_pool=resource.resource_pool,
                    is_active=True,
                    period__overlap=item.period,
                )
                .exclude(pk=item.pk)
                .values_list("resource_id", flat=True)
            )
            candidate = _prefer_fitting(
                resource.product,
                Resource.objects.filter(
                    product=resource.product,
                    resource_pool=resource.resource_pool,
                    status=Resource.Status.AVAILABLE,
                )
                .exclude(id__in=list(occupied))
                .order_by("id"),
                item.period,
            )
            if candidate:
                item.resource = candidate
                item.save(update_fields=["resource"])
                rebooked += 1
            else:
                unfulfilled_by_booking.setdefault(
                    item.booking_id, (item.booking, [])
                )[1].append(item)

    # Notify the pool's contact (opt-in per pool) that a device went defective,
    # and — if the pool has a GitLab project configured — open a tracking issue.
    send_defect_pool_notice(resource, note)
    from .gitlab_service import create_defect_issue

    issue_url = create_defect_issue(resource.resource_pool, resource, note)
    if issue_url:
        # Record the link on the open defect so the lending desk can jump to it.
        # The signal guarantees a single open record per resource.
        ResourceDefect.objects.filter(
            resource=resource, resolved_at__isnull=True
        ).update(gitlab_issue_url=issue_url)

    unfulfilled = 0
    for booking, items in unfulfilled_by_booking.values():
        unfulfilled += len(items)
        send_defect_notice(booking, items)
    return {"rebooked": rebooked, "unfulfilled": unfulfilled}


def _rebook_missing_item(item):
    """Move ``item`` onto a free alternative unit of the same product/pool
    (best condition, longest idle first). Returns True on success."""
    occupied = (
        BookingItem.objects.filter(
            resource__product=item.resource.product,
            resource__resource_pool=item.resource.resource_pool,
            is_active=True,
            period__overlap=item.period,
        )
        .exclude(pk=item.pk)
        .values_list("resource_id", flat=True)
    )
    candidate = _prefer_fitting(
        item.resource.product,
        Resource.objects.filter(
            product=item.resource.product,
            resource_pool=item.resource.resource_pool,
            status=Resource.Status.AVAILABLE,
        )
        .exclude(id__in=list(occupied))
        .exclude(id=item.resource_id)
        .annotate(last_return=Max("booking_items__returned_at"))
        .order_by("-condition_rating", F("last_return").asc(nulls_first=True), "id"),
        item.period,
    )
    if not candidate:
        return False
    try:
        with transaction.atomic():
            item.resource = candidate
            item.save(update_fields=["resource"])
        return True
    except IntegrityError:
        return False


def notify_missing_products(dry_run=False):
    """Warn upcoming borrowers whose assigned unit is still out (overdue prior
    holder) and can't be rebooked (issue #48). Tries to rebook onto a free unit
    first; otherwise sends one notice per booking and marks the items. The
    booking is kept (the holder may still return). Idempotent.

    In ``dry_run`` mode rebooking is intentionally skipped (it mutates), so the
    reported counts assume no rebooking: ``notified`` overstates, and
    ``rebooked`` (always 0) understates, what a real run would do — items a real
    run would silently rebook are counted as notices here."""
    from .notifications import send_missing_product_notice

    now = timezone.now()
    active = [Booking.Status.CONFIRMED, Booking.Status.PENDING]
    candidates = (
        BookingItem.objects.filter(
            is_active=True,
            handed_out_at__isnull=True,
            returned_at__isnull=True,
            missing_notified_at__isnull=True,
            booking__status__in=active,
            period__overlap=DateTimeTZRange(now, None),
        )
        .select_related(
            "booking__borrower", "resource__product", "resource__resource_pool"
        )
    )
    notify_by_booking = {}
    rebooked = 0
    for item in candidates:
        lead = missing_lead_delta(item.resource.product)
        if not lead:
            continue
        pickup = item.period.lower
        if pickup is None or now >= pickup or now < pickup - lead:
            continue  # outside the notice window (too early, or pickup passed)
        # "Still out" means another active item on this resource was handed out,
        # never returned, AND is already OVERDUE — its booked period ended at or
        # before now. A holder still within their period is on time (expected
        # back before this pickup), not missing. An active handed-out item can
        # never share a period with `item` (the no-overlap exclusion constraint
        # forbids two overlapping active bookings on the same resource), so the
        # blocker is always an earlier, non-overlapping booking; the overdue
        # test (`period.upper <= now`) is what distinguishes a genuinely late
        # return from a normal sequential loan that isn't due yet.
        still_out = (
            BookingItem.objects.filter(
                resource=item.resource,
                is_active=True,
                handed_out_at__isnull=False,
                returned_at__isnull=True,
                period__endswith__lte=now,
            )
            .exclude(pk=item.pk)
            .exists()
        )
        if not still_out:
            continue
        # In dry-run mode do NOT call _rebook_missing_item (it mutates); just
        # count what would be notified.
        if not dry_run and _rebook_missing_item(item):
            rebooked += 1
            continue
        notify_by_booking.setdefault(item.booking_id, (item.booking, []))[1].append(item)

    notified = 0
    if not dry_run:
        for booking, items in notify_by_booking.values():
            send_missing_product_notice(booking, items)
            BookingItem.objects.filter(
                pk__in=[i.pk for i in items]
            ).update(missing_notified_at=now)
            notified += len(items)
    else:
        notified = sum(len(v[1]) for v in notify_by_booking.values())
    return {"rebooked": rebooked, "notified": notified}


def _next_open_day(pool_id, from_day, max_days=400):
    """First day >= ``from_day`` on which the pool is open (not a closed weekday
    and not covered by a pool-wide/system block). ``None`` if none within range."""
    horizon = from_day + timedelta(days=max_days)
    closed = set(closed_days_for_pools([pool_id], from_day, horizon))
    day = from_day
    while day < horizon:
        if day.isoformat() not in closed:
            return day
        day += timedelta(days=1)
    return None


def _plan_block_item(item):
    """Decide what a newly-created closure does to one affected booking item.

    Returns ``("unchanged", None)``, ``("move", new_period)`` or
    ``("cancel", None)``. Day bookings shift a blocked pickup/return day to the
    next open day (mid-loan closures stay put); an hourly (single-day) booking
    on a blocked day, or a day booking with no open day left, is cancelled.
    """
    pool_id = item.resource.resource_pool_id
    if item.resource.product.lending_type != Product.LendingType.DAYS:
        return "cancel", None

    first_day = timezone.localtime(item.period.lower).date()
    last_day = timezone.localtime(item.period.upper - timedelta(microseconds=1)).date()
    closed = set(closed_days_for_pools([pool_id], first_day, last_day + timedelta(days=1)))
    booked = [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]
    if all(d.isoformat() in closed for d in booked):
        return "cancel", None

    new_first = _next_open_day(pool_id, first_day)
    new_last = _next_open_day(pool_id, last_day)
    if new_first is None or new_last is None or new_first > new_last:
        return "cancel", None
    if new_first == first_day and new_last == last_day:
        return "unchanged", None
    new_period = DateTimeTZRange(
        timezone.make_aware(datetime.combine(new_first, time.min)),
        timezone.make_aware(datetime.combine(new_last + timedelta(days=1), time.min)),
    )
    return "move", new_period


def _move_item(item, new_period):
    """Move ``item`` to ``new_period`` on the same unit, or onto a free unit of
    the same product/pool. Returns True on success, False if no slot is free."""
    try:
        with transaction.atomic():
            item.period = new_period
            item.save(update_fields=["period"])
        return True
    except IntegrityError:
        pass  # the unit is taken for the new period — look for another one
    occupied = (
        BookingItem.objects.filter(
            resource__product=item.resource.product,
            resource__resource_pool=item.resource.resource_pool,
            is_active=True,
            period__overlap=new_period,
        )
        .exclude(pk=item.pk)
        .values_list("resource_id", flat=True)
    )
    candidate = _prefer_fitting(
        item.resource.product,
        Resource.objects.filter(
            product=item.resource.product,
            resource_pool=item.resource.resource_pool,
            status=Resource.Status.AVAILABLE,
        )
        .exclude(id__in=list(occupied))
        .exclude(id=item.resource_id)
        .order_by("id"),
        new_period,
    )
    if not candidate:
        return False
    try:
        with transaction.atomic():
            item.resource = candidate
            item.period = new_period
            item.save(update_fields=["resource", "period"])
        return True
    except IntegrityError:
        return False


def apply_block_to_bookings(block):
    """Adjust existing bookings when a new closure (``block``) is created.

    Per booking (boundary-shift): a blocked pickup day moves the pickup to the
    next open day, a blocked return (last) day moves the return to the next open
    day; if a shifted day clashes with the unit, a free unit of the same
    product/pool is used, else the booking is cancelled. Single-day/hourly
    bookings on the blocked day are cancelled. Borrowers are emailed. Returns
    ``{"rescheduled": n, "cancelled": n}`` (booking counts).
    """
    from .notifications import send_booking_cancelled_closure, send_booking_rescheduled

    active = [Booking.Status.PENDING, Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT]
    block_row = {
        "resource_id": block.resource_id,
        "product_id": block.product_id,
        "resource_pool_id": block.resource_pool_id,
    }
    reschedule_out, cancel_out = [], []

    with transaction.atomic():
        items = list(
            BookingItem.objects.filter(
                is_active=True,
                returned_at__isnull=True,
                booking__status__in=active,
                period__overlap=block.period,
            ).select_related(
                "booking__borrower", "resource__product", "resource__resource_pool"
            )
        )
        rows = [(i.resource_id, i.resource.product_id, i.resource.resource_pool_id) for i in items]
        scoped = _blocked_ids(rows, [block_row])
        by_booking = defaultdict(list)
        for item in items:
            if item.resource_id in scoped:
                by_booking[item.booking].append(item)

        for booking, bitems in by_booking.items():
            plan, must_cancel = [], False
            for item in bitems:
                action, new_period = _plan_block_item(item)
                if action == "cancel":
                    must_cancel = True
                    break
                if action == "move":
                    plan.append((item, item.period, new_period))
            if must_cancel:
                cancel_out.append((booking, bitems))
                continue
            if not plan:
                continue  # mid-loan closure — nothing changes
            sid = transaction.savepoint()
            changes, ok = [], True
            for item, old_period, new_period in plan:
                if _move_item(item, new_period):
                    changes.append((item, old_period, new_period))
                else:
                    ok = False
                    break
            if ok:
                transaction.savepoint_commit(sid)
                # The pickup may have moved: re-arm its reminder. Unconditional
                # but harmless — only pickups starting tomorrow are mailed, and
                # a closure only ever moves a pickup later.
                Booking.objects.filter(pk=booking.pk).update(pickup_reminded_at=None)
                reschedule_out.append((booking, changes))
            else:
                transaction.savepoint_rollback(sid)
                cancel_out.append((booking, bitems))

        for booking, _bitems in cancel_out:
            booking.cancel()

    for booking, changes in reschedule_out:
        send_booking_rescheduled(booking, changes, block)
    for booking, bitems in cancel_out:
        send_booking_cancelled_closure(booking, bitems, block)
    return {"rescheduled": len(reschedule_out), "cancelled": len(cancel_out)}


def defect_stats(pool_ids):
    """Defect statistics over the given pools (concept §3.6 reporting).

    Returns overall counts plus a per-product breakdown of defect incidents,
    sorted by incident count (which products break most), for procurement.
    """
    resources = Resource.objects.filter(resource_pool_id__in=pool_ids)
    incidents = ResourceDefect.objects.filter(
        resource__resource_pool_id__in=pool_ids
    )

    incidents_by_product = defaultdict(int)
    resources_by_product = defaultdict(set)
    titles = {}
    for pid, title, rid in incidents.values_list(
        "resource__product_id", "resource__product__title", "resource_id"
    ):
        incidents_by_product[pid] += 1
        resources_by_product[pid].add(rid)
        titles[pid] = title

    current_by_product = defaultdict(int)
    for pid in resources.filter(status=Resource.Status.DEFECTIVE).values_list(
        "product_id", flat=True
    ):
        current_by_product[pid] += 1

    products = [
        {
            "id": pid,
            "title": titles[pid],
            "incidents": incidents_by_product[pid],
            "defective_resources": len(resources_by_product[pid]),
            "currently_defective": current_by_product.get(pid, 0),
        }
        for pid in incidents_by_product
    ]
    products.sort(key=lambda p: (-p["incidents"], p["title"]))

    return {
        "resources_total": resources.count(),
        "currently_defective": resources.filter(
            status=Resource.Status.DEFECTIVE
        ).count(),
        "ever_defective": resources.filter(defects__isnull=False).distinct().count(),
        "incidents": incidents.count(),
        "products": products,
    }


def _set_product_period(product, start, end):
    """Per-product period for a set booking: hourly products use [start, end];
    daily products round up to the whole day(s) the span touches (concept §4.5)."""
    if product.lending_type == Product.LendingType.DAYS:
        first = timezone.localtime(start).date()
        last = timezone.localtime(end - timedelta(microseconds=1)).date()
        s = timezone.make_aware(datetime.combine(first, time.min))
        e = timezone.make_aware(datetime.combine(last + timedelta(days=1), time.min))
        return s, e
    return start, end


def _set_lines(product_set):
    """``(product, quantity)`` per item of the set, in the set's order (#93)."""
    return [(item.product, item.quantity) for item in product_set.ordered_items()]


def set_availability(product_set, start, end):
    """Availability of a set in its pool — limited by the scarcest product.

    Each product counts in whole sets: its free (and total) units divided by
    the quantity the set needs (#93). ``available``/``total`` per product row
    are those set counts; ``free_units`` the raw free units.
    """
    pool_id = product_set.resource_pool_id
    rows = []
    for product, quantity in _set_lines(product_set):
        p_start, p_end = _set_product_period(product, start, end)
        free_units = available_resources(
            product, p_start, p_end, {pool_id}, check_duration=True
        ).count()
        rows.append(
            {
                "id": product.id,
                "title": product.title,
                "quantity": quantity,
                "free_units": free_units,
                "total": _available_base(product, {pool_id}).count() // quantity,
                "available": free_units // quantity,
            }
        )
    available = min((r["available"] for r in rows), default=0)
    scarcest = min(rows, key=lambda r: r["available"]) if rows else None
    return {
        "available": available,
        "products": rows,
        "scarcest": scarcest["title"] if scarcest and available == 0 else None,
    }


def add_set_to_cart(borrower, product_set, start, end):
    """Add every product of a set to the cart from its pool (concept §4.5),
    ``quantity`` distinct units per product (#93).

    All-or-nothing: if any product lacks enough free units, nothing is added
    and the scarce product is named in the error.
    """
    pool_id = product_set.resource_pool_id
    lines = _set_lines(product_set)
    if not lines:
        raise ValueError(_("This set is empty."))
    cart = get_active_cart(borrower)
    with transaction.atomic():
        allocations = []
        for product, quantity in lines:
            p_start, p_end = _set_product_period(product, start, end)
            chosen = []
            for _unit in range(quantity):
                try:
                    resource = allocate_resource(
                        product, p_start, p_end, {pool_id}, exclude_ids=chosen
                    )
                except DurationLimitError:
                    raise
                except ValueError:
                    if quantity == 1:
                        raise ValueError(
                            _("“%(title)s” is not available in the selected period.")
                            % {"title": product.title}
                        ) from None
                    raise ValueError(
                        _("“%(title)s”: only %(free)s of %(wanted)s available.")
                        % {"title": product.title, "free": len(chosen),
                           "wanted": quantity}
                    ) from None
                chosen.append(resource.id)
                allocations.append((resource, p_start, p_end))
        if cart is None:
            cart = Booking.objects.create(
                borrower=borrower, status=Booking.Status.CART
            )
            _assign_code(cart)
        cart.expires_at = timezone.now() + timedelta(minutes=cart_hold_minutes())
        cart.save(update_fields=["code", "expires_at", "updated_at"])
        for resource, p_start, p_end in allocations:
            BookingItem.objects.create(
                booking=cart, resource=resource,
                period=DateTimeTZRange(p_start, p_end),
            )
    return _hydrated_cart(cart.pk)


def set_availability_per_day(product_set, start_date, end_date):
    """Per-day set availability for a daily set's calendar: per product its
    units divided by the quantity the set needs (#93), min over products."""
    pool_id = product_set.resource_pool_id
    lines = _set_lines(product_set)
    if pool_id is None or not lines:
        return []
    per_product = [
        (availability_per_day(p, start_date, end_date, {pool_id}), q)
        for p, q in lines
    ]
    days = []
    for i in range(len(per_product[0][0])):
        cells = [(pp[i], q) for pp, q in per_product]
        days.append(
            {
                "date": cells[0][0]["date"],
                "available": min(c["available"] // q for c, q in cells),
                "total": min(c["total"] // q for c, q in cells),
                "closed": any(c["closed"] for c, _q in cells),
            }
        )
    return days


def set_hourly_utilization_per_day(product_set, start_date, end_date):
    """Per-day booked% for a set's hourly month grid (the busiest product drives).

    Every product counts in whole sets (units // quantity, #93); a product
    with fewer units than the set needs shows the day as fully booked.
    """
    pool_id = product_set.resource_pool_id
    lines = _set_lines(product_set)
    if pool_id is None or not lines:
        return []
    hourly = [
        hourly_utilization_per_day(p, start_date, end_date, {pool_id}, quantity=q)
        for p, q in lines
        if p.lending_type == Product.LendingType.HOURS
    ]
    daily = [
        (availability_per_day(p, start_date, end_date, {pool_id}), q)
        for p, q in lines
        if p.lending_type == Product.LendingType.DAYS
    ]
    length = len(hourly[0]) if hourly else (len(daily[0][0]) if daily else 0)
    days = []
    for i in range(length):
        date = (hourly[0] if hourly else daily[0][0])[i]["date"]
        pcts, closed = [], False
        for series in hourly:
            cell = series[i]
            if cell["closed"]:
                closed = True
            elif cell["booked_pct"] is not None:
                pcts.append(cell["booked_pct"])
        for series, quantity in daily:
            cell = series[i]
            if cell["closed"]:
                closed = True
            elif cell["total"]:
                total = cell["total"] // quantity
                free = cell["available"] // quantity
                pcts.append(round((total - free) / total * 100) if total else 100)
        booked = max(pcts) if pcts else None
        days.append(
            {"date": date, "booked_pct": None if closed else booked, "closed": closed}
        )
    return days


def set_availability_per_hour(product_set, date):
    """Per-hour set availability for the hour grid: hourly products by the hour,
    daily products floored by their whole-day availability (concept §4.5)."""
    pool_id = product_set.resource_pool_id
    lines = _set_lines(product_set)
    hourly_lines = [(p, q) for p, q in lines if p.lending_type == Product.LendingType.HOURS]
    daily_lines = [(p, q) for p, q in lines if p.lending_type == Product.LendingType.DAYS]
    if pool_id is None or not hourly_lines:
        return []

    # Whole-day floor from the daily products of the set on this date, in
    # whole sets (units // quantity, #93).
    day_floor_avail = None
    day_floor_total = None
    if daily_lines:
        on_date = availability_on_date(
            [p.id for p, _q in daily_lines], date, {pool_id}
        )
        quantity_of = {p.id: q for p, q in daily_lines}
        day_floor_avail = min(
            v["available"] // quantity_of[pid] for pid, v in on_date.items()
        )
        day_floor_total = min(
            v["total"] // quantity_of[pid] for pid, v in on_date.items()
        )

    per = [
        (availability_per_hour(p, date, {pool_id}), q) for p, q in hourly_lines
    ]
    by_start = {}
    for slots, quantity in per:
        for slot in slots:
            by_start.setdefault(slot["start"], []).append((slot, quantity))

    result = []
    for start in sorted(by_start):
        group = by_start[start]
        if len(group) < len(per):
            continue  # not open in every hourly product
        available = min(s["available"] // q for s, q in group)
        total = min(s["total"] // q for s, q in group)
        if daily_lines:
            available = min(available, day_floor_avail)
            total = min(total, day_floor_total)
        sample = group[0][0]
        result.append(
            {
                "start": sample["start"],
                "end": sample["end"],
                "label": sample["label"],
                "available": available,
                "total": total,
            }
        )
    return result
