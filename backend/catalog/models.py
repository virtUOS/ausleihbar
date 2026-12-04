# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Catalog domain models: product types, products, resources, grouping."""
import datetime

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from common.models import SoftDeleteModel, TimeStampedModel

from .fields import EncryptedTextField
from .richtext import RichHtmlModelMixin


def default_closed_weekdays():
    """Default closed weekdays: Saturday and Sunday (Mon=0 … Sun=6)."""
    return [5, 6]


def default_attribute_schema():
    """Return an empty attribute schema for a new ProductType.

    The schema is a list of attribute definitions. Each entry describes a
    dynamic attribute, e.g.:

        {
            "key": "serial_number",
            "label": "Serial number",
            "type": "string",      # short_text, long_text, date, time, number,
                                   # url, media, image
            "scope": "product",  # or "device": filled in per device (#106)
            "default": "",
            "visible": True,       # shown to borrowers
            "required": False,     # mandatory when creating a product
        }
    """
    return []


class ProductType(SoftDeleteModel):
    """Reusable template defining dynamic attributes for products."""

    name = models.CharField(max_length=255, unique=True)
    description = models.TextField(blank=True)
    attribute_schema = models.JSONField(default=default_attribute_schema, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# Range of ``Product.checkin_release_minutes`` (also checked on ZIP import).
CHECKIN_MINUTES_MIN = 5
CHECKIN_MINUTES_MAX = 240


class Product(RichHtmlModelMixin, SoftDeleteModel):
    """Catalog entry derived from a ProductType.

    A product is a group of equivalent resources (ADR-0001, concept §1.3).
    """

    # Rich HTML (#98): "Product details" and the return information are
    # authored in the rich-text editor; sanitized on every save().
    rich_fields = (
        "description", "description_de", "description_en",
        "return_info", "return_info_de", "return_info_en",
    )

    class LendingType(models.TextChoices):
        HOURS = "hours", "Hours"
        DAYS = "days", "Days"

    class UseType(models.TextChoices):
        LOAN = "loan", "Loan"
        ONSITE = "onsite", "On-site use"

    class OverdueReminders(models.TextChoices):
        # auto: day lendings are reminded, hourly ones not (#221).
        AUTO = "auto", "Automatic"
        ALWAYS = "always", "Always"
        NEVER = "never", "Never"

    product_type = models.ForeignKey(
        ProductType,
        on_delete=models.PROTECT,
        related_name="products",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    short_description = models.CharField(max_length=200, blank=True)
    # Guidance shown to lenders at return time: what to check before taking the
    # device back (concept §6.3). Not shown to borrowers.
    return_info = models.TextField(blank=True)

    lending_type = models.CharField(
        max_length=10,
        choices=LendingType.choices,
        default=LendingType.DAYS,
    )
    # Lent out vs. reserved for use on site (#116). Booking logic is the same;
    # only wording differs — and, for on-site use, whether the desk hands the
    # item out at all (requires_handout; ignored for loans).
    use_type = models.CharField(
        max_length=10,
        choices=UseType.choices,
        default=UseType.LOAN,
    )
    requires_handout = models.BooleanField(
        default=True,
        help_text="On-site use only: the desk hands the item out and takes it "
        "back. Without, the booking is a time slot that closes automatically.",
    )
    # Item check-in (self-service hourly use): the borrower confirms the start;
    # an unconfirmed booking is released after ``checkin_release_minutes``.
    checkin_required = models.BooleanField(
        default=False,
        help_text="Self-service, hourly products only: the borrower must check "
        "in; an unconfirmed booking is released.",
    )
    checkin_release_minutes = models.PositiveSmallIntegerField(
        default=30,
        validators=[
            MinValueValidator(CHECKIN_MINUTES_MIN), MaxValueValidator(CHECKIN_MINUTES_MAX),
        ],
        help_text="Minutes after the start when an unconfirmed booking is released.",
    )
    # Overdue pickup/return reminders for this product (#221): ``auto`` =
    # only when lent by the day (an hourly lending is usually back by closing
    # time, recorded or not). Resolved by ``lending.services.reminds_overdue``.
    overdue_reminders = models.CharField(
        max_length=10,
        choices=OverdueReminders.choices,
        default=OverdueReminders.AUTO,
    )
    min_duration = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Minimum lending duration in the lending_type unit (overrides pool default).",
    )
    max_duration = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum lending duration in the lending_type unit (overrides pool default).",
    )
    min_gap = models.PositiveIntegerField(
        default=0,
        help_text="Minimum gap between two bookings of a device, in the "
        "lending_type unit (days/hours). 0 = no gap.",
    )
    missing_notice_lead = models.PositiveIntegerField(
        default=0,
        help_text="How far before pickup to warn the next borrower that the "
        "product is missing, in the lending_type unit. 0 = never notify.",
    )

    # Concrete attribute values matching the product type's attribute_schema.
    attributes = models.JSONField(default=dict, blank=True)

    # Complementary devices ("Ergänzende Gegenstände", #23): symmetric — linking A to B
    # also links B to A.
    complementary_products = models.ManyToManyField("self", blank=True)
    # This product's own display order of its complements (list of product ids).
    # Complements not listed (e.g. linked from the other side) sort after.
    complementary_order = ArrayField(
        models.PositiveIntegerField(), default=list, blank=True
    )
    # Shop navigation (#78, ADR-0011): a product can sit in several categories.
    categories = models.ManyToManyField(
        "Category", related_name="products", blank=True
    )

    class Meta:
        ordering = ["title"]

    @property
    def is_self_service(self):
        """On-site use without desk hand-out (#116)."""
        return self.use_type == self.UseType.ONSITE and not self.requires_handout

    @property
    def checkin_allowed(self):
        """Item check-in only fits self-service products lent by the hour."""
        return self.is_self_service and self.lending_type == self.LendingType.HOURS

    def clean(self):
        from django.core.exceptions import ValidationError

        super().clean()
        if self.checkin_required and not self.checkin_allowed:
            raise ValidationError({
                "checkin_required": "Check-in is only available for "
                "self-service on-site products lent by the hour."
            })

    def __str__(self):
        return self.title


