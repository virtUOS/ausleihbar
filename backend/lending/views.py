# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Read API for resource availability (ADR-0006)."""
import logging
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _
from rest_framework import mixins, serializers as drf_serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, ParseError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts import roles
from accounts.eligibility import eligible_pool_ids
from accounts.permissions import IsAdmin, IsLenderOrAdmin
from catalog.models import Product, ProductSet, Resource, ResourcePool
from catalog.navigation import product_category_groups

from .confirmations import dispatch_confirmation_mails
from .durations import calendar_limits
from .models import (
    SELF_SERVICE_ITEM,
    Block,
    Booking,
    BookingItem,
    CartSetting,
    HolidaySetting,
)
from .notifications import (
    send_booking_cancelled_by_team,
    format_date,
    send_cancellation_notice,
    send_reservation_email,
)
from .scope import admin_scope_pool_ids, lending_scope_pool_ids
from .serializers import (
    BlockCreateSerializer,
    BlockSerializer,
    BookingSerializer,
    CartSettingSerializer,
    HolidaySettingSerializer,
    ManageBookingSerializer,
)
from .services import (
    add_months,
    add_set_to_cart,
    add_to_cart,
    apply_block_to_bookings,
    create_walkin_booking,
    walkin_resource_options,
    WalkinPeriodError,
    walkin_period_issues,
    availability,
    availability_by_pool,
    cancel_booking_items,
    set_availability,
    availability_on_date,
    availability_per_day,
    availability_per_hour,
    closed_days_for_pools,
    get_active_cart,
    holiday_horizon_months,
    hourly_utilization_per_day,
    defect_stats,
    import_holidays,
    mark_resource_defective,
    overdue_items,
    product_stats,
    product_timeseries,
    refresh_holidays,
    remind_overdue_now,
    set_availability_per_day,
    set_availability_per_hour,
    set_hourly_utilization_per_day,
    submit_cart,
)
from .stats import stats_overview

logger = logging.getLogger(__name__)


def _parse_bound(value, *, is_end):
    """Parse an ISO datetime or date into an aware datetime.

    A date-only value maps to midnight; for the end bound one day is added so
    a day range like start=2026-06-01&end=2026-06-01 covers the whole day.
    """
    if not value:
        return None
    # Date-only value (no time component) -> treat as a full day.
    if "T" not in value and ":" not in value:
        d = parse_date(value)
        if d is None:
            return None
        dt = datetime.combine(d, time.min)
        if is_end:
            dt += timedelta(days=1)
    else:
        dt = parse_datetime(value)
        if dt is None:
            return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _visible_pool_ids(request, product):
    """Eligible pool ids for the request user, or 404 if the product is hidden.

    A product is visible when it has at least one resource in a pool the user
    may access (concept §3.4). Returns the eligible pool-id set to pass to the
    availability services so counts only reflect usable pools.
    """
    pool_ids = eligible_pool_ids(request.user)
    if not product.resources.filter(resource_pool_id__in=pool_ids).exists():
        raise Http404("No such product.")
    return pool_ids


def _scoped_pool_ids(request, product):
    """Eligible pool ids, optionally narrowed to a chosen `pool` query/body param
    (#10). 404 if the product is hidden; the chosen pool must be eligible and hold
    a resource for this product, else ignored (falls back to all eligible)."""
    pool_ids = _visible_pool_ids(request, product)  # may raise 404
    raw = request.query_params.get("pool")
    if raw is None:
        raw = (request.data or {}).get("pool")  # POST add-to-cart body
    if raw:
        try:
            chosen = int(raw)
        except (TypeError, ValueError):
            chosen = None
        if chosen in pool_ids and product.resources.filter(resource_pool_id=chosen).exists():
            return {chosen}
    return pool_ids


def _blocked_response(user):
    """A 403 Response if the user is suspended (concept §7.3), else None.

    Localized for the request's active language; ``code`` lets the SPA tell
    this apart from an expired session (#141)."""
    if not user.is_blocked():
        return None
    if user.blocked_permanently:
        message = _("Your account is blocked from new bookings.")
    else:
        message = _("Your account is blocked from new bookings until %(date)s.") % {
            "date": format_date(user.blocked_until)
        }
    return Response({"detail": message, "code": "account_blocked"}, status=403)



class ProductAvailabilityView(APIView):
    """GET /api/products/<id>/availability/?start=<iso>&end=<iso>"""

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        pool_ids = _scoped_pool_ids(request, product)
        start = _parse_bound(request.query_params.get("start"), is_end=False)
        end = _parse_bound(request.query_params.get("end"), is_end=True)
        if start is None or end is None:
            return Response(
                {"detail": "Provide valid 'start' and 'end' (ISO date or datetime)."},
                status=400,
            )
        if end <= start:
            return Response({"detail": "'end' must be after 'start'."}, status=400)

        data = availability(product, start, end, pool_ids)
        data.update({"start": start.isoformat(), "end": end.isoformat()})
        return Response(data)


class ProductPoolAvailabilityView(APIView):
    """GET /api/products/<id>/availability/pools/?start=<iso>&end=<iso>

    Per-pool availability breakdown for the exact selection, across every pool
    the user may access (used to choose the pick-up pool after a date is picked,
    #10). Ignores any `pool` param — it always returns the full eligible set.
    """

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        pool_ids = _visible_pool_ids(request, product)  # 404 if hidden
        start = _parse_bound(request.query_params.get("start"), is_end=False)
        end = _parse_bound(request.query_params.get("end"), is_end=True)
        if start is None or end is None:
            return Response(
                {"detail": "Provide valid 'start' and 'end' (ISO date or datetime)."},
                status=400,
            )
        if end <= start:
            return Response({"detail": "'end' must be after 'start'."}, status=400)

        rows = availability_by_pool(product, start, end, pool_ids)
        meta = {
            p.id: p
            for p in ResourcePool.objects.filter(id__in=[r["pool_id"] for r in rows])
        }
        pools = [
            {
                "pool_id": r["pool_id"],
                "name": meta[r["pool_id"]].name,
                "accent_color": meta[r["pool_id"]].accent_color,
                "position": meta[r["pool_id"]].position,
                "total": r["total"],
                "available": r["available"],
            }
            for r in rows
        ]
        return Response({"pools": pools})


class ProductAvailabilityCalendarView(APIView):
    """GET /api/products/<id>/availability/calendar/?from=<date>&to=<date>

    Returns the available count per day, for colouring a month calendar.
    """

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        pool_ids = _scoped_pool_ids(request, product)
        from_date = parse_date(request.query_params.get("from") or "")
        to_date = parse_date(request.query_params.get("to") or "")
        if from_date is None or to_date is None or to_date <= from_date:
            return Response({"detail": "Provide valid 'from' and 'to' dates."}, status=400)
        if (to_date - from_date).days > 62:
            return Response({"detail": "Range too large (max 62 days)."}, status=400)
        return Response(
            {"days": availability_per_day(product, from_date, to_date, pool_ids)}
        )


class ProductHourlyAvailabilityView(APIView):
    """GET /api/products/<id>/availability/hours/?date=<date>

    Per-hour availability within opening hours, for the hourly booking grid.
    """

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        pool_ids = _scoped_pool_ids(request, product)
        date = parse_date(request.query_params.get("date") or "")
        if date is None:
            return Response({"detail": "Provide a valid 'date'."}, status=400)
        return Response(
            {
                "date": date.isoformat(),
                "slots": availability_per_hour(product, date, pool_ids),
                **dict(zip(("min_hours", "max_hours"), calendar_limits(product, pool_ids))),
            }
        )


class ProductHourlyCalendarView(APIView):
    """GET /api/products/<id>/availability/hours/calendar/?from=&to=

    Per-day capacity utilization (booked %) for an hourly product's month grid.
    """

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        pool_ids = _scoped_pool_ids(request, product)
        from_date = parse_date(request.query_params.get("from") or "")
        to_date = parse_date(request.query_params.get("to") or "")
        if from_date is None or to_date is None or to_date <= from_date:
            return Response({"detail": "Provide valid 'from' and 'to' dates."}, status=400)
        if (to_date - from_date).days > 62:
            return Response({"detail": "Range too large (max 62 days)."}, status=400)
        return Response(
            {"days": hourly_utilization_per_day(product, from_date, to_date, pool_ids)}
        )


def _bookable_set_or_404(request, set_id):
    """Fetch a set whose pool the requester may access, else 404."""
    product_set = get_object_or_404(ProductSet, pk=set_id)
    pool_id = product_set.resource_pool_id
    if pool_id is None or pool_id not in eligible_pool_ids(request.user):
        raise Http404("This set isn't bookable.")
    return product_set


class SetAvailabilityView(APIView):
    """GET /api/sets/<set_id>/availability/?start=&end=

    Availability of a whole set — limited by the scarcest product.
    """

    def get(self, request, set_id):
        product_set = _bookable_set_or_404(request, set_id)
        start = _parse_bound(request.query_params.get("start"), is_end=False)
        end = _parse_bound(request.query_params.get("end"), is_end=True)
        if start is None or end is None or end <= start:
            return Response({"detail": "Invalid date range."}, status=400)
        return Response(set_availability(product_set, start, end))


