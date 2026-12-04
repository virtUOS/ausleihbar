# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""The single place that decides whether a person may be shown.

- **Opt-out** (``DeskProfile.hide_name``, off by default) hides the holder of
  **desks** from everyone but the holder — department admins and assistants
  included. Meeting room holders are always shown.
- Reservations snapshot the opt-out in ``holder_hidden`` when they are
  created (moves and swaps stay within one kind of place, so the snapshot
  stays valid); ``set_hide_name`` updates the person's reservations that
  have not ended yet.
- For a hidden holder no user id (holder or booker) and no comment leaves
  the API either, except to the holder; admins act on the reservation id.
- Retention: ``anonymize_due`` clears holder, booker and comment once a
  reservation ended ``retention_days`` ago (hidden desk holders right after
  the end) and deletes absences and ended requests after the retention.

- **Open places** (ADR-0021, privacy (2)): whoever reaches a place only
  through "Alle Angemeldeten" (``rights.sees_people`` false) sees no person
  data there — desks and meeting rooms alike: no names, user ids, comments
  or fixed owners (same payload shape as a hidden holder). The holder always
  sees their own data.

- The voluntary personal status ("Gleich zurück") follows the name: shown
  exactly where the holder's name is (``holder_status`` /
  ``fixed_owner_status``), so never for hidden holders but to themselves;
  admins may remove only a status they could see (``status_removable_by``).

Viewer ``None`` means the public (displays): never a hidden name.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Func, Q, UUIDField
from django.utils import timezone

from . import hours, rights
from .models import (
    Absence, DeskProfile, DeskSettings, DisplayEvent, Place, ReleaseRequest, Reservation, Series,
    SwapRequest,
)

DEFAULT_RETENTION_DAYS = DeskSettings._meta.get_field("retention_days").default
NEUTRAL_RELEASE_REASON = "other"
# Door sign / board literals (German UI of the displays).
LABEL_HIDDEN = "belegt"
TITLE_ANONYMOUS = "Spontan belegt"


def display_name(user) -> str:
    return (user.get_full_name() or user.get_username()) if user else ""


def hides_name(user) -> bool:
    """The person's current opt-out."""
    if user is None or not getattr(user, "pk", None):
        return False
    return DeskProfile.objects.filter(user_id=user.pk, hide_name=True).exists()


def snapshot_hidden(holder, place) -> bool:
    """``holder_hidden`` for a new reservation of ``place``."""
    return place.kind == Place.Kind.DESK and hides_name(holder)


def is_hidden(reservation) -> bool:
    return bool(reservation.holder_hidden and reservation.place.kind == Place.Kind.DESK)


def _is_self(viewer, user_id) -> bool:
    return bool(viewer is not None and user_id is not None and getattr(viewer, "pk", None) == user_id)


def _sees_people(viewer, place, pool_id=None) -> bool:
    """``rights.sees_people`` for the place, or the viewer administers or
    assists the department the booking was made in (``pool_id``: it keeps
    its department when the place moves on). Viewer ``None`` (displays) is
    not limited by the access path."""
    if viewer is None or rights.sees_people(viewer, place):
        return True
    return pool_id is not None and pool_id in rights.assistant_pool_ids(viewer)


def _visible_to(reservation, viewer) -> bool:
    """Whether ``viewer`` may see who holds ``reservation``."""
    if _is_self(viewer, reservation.holder_id):
        return True
    return not is_hidden(reservation) and _sees_people(
        viewer, reservation.place, reservation.pool_id
    )


def holder_label(reservation, *, viewer) -> str | None:
    """The holder's name for ``viewer``; ``None`` when anonymized or hidden
    (the UI shows "Person (verborgen)")."""
    if reservation.holder_id is None or not _visible_to(reservation, viewer):
        return None
    return display_name(reservation.holder) or None


def is_door_booking(reservation) -> bool:
    """Booked anonymously at a door sign: no person behind it at all, so
    the UI may say so instead of "Person (verborgen)"."""
    return reservation.holder_id is None and reservation.display_id is not None