class ProductImage(TimeStampedModel):
    """One image in a product's gallery. The lowest ``position`` is the cover
    used on cards and as the product page's first image (concept §1.3)."""

    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="images"
    )
    image = models.ImageField(upload_to="products/")
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.product.title} image #{self.position}"


class ResourcePool(RichHtmlModelMixin, SoftDeleteModel):
    """Physical location that holds resources (concept §1.5)."""

    # Sanitized on every save() (I1), not just through the API serializer —
    # see RichHtmlModelMixin.
    rich_fields = (
        "description", "description_de", "description_en",
        "directions", "directions_de", "directions_en",
    )

    name = models.CharField(max_length=255, unique=True)
    pool_id = models.CharField(max_length=64, unique=True)
    # Rich HTML (#5): authored in the pool form's rich-text editor.
    description = models.TextField(blank=True)

    # Postal/building address (multi-line) and the specific room, kept separate.
    address = models.TextField(blank=True)
    room = models.CharField(max_length=255, blank=True)
    image = models.ImageField(upload_to="pools/", blank=True, null=True)
    directions = models.TextField(blank=True)
    phone = models.CharField(max_length=64, blank=True)
    email = models.EmailField(blank=True)
    # Optional note shown in this pool's block of borrower emails, e.g.
    # "This pool is only available to students of subject XY" (issue #30).
    # Translatable (de/en); appears wherever the pool is listed in a mail.
    email_note = models.TextField(blank=True)
    # Email the pool's contact (``email``) when one of its resources is marked
    # defective (concept §3.6). No effect if no contact email is set.
    notify_on_defect = models.BooleanField(default=True)
    # Email the pool's contact (``email``) when a borrower cancels a booking
    # that involves this pool (concept §6.5). No effect without a contact email.
    notify_on_cancellation = models.BooleanField(default=True)
    # Email the pool's contact (``email``) when an item is still not back one
    # interval after its last overdue return reminder (#221) — once per item;
    # items due together share one mail per booking and pool. No effect
    # without a contact email.
    notify_on_overdue_return = models.BooleanField(default=True)
    # Require borrowers to enter a message when their order includes a resource
    # from this pool. If any pool in a cart requires it, the note becomes
    # mandatory on submit (concept §6.1).
    require_booking_note = models.BooleanField(default=False)
    # Optionally open a GitLab issue when a resource here is marked defective
    # (per-pool, opt-in — most pools leave this blank). The full project URL
    # may differ per pool, server included, e.g.
    # "https://gitlab.example.com/group/project". The access token is
    # write-only: never returned by the API and hidden in the Django admin.
    defect_gitlab_url = models.URLField(blank=True)
    defect_gitlab_token = EncryptedTextField(blank=True, default="")

    # Structured opening hours incl. breaks, e.g. {"mon": [["09:00", "17:00"]], ...}.
    opening_hours = models.JSONField(default=dict, blank=True)
    # Weekdays the pool is closed (0=Mon … 6=Sun) — not bookable on those days.
    closed_weekdays = ArrayField(
        models.PositiveSmallIntegerField(),
        default=default_closed_weekdays,
        blank=True,
    )
    # Minimum lead time (in hours) required between booking and pickup.
    lead_time_hours = models.PositiveIntegerField(default=0)
    # Manual shop order (#6); new pools append at the end via PositionOrderedMixin.
    position = models.PositiveIntegerField(default=0, db_index=True)
    # Accent palette key (#16) — one of the curated keys, or "" for neutral.
    accent_color = models.CharField(max_length=20, blank=True, default="")
    # How far into the future bookings are allowed (in months). Mandatory;
    # prevents stray bookings years ahead. Concept §1.5 / §3.5.
    max_booking_months = models.PositiveIntegerField(default=24)

    # Default lending duration bounds per lending type (override the system default).
    default_min_days = models.PositiveIntegerField(null=True, blank=True)
    default_max_days = models.PositiveIntegerField(null=True, blank=True)
    default_min_hours = models.PositiveIntegerField(null=True, blank=True)
    default_max_hours = models.PositiveIntegerField(null=True, blank=True)

    is_active = models.BooleanField(default=True)

    # Personal pool of a lecturer (LTI course pools): never open to everyone
    # (``accounts.eligibility``), independent of whether ``owner`` still exists.
    is_personal = models.BooleanField(default=False)
    # The lecturer owning a personal pool: a lender of the pool who may edit a
    # subset of its settings. Display/edit rights only — restriction follows
    # ``is_personal``. Null for normal pools (or once the owner is deleted).
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_pools",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Resource(SoftDeleteModel):
    """A single physical device or room available for lending (concept §1.4)."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        BLOCKED = "blocked", "Blocked"
        DEFECTIVE = "defective", "Defective"
        RETIRED = "retired", "Retired"

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="resources",
    )
    resource_pool = models.ForeignKey(
        ResourcePool,
        on_delete=models.PROTECT,
        related_name="resources",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.AVAILABLE,
    )
    # Human-readable, pool-scoped identifier, e.g. "DigiLab-001" (ADR concept C4).
    inventory_number = models.CharField(max_length=255, unique=True)
    qr_code_id = models.CharField(max_length=255, unique=True)
    # Manufacturer serial number of this physical unit (optional).
    serial_number = models.CharField(max_length=255, blank=True)
    # What is wrong, set when status is defective; cleared on repair.
    defect_note = models.CharField(max_length=500, blank=True)

    # Lender-internal quality rating (1–5 stars); does not affect bookability,
    # only allocation order (best rating first). Never shown to borrowers.
    condition_rating = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    condition_note = models.CharField(max_length=500, blank=True)

    storage_location = models.CharField(max_length=255, blank=True)
    procurement_date = models.DateField(null=True, blank=True)
    warranty_end = models.DateField(null=True, blank=True)
    value = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    procuring_institution = models.CharField(max_length=255, blank=True)
    owning_institution = models.CharField(max_length=255, blank=True)
    # Values for the product type's device-scope properties (#106), e.g.
    # last maintenance; shape like Product.attributes.
    attributes = models.JSONField(default=dict, blank=True)

    # Optional overrides of the product's lending settings.
    lending_type = models.CharField(
        max_length=10,
        choices=Product.LendingType.choices,
        blank=True,
    )
    # Device-level lending-duration limits in the product's lending unit;
    # empty = inherit from the product, then the pool default (#109,
    # resolved in ``lending.durations``).
    min_duration = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
        help_text="Minimum lending duration of this device (empty = inherit from product/pool).",
    )
    max_duration = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
        help_text="Maximum lending duration of this device (empty = inherit from product/pool).",
    )

    class Meta:
        ordering = ["inventory_number"]

    def __str__(self):
        return f"{self.inventory_number} ({self.product.title})"


class ResourceDefect(TimeStampedModel):
    """One recorded defect on a resource (history).

    ``created_at`` is when the defect was reported; ``resolved_at`` is set when
    the resource is returned to service. Records are created/closed
    automatically when a resource's status moves to/from ``defective``.
    """

    resource = models.ForeignKey(
        Resource, on_delete=models.CASCADE, related_name="defects"
    )
    note = models.CharField(max_length=500, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    # Link to the GitLab issue opened for this defect, when the pool has the
    # integration configured (see ResourcePool.defect_gitlab_url).
    gitlab_issue_url = models.URLField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Defect on {self.resource_id} ({'resolved' if self.resolved_at else 'open'})"


class Category(SoftDeleteModel):
    """A shop navigation node (#78, ADR-0011): Section → Category →
    Subcategory (any depth) → Product.

    ``parent`` is PROTECT: a category with children (live or trashed) can't be
    hard-deleted — purge children first (``children_first``). Only top-level
    categories (no parent) may be placed in sections.
    """

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="categories/", blank=True, null=True)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    # Manual display order among siblings; new entries are appended at the end.
    position = models.PositiveIntegerField(default=0, db_index=True)
    # Manual display order of the products directly in this category (list of
    # product ids). Products not listed (e.g. newly added) sort after.
    product_order = ArrayField(models.IntegerField(), default=list, blank=True)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["position", "name"]
        # Live sibling names are unique (a root's siblings are the other
        # roots): the path of names is the category's natural key in the ZIP
        # transfer. Trashed rows don't count, so a restore can conflict.
        constraints = [
            models.UniqueConstraint(
                fields=["parent", "name"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_live_category_name_per_parent",
                violation_error_message="A category with this name already exists here.",
            ),
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(parent__isnull=True, deleted_at__isnull=True),
                name="unique_live_root_category_name",
                violation_error_message="A top-level category with this name already exists.",
            ),
        ]

    def __str__(self):
        return self.name

    def ancestors(self):
        """Ancestors from the root down to the direct parent (trashed included)."""
        chain = []
        seen = {self.pk}
        node = self.parent
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    @property
    def depth(self):
        """0 for a top-level category."""
        return len(self.ancestors())

    def descendant_ids(self):
        """Ids of all (live and trashed) descendants, without ``self``."""
        found = set()
        frontier = [self.pk]
        while frontier:
            children = set(
                Category.all_objects.filter(parent_id__in=frontier).values_list(
                    "pk", flat=True
                )
            ) - found - {self.pk}
            found |= children
            frontier = list(children)
        return found

    def validate_parent(self, parent):
        """Raise ``ValidationError`` if ``parent`` can't be this category's
        parent: itself, one of its descendants, or a trashed category.
        ``None`` (top-level) is always fine. Reusable by serializers."""
        from django.core.exceptions import ValidationError

        if parent is None:
            return
        if self.pk and (parent.pk == self.pk or parent.pk in self.descendant_ids()):
            raise ValidationError("A category cannot be placed below itself.")
        if parent.is_trashed or any(a.is_trashed for a in parent.ancestors()):
            raise ValidationError(
                "A trashed category (or one below a trashed category) cannot be a parent."
            )

    def clean(self):
        from django.core.exceptions import ValidationError

        super().clean()
        if self.parent_id is None:
            return
        parent = Category.all_objects.filter(pk=self.parent_id).first()
        if parent is not None:
            try:
                self.validate_parent(parent)
            except ValidationError as exc:
                raise ValidationError({"parent": exc.messages}) from exc
        if self.pk and self.sections.exists():
            raise ValidationError(
                {"parent": "A category in a section must stay top-level."}
            )

    def _restore_at_end(self):
        """Un-trash this one row and append it after its live siblings: its
        old position may have been taken while it was in the trash."""
        last = (
            Category.objects.filter(parent_id=self.parent_id)
            .exclude(pk=self.pk)
            .order_by("-position")
            .values_list("position", flat=True)
            .first()
        )
        self.position = (last + 1) if last is not None else 0
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=["position", "deleted_at", "deleted_by", "updated_at"])

    def restore(self):
        """Restore this category and any trashed ancestors (root first), so
        it never sits below a trashed parent. Each restored row is appended
        after its live siblings."""
        for node in self.ancestors():
            if node.is_trashed:
                node._restore_at_end()
        self._restore_at_end()

    @staticmethod
    def children_first(categories):
        """``categories`` sorted deepest first — the hard-delete order that
        never trips the PROTECT on ``parent``."""
        return sorted(categories, key=lambda c: c.depth, reverse=True)


class Section(SoftDeleteModel):
    """Groups top-level categories (and sets) into a section ("Sparte",
    concept §1.6; ADR-0011).

    Renamed from the earlier ``Department`` to match the concept terminology
    (ADR-0003).
    """

    title = models.CharField(max_length=255, unique=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="sections/", blank=True, null=True)
    sets = models.ManyToManyField("ProductSet", related_name="sections", blank=True)
    # Shop navigation (#78, ADR-0011): top-level categories only.
    categories = models.ManyToManyField(
        Category,
        related_name="sections",
        blank=True,
        limit_choices_to={"parent__isnull": True},
    )
    # Manual display order of the categories / sets within this section
    # (lists of ids). Entries not listed (e.g. newly added) sort after the
    # listed ones.
    set_order = ArrayField(models.PositiveIntegerField(), default=list, blank=True)
    category_order = ArrayField(
        models.PositiveIntegerField(), default=list, blank=True
    )
    # Manual display order; new entries are appended at the end (concept §1.6).
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["position", "title"]

    def __str__(self):
        return self.title


class ProductSet(RichHtmlModelMixin, SoftDeleteModel):
    """A list of products frequently lent together (concept §1.1, C3).

    A set belongs to one resource pool; all its products are lent from there.
    Each product is listed once with the number of units the set needs
    (``ProductSetItem``, #93); ``products`` reads through those rows.
    The pool is required by the manage API; older sets without one stay
    readable but are not bookable. Images live in a gallery
    (``ProductSetImage``, cover = lowest position); like products, a set may
    sit in several shop categories.
    """

    # Sanitized on every save() (I1) — see RichHtmlModelMixin.
    rich_fields = ("description", "description_de", "description_en")

    name = models.CharField(max_length=255, unique=True)
    # Rich HTML (#93), authored in the set form's rich-text editor.
    description = models.TextField(blank=True)
    resource_pool = models.ForeignKey(
        ResourcePool,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="product_sets",
    )
    products = models.ManyToManyField(
        Product, through="ProductSetItem", related_name="product_sets", blank=True
    )
    # Shop navigation (#93 follow-up): a set is listed on the pages of these
    # categories (and their ancestors), like ``Product.categories``.
    categories = models.ManyToManyField(
        "Category", related_name="product_sets", blank=True
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def ordered_items(self):
        """The set's items (with their product) in the curated order, without
        trashed products (as ``products`` hides them). Uses a prefetched
        ``items`` (``prefetch_related("items__product")``) when present, else
        one joined query."""
        if "items" in getattr(self, "_prefetched_objects_cache", {}):
            return [i for i in self.items.all() if i.product.deleted_at is None]
        return list(
            self.items.filter(product__deleted_at__isnull=True).select_related(
                "product"
            )
        )


class ProductSetImage(TimeStampedModel):
    """One image in a set's gallery (#93 follow-up), like ``ProductImage``:
    the lowest ``position`` is the cover used on set cards."""

    product_set = models.ForeignKey(
        ProductSet, on_delete=models.CASCADE, related_name="images"
    )
    image = models.ImageField(upload_to="sets/")
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.product_set.name} image #{self.position}"


class ProductSetItem(models.Model):
    """One product of a set with the number of units it needs (#93)."""

    product_set = models.ForeignKey(
        ProductSet, on_delete=models.CASCADE, related_name="items"
    )
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="set_items"
    )
    quantity = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1)]
    )
    # Manual display order within the set.
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]
        # Kept as unique_together: it matches the unique index the former
        # auto-created M2M table already has (migration 0063).
        unique_together = [("product_set", "product")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1),
                name="productsetitem_quantity_gte_1",
            ),
        ]

    def __str__(self):
        return f"{self.product_set} – {self.quantity} × {self.product}"


