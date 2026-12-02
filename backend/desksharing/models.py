# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Desksharing settings per department (= ``catalog.ResourcePool``)."""
import secrets
import uuid

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import ArrayField, DateTimeRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from common.models import TimeStampedModel


def default_business_hours():
    """Mon-Fri 06-20, weekend closed (keys: weekday 0=Monday)."""
    return {str(d): ([6, 20] if d < 5 else None) for d in range(7)}


def default_status_presets():
    """Default department list of the voluntary personal status."""
    return [
        "Gleich zurück",
        "Mittagspause",
        "In der Mensa",
        "Im Besprechungsraum",
        "Im Homeoffice",
        "Unterwegs",
    ]


def window_errors(cycle_months, transition_weeks, advance_months) -> dict:
    """Field -> message for inconsistent booking-window settings."""
    errors = {}
    if transition_weeks * 7 >= cycle_months * 28:
        errors["transition_weeks"] = "The transition must be shorter than a cycle."
    if advance_months < cycle_months:
        errors["advance_months"] = "Advance booking must cover at least one cycle."
    return errors


def _check_window(cycle_months, transition_weeks, advance_months):
    errors = window_errors(cycle_months, transition_weeks, advance_months)
    if errors:
        raise ValidationError(errors)


class DeskSettings(TimeStampedModel):
    pool = models.OneToOneField(
        "catalog.ResourcePool",
        on_delete=models.CASCADE,
        related_name="desk_settings",
    )
    enabled = models.BooleanField(default=False)
    assistant_group = models.ForeignKey(
        "accounts.AccessGroup",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # {"0": [start_hour, end_hour], ..., "6": null}: weekday -> hours or closed.
    business_hours = models.JSONField(default=default_business_hours, blank=True)
    desk_grace_normal_min = models.PositiveIntegerField(default=60)
    desk_grace_short_min = models.PositiveIntegerField(default=15)
    desk_scarcity_free_below = models.PositiveIntegerField(default=2)
    room_grace_normal_min = models.PositiveIntegerField(default=60)
    room_grace_short_min = models.PositiveIntegerField(default=15)
    room_scarcity_free_below = models.PositiveIntegerField(default=2)
    retention_days = models.PositiveIntegerField(default=90)
    # Booking window: bookings are possible until the end of the current
    # cycle, and during the last ``transition_weeks`` also the next one.
    cycle_months = models.PositiveSmallIntegerField(
        choices=[(n, str(n)) for n in (1, 2, 3, 4, 6, 12)], default=3
    )
    transition_weeks = models.PositiveSmallIntegerField(
        default=4, validators=[MaxValueValidator(26)]
    )
    advance_months = models.PositiveSmallIntegerField(
        default=12, validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    advance_days = models.PositiveSmallIntegerField(
        default=15, validators=[MinValueValidator(1), MaxValueValidator(366)]
    )
    advance_places = models.PositiveSmallIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(50)]
    )
    # Ordered short texts offered for the voluntary personal status.
    status_presets = models.JSONField(default=default_status_presets, blank=True)

    class Meta:
        verbose_name = "desksharing settings"
        verbose_name_plural = "desksharing settings"

    def __str__(self):
        return f"Desksharing: {self.pool}"

    @classmethod
    def for_pool(cls, pool) -> "DeskSettings":
        return cls.objects.get_or_create(pool=pool)[0]

    def clean(self):
        super().clean()
        # Desksharing needs a closed circle of users: no university-wide list.
        # LTI course groups and "Alle Angemeldeten" don't count.
        if self.enabled and self.pool_id and not self.pool.access_groups.filter(
            system_course__isnull=True, system_all=False
        ).exists():
            raise ValidationError(
                {"enabled": "Desksharing needs at least one access group on the pool."}
            )
        if self.assistant_group_id and self.assistant_group.system_course_id:
            # Course groups are filled by LMS launches: never a rights group.
            raise ValidationError(
                {"assistant_group": "An LTI course group cannot be the assistants group."}
            )
        if self.assistant_group_id and self.assistant_group.system_all:
            raise ValidationError(
                {"assistant_group": "The all-users group cannot be the assistants group."}
            )
        _check_window(self.cycle_months, self.transition_weeks, self.advance_months)


def new_qr_token() -> str:
    return secrets.token_urlsafe(16)


class Feature(TimeStampedModel):
    """Equipment of a place (e.g. "Docking station"): one campus-wide
    catalogue with a description and pictures."""

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), name="desk_feature_name_unique"),
        ]

    def __str__(self):
        return self.name