def user_id_for(reservation, user_id, *, viewer):
    """A user id of the reservation (holder or booker), or ``None`` when the
    holder is hidden from ``viewer``."""
    return user_id if _visible_to(reservation, viewer) else None


def comment_for(reservation, *, viewer) -> str:
    """Desk comments of a hidden holder might name the person."""
    return reservation.comment if _visible_to(reservation, viewer) else ""


def release_reason_for(reservation, *, viewer) -> str:
    """An absence is shown only to the holder and the department's current
    admins and assistants; everyone else sees a neutral reason."""
    reason = reservation.release_reason
    if reason != Reservation.ReleaseReason.ABSENCE:
        return reason
    if _is_self(viewer, reservation.holder_id):
        return reason
    if viewer is not None and reservation.pool_id in rights.assistant_pool_ids(viewer):
        return reason
    return NEUTRAL_RELEASE_REASON


def series_hidden(series) -> bool:
    """Series have no snapshot: the holder's current opt-out (desks only)."""
    return series.place.kind == Place.Kind.DESK and hides_name(series.holder)


def series_user_id(series, user_id, *, viewer):
    if _is_self(viewer, series.holder_id):
        return user_id
    if series_hidden(series) or not _sees_people(viewer, series.place, series.pool_id):
        return None
    return user_id


def hidden_user_ids(user_ids) -> set[int]:
    """Of ``user_ids``, those who opted out (one query)."""
    user_ids = {u for u in user_ids if u}
    if not user_ids:
        return set()
    return set(
        DeskProfile.objects.filter(user_id__in=user_ids, hide_name=True).values_list(
            "user_id", flat=True
        )
    )


def fixed_owner_label(place, *, viewer, hidden_ids=None) -> str | None:
    """Name of a fixed place's owner (no reservation to snapshot: the
    owner's current opt-out counts). ``hidden_ids`` (from
    ``hidden_user_ids``) avoids a query per place."""
    owner = place.fixed_owner
    if owner is None:
        return None
    if not _is_self(viewer, owner.pk):
        if not _sees_people(viewer, place):
            return None
        hidden = owner.pk in hidden_ids if hidden_ids is not None else hides_name(owner)
        if hidden:
            return None
    return display_name(owner) or None


def slot_label(res, member_ids: set[int] | None = None) -> str:
    """The text of a meeting slot on a display (``viewer=None``): a door
    booking is anonymous; else the comment; else the holder's name — on the
    door sign always, on a board (``member_ids`` given) only for members of
    its groups — else "belegt"."""
    if res.display_id:
        return TITLE_ANONYMOUS
    comment = comment_for(res, viewer=None)
    if comment:
        return comment
    if member_ids is None or res.holder_id in member_ids:
        return holder_label(res, viewer=None) or LABEL_HIDDEN
    return LABEL_HIDDEN


def board_member_ids(display) -> set[int]:
    """Who a staff board may name: the effective members of its groups
    (``system_all`` contributes nobody) minus those who opted out."""
    from accounts import roles

    ids: set[int] = set()
    for group in display.board_groups.all():
        ids.update(user.pk for user, _source in roles.effective_members(group))
    return ids - hidden_user_ids(ids)


def board_slot_text(reservation, *, member_ids: set[int]) -> str:
    """Meeting slot text on a board (comment, member name, "belegt")."""
    # A set always: ``None`` (door sign) would name everyone.
    return slot_label(reservation, set(member_ids))


def status_hidden_ids(texts) -> set[int]:
    """Of the people in ``texts`` (``personal_status.shown_texts``), those
    who opted out (one query): their status is shown only to themselves,
    meeting rooms included."""
    return hidden_user_ids(texts)


def _status_for(user_id, label, texts, hidden_ids, viewer) -> str | None:
    if label is None:
        return None
    if user_id in hidden_ids and not _is_self(viewer, user_id):
        return None
    return texts.get(user_id)


