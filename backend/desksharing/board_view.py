# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""What a staff board shows: who is here today and today's meeting rooms.

A pure data model (JSON-ready dict). Only members of the board's groups are
named, never opted-out people (``privacy``); no check-in state.
"""
import unicodedata
from datetime import date, datetime

from django.utils import timezone

from . import absences, hours, personal_status, privacy
from .models import DeskSettings, PersonalStatus, Place, Reservation

DEFAULT_HOURS = [8, 18]


def _fold(text: str) -> str:
    """Casefolded without diacritics (Ö sorts as O)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _person_name(user) -> str:
    if user.last_name:
        return f"{user.last_name}, {user.first_name}" if user.first_name else user.last_name
    return privacy.display_name(user)


def _letter(name: str) -> str:
    first = _fold(name)[:1].upper()
    return first if "A" <= first <= "Z" else "#"


def _iso(dt: datetime) -> str:
    return timezone.localtime(dt, hours.TZ).isoformat()


def _active_places():
    return Place.objects.filter(
        is_active=True, room__is_active=True, room__floor__is_active=True,
    )


def _open_today(pool, day: date) -> bool:
    """The department has bookable hours on ``day`` (not a closed weekday,
    not fully blocked by a holiday or block)."""
    span = hours.business_hours(pool, day)
    return bool(span) and bool(set(range(*span)) - hours.closed_hours(pool, day))


def _hours_span(pools, day: date) -> list[int]:
    spans = [h for h in (hours.business_hours(p, day) for p in pools) if h]
    if not spans:
        return list(DEFAULT_HOURS)
    return [min(s[0] for s in spans), max(s[1] for s in spans)]


def _people(pool_ids, open_pool_ids, member_ids, now, today) -> list[dict]:
    if not member_ids:
        return []
    day_range = hours.local_range(today, 0, 24)
    rows = (
        Reservation.objects.filter(
            status=Reservation.Status.ACTIVE,
            holder_id__in=member_ids,
            place__in=_active_places().filter(kind=Place.Kind.DESK, pool_id__in=pool_ids),
            period__overlap=day_range,
            period__endswith__gt=now,
        )
        .select_related("holder", "place")
        .order_by("period", "pk")
    )
    # holder -> (running?, start, place name): the first row by start is the
    # running one if any, else the next.
    chosen: dict[int, tuple] = {}
    users = {}
    for res in rows:
        if res.holder_id not in chosen:
            users[res.holder_id] = res.holder
            chosen[res.holder_id] = (res.period.lower <= now, res.period.lower, res.place.name)

    fixed = (
        _active_places()
        .filter(
            kind=Place.Kind.DESK, pool_id__in=open_pool_ids, fixed_owner_id__in=member_ids,
        )
        .exclude(fixed_owner_id__in=list(chosen))
        .select_related("fixed_owner")
        .order_by("name", "pk")
    )
    fixed_places: dict[int, Place] = {}
    for place in fixed:
        fixed_places.setdefault(place.fixed_owner_id, place)
    absent = absences.fully_absent_user_ids(list(fixed_places), day_range)
    for user_id, place in fixed_places.items():
        if user_id in absent:
            continue
        users[user_id] = place.fixed_owner
        chosen[user_id] = (True, None, place.name)

    # Opt-out safety: ``member_ids`` already excludes hidden users, so every
    # person listed here (and their status) may be named.
    texts = personal_status.shown_texts(set(chosen), now)
    untils = dict(
        PersonalStatus.objects.filter(user_id__in=list(texts), until__gt=now).values_list(
            "user_id", "until"
        )
    )
    people = []
    for user_id, (running, start, place_name) in chosen.items():
        user = users[user_id]
        name = _person_name(user)
        # Like the door signs: a status only while the listed place is running.
        status = texts.get(user_id) if running else None
        people.append({
            "name": name,
            "letter": _letter(name),
            "place": place_name,
            "from": None if running or start is None else _iso(start),
            "status": status,
            "status_until": _iso(untils[user_id]) if status and user_id in untils else None,
        })
    people.sort(key=lambda p: (p["letter"] == "#", _fold(p["name"]), p["name"]))
    return people


def _rooms(pool_ids, member_ids, today) -> list[dict]:
    places = list(
        _active_places().filter(kind=Place.Kind.MEETING_ROOM, pool_id__in=pool_ids)
        .order_by("name", "pk")
    )
    by_place: dict[int, list] = {p.pk: [] for p in places}
    reservations = (
        Reservation.objects.filter(
            status=Reservation.Status.ACTIVE, place__in=places,
            period__overlap=hours.local_range(today, 0, 24),
        )
        .select_related("holder", "place")
        .order_by("period", "pk")
    )
    for res in reservations:
        by_place[res.place_id].append({
            "start": _iso(res.period.lower),
            "end": _iso(res.period.upper),
            "text": privacy.board_slot_text(res, member_ids=member_ids),
        })
    return [
        {"id": p.pk, "name": p.name, "capacity": p.capacity, "slots": by_place[p.pk]}
        for p in places
    ]


def build_board_view(display, now: datetime) -> dict:
    """The model of a staff board at ``now``."""
    today = timezone.localtime(now, hours.TZ).date()
    pools = list(display.board_pools.order_by("name"))
    # Disabled departments contribute nothing.
    enabled = [
        p for p in pools if DeskSettings.objects.filter(pool=p, enabled=True).exists()
    ]
    pool_ids = [p.pk for p in enabled]
    open_pool_ids = [p.pk for p in enabled if _open_today(p, today)]
    member_ids = privacy.board_member_ids(display)
    return {
        "state": "board",
        "content": "staff",
        "theme": display.board_theme,
        "name": display.name,
        "pools": [p.name for p in enabled],
        "date": today.isoformat(),
        "now": _iso(now),
        "hours": _hours_span(enabled, today),
        "people": _people(pool_ids, open_pool_ids, member_ids, now, today),
        "rooms": _rooms(pool_ids, member_ids, today),
    }