class WelcomeSetting(RichHtmlModelMixin, models.Model):
    """Public welcome page content shown to not-yet-logged-in visitors.

    A singleton (pk forced to 1). ``text`` is admin-editable sanitized rich
    HTML (#5, authored in the rich-text editor); ``logo`` is the
    institution's logo shown in the shop header (raster image or SVG — a
    FileField, since ImageField would reject SVG).
    """

    # Sanitized on every save() (I1) — see RichHtmlModelMixin.
    rich_fields = ("text",)

    text = models.TextField(blank=True)
    logo = models.FileField(upload_to="branding/", blank=True, null=True)

    class Meta:
        verbose_name = "welcome setting"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Welcome page"


class NotificationSetting(models.Model):
    """Admin-editable custom text woven into the automatic reservation email.

    Singleton (pk=1). ``reservation_intro`` replaces the default opening line of
    the "reservation received" email; ``reservation_footer`` is a closing block
    shown before the signature. Both are optional and translatable (de/en) — the
    mail uses the borrower's language. The structured parts (pickup/pool details,
    booking number, link to "My bookings") are always kept (issue #30).
    """

    reservation_intro = models.TextField(blank=True)
    reservation_footer = models.TextField(blank=True)
    # Optional extra paragraphs woven into the other borrower emails (issue #30
    # follow-up). All optional and translatable. The closure notes give the
    # reason and stand right after the greeting; the others stand before the
    # mail's contact paragraph, or before the bookings link without one.
    rescheduled_note = models.TextField(blank=True)   # booking moved by a closure
    cancellation_note = models.TextField(blank=True)  # booking cancelled by a closure
    defect_note = models.TextField(blank=True)        # reserved device unavailable
    # Automatic reminder the day before pickup (``send_pickup_reminders``).
    pickup_reminder_enabled = models.BooleanField(default=True)
    # Local time from which the reminder goes out on the day before pickup
    # (no night mails; later runs still catch late confirmations).
    pickup_reminder_send_time = models.TimeField(default=datetime.time(9, 0))
    pickup_reminder_note = models.TextField(blank=True)
    # Reminders about a missed pickup / a missed return (#221,
    # ``send_overdue_reminders``, daily), counted per item: an item is first
    # listed on the day after its pickup day / last booked day, then every
    # ``*_interval_days``, at most ``*_count`` times. An item still out one
    # interval after its last return reminder is reported to the pool's
    # contact once (``ResourcePool.notify_on_overdue_return``); items due
    # together share one mail per booking and pool.
    overdue_pickup_enabled = models.BooleanField(default=True)
    overdue_pickup_count = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(10)]
    )
    overdue_pickup_interval_days = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(14)]
    )
    overdue_pickup_note = models.TextField(blank=True)
    overdue_return_enabled = models.BooleanField(default=True)
    overdue_return_count = models.PositiveSmallIntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(10)]
    )
    overdue_return_interval_days = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(14)]
    )
    overdue_return_note = models.TextField(blank=True)
    # Daily time at which held confirmation mails are actually sent (#26).
    confirmation_send_time = models.TimeField(default=datetime.time(17, 0))

    class Meta:
        verbose_name = "notification setting"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Notification settings"