class SetAvailabilityCalendarView(APIView):
    """GET /api/sets/<set_id>/availability/calendar/?from=&to= (daily sets)."""

    def get(self, request, set_id):
        product_set = _bookable_set_or_404(request, set_id)
        from_date = parse_date(request.query_params.get("from") or "")
        to_date = parse_date(request.query_params.get("to") or "")
        if from_date is None or to_date is None or to_date <= from_date:
            return Response({"detail": "Provide valid 'from' and 'to' dates."}, status=400)
        if (to_date - from_date).days > 62:
            return Response({"detail": "Range too large (max 62 days)."}, status=400)
        return Response({"days": set_availability_per_day(product_set, from_date, to_date)})


class SetHourlyAvailabilityView(APIView):
    """GET /api/sets/<set_id>/availability/hours/?date= (hourly/mixed sets)."""

    def get(self, request, set_id):
        product_set = _bookable_set_or_404(request, set_id)
        date = parse_date(request.query_params.get("date") or "")
        if date is None:
            return Response({"detail": "Provide a valid 'date'."}, status=400)
        from catalog.sets import set_durations

        min_h, max_h = set_durations(
            list(product_set.products.all()), product_set.resource_pool_id
        )
        return Response(
            {
                "date": date.isoformat(),
                "slots": set_availability_per_hour(product_set, date),
                "min_hours": min_h,
                "max_hours": max_h,
            }
        )


class SetHourlyCalendarView(APIView):
    """GET /api/sets/<set_id>/availability/hours/calendar/?from=&to="""

    def get(self, request, set_id):
        product_set = _bookable_set_or_404(request, set_id)
        from_date = parse_date(request.query_params.get("from") or "")
        to_date = parse_date(request.query_params.get("to") or "")
        if from_date is None or to_date is None or to_date <= from_date:
            return Response({"detail": "Provide valid 'from' and 'to' dates."}, status=400)
        if (to_date - from_date).days > 62:
            return Response({"detail": "Range too large (max 62 days)."}, status=400)
        return Response(
            {"days": set_hourly_utilization_per_day(product_set, from_date, to_date)}
        )


class BulkAvailabilityView(APIView):
    """GET /api/availability/?date=<date>&products=1,2,3

    Per-product availability for one date — for the shop list indicators.
    """

    def get(self, request):
        date = parse_date(request.query_params.get("date") or "")
        if date is None:
            return Response({"detail": "Provide a valid 'date'."}, status=400)
        products_param = request.query_params.get("products")
        if products_param:
            try:
                product_ids = [int(x) for x in products_param.split(",") if x]
            except ValueError:
                return Response({"detail": "Invalid 'products'."}, status=400)
        else:
            product_ids = list(Product.objects.values_list("id", flat=True))

        data = availability_on_date(product_ids, date, eligible_pool_ids(request.user))
        return Response(
            {"date": date.isoformat(), "availability": {str(k): v for k, v in data.items()}}
        )


class HolidayImportView(APIView):
    """POST /api/manage/holidays/import/  {country, subdiv, year, pool?}

    Lenders/admins import public holidays as blocks for the given year.
    """

    permission_classes = [IsLenderOrAdmin]

    def post(self, request):
        country = (request.data.get("country") or "DE").strip()
        subdiv = (request.data.get("subdiv") or "").strip()
        try:
            year = int(request.data.get("year"))
        except (TypeError, ValueError):
            return Response({"detail": "Provide a valid 'year'."}, status=400)

        pool = None
        pool_id = request.data.get("pool")
        if pool_id:
            pool = get_object_or_404(ResourcePool, pk=pool_id)

        # Same rule as ManageBlockViewSet.create: only admins may create
        # system-wide blocks; lenders only for pools they manage.
        if not roles.is_app_admin(request.user):
            if pool is None:
                return Response(
                    {"detail": "Provide a 'pool' you manage."}, status=403
                )
            if pool.id not in roles.managed_pool_ids(request.user):
                return Response({"detail": "You don't manage this pool."}, status=403)

        try:
            created = import_holidays(country, subdiv, year, pool)
        except (NotImplementedError, KeyError, ValueError) as exc:
            return Response(
                {"detail": f"Unsupported country/subdivision ({exc})."}, status=400
            )
        return Response({"created": created, "count": len(created)})


def _end_use_error(key):
    """Localized reason why a self-service use can't be ended (#167)."""
    if key == "not_started":
        return _("This use hasn't started yet.")
    return _("This item can't be ended this way.")


class BookingViewSet(viewsets.ModelViewSet):
    """The current user's submitted reservations (the cart is separate)."""

    serializer_class = BookingSerializer
    permission_classes = [IsAuthenticated]
    # POST only for the detail action ``end-use`` (#167); no create route.
    http_method_names = ["get", "post", "delete"]

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed(request.method)

    def get_queryset(self):
        return (
            Booking.objects.filter(borrower=self.request.user)
            .exclude(status=Booking.Status.CART)
            .select_related("resource_pool")
            .prefetch_related(
                "items__resource__product__images",
                "items__resource__resource_pool",
                "strikes",
            )
        )

    @action(detail=False, methods=["get"], url_path="by-code")
    def by_code(self, request):
        """The current user's booking with this code — for the pickup deeplink."""
        code = (request.query_params.get("code") or "").strip()
        booking = self.get_queryset().filter(code__iexact=code).first()
        if booking is None:
            return Response({"detail": "No such booking."}, status=404)
        return Response(BookingSerializer(booking, context={"request": request}).data)

    @action(detail=False, methods=["get"])
    def overdue(self, request):
        """The user's overdue bookings (missed return or pickup, same rule as
        the lending desk), unpaginated — for the start-page notice (#133)."""
        from .services import overdue_items

        candidates = self.get_queryset().filter(
            status__in=[Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT]
        )
        rows = [b for b in candidates if any(overdue_items(b))]
        return Response(
            BookingSerializer(rows, many=True, context={"request": request}).data
        )

    @action(detail=False, methods=["get"], url_path="current-count")
    def current_count(self, request):
        """How many of the user's bookings are still active — awaiting pickup or
        currently out. Drives the start-page summary (#11) without paging the
        whole (paginated) list, which would undercount for heavy users."""
        count = self.get_queryset().filter(
            status__in=[
                Booking.Status.PENDING,
                Booking.Status.CONFIRMED,
                Booking.Status.HANDED_OUT,
            ]
        ).count()
        return Response({"count": count})

    @action(detail=True, methods=["post"], url_path="end-use")
    def end_use(self, request, pk=None):
        """End a running self-service use of the user's own booking early
        (#167): body ``{"item": <id>}``; returns the updated booking."""
        from .services import end_self_service_use

        booking = self.get_object()
        raw = request.data.get("item")
        try:
            if isinstance(raw, bool):
                raise TypeError
            item_id = int(raw)
        except (TypeError, ValueError):
            return Response({"detail": "Provide an 'item' id."}, status=400)
        item = get_object_or_404(booking.items, pk=item_id)
        try:
            end_self_service_use(item)
        except ValueError as exc:
            return Response({"detail": _end_use_error(str(exc))}, status=400)
        return Response(
            BookingSerializer(self.get_object(), context={"request": request}).data
        )

    def destroy(self, request, *args, **kwargs):
        booking = self.get_object()
        # #125: same guard as the lender-side cancel — only open reservations
        # with nothing handed out; items that are out go back at the desk.
        if booking.status not in (Booking.Status.PENDING, Booking.Status.CONFIRMED):
            return Response(
                {"detail": _("This booking can no longer be cancelled.")}, status=400
            )
        if booking.items.filter(
            handed_out_at__isnull=False, returned_at__isnull=True
        ).exists():
            return Response(
                {"detail": _("Please return the handed-out items at the desk.")},
                status=400,
            )
        # #116: self-service on-site items are never handed out — once one
        # has started (or was already closed as used) the booking is in use,
        # so it can't be cancelled anymore.
        now = timezone.now()
        items = list(booking.items.select_related(
            "resource__product", "resource__resource_pool"
        ))
        if any(
            i.is_self_service and not i.is_dropped and (
                i.handed_out_at
                or (i.period and i.period.lower and i.period.lower <= now)
            )
            for i in items
        ):
            return Response(
                {"detail": _("This booking can no longer be cancelled.")}, status=400
            )
        # The positions still open, captured before cancel() deactivates
        # them — items the team cancelled earlier (#220) were freed then.
        open_items = [i for i in items if i.is_active and not i.returned_at]
        booking.cancel()
        # Let the lending team know a borrower freed these slots (concept §6.5).
        send_cancellation_notice(booking, open_items)
        return Response(status=204)