class FeatureImage(models.Model):
    """A picture of a piece of equipment (gallery; cover = lowest position)."""

    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="desk-features/")
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"Image {self.position} of {self.feature}"


class DeskAdminSetting(models.Model):
    """Campus-wide desksharing administration settings (singleton, pk 1)."""

    class PlaceNamePattern(models.TextChoices):
        LETTER = "letter", "Room + letter"
        NUMBER = "number", "Room + number"

    place_name_pattern = models.CharField(
        max_length=10, choices=PlaceNamePattern.choices, default=PlaceNamePattern.LETTER
    )

    class Meta:
        verbose_name = "desksharing admin setting"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"Place names: {self.get_place_name_pattern_display()}"


class Building(TimeStampedModel):
    """A campus building, shared by all departments: the short code people
    use ("15", "AX"), an optional description ("EW-Gebäude") and the
    address. App admins maintain the list; department admins may add one."""

    code = models.CharField(max_length=20)
    description = models.CharField(max_length=200, blank=True)
    address = models.TextField(blank=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(Lower("code"), name="desk_building_code_unique"),
        ]

    def __str__(self):
        return f"{self.code} – {self.description}" if self.description else self.code


class Floor(TimeStampedModel):
    """A floor of a building with its plan, shared by all departments."""

    building = models.ForeignKey(
        Building, null=True, blank=True, on_delete=models.PROTECT, related_name="floors"
    )
    name = models.CharField(max_length=100)
    position = models.PositiveIntegerField(default=0)
    scale_px_per_m = models.FloatField(null=True, blank=True)
    plan = models.JSONField(default=dict, blank=True)
    # Soft delete: false once removed while its places have reservation history.
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["building__code", "position", "name"]
        constraints = [
            models.UniqueConstraint(
                "building", Lower("name"), name="desk_floor_name_per_building"
            ),
        ]

    def __str__(self):
        return f"{self.building_code} {self.name}".strip()

    @property
    def building_code(self) -> str:
        """The building's short code, "" without a building (select_related
        ``building`` where this runs per row)."""
        return self.building.code if self.building_id else ""

    def save(self, *args, **kwargs):
        if not self.plan:
            self.plan = {"shapes": []}
        super().save(*args, **kwargs)


class FloorTemplate(models.Model):
    """A floor's admin-only drawing template (re-encoded image). Kept in the
    database, not under MEDIA_ROOT (served unauthenticated), and streamed
    only by an admin-gated view. A table of its own so that no query through
    a floor ever loads the blob."""

    floor = models.OneToOneField(Floor, on_delete=models.CASCADE, related_name="template")
    data = models.BinaryField()
    content_type = models.CharField(max_length=50)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Template of {self.floor}"


class Room(TimeStampedModel):
    class Kind(models.TextChoices):
        OFFICE = "office", "Office"
        MEETING = "meeting", "Meeting"

    floor = models.ForeignKey(Floor, on_delete=models.CASCADE, related_name="rooms")
    # The department its places belong to by default (null = unassigned).
    pool = models.ForeignKey(
        "catalog.ResourcePool",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="desk_rooms",
    )
    # Default access groups of its places: a place follows them unless
    # ``Place.groups_overridden``.
    access_groups = models.ManyToManyField(
        "accounts.AccessGroup", blank=True, related_name="desk_rooms_default"
    )
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.OFFICE)
    # Soft delete: false once removed while its places have reservation history.
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["floor_id", "name"]
        constraints = [
            models.UniqueConstraint("floor", Lower("name"), name="desk_room_name_per_floor"),
        ]

    def __str__(self):
        return f"{self.floor} / {self.name}"