def holder_status(reservation, texts, *, viewer, hidden_ids) -> str | None:
    """The holder's voluntary status (``texts`` from
    ``personal_status.shown_texts``), shown where the name is — but never for
    an opted-out holder (``hidden_ids`` from ``status_hidden_ids``), not even
    in meeting rooms, whose names are always shown; only to themselves."""
    return _status_for(
        reservation.holder_id, holder_label(reservation, viewer=viewer), texts, hidden_ids,
        viewer,
    )


def fixed_owner_status(place, texts, *, viewer, hidden_ids) -> str | None:
    """A fixed place owner's voluntary status, under the rules of
    ``holder_status``."""
    return _status_for(
        place.fixed_owner_id,
        fixed_owner_label(place, viewer=viewer, hidden_ids=hidden_ids), texts, hidden_ids,
        viewer,
    )


def status_removable_by(admin, target, eligible_pool_ids) -> bool:
    """May ``admin`` remove ``target``'s status? Only as a department admin
    of a department where the target may hold a status now
    (``personal_status.eligible_pool_ids``), and never for an opted-out
    target: their status is never shown to admins, so there is nothing to
    remove — and a different answer would reveal who a hidden row is."""
    if admin is None or target is None or hides_name(target):
        return False
    return bool(set(eligible_pool_ids) & rights.admin_pool_ids(admin))


def get_hide_name(user) -> bool:
    return hides_name(user)


def set_hide_name(user, hide: bool) -> None:
    """Store the opt-out. Hiding applies to all of the person's desk
    reservations that still carry the holder (ended ones are anonymized by
    the next ``anonymize_due``); un-hiding only to those not ended yet."""
    with transaction.atomic():
        DeskProfile.objects.update_or_create(user=user, defaults={"hide_name": bool(hide)})
        rows = Reservation.objects.filter(holder=user, place__kind=Place.Kind.DESK)
        if hide:
            # Ended ones too: the next retention pass anonymizes them.
            rows.update(holder_hidden=True)
        else:
            # Ended reservations stay hidden (and are anonymized anyway).
            rows.filter(period__endswith__gt=timezone.now()).update(holder_hidden=False)


# Retention ----------------------------------------------------------------


def retention_by_pool() -> dict[int, int]:
    """Retention days of every pool that has places, bookings or series
    (default when unset)."""
    pool_ids = set(
        Place.objects.filter(pool__isnull=False).values_list("pool_id", flat=True).distinct()
    ) | set(
        Reservation.objects.filter(pool__isnull=False).values_list("pool_id", flat=True).distinct()
    ) | set(
        Series.objects.filter(pool__isnull=False).values_list("pool_id", flat=True).distinct()
    )
    configured = dict(
        DeskSettings.objects.filter(pool_id__in=pool_ids).values_list("pool_id", "retention_days")
    )
    return {pid: configured.get(pid, DEFAULT_RETENTION_DAYS) for pid in pool_ids}


def personal_data_q():
    return Q(holder__isnull=False) | Q(booked_by__isnull=False) | ~Q(comment="") | Q(
        series__isnull=False
    )


def _anonymize(qs) -> int:
    rows = qs.filter(personal_data_q())
    # Record a no-show before the holder link goes (same rule as
    # ``desks_tick``, which skips anonymized rows).
    rows.filter(
        status=Reservation.Status.ACTIVE, checked_in_at__isnull=True, no_show=False,
        owner_use=False,
    ).update(no_show=True)
    # A fresh group per row: the shared group would re-link the anonymized
    # rows of one booking action.
    return rows.update(
        holder=None, booked_by=None, comment="", series=None,
        group=Func(function="gen_random_uuid", output_field=UUIDField()),
    )


def _anonymize_series(qs) -> int:
    return qs.filter(
        Q(holder__isnull=False) | Q(booked_by__isnull=False) | ~Q(comment="")
    ).update(holder=None, booked_by=None, comment="")