class CartView(APIView):
    """The current user's cart (a held, not-yet-submitted reservation)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        cart = get_active_cart(request.user)
        data = BookingSerializer(cart, context={"request": request}).data if cart else None
        return Response({"cart": data})

    def delete(self, request):
        """Discard the whole cart, releasing its held slots."""
        cart = get_active_cart(request.user)
        if cart:
            cart.cancel()
        return Response(status=204)


class CartItemsView(APIView):
    """Add a product/period to the cart."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        blocked = _blocked_response(request.user)
        if blocked:
            return blocked
        product = get_object_or_404(Product, pk=request.data.get("product"))
        pool_ids = _scoped_pool_ids(request, product)
        start = _parse_bound(request.data.get("start"), is_end=False)
        end = _parse_bound(request.data.get("end"), is_end=True)
        if start is None or end is None or end <= start:
            return Response({"detail": "Invalid date range."}, status=400)
        try:
            with transaction.atomic():
                cart = add_to_cart(request.user, product, start, end, pool_ids)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=409)
        except IntegrityError:
            return Response(
                {"detail": "The selected period was just taken. Please try again."},
                status=409,
            )
        return Response(
            BookingSerializer(cart, context={"request": request}).data, status=201
        )


class CartSetView(APIView):
    """Add every product of a set to the cart from one pool (concept §4.5)."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        blocked = _blocked_response(request.user)
        if blocked:
            return blocked
        product_set = get_object_or_404(ProductSet, pk=request.data.get("set"))
        pool_id = product_set.resource_pool_id
        if pool_id is None or pool_id not in eligible_pool_ids(request.user):
            return Response(
                {"detail": "This set isn't bookable."}, status=400
            )
        start = _parse_bound(request.data.get("start"), is_end=False)
        end = _parse_bound(request.data.get("end"), is_end=True)
        if start is None or end is None or end <= start:
            return Response({"detail": "Invalid date range."}, status=400)
        try:
            with transaction.atomic():
                cart = add_set_to_cart(request.user, product_set, start, end)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=409)
        except IntegrityError:
            return Response(
                {"detail": "The selected period was just taken. Please try again."},
                status=409,
            )
        return Response(
            BookingSerializer(cart, context={"request": request}).data, status=201
        )


class CartItemView(APIView):
    """Add one more of, or remove, a single cart item."""

    permission_classes = [IsAuthenticated]

    def post(self, request, item_id):
        """Add one more unit of an existing line — same product and period, a
        fresh free resource. Powers the cart's quantity stepper, reusing the
        item's exact stored period (no client-side date math)."""
        blocked = _blocked_response(request.user)
        if blocked:
            return blocked
        cart = get_active_cart(request.user)
        if cart is None:
            return Response({"detail": "No active cart."}, status=404)
        item = (
            cart.items.filter(pk=item_id)
            .select_related("resource__product")
            .first()
        )
        if item is None:
            return Response({"detail": "Item not in cart."}, status=404)
        product = item.resource.product
        # Keep the "+1" in the same pool as the rest of this line (#10) — an
        # extra unit from a different pool would split one line's pickup
        # across pools. Intersected with eligibility as a safety net: if the
        # line's own pool somehow isn't visible to this user anymore, this
        # yields an empty set (→ "none available") rather than reaching into
        # a different pool.
        pool_ids = {item.resource.resource_pool_id} & _visible_pool_ids(request, product)
        start, end = item.period.lower, item.period.upper
        try:
            with transaction.atomic():
                cart = add_to_cart(request.user, product, start, end, pool_ids)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=409)
        except IntegrityError:
            return Response(
                {"detail": "The selected period was just taken. Please try again."},
                status=409,
            )
        return Response(
            BookingSerializer(cart, context={"request": request}).data, status=201
        )

    def delete(self, request, item_id):
        cart = get_active_cart(request.user)
        if cart is None:
            return Response({"detail": "No active cart."}, status=404)
        item = cart.items.filter(pk=item_id).first()
        if item is None:
            return Response({"detail": "Item not in cart."}, status=404)
        item.delete()
        cart.refresh_from_db()
        return Response(BookingSerializer(cart, context={"request": request}).data)


class CartSubmitView(APIView):
    """Submit the cart as a reservation (awaiting lender confirmation)."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        blocked = _blocked_response(request.user)
        if blocked:
            return blocked
        cart = get_active_cart(request.user)
        if cart is None or not cart.items.filter(is_active=True).exists():
            return Response({"detail": "Your cart is empty."}, status=400)
        note = (request.data.get("note") or "").strip()
        note_required = cart.items.filter(
            is_active=True, resource__resource_pool__require_booking_note=True
        ).exists()
        if note_required and not note:
            return Response(
                {
                    "detail": "A message to the lending team is required for this order.",
                    "note_required": True,
                },
                status=400,
            )
        try:
            bookings = submit_cart(cart, note)
        except ValueError:
            # A concurrent request already submitted this same cart (M1) —
            # submit_cart re-checks the status under a row lock.
            return Response(
                {"detail": "This cart was already submitted."}, status=400
            )
        send_reservation_email(bookings)
        return Response(
            {
                "bookings": BookingSerializer(
                    bookings, many=True, context={"request": request}
                ).data
            },
            status=201,
        )


User = get_user_model()


def _managed_pool_ids(user):
    """Pool ids the user may lend from: their managed pools, or all (admin)."""
    if roles.is_app_admin(user):
        qs = ResourcePool.objects.filter(is_active=True)
    else:
        qs = ResourcePool.objects.filter(id__in=roles.managed_pool_ids(user))
    return set(qs.values_list("id", flat=True))


class WalkinContextView(APIView):
    """GET /api/manage/walkin/context/ — pools the lender may lend from.

    Each pool carries its ``opening_hours`` so the desk can prefill the times
    of an hourly reservation.

    Admins assigned as lenders get their own pools by default ("My pools",
    ``lending.scope``); the walk-in endpoints themselves still accept any pool.
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        pools = (
            ResourcePool.objects.filter(id__in=lending_scope_pool_ids(request))
            .order_by("name")
            .values("id", "name", "room", "require_booking_note", "opening_hours")
        )
        return Response({"pools": list(pools)})


class WalkinProductsView(APIView):
    """GET /api/manage/walkin/products/?pool=<id> — products stocked in a pool."""

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        try:
            pool_id = int(request.query_params.get("pool"))
        except (TypeError, ValueError):
            return Response({"detail": "Provide a 'pool' id."}, status=400)
        if pool_id not in _managed_pool_ids(request.user):
            return Response({"detail": "You don't manage this pool."}, status=403)
        products = (
            Product.objects.filter(
                resources__resource_pool_id=pool_id,
                resources__status=Resource.Status.AVAILABLE,
            )
            .distinct()
            .order_by("title")
        )
        groups = product_category_groups([p.id for p in products])
        rows = []
        for product in products:
            # Effective limits in this pool (#109) so the desk can show them.
            low, high = calendar_limits(product, {pool_id})
            rows.append(
                {
                    "id": product.id,
                    "title": product.title,
                    "lending_type": product.lending_type,
                    "effective_min_duration": low,
                    "effective_max_duration": high,
                    "use_type": product.use_type,
                    "self_service": product.is_self_service,
                    "groups": groups.get(product.id, []),
                }
            )
        return Response({"products": rows})


def _walkin_target(request):
    """Resolve (product, pool_id) for a walk-in lookup from query params.

    Returns ``(product, pool_id, None)`` or ``(None, None, error_response)``.
    """
    try:
        pool_id = int(request.query_params.get("pool"))
    except (TypeError, ValueError):
        return None, None, Response({"detail": "Provide a 'pool' id."}, status=400)
    if pool_id not in _managed_pool_ids(request.user):
        return None, None, Response(
            {"detail": "You don't manage this pool."}, status=403
        )
    product = get_object_or_404(Product, pk=request.query_params.get("product"))
    return product, pool_id, None