class Place(TimeStampedModel):
    class Kind(models.TextChoices):
        DESK = "desk", "Desk"
        MEETING_ROOM = "meeting_room", "Meeting room"

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="places")
    # The effective department (null = unassigned: not bookable, not shown
    # to members). Follows ``room.pool`` unless ``pool_overridden``.
    pool = models.ForeignKey(
        "catalog.ResourcePool",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="desk_places",
        db_index=True,
    )
    pool_overridden = models.BooleanField(default=False)
    kind = models.CharField(max_length=15, choices=Kind.choices, default=Kind.DESK)
    name = models.CharField(max_length=100)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    features = models.ManyToManyField(Feature, blank=True, related_name="places")
    # Equals ``room.access_groups`` unless ``groups_overridden``.
    access_groups = models.ManyToManyField(
        "accounts.AccessGroup", blank=True, related_name="desk_places"
    )
    groups_overridden = models.BooleanField(default=False)
    is_special = models.BooleanField(default=False)
    fixed_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # {"x": float, "y": float, "rotation": float} in plan coordinates.
    plan_symbol = models.JSONField(null=True, blank=True)
    qr_token = models.CharField(max_length=32, unique=True, default=new_qr_token)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["room_id", "name"]
        constraints = [
            # A fixed desk is never a special place: special places are shown
            # individually in the statistics, and a fixed desk's assigned hours
            # would reveal its owner's absence days.
            models.CheckConstraint(
                name="desk_fixed_place_not_special",
                condition=Q(is_special=False) | Q(fixed_owner__isnull=True),
            )
        ]

    def __str__(self):
        return self.name

    @property
    def is_bookable(self) -> bool:
        """Assigned to a department, active, in an active room on an active floor."""
        return (
            self.pool_id is not None and self.is_active
            and self.room.is_active and self.room.floor.is_active
        )

    def save(self, *args, **kwargs):
        # A new place takes its room's department unless it deliberately differs.
        if self._state.adding and self.pool_id is None and not self.pool_overridden and self.room_id:
            self.pool = self.room.pool
        update_fields = kwargs.get("update_fields")
        track = not self._state.adding and self.pk and (
            update_fields is None or "fixed_owner" in update_fields
            or "fixed_owner_id" in update_fields
        )
        old_owner = (
            Place.objects.filter(pk=self.pk).values_list("fixed_owner_id", flat=True).first()
            if track else None
        )
        super().save(*args, **kwargs)
        if track and old_owner != self.fixed_owner_id:
            self.sync_owner_use()

    def sync_owner_use(self) -> None:
        """Recompute ``Reservation.owner_use`` of the reservations not yet
        ended after the fixed owner changed (ended rows keep their history).
        ``save()`` calls it; call it after a queryset ``update()`` of
        ``fixed_owner``."""
        from django.utils import timezone

        rows = Reservation.objects.filter(
            place=self, holder__isnull=False, period__endswith__gt=timezone.now()
        )
        if self.fixed_owner_id:
            rows.filter(holder_id=self.fixed_owner_id).update(owner_use=True)
            rows.exclude(holder_id=self.fixed_owner_id).update(owner_use=False)
        else:
            rows.update(owner_use=False)

    def has_reservations(self) -> bool:
        """Whether the place has any reservation (of any status) in its history."""
        return self.reservations.exists()


class Series(models.Model):
    """A weekly recurring reservation of one place. The occurrences are
    ordinary ``Reservation``s created up front for the whole validity."""

    holder = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="desk_series",
    )
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="series")
    # The department the series was made in (the place's at creation; like
    # ``Reservation.pool``): retention, rights and admin lists. Kept when the
    # place later changes department.
    pool = models.ForeignKey(
        "catalog.ResourcePool",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="desk_series",
        db_index=True,
    )
    # Weekdays, 0 = Monday.
    weekdays = ArrayField(models.PositiveSmallIntegerField(), size=7)
    start_hour = models.PositiveSmallIntegerField()
    end_hour = models.PositiveSmallIntegerField()
    valid_from = models.DateField()
    valid_until = models.DateField()
    comment = models.CharField(max_length=200, blank=True)
    # Set when the whole series was cancelled (the row stays for the history).
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # Extension reminders already sent for the current ``valid_until``
    # (28 and 7 days before it; reset when the series is extended).
    reminder_28_sent = models.BooleanField(default=False)
    reminder_7_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["valid_from", "pk"]
        verbose_name_plural = "series"

    def __str__(self):
        return f"{self.place} {self.valid_from}..{self.valid_until}"

    def save(self, *args, **kwargs):
        if self._state.adding and self.pool_id is None and self.place_id:
            self.pool_id = self.place.pool_id
        super().save(*args, **kwargs)


