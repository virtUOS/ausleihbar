# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Account-related API views."""
from basicbar_auth.views import whoami_payload
from django.conf import settings
from basicbar_integrations.capabilities import capabilities_payload
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.fields import DateTimeField
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import ResourcePool

from .models import (
    AccessGroup,
    RetentionSetting,
    Strike,
    StrikeSetting,
    User,
)
from basicbar_auth.oidc import is_oidc_admin
from .permissions import IsAdmin, IsLenderOrAdmin
from . import retention, roles, strikes
from .eligibility import claims_match, idp_claims
from .serializers import (
    MyStrikeSerializer,
    AccessGroupSerializer,
    BorrowerProfileSerializer,
    RetentionSettingSerializer,
    StrikeSerializer,
    StrikeSettingSerializer,
    UserGroupsUpdateSerializer,
    UserManageSerializer,
    UserPoolsUpdateSerializer,
    UserRoleUpdateSerializer,
    maintainable_group_item,
    member_entries,
)
from .strikes import issue_strike


class BookingHistoryPagination(PageNumberPagination):
    """Smaller pages for the per-user booking history."""

    page_size = 10


def user_booking_history(user, request, view, pool_ids=None):
    """A user's bookings for one group (paginated), shared by the admin user
    management and the lending-desk borrower profile.

    ``?group=`` is one of ``upcoming`` (pending/confirmed), ``handed_out`` or
    ``completed`` (returned/cancelled). ``pool_ids`` (if not ``None``) limits
    the history to bookings of those pools — a lender's view. Returns a DRF
    ``Response``.
    """
    from lending.models import Booking
    from lending.serializers import BookingSerializer

    groups = {
        "upcoming": ([Booking.Status.PENDING, Booking.Status.CONFIRMED], "created_at"),
        "handed_out": ([Booking.Status.HANDED_OUT], "created_at"),
        "completed": (
            [Booking.Status.RETURNED, Booking.Status.CANCELLED],
            "-created_at",
        ),
    }
    group = request.query_params.get("group", "upcoming")
    if group not in groups:
        return Response({"detail": "Unknown 'group'."}, status=400)
    statuses, ordering = groups[group]

    queryset = (
        Booking.objects.filter(borrower=user, status__in=statuses)
        .select_related("resource_pool")
        .prefetch_related(
            "items__resource__product__images",
            "items__resource__resource_pool",
            "strikes",
        )
        .order_by(ordering)
    )
    if pool_ids is not None:
        queryset = queryset.filter(resource_pool_id__in=pool_ids)
    paginator = BookingHistoryPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    serializer = BookingSerializer(page, many=True, context={"request": request})
    return paginator.get_paginated_response(serializer.data)


def _lending_scope_pool_ids(user):
    from lending.scope import admin_membership_pool_ids

    ids = admin_membership_pool_ids(user)
    return sorted(ids) if ids is not None else None


def whoami(request):
    """Return the current session user (for the SPA to check login state).

    The shared part (identity, ``language``, CSRF token) comes from
    basicbar-auth; ``set_language`` and ``logout_view`` are the package's,
    wired by ``basicbar_auth.urls``."""
    from desksharing import rights as desk_rights
    from lti.views import instructor_course

    payload = whoami_payload(request)
    user = request.user
    if not user.is_authenticated:
        return JsonResponse(payload)
    return JsonResponse(
        {
            **payload,
            # NB: ``is_staff`` here means "app admin" for the SPA, not the
            # Django flag — it reports the role (incl. admin via an access
            # group, #80). ``is_admin`` is the same value under its real name.
            "is_staff": roles.is_app_admin(user),
            "is_admin": roles.is_app_admin(user),
            # Admin via the Django flags themselves (only such admins may
            # change another user's ``is_admin`` toggle).
            "admin_via_flag": bool(user.is_staff or user.is_superuser),
            "is_lender": roles.is_lender(user),
            # Shared feature flags (basicbar-integrations): ai_enabled,
            # content_default_language, content_translation_enabled (#6).
            **capabilities_payload(),
            "content_languages": list(settings.MODELTRANSLATION_LANGUAGES),
            # Admins assigned as lenders: their (active) pools, the default
            # lending-area scope ("My pools" switch). null = no switch.
            "lending_scope_pool_ids": _lending_scope_pool_ids(user),
            # LTI course pools: personal pools the user owns (may edit their
            # settings and courses).
            "owned_pool_ids": sorted(
                ResourcePool.objects.filter(owner=user).values_list("pk", flat=True)
            ),
            # Desksharing: departments the user may book in / administers.
            "desk_pool_ids": sorted(desk_rights.visible_pool_ids(user)),
            "desk_admin_pool_ids": sorted(desk_rights.admin_pool_ids(user)),
            "desk_assistant_pool_ids": sorted(desk_rights.assistant_pool_ids(user)),
            "desk_pools": [
                {"id": p.pk, "name": p.name}
                for p in ResourcePool.objects.filter(
                    pk__in=desk_rights.visible_pool_ids(user)
                ).order_by("name", "pk")
            ],
            # App admins: active pools without desksharing that may be
            # switched on (the desk area's setup page; before the first one).
            "desk_setup_pools": [
                {"id": p.pk, "name": p.name}
                for p in desk_rights.setup_pools(user).order_by("name", "pk")
            ],
            # Suspension state for the borrower-facing notice (#141).
            "blocked_until": (
                user.blocked_until.isoformat()
                if user.is_blocked() and user.blocked_until
                else None
            ),
            "blocked_permanently": bool(user.blocked_permanently),
            "active_strikes": strikes.active_strike_count(user),
            # LTI: the course an instructor launched from (title + URL of
            # its "Kurs verknüpfen" page), null otherwise.
            "lti_course": instructor_course(request),
        }
    )