def anonymize_due(now=None) -> dict:
    """Retention pass (``desks_daily``). Idempotent; returns counts."""
    now = now or timezone.now()
    today = timezone.localtime(now, hours.TZ).date()
    counts = {
        "reservations": 0, "series": 0, "absences": 0, "requests": 0, "display_events": 0,
    }
    retention = retention_by_pool()
    with transaction.atomic():
        # Opted-out desk holders: right after the end (series: after the
        # last day or the cancellation).
        counts["series"] += _anonymize_series(
            Series.objects.filter(
                place__kind=Place.Kind.DESK,
                holder__desk_profile__hide_name=True,
            ).filter(Q(valid_until__lt=today) | Q(cancelled_at__lte=now))
        )
        counts["reservations"] += _anonymize(
            Reservation.objects.filter(
                holder_hidden=True, place__kind=Place.Kind.DESK, period__endswith__lte=now
            )
        )
        # Bookings and series by the department they were made in (``pool``);
        # those without one (department deleted, place unassigned) by the
        # default.
        for pool_id, days in [*retention.items(), (None, DEFAULT_RETENTION_DAYS)]:
            cutoff = now - timedelta(days=days)
            in_pool = Q(pool_id=pool_id) if pool_id else Q(pool__isnull=True)
            # Ended requests go before their reservations lose the holder.
            counts["requests"] += _delete_requests(in_pool, cutoff)
            counts["reservations"] += _anonymize(
                Reservation.objects.filter(in_pool, period__endswith__lte=cutoff)
            )
            last_day = today - timedelta(days=days)
            counts["series"] += _anonymize_series(
                Series.objects.filter(in_pool).filter(
                    Q(valid_until__lt=last_day) | Q(cancelled_at__lte=cutoff)
                )
            )
        counts["absences"] = _delete_absences(today, retention)
        counts["display_events"] = _delete_display_events(now)
    return counts


def _delete_display_events(now) -> int:
    """Door-display audit rows by their department's retention (the default
    for events without one)."""
    pool_ids = set(
        DisplayEvent.objects.filter(pool__isnull=False).values_list("pool_id", flat=True).distinct()
    )
    configured = dict(
        DeskSettings.objects.filter(pool_id__in=pool_ids).values_list("pool_id", "retention_days")
    )
    deleted = 0
    for pool_id in [*pool_ids, None]:
        days = configured.get(pool_id, DEFAULT_RETENTION_DAYS)
        in_pool = Q(pool_id=pool_id) if pool_id else Q(pool__isnull=True)
        deleted += DisplayEvent.objects.filter(
            in_pool, created_at__lt=now - timedelta(days=days)
        ).delete()[0]
    return deleted


def _delete_requests(in_pool: Q, cutoff) -> int:
    """Requests touching a reservation that ended before ``cutoff`` (open
    ones are long stale by then)."""
    ended = Reservation.objects.filter(in_pool, period__endswith__lte=cutoff)
    release = ReleaseRequest.objects.filter(reservation__in=ended)
    swap = SwapRequest.objects.filter(
        Q(from_reservation__in=ended) | Q(to_reservation__in=ended)
    )
    deleted = release.delete()[1].get(ReleaseRequest._meta.label, 0)
    deleted += swap.delete()[1].get(SwapRequest._meta.label, 0)
    return deleted


def _delete_absences(today, retention: dict[int, int]) -> int:
    """Absences have no department: the shortest retention of the person's
    departments applies (the default when they belong to none)."""
    shortest = min([DEFAULT_RETENTION_DAYS, *retention.values()])
    candidates = Absence.objects.filter(end_date__lt=today - timedelta(days=shortest)).select_related("user")
    doomed = []
    for absence in candidates:
        pools = rights.member_pool_ids(absence.user)
        days = min((retention.get(p, DEFAULT_RETENTION_DAYS) for p in pools), default=DEFAULT_RETENTION_DAYS)
        if absence.end_date < today - timedelta(days=days):
            doomed.append(absence.pk)
    Absence.objects.filter(pk__in=doomed).delete()
    return len(doomed)