class Reservation(models.Model):
    """One place for whole local hours of one day (``period`` is [start, end))."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"
        RELEASED = "released", "Released"

    class ReleaseReason(models.TextChoices):
        NONE = "", "-"
        NO_SHOW = "no_show", "No-show"
        ABSENCE = "absence", "Absence"
        HOLDER = "holder", "Holder"
        ADMIN = "admin", "Admin"
        REQUEST = "request", "Request"
        BLOCK = "block", "Block"
        RIGHTS = "rights", "Rights"
        DISPLAY = "display", "Display"

    # PROTECT: places with reservations are soft-deleted (history for stats).
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="reservations")
    # The department the booking was made in (the place's at creation); kept
    # when the place later changes department.
    pool = models.ForeignKey(
        "catalog.ResourcePool",
        null=True,
        on_delete=models.SET_NULL,
        related_name="desk_reservations",
        db_index=True,
    )
    # Null after anonymization.
    holder = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="desk_reservations",
    )
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # Places booked together in one action.
    group = models.UUIDField(default=uuid.uuid4, db_index=True)
    # SET_NULL: deleting a series (admin) must not erase reservation history.
    series = models.ForeignKey(
        Series, null=True, blank=True, on_delete=models.SET_NULL, related_name="reservations"
    )
    period = DateTimeRangeField()
    comment = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    late_until = models.DateTimeField(null=True, blank=True)
    potentially_free_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.CharField(
        max_length=10, choices=ReleaseReason.choices, default="", blank=True
    )
    no_show = models.BooleanField(default=False)
    # Snapshot of the holder's opt-out at booking time.
    holder_hidden = models.BooleanField(default=False)
    # The holder is the place's fixed owner (set on create, move and swap;
    # kept after anonymization for the no-show rule and statistics).
    owner_use = models.BooleanField(default=False)
    # Set only on anonymous bookings made at a door display.
    display = models.ForeignKey(
        "Display",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="anonymous_reservations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["period", "place_id"]
        constraints = [
            ExclusionConstraint(
                name="desk_no_overlapping_active_reservations",
                expressions=[
                    ("place", RangeOperators.EQUAL),
                    ("period", RangeOperators.OVERLAPS),
                ],
                condition=Q(status="active"),
            )
        ]

    def __str__(self):
        return f"{self.place} {self.period}"

    def save(self, *args, **kwargs):
        # Every creation path: the fixed owner using their own place.
        if self._state.adding and self.holder_id and self.place_id:
            self.owner_use = self.place.fixed_owner_id == self.holder_id
        if self._state.adding and self.pool_id is None and self.place_id:
            self.pool_id = self.place.pool_id
        super().save(*args, **kwargs)


class Display(TimeStampedModel):
    """A device registered with the server: an e-ink door/item sign (the server
    renders frames, the device only shows them) or a colour staff board."""

    class Kind(models.TextChoices):
        DOOR = "door", "Door / item sign"
        BOARD = "board", "Staff board"

    class BoardTheme(models.TextChoices):
        LIGHT = "light", "Light"
        DARK = "dark", "Dark"
        AUTO = "auto", "Auto"

    class BoardContent(models.TextChoices):
        STAFF = "staff", "Staff"
        ITEMS = "items", "Items"

    class Panel(models.TextChoices):
        SMALL = "2.1", '2.1"'
        WIDE = "5.79", '5.79"'

    name = models.CharField(max_length=100, blank=True)
    room = models.ForeignKey(
        Room, null=True, blank=True, on_delete=models.SET_NULL, related_name="displays"
    )
    # Item sign (spec §6.5): a single lendable unit instead of a room.
    resource = models.ForeignKey(
        "catalog.Resource", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="displays",
    )
    kind = models.CharField(max_length=5, choices=Kind.choices, default=Kind.DOOR)
    # Boards have no panel (stored as "").
    panel = models.CharField(max_length=5, choices=Panel.choices, blank=True)
    board_pools = models.ManyToManyField(
        "catalog.ResourcePool", blank=True, related_name="boards"
    )
    board_groups = models.ManyToManyField(
        "accounts.AccessGroup", blank=True, related_name="boards"
    )
    board_content = models.CharField(
        max_length=5, choices=BoardContent.choices, default=BoardContent.STAFF
    )
    board_theme = models.CharField(
        max_length=5, choices=BoardTheme.choices, default=BoardTheme.AUTO
    )
    secret_hash = models.CharField(max_length=64, unique=True)
    pairing_code = models.CharField(max_length=8, blank=True, db_index=True)
    pairing_expires_at = models.DateTimeField(null=True)
    paired_at = models.DateTimeField(null=True)
    last_seen_at = models.DateTimeField(null=True)
    battery_mv = models.PositiveIntegerField(null=True)
    firmware = models.CharField(max_length=40, blank=True)
    last_etag = models.CharField(max_length=64, blank=True)
    ui_state = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind="door")
                    & (Q(room__isnull=True) | Q(resource__isnull=True))
                ) | (
                    Q(kind="board")
                    & Q(room__isnull=True, resource__isnull=True, panel="")
                ),
                name="display_kind_target",
            )
        ]

    @property
    def is_paired(self) -> bool:
        if self.kind == self.Kind.BOARD:
            return self.paired_at is not None
        return self.room_id is not None or self.resource_id is not None

    def __str__(self):
        return self.name or f"Display {self.pk}"


class DisplayEvent(models.Model):
    """Audit row for a button action at a door display. Holds no person data."""

    class Action(models.TextChoices):
        CHECK_IN = "check_in", "Check-in"
        CHECK_OUT = "check_out", "Check-out"
        BOOK = "book", "Book"

    display = models.ForeignKey(Display, null=True, on_delete=models.SET_NULL)
    # Survives deleting the display.
    display_label = models.CharField(max_length=120)
    pool = models.ForeignKey("catalog.ResourcePool", null=True, on_delete=models.SET_NULL)
    room = models.ForeignKey(Room, null=True, on_delete=models.SET_NULL)
    place = models.ForeignKey(Place, null=True, on_delete=models.SET_NULL)
    reservation = models.ForeignKey(Reservation, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=10, choices=Action.choices)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{self.display_label} {self.action}"


class Absence(models.Model):
    """A period (whole local days, inclusive) in which a person is away.
    No reason is stored (privacy); deleted after retention (``privacy.anonymize_due``)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_absences"
    )
    start_date = models.DateField()
    end_date = models.DateField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_date", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")),
                name="desk_absence_end_after_start",
            )
        ]

    def __str__(self):
        return f"{self.user} {self.start_date}..{self.end_date}"


