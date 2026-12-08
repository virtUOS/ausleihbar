# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Natural keys for access groups in the admin ZIP export/import.

Groups are identified by kind and name, never by id: ``plain`` groups by name,
the system groups "Alle Angemeldeten" / "Administratoren" by their flag and a
pool's lender group by the pool's ``pool_id``. Members and claim rules are
never carried (see ``docs/data-transfer.md``).
"""

from accounts import roles
from accounts.models import AccessGroup


def group_key(group: AccessGroup) -> dict | None:
    """Archive key of ``group``; ``None`` for LTI course groups and lender
    groups of trashed pools (neither is exported)."""
    if group.system_course_id is not None:
        return None
    if group.system_pool_id and group.system_pool.deleted_at is not None:
        return None
    if group.system_all:
        return {"name": group.name, "kind": "all"}
    if group.system_admin:
        return {"name": group.name, "kind": "admin"}
    if group.system_pool_id:
        return {
            "name": group.name,
            "kind": "pool",
            "pool_id": group.system_pool.pool_id,
        }
    return {"name": group.name, "kind": "plain"}


def _is_special(group: AccessGroup) -> bool:
    """True when a group carries rights or system meaning (not a pure group)."""
    return (
        group.is_admin
        or group.is_system
        or group.lender_pools.exists()
    )


class GroupResolver:
    """Resolves archive group keys to target groups, creating plain ones empty."""

    def __init__(self, summary: dict, bump):
        self.summary = summary
        self.bump = bump
        self._cache: dict[tuple, AccessGroup] = {}

    def resolve(self, key: dict) -> AccessGroup:
        from catalog.models import ResourcePool
        from catalog.transfer import ImportError_

        kind = key.get("kind", "plain")
        name = key.get("name", "")
        pool_id = key.get("pool_id")
        cache_key = (kind, name, pool_id)
        if cache_key in self._cache:
            return self._cache[cache_key]

        if kind == "all":
            group = roles.all_users_group()
        elif kind == "admin":
            group = roles.admin_group()
        elif kind == "pool":
            pool = ResourcePool.objects.filter(pool_id=pool_id).first()
            if pool is None:
                raise ImportError_(
                    f"Access group '{name}' refers to unknown pool '{pool_id}'."
                )
            group = roles.ensure_pool_lender_group(pool)
        elif kind == "plain":
            if not isinstance(name, str) or not name.strip():
                raise ImportError_("An access group in the archive has no name.")
            group = AccessGroup.objects.filter(name=name).first()
            if group is None:
                group = AccessGroup.objects.create(name=name)
                self.bump("created", "access_groups")
                self.summary.setdefault("access_groups_created", []).append(name)
            elif _is_special(group):
                raise ImportError_(
                    f"Access group '{name}' exists in this system with a "
                    "different kind (admin, lender or system group); "
                    "rename it or the archive group."
                )
        else:
            raise ImportError_(f"Unknown access group kind '{kind}' for '{name}'.")

        self._cache[cache_key] = group
        return group
