# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""The voluntary personal status ("Gleich zurück") — rules only.

A person may set one while they use a place today: an active reservation
that has not ended, or a fixed desk of an enabled department they are not
fully absent from. Visibility to others is decided by the callers (privacy
rules); here a status merely stops counting once its owner is no longer
eligible or it has expired.
"""
import unicodedata
from datetime import datetime

from . import absences, hours
from .models import DeskProfile, DeskSettings, PersonalStatus, Place, Reservation

MAX_LEN = 30
MAX_OWN = 5
MAX_PRESETS = 20
MEETING_TEXT = "Im Besprechungsraum"


# Control characters (incl. \t, \n, \r, \v, NEL) and line/paragraph
# separators: a status is one plain line.
_FORBIDDEN_CATEGORIES = {"Cc", "Zl", "Zp"}


def clean_text(value) -> str:
    """Plain, trimmed text of 1-30 characters without line breaks or other
    control characters."""
    if not isinstance(value, str):
        raise ValueError("invalid_text")
    text = value.strip()
    if not text or len(text) > MAX_LEN or any(
        unicodedata.category(ch) in _FORBIDDEN_CATEGORIES for ch in text
    ):
        raise ValueError("invalid_text")
    return text


def end_of_day(now: datetime) -> datetime:
    """The next local midnight after ``now``."""
    day = now.astimezone(hours.TZ).date()
    return hours.local_dt(day, 24)


def _today_range(now):
    day = now.astimezone(hours.TZ).date()
    return day, hours.local_range(day, 0, 24)


def eligible_pool_ids(user, now) -> list[int]:
    """Departments in which ``user`` may set a status now: those of today's
    unfinished active reservations (the running one's first) and of the fixed
    desks they are not fully absent from. No duplicates."""
    if user is None or not getattr(user, "pk", None):
        return []
    _day, today = _today_range(now)
    rows = (
        Reservation.objects.filter(
            holder=user,
            status=Reservation.Status.ACTIVE,
            period__startswith__lt=today.upper,
            period__endswith__gt=now,
        )
        .select_related("place")
        .order_by("period")
    )
    running, later = [], []
    for res in rows:
        pool_id = res.pool_id or res.place.pool_id
        if pool_id is None:
            continue
        (running if res.period.lower <= now else later).append(pool_id)
    result: list[int] = []
    for pool_id in running + later:
        if pool_id not in result:
            result.append(pool_id)
    fixed = (
        Place.objects.filter(
            fixed_owner=user,
            is_active=True,
            room__is_active=True,
            room__floor__is_active=True,
            pool__desk_settings__enabled=True,
        )
        .order_by("pk")
        .values_list("pool_id", flat=True)
    )
    fixed = [p for p in fixed if p not in result]
    if fixed and user.pk not in absences.fully_absent_user_ids([user.pk], today):
        for pool_id in fixed:
            if pool_id not in result:
                result.append(pool_id)
    return result


def _pool_ids(user, now, pool_ids):
    """``pool_ids`` if the caller computed ``eligible_pool_ids`` already
    (once per request), else computed here."""
    return eligible_pool_ids(user, now) if pool_ids is None else pool_ids


def is_eligible(user, now, pool_ids=None) -> bool:
    return bool(_pool_ids(user, now, pool_ids))


def presets_for(user, now, pool_ids=None) -> list[str]:
    """Union of the eligible departments' preset lists (order kept)."""
    pool_ids = _pool_ids(user, now, pool_ids)
    by_pool = {
        s.pool_id: s.status_presets or []
        for s in DeskSettings.objects.filter(pool_id__in=pool_ids)
    }
    result: list[str] = []
    for pool_id in pool_ids:
        for text in by_pool.get(pool_id, []):
            if isinstance(text, str) and text not in result:
                result.append(text)
    return result


def set_status(user, text, until, now, pool_ids=None) -> PersonalStatus:
    text = clean_text(text)
    if not is_eligible(user, now, pool_ids):
        raise ValueError("not_eligible")
    if until <= now or until > end_of_day(now):
        raise ValueError("invalid_until")
    status, _created = PersonalStatus.objects.update_or_create(
        user=user, defaults={"text": text, "until": until}
    )
    return status


def clear_status(user) -> None:
    PersonalStatus.objects.filter(user=user).delete()


def _dedupe_own(texts) -> list[str]:
    result: list[str] = []
    for value in texts:
        text = clean_text(value)
        if text not in result:
            result.append(text)
    return result[:MAX_OWN]


def _save_own(user, texts) -> list[str]:
    profile, _ = DeskProfile.objects.get_or_create(user=user)
    profile.own_statuses = texts
    profile.save(update_fields=["own_statuses"])
    return texts


def remember(user, text) -> list[str]:
    """Save ``text`` first in the person's own list, dropping the oldest."""
    text = clean_text(text)
    profile, _ = DeskProfile.objects.get_or_create(user=user)
    own = [t for t in (profile.own_statuses or []) if isinstance(t, str) and t != text]
    return _save_own(user, _dedupe_own([text] + own))


def set_own(user, texts) -> list[str]:
    """Replace the own list (cleaned, deduplicated, at most 5)."""
    return _save_own(user, _dedupe_own(texts))


def shown_texts(user_ids, now) -> dict[int, str]:
    """Text to show for each of ``user_ids`` with an unexpired status. Does
    not check eligibility or privacy: callers attach it only where the person
    holds the current place. The meeting-room preset gets the name of the
    meeting room the person is using right now."""
    user_ids = {u for u in user_ids if u}
    if not user_ids:
        return {}
    texts = dict(
        PersonalStatus.objects.filter(user_id__in=user_ids, until__gt=now)
        .values_list("user_id", "text")
    )
    wanting = [u for u, t in texts.items() if t == MEETING_TEXT]
    if wanting:
        rooms = (
            Reservation.objects.filter(
                holder_id__in=wanting,
                status=Reservation.Status.ACTIVE,
                place__kind=Place.Kind.MEETING_ROOM,
                period__startswith__lte=now,
                period__endswith__gt=now,
            )
            .select_related("place")
            .order_by("-period")
        )
        seen = set()
        for res in rooms:
            if res.holder_id not in seen:
                seen.add(res.holder_id)
                texts[res.holder_id] = f"{MEETING_TEXT} {res.place.name}"
    return texts


def current_for(user, now, pool_ids=None) -> dict | None:
    """``{"text", "shown_text", "until"}`` while unexpired and eligible."""
    status = PersonalStatus.objects.filter(user=user, until__gt=now).first()
    if status is None or not is_eligible(user, now, pool_ids):
        return None
    return {
        "text": status.text,
        "shown_text": shown_texts([user.pk], now).get(user.pk, status.text),
        "until": status.until,
    }


def purge_expired(now) -> int:
    return PersonalStatus.objects.filter(until__lte=now).delete()[0]
