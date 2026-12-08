# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Which products a lender may edit (#312).

Products are the shared catalog: every lender may *read* all of them (to add
an item of an existing product). *Editing* — fields, gallery, attribute PDFs,
deletion — is limited to products a lender is responsible for: those with an
item in a pool they manage, plus products without any item yet (freshly
created ones). Admins edit everything.
"""

from django.db.models import Exists, OuterRef, Q

from accounts import roles

from .models import Resource


def _is_admin(user) -> bool:
    return roles.is_app_admin(user)


def editable_products(user, queryset):
    """``queryset`` narrowed to the products ``user`` may edit."""
    if _is_admin(user):
        return queryset
    live = Resource.objects.filter(product=OuterRef("pk"))
    return queryset.filter(
        Q(Exists(live.filter(resource_pool_id__in=roles.managed_pool_ids(user))))
        | ~Q(Exists(live))
    )


def can_edit_product(user, product) -> bool:
    """Whether ``user`` may change ``product`` (uses a prefetched
    ``resources`` relation when present)."""
    if _is_admin(user):
        return True
    pool_ids = set(roles.managed_pool_ids(user))
    resources = list(product.resources.all())
    return not resources or any(r.resource_pool_id in pool_ids for r in resources)