class SwapRequest(models.Model):
    """A request to exchange the places of two reservations of the same day.
    ``from_reservation`` belongs to the requester, ``to_reservation`` to the
    person asked."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        WITHDRAWN = "withdrawn", "Withdrawn"

    from_reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, related_name="swap_requests_out"
    )
    to_reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, related_name="swap_requests_in"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"swap {self.from_reservation_id} <-> {self.to_reservation_id} ({self.status})"


class ReleaseRequest(models.Model):
    """A request to the holder to hand over the rest of a reservation."""

    Status = SwapRequest.Status

    reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, related_name="release_requests"
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    # Whether the holder may see the requester's name.
    show_name = models.BooleanField(default=False)
    # The hours wanted (one day); null = the legacy "rest of the reservation".
    wanted_period = DateTimeRangeField(null=True, blank=True)
    # Requests created together from one multi-day booking.
    batch = models.UUIDField(null=True, blank=True, db_index=True)
    # The reservation the requester received on acceptance.
    result = models.ForeignKey(
        Reservation, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # The series whose taken date this asks for: the handed-over reservation
    # becomes one of its occurrences.
    series = models.ForeignKey(
        "Series", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Created by an assistant for somebody else beyond the advance quota: on
    # acceptance the quota is not checked again (the horizon still is).
    limits_waived = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"release {self.reservation_id} ({self.status})"


class DeskProfile(models.Model):
    """Per-person desksharing preferences."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_profile"
    )
    # Opt-out: hide the name as holder of desks everywhere in the UI.
    hide_name = models.BooleanField(default=False)
    # Local day of the last daily summary mail (so re-runs never duplicate it).
    last_summary_date = models.DateField(null=True, blank=True)
    # The person's own saved status texts (at most 5, newest first).
    own_statuses = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f"Desk profile {self.user}"


class NotificationPreference(models.Model):
    """Channel per person and event; no row means the default (``mail``).
    ``push`` and ``both`` are stored for spec 2 but not accepted yet."""

    class Channel(models.TextChoices):
        MAIL = "mail", "Mail"
        PUSH = "push", "Push"
        BOTH = "both", "Mail and push"
        OFF = "off", "Off"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_notification_prefs"
    )
    event = models.CharField(max_length=40)
    channel = models.CharField(max_length=5, choices=Channel.choices, default=Channel.MAIL)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "event"], name="desk_pref_unique_user_event"),
        ]

    def __str__(self):
        return f"{self.user_id} {self.event}={self.channel}"


class FavoritePlace(models.Model):
    """A place or meeting room a person marked as favourite. Personal: only
    the person sees it; it never enters statistics. Rows for places the
    person may no longer book are dropped when the list is read."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_favorites"
    )
    place = models.ForeignKey(Place, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["user", "place"], name="desk_favorite_unique_user_place"),
        ]

    def __str__(self):
        return f"{self.user_id} ★ {self.place_id}"


class PersonalStatus(models.Model):
    """The voluntary status a person shows next to their name ("Gleich
    zurück"): one row per person, no history; expired rows are purged."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="desk_status"
    )
    text = models.CharField(max_length=30)
    until = models.DateTimeField()
    set_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "personal statuses"

    def __str__(self):
        return f"{self.user}: {self.text}"