class MyStrikesView(APIView):
    """GET /api/strikes/mine/ — the caller's own strikes, newest first (#141).

    Never exposes the lending team's private ``note`` or who issued it."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = request.user.strikes.select_related(
            "booking", "booking__resource_pool"
        ).order_by("-created_at", "-id")
        return Response(MyStrikeSerializer(rows, many=True).data)


class ManageUserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Admin-only user management: view accounts and adjust their roles.

    - ``GET``                list/retrieve users (``?search=``, ``?role=``,
      ``?active=1`` for active accounts only).
    - ``PATCH .../<id>/``    set ``is_admin`` / ``is_active`` flags.
    - ``PUT   .../<id>/pools/``  replace the set of pools whose system lender
      group ("Verleiher ‹Pool›") the user is a manual member of.
    - ``GET   .../<id>/claims/``  login claims of the user's last sign-in.

    Per concept §2, only admins may promote accounts; the catalog/booking
    management endpoints derive the roles from access groups (``accounts.roles``).
    """

    permission_classes = [IsAdmin]
    serializer_class = UserManageSerializer

    def get_queryset(self):
        queryset = User.objects.prefetch_related(
            "access_groups", "strikes__issued_by"
        ).order_by("username")
        search = self.request.query_params.get("search")
        if search:
            queryset = queryset.filter(
                Q(username__icontains=search)
                | Q(email__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
            )
        if self.request.query_params.get("active") == "1":
            queryset = queryset.filter(is_active=True)
        role = self.request.query_params.get("role")
        if role == "admin":
            queryset = queryset.filter(roles.admin_user_q())
        elif role == "lender":
            queryset = queryset.filter(id__in=roles.lender_user_ids())
        elif role == "borrower":
            queryset = queryset.exclude(roles.admin_user_q()).exclude(
                id__in=roles.lender_user_ids()
            )
        elif role == "inactive":
            queryset = queryset.filter(is_active=False)
        elif role == "blocked":
            queryset = queryset.filter(
                Q(blocked_permanently=True)
                | Q(blocked_until__gt=timezone.now())
            )
        return queryset

    def partial_update(self, request, *args, **kwargs):
        user = self.get_object()
        serializer = UserRoleUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # ``is_admin`` sets is_staff + is_superuser, i.e. Django-admin
        # superuser access: only staff/superusers may change it. Group-only
        # admins grant admin rights via the "Administratoren" group instead.
        if "is_admin" in data and not (
            request.user.is_staff or request.user.is_superuser
        ):
            return Response(
                {"detail": "Only staff/superuser admins may change the admin flag; "
                           "grant admin rights via an admin group instead."},
                status=403,
            )

        # Guard against an admin locking themselves out.
        if user.pk == request.user.pk:
            if data.get("is_admin") is False:
                return Response(
                    {"detail": "You cannot remove your own admin rights."},
                    status=400,
                )
            if data.get("is_active") is False:
                return Response(
                    {"detail": "You cannot deactivate your own account."},
                    status=400,
                )

        # Admin rights that come from the IdP group are authoritative — a
        # locally-promoted admin must not be able to revoke them here (the group
        # would re-grant them on the next login anyway).
        if data.get("is_admin") is False and is_oidc_admin(user):
            return Response(
                {"detail": "This admin's role is managed by the identity provider "
                           "and cannot be changed here."},
                status=400,
            )

        if "is_admin" in data:
            user.is_staff = data["is_admin"]
            user.is_superuser = data["is_admin"]
        if "is_active" in data:
            user.is_active = data["is_active"]
        user.save()
        return Response(self._serialized(user))

    @action(detail=True, methods=["put"], url_path="pools")
    def pools(self, request, pk=None):
        """Sync the user's manual membership in the pools' system lender groups
        to exactly ``pool_ids`` (lender rights via other groups are untouched)."""
        user = self.get_object()
        serializer = UserPoolsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wanted = set(serializer.validated_data["pool_ids"])

        valid_ids = set(
            # incl. trashed pools: the form may send one the user still lends
            ResourcePool.all_objects.filter(pk__in=wanted).values_list("id", flat=True)
        )
        missing = wanted - valid_ids
        if missing:
            return Response(
                {"detail": f"Unknown pool id(s): {sorted(missing)}."}, status=400
            )

        with transaction.atomic():
            for pool in ResourcePool.all_objects.filter(
                Q(pk__in=valid_ids) | Q(lender_group__members=user)
            ).distinct():
                group = roles.ensure_pool_lender_group(pool)
                if pool.pk in valid_ids:
                    group.members.add(user)
                else:
                    group.members.remove(user)
        return Response(self._serialized(user))

    @action(detail=True, methods=["put"], url_path="groups")
    def groups(self, request, pk=None):
        """Sync the user's manual access-group memberships to ``group_ids``
        (pools' system lender groups excluded, see ``pools``; LTI course
        groups are kept as they are — only course launches add members)."""
        user = self.get_object()
        serializer = UserGroupsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wanted = set(serializer.validated_data["group_ids"])

        valid_ids = set(
            AccessGroup.objects.filter(pk__in=wanted).values_list("id", flat=True)
        )
        missing = wanted - valid_ids
        if missing:
            return Response(
                {"detail": f"Unknown group id(s): {sorted(missing)}."}, status=400
            )
        # Pools' system lender groups are edited via ``pools`` (and the pool's
        # lenders endpoint), not here: keep the user's current ones whatever
        # was sent, so saving pools and groups together can't undo each other.
        # LTI course groups likewise stay as they are.
        lender_groups = set(
            user.access_groups.filter(
                Q(system_pool__isnull=False) | Q(system_course__isnull=False)
            ).values_list("id", flat=True)
        )
        regular = set(
            AccessGroup.objects.filter(
                pk__in=valid_ids,
                system_pool__isnull=True,
                system_course__isnull=True,
                system_all=False,
            ).values_list("id", flat=True)
        )
        new_ids = regular | lender_groups
        with transaction.atomic():
            # Guard against an admin removing their own admin group (as PATCH
            # does for the is_admin toggle); the row lock serialises
            # concurrent lockout checks of the same requester.
            _lock_user(request.user)
            if (
                user.pk == request.user.pk
                and roles.is_app_admin(user)
                and not roles.would_be_admin(user, new_ids)
            ):
                return Response(
                    {"detail": "You cannot remove your own admin rights."}, status=400
                )
            user.access_groups.set(new_ids)
        return Response(self._serialized(user))

    @action(detail=True, methods=["get"], url_path="bookings")
    def bookings(self, request, pk=None):
        """A user's booking history for one group (paginated)."""
        return user_booking_history(self.get_object(), request, self)

    @action(detail=True, methods=["get"], url_path="claims")
    def claims(self, request, pk=None):
        """The login claims stored at the user's last sign-in — what claim
        rules of access groups are matched against (read-only). Loaded on
        demand, so the user list doesn't carry them."""
        return Response({"claims": idp_claims(self.get_object())})

    @action(detail=True, methods=["post"], url_path="unblock")
    def unblock(self, request, pk=None):
        """Lift a user's suspension (admin). Does not remove their strikes."""
        user = self.get_object()
        user.blocked_until = None
        user.blocked_permanently = False
        user.save(update_fields=["blocked_until", "blocked_permanently"])
        return Response(self._serialized(user))

    def _serialized(self, user):
        user = (
            User.objects.prefetch_related(
                "access_groups", "strikes__issued_by",
            ).get(pk=user.pk)
        )
        return UserManageSerializer(user, context=self.get_serializer_context()).data


class ManageBorrowerViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Read-only borrower profile for the lending desk (lenders + admins).

    Lets a lender look up who they're lending to (identity, suspension status,
    strikes) and review the borrower's booking history. Distinct from the
    admin-only ``ManageUserViewSet``, which also edits roles, pools and strikes.
    """

    permission_classes = [IsLenderOrAdmin]
    serializer_class = BorrowerProfileSerializer

    def _scope_pool_ids(self):
        """``None`` for admins (everything); else the lender's pools."""
        user = self.request.user
        return None if roles.is_app_admin(user) else roles.managed_pool_ids(user)

    def get_queryset(self):
        # A lender only sees borrowers with a submitted booking (not a cart)
        # in one of their pools; anyone else is a 404 (security finding 4).
        pool_ids = self._scope_pool_ids()
        qs = User.objects if pool_ids is None else roles.borrowers_of_pools(pool_ids)
        return qs.prefetch_related("strikes__issued_by")

    @action(detail=True, methods=["get"], url_path="bookings")
    def bookings(self, request, pk=None):
        """The borrower's booking history for one group (paginated), limited
        to the lender's pools for non-admins."""
        return user_booking_history(
            self.get_object(), request, self, pool_ids=self._scope_pool_ids()
        )


