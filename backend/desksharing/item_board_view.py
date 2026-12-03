# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""What an item board shows: every self-service unit of the board's lending
pools with its state and today's booking slots.

A pure data model (JSON-ready dict), public like the item door signs: times
and booking codes only — the borrower is never selected, let alone shown.
"""
from datetime import datetime

from django.db.models import Q

from catalog.models import Product, Resource
from lending import opening
from lending.checkin import HOLDING_STATUSES, is_expired
from lending.models import Booking, BookingItem

from . import item_view
from .board_view import DEFAULT_HOURS, _iso, build_board_view
from .models import Display

__all__ = ["build_item_board_view", "build_board_payload"]


def _hours_span(pools, day) -> list[int]:
    ranges = [r for p in pools for r in opening._ranges(p.opening_hours, day)]
    if not ranges:
        return list(DEFAULT_HOURS)
    first = min(lo for lo, _ in ranges).hour
    last = max(hi for _, hi in ranges)
    return [first, last.hour + (1 if last.minute or last.second else 0)]


def _slot(item, *, past: bool) -> dict:
    end = item.period.upper
    if item.returned_at is not None and item.returned_at < end:
        end = item.returned_at  # use ended early
    return {
        "start": _iso(item.period.lower),
        "end": _iso(end),
        "code": item.booking.code,
        "past": past,
    }


def _slots(resource, now) -> list[dict]:
    day_start, day_end = item_view._today(now)
    live, _ = item_view._items(resource, now)
    # Ended today: still active past its end, or closed as used (checked out
    # early or by the nightly pass: handed out + returned, inactive). Released
    # or dropped items were never used and don't show.
    ended = (
        BookingItem.objects.filter(
            Q(is_active=True, period__endswith__lte=now)
            | Q(handed_out_at__isnull=False, returned_at__isnull=False),
            resource=resource,
            booking__status__in=[*HOLDING_STATUSES, Booking.Status.RETURNED],
            period__overlap=(day_start, day_end),
        )
        .select_related("booking")  # never the borrower
    )
    ended = list(ended)
    for item in ended:
        item.resource = resource  # deadline() reads the product, no extra query
    slots = [(i.period.lower, _slot(i, past=False)) for i in live]
    # A missed check-in counts as released (until the cron frees it): no slot.
    slots += [
        (i.period.lower, _slot(i, past=True)) for i in ended if not is_expired(i, now)
    ]
    return [s for _, s in sorted(slots, key=lambda pair: pair[0])]


def _unit(resource, now) -> dict:
    view = item_view.build_item_view(resource, now=now)
    return {
        "id": resource.pk,
        "title": view.title,
        "inventory_number": view.inventory_number,
        "state": view.state,
        "late_minutes": view.late_minutes,
        "free_until": _iso(view.next_start) if view.next_start else None,
        "next_open": _iso(view.next_open) if view.next_open else None,
        "slots": _slots(resource, now),
    }


def build_item_board_view(display, now: datetime) -> dict:
    """The model of an item board at ``now``."""
    today = item_view._today(now)[0].date()
    pools = list(display.board_pools.filter(is_active=True).order_by("name"))
    resources = (
        Resource.objects.filter(
            resource_pool__in=pools,
            product__use_type=Product.UseType.ONSITE,
            product__requires_handout=False,
            product__deleted_at__isnull=True,
            resource_pool__deleted_at__isnull=True,
        )
        .exclude(status=Resource.Status.RETIRED)
        .select_related("product", "resource_pool")
    )
    units = sorted(
        resources, key=lambda r: (r.product.title.casefold(), r.inventory_number, r.pk)
    )
    return {
        "state": "board",
        "content": "items",
        "theme": display.board_theme,
        "name": display.name,
        "pools": [p.name for p in pools],
        "date": today.isoformat(),
        "now": _iso(now),
        "hours": _hours_span(pools, today),
        "items": [_unit(r, now) for r in units],
    }


def build_board_payload(display, now: datetime) -> dict:
    """The kiosk model of any paired board, by its content."""
    if display.board_content == Display.BoardContent.ITEMS:
        return build_item_board_view(display, now)
    return build_board_view(display, now)