class ShopSetting(models.Model):
    """System-wide start-page (logged-in shop) display settings. Singleton (pk=1)."""

    # Admin-toggled rows on the start page.
    show_popular = models.BooleanField(default=True)
    show_new_arrivals = models.BooleanField(default=True)
    # A product shows the "new" label for this many days after it was created
    # (0 disables the label). System-wide, not per product.
    new_product_days = models.PositiveIntegerField(default=30)

    class Meta:
        verbose_name = "shop setting"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Shop settings"


class Page(RichHtmlModelMixin, TimeStampedModel):
    """An admin-editable content page (a small CMS), e.g. Imprint or Privacy.

    The ``body`` is sanitized rich HTML (#5), authored in the rich-text
    editor and rendered as-is client-side, like the welcome page.
    Published pages can be linked from the site footer; ``slug`` is the public
    URL key (``/pages/<slug>``) and ``footer_order`` sorts the footer links.
    Unpublished pages stay editable in admin but are not publicly reachable —
    useful for drafting (e.g. a privacy statement awaiting review).
    """

    # Sanitized on every save() (I1) — see RichHtmlModelMixin.
    rich_fields = ("body", "body_de", "body_en")

    slug = models.SlugField(max_length=64, unique=True)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    # Drafts: editable in admin, but hidden from the footer and the public view.
    is_published = models.BooleanField(default=True)
    # Whether a published page appears as a footer link.
    show_in_footer = models.BooleanField(default=True)
    footer_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["footer_order", "title"]

    def __str__(self):
        return self.title


class Favorite(TimeStampedModel):
    """A borrower's saved product for quick re-booking (concept §4.x).

    Per (user, product); the favorites page lets a borrower pick a period and
    check availability across their marked favorites before reserving.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorites",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="favorited_by",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "product"], name="uniq_favorite_per_user"
            )
        ]

    def __str__(self):
        return f"{self.user} ♥ {self.product}"


class DataRegisterAck(models.Model):
    """Singleton (pk=1): the data register as an admin last confirmed it.

    ``snapshot`` maps entry key to ``{"category", "hash"}``
    (``common.data_register.snapshot``); a difference to the current register
    tells admins the privacy page needs a review.
    """

    snapshot = models.JSONField(default=dict)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return "Data register confirmation"


class TrashSetting(models.Model):
    """Singleton (pk=1): how long trashed objects are kept before purge (#7)."""

    retention_days = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(1)]
    )

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return "Trash settings"