class ManageStrikeViewSet(
    mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """Issue strikes (lenders/admins) and delete them (admins only, §7.3).

    Lenders issue a strike in the context of a booking they manage; admins may
    also strike a user directly. Strikes are pool-wide.
    """

    queryset = Strike.objects.all()
    serializer_class = StrikeSerializer
    permission_classes = [IsLenderOrAdmin]

    def _is_admin(self):
        return roles.is_app_admin(self.request.user)

    def _resolve_target(self, request):
        """The strike's target user and booking from the request body
        (``booking`` or ``user``), after the permission checks — or an error
        ``Response``. Shared by ``create`` and ``preview``."""
        from lending.models import Booking

        booking_id = request.data.get("booking")
        user_id = request.data.get("user")
        if booking_id:
            booking = get_object_or_404(Booking, pk=booking_id)
            if booking.status == Booking.Status.CART:
                return Response(
                    {"detail": "This booking hasn't been submitted yet."},
                    status=400,
                )
            if not self._is_admin():
                managed = roles.managed_pool_ids(request.user)
                # A reservation belongs to a single pool (#26) — check that
                # pool directly rather than whether any of its items happens
                # to sit in a managed pool (M4).
                if booking.resource_pool_id not in managed:
                    return Response(
                        {"detail": "You don't manage this booking's pool."},
                        status=403,
                    )
            return booking.borrower, booking
        if user_id:
            target = get_object_or_404(User, pk=user_id)
            # A lender may strike a borrower directly (e.g. from the borrower
            # profile) only if that borrower has a submitted booking in a pool
            # the lender manages — the same rule as the borrower profile.
            if not self._is_admin():
                managed = roles.managed_pool_ids(request.user)
                if not roles.borrowers_of_pools(managed).filter(
                    pk=target.pk
                ).exists():
                    return Response(
                        {"detail": "You can only strike borrowers from your pools."},
                        status=403,
                    )
            return target, None
        return Response({"detail": "Provide 'booking' or 'user'."}, status=400)

    def create(self, request, *args, **kwargs):
        reason = (request.data.get("reason") or "").strip()
        if not reason:
            return Response({"detail": "A reason is required."}, status=400)
        resolved = self._resolve_target(request)
        if isinstance(resolved, Response):
            return resolved
        target, booking = resolved
        note = (request.data.get("note") or "").strip()
        strike = issue_strike(target, reason, request.user, booking=booking, note=note)
        return Response(StrikeSerializer(strike).data, status=201)

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """The mail a strike with this body would send, in the borrower's
        language, plus the block it would trigger — nothing is saved (#139).
        An empty reason still previews (placeholder), so the dialog can show
        the mail while typing."""
        from datetime import timedelta

        from django.utils import translation

        from lending.notifications import user_mail_body

        resolved = self._resolve_target(request)
        if isinstance(resolved, Response):
            return resolved
        target, booking = resolved
        reason = (request.data.get("reason") or "").strip() or "…"
        note = (request.data.get("note") or "").strip()
        now = timezone.now()
        projected = strikes.projected_block(target, now)
        expires_at = now + timedelta(days=StrikeSetting.load().strike_expiry_days)
        with translation.override(strikes.mail_language(target)):
            subject, text = strikes.strike_mail(
                target,
                reason=reason,
                note=note,
                booking=booking,
                expires_at=expires_at,
                active_count=projected["active_after"],
                blocked_until=projected["blocked_until"],
                blocked_permanently=projected["blocked_permanently"],
            )
            body = user_mail_body(target, text)
        until = projected["blocked_until"]
        return Response({
            "subject": subject,
            "body": body,
            "active_after": projected["active_after"],
            "blocked_until": DateTimeField().to_representation(until) if until else None,
            "blocked_permanently": projected["blocked_permanently"],
            # ``_notify`` skips users without an email address.
            "will_send": bool(target.email),
        })

    def destroy(self, request, *args, **kwargs):
        if not self._is_admin():
            return Response(
                {"detail": "Only admins may delete strikes."}, status=403
            )
        return super().destroy(request, *args, **kwargs)


class RetentionSettingView(APIView):
    """GET/PUT the data-retention policy (admins). The GET also reports how many
    accounts would be anonymized right now, so the impact is visible."""

    permission_classes = [IsAdmin]

    def _payload(self, setting):
        data = RetentionSettingSerializer(setting).data
        data["affected_now"] = retention.inactive_candidates(
            setting.retention_days
        ).count()
        return data

    def get(self, request):
        return Response(self._payload(RetentionSetting.load()))

    def put(self, request):
        setting = RetentionSetting.load()
        serializer = RetentionSettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(self._payload(setting))


class StrikeSettingView(APIView):
    """GET/PUT the system strike policy (admins, concept §7.3)."""

    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(StrikeSettingSerializer(StrikeSetting.load()).data)

    def put(self, request):
        setting = StrikeSetting.load()
        serializer = StrikeSettingSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


def _lock_user(user):
    """Row-lock ``user`` for the surrounding transaction so two concurrent
    requests can't both pass a "keeps own admin rights" check."""
    User.objects.select_for_update().filter(pk=user.pk).first()


class OwnAdminRightsLockout(APIException):
    status_code = 400
    default_detail = "You cannot remove your own admin rights."
    default_code = "own_admin_rights"


class ManageAccessGroupViewSet(viewsets.ModelViewSet):
    """Admin CRUD for access groups (concept §3.4 pool eligibility rules) and
    the rights they grant (#80).

    - System groups can't be deleted; their locked fields are guarded by the
      serializer.
    - An admin can't remove their own admin rights by editing a group's
      ``members`` / ``is_admin`` or deleting an admin group.
    - ``GET .../<id>/members/`` lists the effective members with their source.
    """

    # ``member_count`` = manual members (see AccessGroupSerializer).
    # ``preview_members`` feeds ``member_preview``: only the name columns of
    # the manual members (one query for all groups; small in practice — big
    # audiences come via claim rules, which aren't prefetched).
    queryset = AccessGroup.objects.select_related(
        "system_course__platform"
    ).prefetch_related(
        "pools",
        "lender_pools",
        Prefetch(
            "members",
            queryset=User.objects.only("id", "username", "first_name", "last_name"),
            to_attr="preview_members",
        ),
    ).annotate(member_count=Count("members", distinct=True)).order_by("name")
    serializer_class = AccessGroupSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        # A trashed pool keeps its lender group (restoring brings the lenders
        # back; purging deletes it), but it is no group to pick or edit.
        return super().get_queryset().exclude(system_pool__deleted_at__isnull=False)

    def _other_manual_group_ids(self, group):
        return set(
            self.request.user.access_groups.exclude(pk=group.pk).values_list(
                "id", flat=True
            )
        )

    def _reload(self, serializer):
        """Re-read the saved group so the response carries the annotated,
        current ``member_count``."""
        serializer.instance = self.get_queryset().get(pk=serializer.instance.pk)

    def perform_create(self, serializer):
        serializer.save()
        self._reload(serializer)

    @transaction.atomic
    def perform_update(self, serializer):
        user, group = self.request.user, serializer.instance
        data = serializer.validated_data
        _lock_user(user)
        if roles.is_app_admin(user):
            if "members" in data:
                in_group = any(m.pk == user.pk for m in data["members"])
            else:
                in_group = group.members.filter(pk=user.pk).exists()
            keeps_admin = in_group and data.get("is_admin", group.is_admin)
            if not keeps_admin and not roles.would_be_admin(
                user, self._other_manual_group_ids(group)
            ):
                raise OwnAdminRightsLockout()
        serializer.save()
        self._reload(serializer)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        group = self.get_object()
        if group.is_system:
            return Response(
                {"detail": "System groups can't be deleted."}, status=400
            )
        _lock_user(request.user)
        if (
            group.is_admin
            and roles.is_app_admin(request.user)
            and not roles.would_be_admin(
                request.user, self._other_manual_group_ids(group)
            )
        ):
            raise OwnAdminRightsLockout()
        return super().destroy(request, *args, **kwargs)

    # Lending-desk member maintenance (#171): lenders (and admins) edit the
    # manual members of the pure access groups of their pools. These actions
    # use ``roles.maintainable_group_ids`` instead of ``get_queryset``.
    LENDER_ACTIONS = {"maintainable", "remove_member"}

    def get_permissions(self):
        if self.action in self.LENDER_ACTIONS or (
            self.action == "members" and self.request.method == "POST"
        ):
            return [IsLenderOrAdmin()]
        return super().get_permissions()

    def _maintainable_queryset(self):
        return AccessGroup.objects.filter(
            pk__in=roles.maintainable_group_ids(self.request.user)
        ).prefetch_related("pools", "members")

    def _maintainable_item(self, group):
        user = self.request.user
        managed = None if roles.is_app_admin(user) else roles.managed_pool_ids(user)
        return maintainable_group_item(group, managed)

    def _maintainable_group(self, pk):
        return get_object_or_404(self._maintainable_queryset(), pk=pk)

    @action(detail=False, methods=["get"])
    def maintainable(self, request):
        """The access groups whose manual members the caller may maintain,
        with their pools and effective members, ordered by name."""
        return Response(
            [
                self._maintainable_item(group)
                for group in self._maintainable_queryset().order_by("name")
            ]
        )

    @action(detail=True, methods=["get", "post"], url_path="members")
    def members(self, request, pk=None):
        """GET (admins): effective members (manual, claim-matched and — for
        "Administratoren" — is_staff/is_superuser users), ordered by name.

        POST ``{"user": <id>}`` (lenders/admins, maintainable groups only):
        add a manual member; idempotent. Returns the updated group item."""
        if request.method == "POST":
            return self._add_member(request, pk)
        return Response(member_entries(self.get_object()))

    def _add_member(self, request, pk):
        group = self._maintainable_group(pk)
        user_id = request.data.get("user")
        user = None
        if isinstance(user_id, int) and not isinstance(user_id, bool):
            user = User.objects.filter(pk=user_id).first()
        elif isinstance(user_id, str) and user_id.isdigit():
            user = User.objects.filter(pk=int(user_id)).first()
        if user is None:
            return Response({"detail": _("Unknown user.")}, status=400)
        if not user.is_active and not group.members.filter(pk=user.pk).exists():
            return Response({"detail": _("This account is inactive.")}, status=400)
        group.members.add(user)
        return Response(self._maintainable_item(self._maintainable_group(pk)))

    @action(
        detail=True,
        methods=["delete"],
        url_path=r"members/(?P<user_id>\d+)",
    )
    def remove_member(self, request, pk=None, user_id=None):
        """Remove a manual member of a maintainable group; idempotent. A
        person who is only a claim-matched member can't be removed here."""
        group = self._maintainable_group(pk)
        user_id = int(user_id)
        if group.members.filter(pk=user_id).exists():
            group.members.remove(user_id)
        elif (user := User.objects.filter(pk=user_id).first()) and claims_match(
            idp_claims(user), group.claim_key, group.claim_values
        ):
            return Response(
                {
                    "detail": _(
                        "This person is a member via the login claim rule "
                        "and can't be removed here."
                    )
                },
                status=400,
            )
        return Response(status=204)