class WalkinResourcesView(APIView):
    """GET /api/manage/walkin/resources/?product=&pool=&start=&end=

    The lendable units of a product in a pool, each flagged for a time conflict
    so the lender can choose which unit was handed out (concept §6.4).
    ``issues`` lists why the pool can't serve the period (closed pickup/return
    day, outside opening hours; :func:`walkin_period_issues`), so the desk can
    block a reservation and warn on a hand-out (#87).
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        product, pool_id, error = _walkin_target(request)
        if error:
            return error
        start = _parse_bound(request.query_params.get("start"), is_end=False)
        end = _parse_bound(request.query_params.get("end"), is_end=True)
        if start is None or end is None or end <= start:
            return Response({"detail": "Invalid date range."}, status=400)
        return Response(
            {
                "resources": walkin_resource_options(product, pool_id, start, end),
                "issues": walkin_period_issues(product, pool_id, start, end),
            }
        )


class BorrowerSearchView(APIView):
    """GET /api/manage/borrower-search/?q=<term> — pick a borrower for a walk-in."""

    permission_classes = [IsLenderOrAdmin]

    MIN_TERM_LENGTH = 3

    def get(self, request):
        term = (request.query_params.get("q") or "").strip()
        # #160: lenders may look up a person, not browse the whole user list.
        if len(term) < self.MIN_TERM_LENGTH:
            return Response(
                {"detail": _("Enter at least %(n)d characters.") % {"n": self.MIN_TERM_LENGTH}},
                status=400,
            )
        qs = User.objects.all()
        if term:
            qs = qs.filter(
                Q(username__icontains=term)
                | Q(email__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
            )
        qs = qs.order_by("username")[:20]
        return Response(
            [
                {
                    "id": u.id,
                    "username": u.username,
                    "full_name": u.get_full_name(),
                    "email": u.email,
                    # Block status is deliberately not listed here (#160): the
                    # profile shows it, and the walk-in create refuses blocked
                    # borrowers anyway.
                }
                for u in qs
            ]
        )


class WalkinCreateView(APIView):
    """POST /api/manage/walkin/ — lender creates a walk-in lending (concept §6.4).

    Body: ``{borrower, pool, hand_out, items: [{product,
    start, end, resource?}, ...]}``. Bypasses lead time / horizon; the
    borrower must not be suspended. A period outside the effective duration
    limits (#109) never blocks: the lending is created with
    ``duration_override`` set.
    A pool with ``require_booking_note`` needs a non-empty ``note`` (400 with
    ``note_required``).
    """

    permission_classes = [IsLenderOrAdmin]

    def post(self, request):
        try:
            pool_id = int(request.data.get("pool"))
        except (TypeError, ValueError):
            return Response({"detail": "Provide a 'pool' id."}, status=400)
        if pool_id not in _managed_pool_ids(request.user):
            return Response({"detail": "You don't manage this pool."}, status=403)

        borrower = get_object_or_404(User, pk=request.data.get("borrower"))
        if borrower.is_blocked():
            return Response(
                {"detail": _("This borrower's account is currently suspended.")},
                status=400,
            )

        raw_items = request.data.get("items") or []
        if not isinstance(raw_items, list) or not raw_items:
            return Response({"detail": "Add at least one item."}, status=400)
        items = []
        for entry in raw_items:
            product = get_object_or_404(Product, pk=entry.get("product"))
            start = _parse_bound(entry.get("start"), is_end=False)
            end = _parse_bound(entry.get("end"), is_end=True)
            if start is None or end is None or end <= start:
                return Response({"detail": "Invalid date range."}, status=400)
            resource = None
            if entry.get("resource"):
                resource = get_object_or_404(Resource, pk=entry.get("resource"))
            items.append((product, start, end, resource))

        hand_out = bool(request.data.get("hand_out"))
        note = (request.data.get("note") or "").strip()
        if not note and ResourcePool.objects.filter(
            pk=pool_id, require_booking_note=True
        ).exists():
            return Response(
                {"detail": "A note is required for this pool.", "note_required": True},
                status=400,
            )
        try:
            with transaction.atomic():
                booking = create_walkin_booking(
                    borrower, pool_id, items, hand_out, note=note,
                )
        except WalkinPeriodError as exc:
            return Response({"detail": str(exc)}, status=400)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=409)
        except IntegrityError:
            return Response(
                {"detail": "A selected period was just taken. Please try again."},
                status=409,
            )
        try:
            dispatch_confirmation_mails(booking)
        except Exception:
            # Same rationale as ManageBookingViewSet.confirm (I1): the
            # walk-in lending is already saved; a mail failure is retried
            # later by send_confirmation_mails, not surfaced as a 500.
            logger.exception(
                "Confirmation mail dispatch failed for walk-in booking #%s",
                booking.id,
            )
        return Response(ManageBookingSerializer(booking).data, status=201)


class _HandoutRefused(Exception):
    """Aborts a hand-out (rolls back its swaps) with an HTTP answer."""

    def __init__(self, status, detail, code=None, items=None):
        super().__init__(detail)
        self.status, self.detail, self.code, self.items = status, detail, code, items


class ManageBookingViewSet(viewsets.ReadOnlyModelViewSet):
    """Lender/admin view of bookings with status transitions (concept §6)."""

    serializer_class = ManageBookingSerializer
    permission_classes = [IsLenderOrAdmin]

    # Lists/counters narrowed to an admin's own pools by default ("My pools",
    # lending.scope). A view filter only: detail actions and code/QR lookups
    # keep the full admin scope, and an explicit ?pool= filter overrides it.
    _POOL_SCOPED_ACTIONS = {"list", "day", "calendar"}

    def get_queryset(self):
        user = self.request.user
        queryset = (
            Booking.objects.select_related("borrower", "resource_pool")
            .exclude(status=Booking.Status.CART)  # carts aren't reservations yet
            .prefetch_related(
                "items__resource__product",
                "items__resource__resource_pool",
                "reminders",
            )
            .order_by("-created_at")
        )
        if self.action == "list":
            queryset = self._apply_list_ordering_and_period(queryset)
        # Admins see everything; lenders only bookings in pools they manage
        # (the reservation's own pool, #26 — not merely a pool one of its
        # items happens to sit in).
        if not roles.is_app_admin(user):
            queryset = queryset.filter(
                resource_pool_id__in=roles.managed_pool_ids(user)
            )
        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param)
        pool_param = self.request.query_params.get("pool")
        pool_filter = None
        if pool_param:
            try:
                pool_filter = int(pool_param)
            except ValueError:
                pool_filter = None  # invalid values are ignored
            if pool_filter is not None:
                # Already limited to the user's own pools above, so this only narrows.
                queryset = queryset.filter(resource_pool_id=pool_filter)
        if pool_filter is None and self.action in self._POOL_SCOPED_ACTIONS:
            scope = admin_scope_pool_ids(self.request)
            if scope is not None:
                queryset = queryset.filter(resource_pool_id__in=scope)
        search = self.request.query_params.get("search")
        if search:
            queryset = queryset.filter(
                Q(code__icontains=search)
                | Q(borrower__username__icontains=search)
                | Q(items__resource__product__title__icontains=search)
            ).distinct()
        return queryset

    def _apply_list_ordering_and_period(self, queryset):
        """List-only ``ordering`` (start|created) and ``from``/``to`` period.

        ``ordering=start`` (default): earliest item lending start, latest
        first. ``ordering=created``: newest booking first. ``from``/``to`` are
        inclusive local dates; a booking matches when any item's period
        overlaps them. Invalid values raise a 400.
        """
        params = self.request.query_params
        ordering = params.get("ordering") or "start"
        if ordering not in ("start", "created"):
            raise drf_serializers.ValidationError(
                {"ordering": "Must be 'start' or 'created'."}
            )
        dates = {}
        for key in ("from", "to"):
            raw = params.get(key)
            if not raw:
                continue
            try:
                value = parse_date(raw)
            except ValueError:
                value = None
            if value is None:
                raise drf_serializers.ValidationError({key: "Invalid date (YYYY-MM-DD)."})
            dates[key] = value
        if "from" in dates and "to" in dates and dates["from"] > dates["to"]:
            raise drf_serializers.ValidationError(
                {"detail": "'to' must not be before 'from'."}
            )
        if dates:
            lower = upper = None
            if "from" in dates:
                lower = timezone.make_aware(datetime.combine(dates["from"], time.min))
            if "to" in dates:
                upper = timezone.make_aware(
                    datetime.combine(dates["to"] + timedelta(days=1), time.min)
                )
            queryset = queryset.filter(
                Exists(
                    BookingItem.objects.filter(
                        booking=OuterRef("pk"),
                        period__overlap=DateTimeTZRange(lower, upper),
                    )
                )
            )
        if ordering == "created":
            return queryset.order_by("-created_at", "-id")
        first_start = (
            BookingItem.objects.filter(booking=OuterRef("pk"))
            .annotate(item_start=F("period__startswith"))
            .order_by("item_start")
            .values("item_start")[:1]
        )
        return queryset.annotate(lending_start=Subquery(first_start)).order_by(
            F("lending_start").desc(nulls_last=True), "-created_at", "-id"
        )

    def _transition(self, expected_status, apply, error):
        booking = self.get_object()
        if booking.status != expected_status:
            return Response({"detail": error}, status=400)
        apply(booking)
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        # Optional one-off note the lender adds to this confirmation email
        # (e.g. a pickup-time suggestion, concept §6.2 / issue #29).
        message = (request.data.get("message") or "").strip()
        response = self._transition(
            Booking.Status.PENDING,
            lambda b: b.confirm(message),
            "Only pending bookings can be confirmed.",
        )
        if response.status_code == 200:
            try:
                dispatch_confirmation_mails(self.get_object())
            except Exception:
                # The confirmation itself is already saved; a mail failure
                # must not turn a successful confirm into a 500 (I1). The
                # part stays unmailed (dispatch's own transaction rolls back
                # its claim on error) and is retried by the periodic
                # send_confirmation_mails command.
                logger.exception(
                    "Confirmation mail dispatch failed for booking #%s", pk
                )
        return response

    def _open_handout_items(self, booking):
        """Items of ``booking`` still waiting at the desk (not self-service)."""
        return (
            booking.items.filter(is_active=True, handed_out_at__isnull=True)
            .exclude(SELF_SERVICE_ITEM)
            .select_related("resource__product", "booking")
            .order_by("period", "id")
        )

    @action(detail=True, methods=["get"], url_path="handout-options")
    def handout_options(self, request, pk=None):
        """Per open item its current unit (with ``problem``) and the units it
        could be swapped to, for the hand-out dialog (#330/#318)."""
        from .services import handout_problem, lent_out_resource_ids, swap_options

        booking = self.get_object()
        items = list(self._open_handout_items(booking))
        lent_out = lent_out_resource_ids([i.resource_id for i in items], booking.id)

        def unit(resource, problem=None):
            return {
                "id": resource.id,
                "inventory_number": resource.inventory_number,
                "status": resource.status,
                "problem": problem,
            }

        return Response(
            {
                "items": [
                    {
                        "item": item.id,
                        "current": unit(item.resource, handout_problem(item.resource, lent_out)),
                        "options": [unit(r) for r in swap_options(item)],
                    }
                    for item in items
                ]
            }
        )

    def _swap_error(self, booking, item, resource):
        """Why ``item`` can't move to ``resource`` (a message), or ``None``."""
        if item is None or not item.is_active or item.handed_out_at or item.returned_at:
            return "No such open item on this booking."
        if resource.product_id != item.resource.product_id:
            return "The unit must be of the same product to swap."
        if resource.resource_pool_id != booking.resource_pool_id:
            return "The unit must be from this reservation's pool."
        if resource.status != Resource.Status.AVAILABLE:
            return "That unit isn't available."
        return None

    @action(detail=True, methods=["post"])
    def handout(self, request, pk=None):
        """Hand out items of one appointment (``item_ids``) or the whole booking.

        Optional ``swaps`` (``[{item, resource}]``, #318) move items to other
        units of the same product first. All or nothing: a blocked, defective
        or retired unit refuses the hand-out with 409 ``unit_unavailable``
        and the inventory numbers in ``items`` (#330).
        """
        from .services import handout_problem

        booking = self.get_object()
        if booking.status not in (Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT):
            return Response(
                {"detail": "Only confirmed reservations can be handed out."},
                status=400,
            )
        item_ids = request.data.get("item_ids")
        swaps = request.data.get("swaps") or []
        if not isinstance(swaps, list) or (
            item_ids is not None and not isinstance(item_ids, list)
        ):
            return Response({"detail": "Invalid hand-out request."}, status=400)
        try:
            with transaction.atomic():
                for entry in swaps:
                    if not isinstance(entry, dict):
                        raise _HandoutRefused(400, "Invalid hand-out request.")
                    item = booking.items.filter(pk=entry.get("item")).first()
                    resource = Resource.objects.filter(pk=entry.get("resource")).first()
                    if resource is None:
                        raise _HandoutRefused(400, "Unknown unit.")
                    error = self._swap_error(booking, item, resource)
                    if error:
                        raise _HandoutRefused(400, error)
                    if item.resource_id != resource.id:
                        try:
                            with transaction.atomic():
                                item.resource = resource
                                item.save(update_fields=["resource"])
                        except IntegrityError:
                            raise _HandoutRefused(
                                409, "That unit is booked in this period."
                            )
                items = self._open_handout_items(booking)
                if item_ids is not None:
                    items = items.filter(id__in=item_ids)
                items = list(items)
                # Only the unit's status refuses; "still lent out" is just a
                # warning in the dialog — a return may simply not have been
                # recorded while the unit is on the desk.
                blocked = [
                    i.resource.inventory_number for i in items
                    if handout_problem(i.resource)
                ]
                if blocked:
                    raise _HandoutRefused(
                        409,
                        "Some items can't be handed out right now.",
                        "unit_unavailable",
                        blocked,
                    )
                booking.hand_out_items([i.id for i in items])
        except _HandoutRefused as refusal:
            body = {"detail": refusal.detail}
            if refusal.code:
                body["code"] = refusal.code
            if refusal.items:
                body["items"] = refusal.items
            return Response(body, status=refusal.status)
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="check-in")
    def check_in(self, request, pk=None):
        """Check an item in on the borrower's behalf (lender side, spec
        §6.4): body ``{"item": <id>}``; 409 ``{detail, code}`` if refused."""
        from . import checkin
        from .checkin import CHECKIN_MESSAGES

        booking = self.get_object()
        raw = request.data.get("item")
        try:
            if isinstance(raw, bool):
                raise TypeError
            item_id = int(raw)
        except (TypeError, ValueError):
            return Response({"detail": "Provide an 'item' id."}, status=400)
        item = get_object_or_404(booking.items, pk=item_id)
        try:
            checkin.check_in(item)
        except ValueError as exc:
            key = str(exc)
            return Response(
                {"detail": CHECKIN_MESSAGES.get(key, "Check-in failed."), "code": key},
                status=409,
            )
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="end-use")
    def end_use(self, request, pk=None):
        """End running self-service uses early (#167): ``item_ids`` of this
        booking, all or nothing; returns the managed booking."""
        from .services import end_self_service_use

        booking = self.get_object()
        item_ids = request.data.get("item_ids")
        if (
            not isinstance(item_ids, list) or not item_ids
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in item_ids)
        ):
            return Response({"detail": "Pass a non-empty 'item_ids' list."}, status=400)
        items = list(booking.items.filter(pk__in=item_ids))
        if len(items) != len(set(item_ids)):
            return Response({"detail": _end_use_error("not_endable")}, status=400)
        try:
            with transaction.atomic():
                for item in items:
                    end_self_service_use(item)
        except ValueError as exc:
            return Response({"detail": _end_use_error(str(exc))}, status=400)
        return Response(ManageBookingSerializer(self.get_object()).data)

    def _sibling_in_scope(self, code):
        """The lender's own part of the same split order as ``code`` (I2).

        A pickup code handed to a borrower before the order was split (or
        for a part outside the lender's scope) should still resolve: look the
        code up unscoped, and if that booking belongs to a split multi-pool
        order (``checkout_id``), return whichever sibling reservation of the
        same order is within this lender's scope. Never returns a booking
        outside that scope; returns ``None`` if there is no such sibling.
        """
        sibling = (
            Booking.objects.filter(code__iexact=code)
            .exclude(status=Booking.Status.CART)
            .first()
        )
        if sibling is None or not sibling.checkout_id:
            return None
        return self.get_queryset().filter(checkout_id=sibling.checkout_id).first()

    @action(detail=False, methods=["get"], url_path="by-code")
    def by_code(self, request):
        """Look up a (scoped) booking by its code — for the QR pickup scan."""
        code = (request.query_params.get("code") or "").strip()
        if not code:
            return Response({"detail": "Provide a booking 'code'."}, status=400)
        booking = self.get_queryset().filter(code__iexact=code).first()
        if booking is None:
            booking = self._sibling_in_scope(code)
        if booking is None:
            return Response(
                {"detail": "No booking with that code in your pools."}, status=404
            )
        return Response(ManageBookingSerializer(booking).data)

    @action(detail=False, methods=["get"], url_path="resolve-resource")
    def resolve_resource(self, request):
        """Resolve a scanned device QR (its ``qr_code_id``) to a resource.

        Scoped to the lender's managed pools, so a lender can only act on
        devices they're responsible for.
        """
        qr = (request.query_params.get("qr") or "").strip()
        if not qr:
            return Response({"detail": "Provide a device 'qr' id."}, status=400)
        resource = (
            Resource.objects.filter(
                qr_code_id=qr,
                resource_pool_id__in=_managed_pool_ids(request.user),
            )
            .select_related("product", "resource_pool")
            .first()
        )
        if resource is None:
            return Response(
                {"detail": "Unknown device, or not in your pools."}, status=404
            )
        return Response(
            {
                "id": resource.id,
                "qr_code_id": resource.qr_code_id,
                "inventory_number": resource.inventory_number,
                "status": resource.status,
                "product": resource.product_id,
                "product_title": resource.product.title,
                "pool_id": resource.resource_pool_id,
                "pool_name": resource.resource_pool.name,
            }
        )

    @action(detail=False, methods=["get"])
    def scan(self, request):
        """Resolve any scan (a pickup code or a device QR) to the next action.

        Returns ``kind``/``mode`` so the QR desk can route:
        - a booking code → ``mode="handout"`` with the booking;
        - a device that is currently out → ``mode="return"`` with its booking;
        - a device reserved for a due pickup → ``mode="handout"`` with it;
        - any other device → ``mode="idle"`` (show storage + defect controls).
        Scoped to the lender's managed pools.
        """
        raw = (request.query_params.get("value") or "").strip()
        if not raw:
            return Response({"detail": "Provide a scanned 'value'."}, status=400)
        # Accept a bare id or a resource URL like ".../r/<qr>".
        value = raw.rstrip("/").split("/")[-1]

        booking = self.get_queryset().filter(code__iexact=value).first()
        if booking is None:
            booking = self._sibling_in_scope(value)
        if booking is not None:
            return Response(
                {
                    "kind": "booking",
                    "mode": "handout",
                    "resource": None,
                    "booking": ManageBookingSerializer(booking).data,
                }
            )

        scope = _managed_pool_ids(request.user)
        resource = (
            Resource.objects.filter(qr_code_id__iexact=value, resource_pool_id__in=scope)
            .select_related("product", "resource_pool")
            .first()
        )
        if resource is None:
            return Response(
                {"detail": "Unknown code or device, or not in your pools."}, status=404
            )
        payload = {
            "id": resource.id,
            "inventory_number": resource.inventory_number,
            "product_title": resource.product.title,
            "pool_name": resource.resource_pool.name,
            "status": resource.status,
            "storage_location": resource.storage_location,
            "defect_note": resource.defect_note,
        }

        out_item = (
            BookingItem.objects.filter(
                resource=resource,
                is_active=True,
                handed_out_at__isnull=False,
                returned_at__isnull=True,
            )
            .select_related("booking")
            .order_by("-handed_out_at")
            .first()
        )
        if out_item is not None:
            return Response(
                {
                    "kind": "resource",
                    "mode": "return",
                    "resource": payload,
                    "booking": ManageBookingSerializer(out_item.booking).data,
                }
            )

        # A confirmed reservation whose pickup time has arrived → hand it out.
        now = timezone.now()
        due = next(
            (
                item
                for item in BookingItem.objects.filter(
                    resource=resource,
                    is_active=True,
                    handed_out_at__isnull=True,
                    returned_at__isnull=True,
                    booking__status=Booking.Status.CONFIRMED,
                )
                # Self-service units (#116) are never handed out at the desk:
                # their QR resolves like an idle unit.
                .exclude(SELF_SERVICE_ITEM)
                .select_related("booking")
                .order_by("id")
                if item.period and item.period.lower and item.period.lower <= now
            ),
            None,
        )
        if due is not None:
            return Response(
                {
                    "kind": "resource",
                    "mode": "handout",
                    "resource": payload,
                    "booking": ManageBookingSerializer(due.booking).data,
                }
            )

        return Response(
            {"kind": "resource", "mode": "idle", "resource": payload, "booking": None}
        )

    @action(detail=True, methods=["post"])
    def swap(self, request, pk=None):
        """Swap a booked item to a different unit of the *same* product.

        Used when the scanned device differs from the reserved unit but is the
        same product (concept §6.2).
        """
        booking = self.get_object()
        item = booking.items.filter(pk=request.data.get("item_id")).first()
        if item is None or not item.is_active or item.handed_out_at or item.returned_at:
            return Response({"detail": "No such open item on this booking."}, status=400)
        resource = get_object_or_404(Resource, pk=request.data.get("resource"))
        error = self._swap_error(booking, item, resource)
        if error:
            return Response({"detail": error}, status=400)
        try:
            with transaction.atomic():
                item.resource = resource
                item.save(update_fields=["resource"])
        except IntegrityError:
            return Response(
                {"detail": "That unit is booked in this period."}, status=409
            )
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="add-item")
    def add_item(self, request, pk=None):
        """Add an ad-hoc unit (a different product) to an existing booking.

        Used when the scanned device isn't part of the booking (concept §6.2);
        it takes the booking's overall period.
        """
        booking = self.get_object()
        if booking.status not in (Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT):
            return Response(
                {"detail": "Items can only be added to a confirmed booking."},
                status=400,
            )
        resource = get_object_or_404(Resource, pk=request.data.get("resource"))
        if resource.resource_pool_id != booking.resource_pool_id:
            return Response(
                {"detail": "The unit must be from this reservation's pool."}, status=400
            )
        if resource.status != Resource.Status.AVAILABLE:
            return Response({"detail": "That unit isn't available."}, status=400)
        active = list(booking.items.filter(is_active=True))
        if not active:
            return Response({"detail": "This booking has no active items."}, status=400)
        lower = min(i.period.lower for i in active)
        upper = max(i.period.upper for i in active)
        try:
            with transaction.atomic():
                BookingItem.objects.create(
                    booking=booking,
                    resource=resource,
                    period=DateTimeTZRange(lower, upper),
                )
        except IntegrityError:
            return Response(
                {"detail": "That unit is booked in this period."}, status=409
            )
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="return")
    def return_booking(self, request, pk=None):
        """Take back items of one appointment (``item_ids``) or all handed-out items."""
        booking = self.get_object()
        if booking.status not in (Booking.Status.HANDED_OUT, Booking.Status.RETURNED):
            return Response(
                {"detail": "Only handed-out items can be returned."}, status=400
            )
        item_ids = request.data.get("item_ids")
        booking.return_items(item_ids)
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Cancel a reservation (lender side) — e.g. an overdue, never-collected one.

        Allowed as long as nothing has actually been handed out; if items are
        out, return them first.
        """
        booking = self.get_object()
        if booking.status in (Booking.Status.CANCELLED, Booking.Status.RETURNED):
            return Response({"detail": "This reservation is already closed."}, status=400)
        if booking.items.filter(
            handed_out_at__isnull=False, returned_at__isnull=True
        ).exists():
            return Response(
                {"detail": "Return the handed-out items before cancelling."},
                status=400,
            )
        # The positions that were still open, captured before cancel()
        # deactivates them — the borrower's mail lists them (#150).
        items = list(
            booking.items.filter(is_active=True, returned_at__isnull=True)
            .select_related("resource__product", "resource__resource_pool")
        )
        message = str(request.data.get("message") or "").strip()[:2000]
        booking.cancel()
        if items and booking.borrower.email:
            send_booking_cancelled_by_team(booking, items, message)
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="cancel-items")
    def cancel_items(self, request, pk=None):
        """Cancel selected items of a booking (lender side, #220); one mail
        to the borrower. Body: ``item_ids`` (non-empty), optional ``message``."""
        booking = self.get_object()
        item_ids = request.data.get("item_ids")
        if not isinstance(item_ids, list):
            return Response({"detail": "item_ids must be a list."}, status=400)
        message = str(request.data.get("message") or "").strip()[:2000]
        try:
            cancel_booking_items(booking, item_ids, message)
        except ValueError as exc:
            texts = {
                "booking_closed": "This reservation is already closed.",
                "no_items": "Select at least one item.",
                "invalid_items": (
                    "Some items cannot be cancelled (unknown, already handed "
                    "out or returned, or already started)."
                ),
            }
            code = str(exc)
            return Response(
                {"detail": texts.get(code, "Invalid request."), "code": code},
                status=400,
            )
        return Response(ManageBookingSerializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def remind(self, request, pk=None):
        """Email the borrower about this reservation's overdue pickups/returns
        (every overdue item, whatever the reminder settings)."""
        booking = self.get_object()
        pickups, returns = overdue_items(booking)
        if not pickups and not returns:
            return Response({"detail": "Nothing overdue on this reservation."}, status=400)
        # Two separate mails (pickup / return, #221); not counted, but the
        # next automatic reminder of these items waits one interval.
        remind_overdue_now(booking)
        return Response(ManageBookingSerializer(self.get_object()).data)

    def _pool_scoped_queryset(self, request):
        """get_queryset() narrowed by the optional ?pool=<id> filter.

        Returns (queryset, pool_id, error_response); pool_id is None without a
        filter, and the error is None on success. Invalid id → 400; lenders may
        only filter by pools they manage → 403 (admins: any).
        """
        queryset = self.get_queryset()
        raw = request.query_params.get("pool")
        if raw in (None, ""):
            return queryset, None, None
        try:
            pool_id = int(raw)
        except (TypeError, ValueError):
            return None, None, Response({"detail": "Invalid 'pool'."}, status=400)
        user = request.user
        if not roles.is_app_admin(user) and pool_id not in _managed_pool_ids(user):
            return None, None, Response({"detail": "Not a pool you manage."}, status=403)
        return queryset.filter(resource_pool_id=pool_id), pool_id, None

    @action(detail=False, methods=["get"])
    def day(self, request):
        """Daily overview (concept §6.1): pickups, returns, overdue, to confirm.

        ?date=YYYY-MM-DD (defaults to today); optional ?pool=<id> narrows
        everything to one pool (403 for pools a lender doesn't manage). Pending
        reservations are listed regardless of date, oldest request first;
        pickups/returns are bucketed by the booking's local start/end date.

        ``stats`` counts reservations (not devices): pickups/returns carry
        ``open`` (still to do on that day) and ``done`` (something was handed
        out / taken back on its booked start / last day and nothing of that day
        is left — so "done" follows the booked day, not the real action
        time); ``overdue``, ``to_confirm``; ``lent_out`` is the number of items
        currently out, whatever the viewed date. Self-service items (#116) only
        land in the ``onsite`` bucket (while their period touches the day);
        they and dropped items (inactive, never handed out) are never pickups,
        returns or overdue.
        """
        day = parse_date(request.query_params.get("date") or "") or timezone.localdate()
        today = timezone.localdate()
        buckets = {
            "to_confirm": [], "pickups": [], "returns": [], "overdue": [], "onsite": [],
        }
        micro = timedelta(microseconds=1)
        done = {"pickups": 0, "returns": 0}
        lent_out = 0

        queryset, _pool_id, error = self._pool_scoped_queryset(request)
        if error:
            return error
        # Only statuses that matter here; returned bookings only when one of
        # their items' periods touches the viewed day (done-counts).
        day_start = timezone.make_aware(datetime.combine(day, time.min))
        day_end = day_start + timedelta(days=1)
        day_period = DateTimeTZRange(day_start, day_end)
        touches_day = BookingItem.objects.filter(
            booking=OuterRef("pk"), period__overlap=day_period
        )
        queryset = queryset.filter(
            Q(status__in=[
                Booking.Status.PENDING,
                Booking.Status.CONFIRMED,
                Booking.Status.HANDED_OUT,
            ])
            | (Q(status=Booking.Status.RETURNED) & Exists(touches_day))
        )
        for booking in queryset:
            if booking.status == Booking.Status.PENDING:
                buckets["to_confirm"].append(booking)
                continue
            if booking.status not in (
                Booking.Status.CONFIRMED,
                Booking.Status.HANDED_OUT,
                Booking.Status.RETURNED,
            ):
                continue
            pickup_done = return_done = False
            # Per item: an item awaiting pickup is a pickup on its start day; an
            # item that is out is a return on its last booked day. Already
            # returned items are done.
            has_pickup = has_return = has_overdue = has_onsite = False
            for item in booking.items.all():
                if item.is_dropped:
                    # Dropped, never handed out: no pickup, never overdue.
                    continue
                if item.resource.product.is_self_service:
                    # Never handed out or returned at the desk (also once
                    # auto-closed): only "on site" while its period touches the day.
                    if item.period and (
                        (item.period.lower is None or item.period.lower < day_end)
                        and (item.period.upper is None or item.period.upper > day_start)
                    ):
                        has_onsite = True
                    continue
                if item.handed_out_at and not item.returned_at:
                    lent_out += 1
                if not item.period:
                    continue
                start_day = (
                    timezone.localtime(item.period.lower).date()
                    if item.period.lower else None
                )
                last_day = (
                    timezone.localtime(item.period.upper - micro).date()
                    if item.period.upper else None
                )
                if item.returned_at:
                    # Done work: handed out on its start day / taken back on
                    # its last day (counted toward the "x of y done" stats).
                    if start_day == day:
                        pickup_done = True
                    if last_day == day:
                        return_done = True
                    continue
                if item.handed_out_at and start_day == day:
                    pickup_done = True
                if item.handed_out_at is None:  # awaiting pickup
                    if start_day == day:
                        has_pickup = True
                    elif start_day and start_day < today:
                        has_overdue = True
                else:  # out, awaiting return
                    if last_day == day:
                        has_return = True
                    elif last_day and last_day < today:
                        has_overdue = True
            if has_pickup:
                buckets["pickups"].append(booking)
            if has_return:
                buckets["returns"].append(booking)
            if has_overdue and not has_pickup and not has_return:
                buckets["overdue"].append(booking)
            if has_onsite:
                buckets["onsite"].append(booking)
            # Done = something finished that day and nothing of that day left.
            if pickup_done and not has_pickup:
                done["pickups"] += 1
            if return_done and not has_return:
                done["returns"] += 1

        # Oldest request first — the order lenders should work through them.
        buckets["to_confirm"].sort(key=lambda b: (b.created_at, b.id))

        data = {
            key: ManageBookingSerializer(value, many=True).data
            for key, value in buckets.items()
        }
        data["date"] = day.isoformat()
        data["stats"] = {
            "pickups": {"open": len(buckets["pickups"]), "done": done["pickups"]},
            "returns": {"open": len(buckets["returns"]), "done": done["returns"]},
            "overdue": len(buckets["overdue"]),
            "to_confirm": len(buckets["to_confirm"]),
            "onsite": len(buckets["onsite"]),
            "lent_out": lent_out,
        }
        return Response(data)

    @action(detail=False, methods=["get"])
    def calendar(self, request):
        """Per-day activity counts (pickups/returns) for marking a calendar.

        Counts reservations (each once per day), mirroring the day overview so
        the calendar and the day's lists agree: an item still awaiting pickup counts as a pickup on its start day; an item
        that is out counts as a return on its last booked day. Returned items
        are done, and pending (unconfirmed) reservations aren't desk work yet.
        Self-service items (#116; shown only in the day view's ``onsite``
        bucket) and dropped items (inactive, never handed out) are skipped.
        """
        from_date = parse_date(request.query_params.get("from") or "")
        to_date = parse_date(request.query_params.get("to") or "")
        if from_date is None or to_date is None or to_date <= from_date:
            return Response({"detail": "Provide valid 'from' and 'to' dates."}, status=400)
        if (to_date - from_date).days > 62:
            return Response({"detail": "Range too large (max 62 days)."}, status=400)

        # Per day, the set of reservation ids to pick up / take back, so the
        # badges count reservations like the day view's tiles and lists.
        counts = {}

        def bump(local_dt, key, booking_id):
            d = timezone.localtime(local_dt).date()
            if from_date <= d < to_date:
                entry = counts.setdefault(d, {"pickups": set(), "returns": set()})
                entry[key].add(booking_id)

        queryset, pool_id, error = self._pool_scoped_queryset(request)
        if error:
            return error
        scoped = queryset.filter(
            status__in=[Booking.Status.CONFIRMED, Booking.Status.HANDED_OUT]
        )
        for booking in scoped:
            for item in booking.items.all():
                if not item.period or item.returned_at:
                    continue
                if item.is_self_service or item.is_dropped:
                    continue
                if item.handed_out_at is None:
                    # Awaiting pickup → a pickup on its start day.
                    if item.period.lower:
                        bump(item.period.lower, "pickups", booking.id)
                elif item.period.upper:
                    # Out → a return on its last booked day (inclusive end, not
                    # the exclusive upper bound which is the following midnight).
                    bump(item.period.upper - timedelta(microseconds=1), "returns", booking.id)

        days = [
            {"date": d.isoformat(), "pickups": len(c["pickups"]), "returns": len(c["returns"])}
            for d, c in sorted(counts.items())
        ]

        # Grey out days on which every in-scope pool is closed.
        user = request.user
        pools = ResourcePool.objects.filter(is_active=True)
        if not roles.is_app_admin(user):
            pools = pools.filter(id__in=roles.managed_pool_ids(user))
        elif pool_id is None:
            scope = admin_scope_pool_ids(request)
            if scope is not None:
                pools = pools.filter(id__in=scope)
        pool_ids = set(pools.values_list("id", flat=True))
        if pool_id is not None:
            pool_ids &= {pool_id}
        closed_days = closed_days_for_pools(pool_ids, from_date, to_date)

        return Response({"days": days, "closed_days": closed_days})


class ManageResourceViewSet(viewsets.GenericViewSet):
    """Lender/admin operations on physical resources (concept §6: defects)."""

    permission_classes = [IsLenderOrAdmin]

    def get_queryset(self):
        user = self.request.user
        queryset = Resource.objects.select_related("product", "resource_pool")
        # Admins manage every resource; lenders only those in their pools.
        if not roles.is_app_admin(user):
            queryset = queryset.filter(
                resource_pool_id__in=roles.managed_pool_ids(user)
            )
        return queryset

    def _set_status(self, pk, new_status, allowed_from, defect_note):
        resource = get_object_or_404(self.get_queryset(), pk=pk)
        if resource.status not in allowed_from:
            return Response(
                {"detail": f"A {resource.get_status_display().lower()} resource "
                           "cannot be changed here."},
                status=400,
            )
        resource.status = new_status
        resource.defect_note = defect_note
        resource.save(update_fields=["status", "defect_note", "updated_at"])
        return Response(
            {
                "id": resource.id,
                "inventory_number": resource.inventory_number,
                "status": resource.status,
                "defect_note": resource.defect_note,
            }
        )

    @action(detail=True, methods=["post"])
    def defective(self, request, pk=None):
        """Flag a working resource as defective and rebook its upcoming bookings.

        An optional ``note`` describes what is wrong. Affected bookings are moved
        to free units of the same product/pool where possible; otherwise the
        borrowers are notified (concept §3.6).
        """
        resource = get_object_or_404(self.get_queryset(), pk=pk)
        if resource.status != Resource.Status.AVAILABLE:
            return Response(
                {"detail": f"A {resource.get_status_display().lower()} resource "
                           "cannot be flagged here."},
                status=400,
            )
        note = (request.data.get("note") or "").strip()[:500]
        summary = mark_resource_defective(resource, note)
        return Response(
            {
                "id": resource.id,
                "inventory_number": resource.inventory_number,
                "status": resource.status,
                "defect_note": resource.defect_note,
                "rebooked": summary["rebooked"],
                "unfulfilled": summary["unfulfilled"],
            }
        )

    @action(detail=True, methods=["post"], url_path="available")
    def make_available(self, request, pk=None):
        """Return a repaired resource to service (clears the defect note)."""
        return self._set_status(
            pk, Resource.Status.AVAILABLE, {Resource.Status.DEFECTIVE}, ""
        )


class ManageBlockViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Manage block days (Sperrtage).

    Admins see and manage all blocks (system-wide + every pool); lenders manage
    only blocks for the pools they run. ``?pool=<id>`` filters to one pool.
    """

    permission_classes = [IsLenderOrAdmin]

    def _is_admin(self):
        return roles.is_app_admin(self.request.user)

    def _managed_pool_ids(self):
        return roles.managed_pool_ids(self.request.user)

    def get_serializer_class(self):
        if self.action == "create":
            return BlockCreateSerializer
        return BlockSerializer

    def get_queryset(self):
        queryset = Block.objects.select_related("resource_pool").all()
        if not self._is_admin():
            queryset = queryset.filter(resource_pool_id__in=self._managed_pool_ids())
        pool = self.request.query_params.get("pool")
        if pool:
            queryset = queryset.filter(resource_pool_id=pool)
        # ``?when=upcoming`` — not over yet (incl. one running today), soonest
        # first; ``?when=past`` — ended before today, latest first (#136).
        when = self.request.query_params.get("when")
        if when in ("upcoming", "past"):
            today_start = timezone.make_aware(
                datetime.combine(timezone.localdate(), time.min)
            )
            if when == "upcoming":
                return queryset.filter(period__endswith__gt=today_start).order_by("period")
            return queryset.filter(period__endswith__lte=today_start).order_by("-period")
        return queryset.order_by("period")

    def create(self, request, *args, **kwargs):
        serializer = BlockCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pool = serializer.validated_data.get("resource_pool")
        if not self._is_admin():
            if pool is None or pool.id not in self._managed_pool_ids():
                return Response(
                    {"detail": "You can only block days for pools you manage."},
                    status=403,
                )
        block = serializer.save()
        # Reschedule / cancel the bookings this closure now collides with and
        # notify the borrowers (concept §3.5).
        adjusted = apply_block_to_bookings(block)
        data = BlockSerializer(block).data
        data["adjusted"] = adjusted
        return Response(data, status=201)

    def destroy(self, request, *args, **kwargs):
        # get_queryset already limits lenders to their own pools' blocks.
        block = self.get_object()
        block.delete()
        return Response(status=204)


class HolidaySettingView(APIView):
    """GET/PUT the system holiday region; PUT also (re)loads holidays.

    Admins set only the country and subdivision (the Land); the system loads
    public holidays across the longest pool booking horizon (concept §3.5).
    """

    permission_classes = [IsAdmin]

    def _payload(self, setting, loaded=None):
        data = HolidaySettingSerializer(setting).data
        data["horizon_months"] = holiday_horizon_months()
        if loaded is not None:
            data["loaded"] = loaded
        return data

    def get(self, request):
        return Response(self._payload(HolidaySetting.load()))

    def put(self, request):
        setting = HolidaySetting.load()
        serializer = HolidaySettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        try:
            created = refresh_holidays()
        except (NotImplementedError, KeyError, ValueError) as exc:
            return Response(
                {"detail": f"Unsupported country/subdivision ({exc})."}, status=400
            )
        return Response(self._payload(setting, loaded=len(created)))


class CartSettingView(APIView):
    """GET/PUT the system cart-hold timeout (concept §4.5).

    ``hold_minutes`` is how long a cart keeps its reserved resources before the
    hold expires; every cart action renews it.
    """

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(CartSettingSerializer(CartSetting.load()).data)

    def put(self, request):
        setting = CartSetting.load()
        serializer = CartSettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


def _stats_pools(request):
    """(selectable pools, scoped pool ids) for the stats requester.

    Admins get all pools (optionally narrowed by ``?pool``); lenders only the
    pools they manage. An admin assigned as lender gets their own pools as the
    selectable/default set ("My pools", ``lending.scope``) — a view filter: an
    explicit ``?pool`` may still name any pool.
    """
    user = request.user
    if roles.is_app_admin(user):
        allowed = ResourcePool.objects.all()
        pools = allowed
        scope = admin_scope_pool_ids(request)
        if scope is not None:
            pools = allowed.filter(id__in=scope)
    else:
        allowed = pools = ResourcePool.objects.filter(
            id__in=roles.managed_pool_ids(user)
        )
    pool_param = request.query_params.get("pool")
    if pool_param and not pool_param.isdigit():
        raise ParseError("'pool' must be a pool id.")
    scoped = allowed.filter(id=pool_param) if pool_param else pools
    return pools, list(scoped.values_list("id", flat=True))


_STATS_MAX_MONTHS = 60  # longest stats window: 5 years


def _stats_window(request):
    """(from_date, to_date) for stats, defaulting to the last 90 days.

    Raises ``ParseError`` (400) when ``to`` is before ``from`` or the range
    exceeds 5 years.
    """
    try:
        to_date = _stats_date(request, "to") or timezone.localdate()
        from_date = _stats_date(request, "from") or (to_date - timedelta(days=90))
        if to_date < from_date:
            raise ParseError("'to' must not be before 'from'.")
        if to_date > add_months(from_date, _STATS_MAX_MONTHS):
            raise ParseError("Range too large (max 5 years).")
        _stats_bounds(from_date, to_date)  # must be representable
    except (OverflowError, ValueError):
        raise ParseError("Date out of range.") from None
    return from_date, to_date


def _stats_date(request, name):
    """The ``name`` query date or None; ParseError for an impossible date."""
    try:
        return parse_date(request.query_params.get(name) or "")
    except ValueError:
        raise ParseError(f"'{name}' is not a valid date.") from None


def _stats_bounds(from_date, to_date):
    """Aware [start, end) datetimes: ``from`` 00:00 to the day after ``to``."""
    start = timezone.make_aware(datetime.combine(from_date, time.min))
    end = timezone.make_aware(datetime.combine(to_date + timedelta(days=1), time.min))
    return start, end


class ProductStatsView(APIView):
    """GET /api/manage/stats/products/?from=&to=&pool=

    Per-product lending statistics (every in-scope product, including
    never-borrowed ones). Admins see all pools (optionally filtered by
    ``pool``); lenders see only the pools they manage. Defaults to the last 90
    days. Returns the products plus the pools the requester may filter by.
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        pools, pool_ids = _stats_pools(request)
        from_date, to_date = _stats_window(request)
        start, end = _stats_bounds(from_date, to_date)

        return Response(
            {
                "from": from_date.isoformat(),
                "to": to_date.isoformat(),
                "products": product_stats(pool_ids, start, end),
                "pools": [{"id": p.id, "name": p.name} for p in pools.order_by("name")],
            }
        )


class OverviewStatsView(APIView):
    """GET /api/manage/stats/overview/?from=&to=&pool=

    Overview figures for loans handed out in the window (users, late returns,
    durations, currently overdue), as totals and per pool. Same scope as
    ``ProductStatsView`` (inactive pools count towards the totals; the
    per-pool rows skip an inactive pool without loans in the period);
    borrowers are only counted, never named.
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        _pools, pool_ids = _stats_pools(request)
        from_date, to_date = _stats_window(request)
        start, end = _stats_bounds(from_date, to_date)
        return Response(
            {
                "from": from_date.isoformat(),
                "to": to_date.isoformat(),
                **stats_overview(pool_ids, start, end),
            }
        )


class CapacityStatsView(APIView):
    """GET /api/manage/stats/capacity/

    Deployment-wide totals against the optional creation caps (resources,
    products, users). ``max`` is null when no cap is configured. Users counted
    exclude anonymized (deleted) accounts, matching the cap logic.
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        return Response(
            {
                "resources": {
                    "count": Resource.objects.count(),
                    "max": settings.MAX_RESOURCES,
                },
                "products": {
                    "count": Product.objects.count(),
                    "max": settings.MAX_PRODUCTS,
                },
                "users": {
                    "count": User.objects.filter(anonymized_at__isnull=True).count(),
                    "max": settings.MAX_USERS,
                },
            }
        )


class DefectStatsView(APIView):
    """GET /api/manage/stats/defects/?pool=

    Defect statistics for the requester's pools (admins: all, optionally one).
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request):
        _pools, pool_ids = _stats_pools(request)
        return Response(defect_stats(pool_ids))


class ProductTimeseriesView(APIView):
    """GET /api/manage/stats/products/<id>/timeseries/?from=&to=&pool=&bucket=

    How often one product was borrowed per day/week/month over the window.
    """

    permission_classes = [IsLenderOrAdmin]

    def get(self, request, product_id):
        _pools, pool_ids = _stats_pools(request)
        bucket = request.query_params.get("bucket", "week")
        if bucket not in ("day", "week", "month"):
            return Response({"detail": "bucket must be day, week or month."}, status=400)
        from_date, to_date = _stats_window(request)
        start, end = _stats_bounds(from_date, to_date)

        return Response(
            {
                "from": from_date.isoformat(),
                "to": to_date.isoformat(),
                "bucket": bucket,
                "series": product_timeseries(product_id, pool_ids, start, end, bucket),
            }
        )
