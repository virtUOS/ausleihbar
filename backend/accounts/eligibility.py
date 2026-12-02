# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Pool eligibility: which resource pools a user may see and book.

Implements concept §3.4. A pool that carries access groups is visible to
members of those groups, plus the pool's own lenders and any admin.

The system group "Alle Angemeldeten" (``AccessGroup.system_all``, ADR-0021)
decides openness: a pool is open to everyone iff it carries that group. A pool
without it (and without any group) is visible only to its lenders and admins.
Membership of the group is implicit for every authenticated user; anonymous
visitors still see open pools in the shop.

LTI course pools: course groups (``AccessGroup.system_course``) never open a
pool — they only *add* eligibility for their members.
"""
from django.db.models import Exists, OuterRef

from catalog.models import Resource, ResourcePool

from .models import AccessGroup


def user_group_ids(user):
    """IDs of the access groups a user belongs to (manual + claim-matched)."""
    if not user or not user.is_authenticated:
        return set()
    ids = set(user.access_groups.values_list("id", flat=True))
    from . import roles  # roles imports this module

    all_id = roles.all_users_group_id()
    if all_id is not None:
        ids.add(all_id)
    claims = idp_claims(user)
    if claims:
        claim_groups = AccessGroup.objects.exclude(claim_key="").values_list(
            "id", "claim_key", "claim_values"
        )
        for group_id, claim_key, claim_values in claim_groups:
            if group_id not in ids and claims_match(claims, claim_key, claim_values):
                ids.add(group_id)
    return ids


LTI_SUBJECT_PREFIX = "lti:"


def idp_claims(user):
    """The user's stored login claims for claim rules — IdP (OIDC) claims only.

    LTI-native accounts (``subject`` "lti:…") carry the LMS launch payload in
    ``claims`` (``basicbar_lti.provision_user``). A platform controls that
    payload, so it must never grant group membership (nor lender rights through
    a claim group): those users have no claims here."""
    if (getattr(user, "subject", "") or "").startswith(LTI_SUBJECT_PREFIX):
        return {}
    return getattr(user, "claims", None) or {}


def claims_match(claims, claim_key, claim_values):
    """Whether a claims snapshot satisfies a group's claim rule.

    True if the claim ``claim_key`` (a scalar or a list) contains any of
    ``claim_values``. An empty key or value list never matches.
    """
    if not claims or not claim_key or not claim_values:
        return False
    raw = claims.get(claim_key)
    if raw is None:
        return False
    have = {str(v) for v in (raw if isinstance(raw, (list, tuple)) else [raw])}
    return bool(have & {str(v) for v in claim_values})


def eligible_pool_ids(user):
    """Set of active pool IDs the given user may access in the shop."""
    active = set(
        ResourcePool.objects.filter(is_active=True).values_list("id", flat=True)
    )
    open_ids = set(
        ResourcePool.objects.filter(
            is_active=True, access_groups__system_all=True
        ).values_list("id", flat=True)
    )

    if not user or not user.is_authenticated:
        return open_ids
    from . import roles  # roles imports this module

    if roles.is_app_admin(user):
        return active
    return _own_pool_ids(user, open_ids, active)


def _own_pool_ids(user, open_ids, active):
    """Pools a signed-in user reaches by their own standing — open pools,
    managed pools, group membership — leaving the admin role aside."""
    from . import roles  # roles imports this module

    eligible = set(open_ids)
    # Lenders always reach the pools they manage.
    eligible |= roles.managed_pool_ids(user) & active
    # Restricted pools the user is eligible for via group membership.
    group_ids = roles.group_ids(user)  # memoised per request
    if group_ids:
        eligible |= set(
            ResourcePool.objects.filter(
                is_active=True, access_groups__in=group_ids
            ).values_list("id", flat=True)
        )
    return eligible


def admin_only_pool_ids(user):
    """Personal (LTI) pools an app admin sees only because of the admin role
    — not open to everyone, not managed, no group of theirs. Shop lists keep
    them apart from the admin's own pools (they are nobody else's business
    to browse). Empty for everyone else."""
    if not user or not user.is_authenticated:
        return set()
    from . import roles  # roles imports this module

    if not roles.is_app_admin(user):
        return set()
    active = set(
        ResourcePool.objects.filter(is_active=True).values_list("id", flat=True)
    )
    open_ids = set(
        ResourcePool.objects.filter(
            is_active=True, access_groups__system_all=True
        ).values_list("id", flat=True)
    )
    personal = set(
        ResourcePool.objects.filter(is_active=True, is_personal=True).values_list(
            "id", flat=True
        )
    )
    return personal - _own_pool_ids(user, open_ids, active)


def visible_products(product_qs, user, pool_ids=None):
    """Restrict a Product queryset to products the user may see in the shop.

    A product is shown only if it has at least one *bookable* resource — status
    AVAILABLE — in a pool the user can access. Hidden therefore are products
    with no resources, with only blocked/defective/retired ones, or with
    resources only in pools the user can't reach: none of these can be borrowed.

    ``pool_ids`` lets a caller that already computed ``eligible_pool_ids(user)``
    (e.g. once per serializer, for several products) pass it in instead of
    recomputing it here; omit it to compute it as before.
    """
    if pool_ids is None:
        pool_ids = eligible_pool_ids(user)
    has_bookable = Exists(
        Resource.objects.filter(
            product=OuterRef("pk"),
            resource_pool_id__in=pool_ids,
            status=Resource.Status.AVAILABLE,
        )
    )
    return product_qs.annotate(_has_bookable=has_bookable).filter(_has_bookable=True)
