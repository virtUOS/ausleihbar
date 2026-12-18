// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../api";
import { useAuth } from "../auth";
import { useFetch } from "../useFetch";
import { AdminTabs } from "../components/AdminTabs";
import { ListToolbar } from "../components/ListToolbar";
import { Pager } from "../components/Pager";
import { EditButton } from "../components/RowActions";
import { ErrorBox, Loading } from "../components/Status";
import { UserBookingHistory } from "../components/UserBookingHistory";
import { UserClaims } from "../components/UserClaims";
import { UserStrikes } from "../components/UserStrikes";
import type { AccessGroup, ManageUser, Paginated, ResourcePool } from "../types";
import { FormActionBar } from "../components/FormActionBar";

function RoleBadges({
  user,
  onFilter,
}: {
  user: ManageUser;
  onFilter?: (role: string) => void;
}) {
  const { t } = useTranslation();
  function Badge({
    role,
    className,
    children,
  }: {
    role?: string;
    className: string;
    children: React.ReactNode;
  }) {
    const base = `rounded-full px-2 py-0.5 text-xs font-semibold ${className}`;
    if (role && onFilter) {
      return (
        <button
          type="button"
          title={t("Filter by {{role}}", { role })}
          onClick={(e) => {
            e.stopPropagation();
            onFilter(role);
          }}
          className={`${base} hover:ring-2 hover:ring-slate-300 dark:hover:ring-slate-600`}
        >
          {children}
        </button>
      );
    }
    return <span className={base}>{children}</span>;
  }

  return (
    <div className="flex flex-wrap gap-1">
      {user.is_admin && (
        <Badge role="admin" className="bg-purple-100 text-purple-800 dark:bg-purple-950/50 dark:text-purple-300">
          {t("Admin")}
        </Badge>
      )}
      {user.is_lender && (
        <Badge role="lender" className="bg-blue-100 text-blue-800 dark:bg-blue-950/50 dark:text-blue-300">
          {t("Lender")} · {user.managed_pools.length}
        </Badge>
      )}
      {!user.is_admin && !user.is_lender && (
        <Badge role="borrower" className="bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          {t("Borrower")}
        </Badge>
      )}
      {!user.is_active && (
        <Badge role="inactive" className="bg-red-100 text-red-700 dark:bg-red-950/50 dark:text-red-300">
          {t("Inactive")}
        </Badge>
      )}
      {user.is_blocked && (
        <Badge role="blocked" className="bg-red-600 text-white">
          {t("Blocked")}
        </Badge>
      )}
      {user.active_strikes > 0 && !user.is_blocked && (
        <Badge className="bg-amber-100 text-amber-800 dark:bg-amber-950/50 dark:text-amber-300">
          {t("{{count}} strike", { count: user.active_strikes })}
        </Badge>
      )}
    </div>
  );
}

export function AdminUsersPage() {
  const { t } = useTranslation();
  const { user: me } = useAuth();
  const [version, setVersion] = useState(0);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<ManageUser | null>(null);

  // Debounce the search box, and reset to page 1 on any filter change.
  useEffect(() => {
    const t = setTimeout(() => setQuery(search.trim()), 300);
    return () => clearTimeout(t);
  }, [search]);
  useEffect(() => setPage(1), [query, roleFilter]);

  const users = useFetch<Paginated<ManageUser>>(
    () =>
      api.listUsers({
        search: query || undefined,
        role: roleFilter || undefined,
        page,
      }),
    [query, roleFilter, version, page],
  );
  const pools = useFetch<Paginated<ResourcePool>>(
    () => api.listPools({ pageSize: 2000 }),
    [],
  );
  const groups = useFetch<Paginated<AccessGroup>>(() => api.listAccessGroups(), []);

  if (me && !me.is_staff) {
    return <div className="py-10 text-center text-slate-600 dark:text-slate-300">{t("Not authorized.")}</div>;
  }

  const refetch = () => setVersion((v) => v + 1);

  return (
    <div>
      <h1 className="mb-3 text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100">{t("Administration")}</h1>
      <AdminTabs />

      {!editing && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{t("Users")}</h2>
            {roleFilter && (
              <button
                type="button"
                onClick={() => setRoleFilter(null)}
                className="rounded-full bg-slate-900 px-2 py-0.5 text-xs font-medium text-white"
                title={t("Clear filter")}
              >
                {roleFilter} ✕
              </button>
            )}
          </div>
        </div>
      )}

      {!editing && (
        <ListToolbar
          search={search}
          onSearch={setSearch}
          placeholder={t("Search name or email…")}
        />
      )}

      {editing && (
        <UserForm
          user={editing}
          pools={pools.data?.results ?? []}
          groups={groups.data?.results ?? []}
          isSelf={me?.username === editing.username}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            refetch();
          }}
        />
      )}

      {users.loading && <Loading />}
      {users.error && <ErrorBox message={users.error} />}

      {users.data && !editing && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-800/50 dark:text-slate-300">
              <tr>
                <th className="px-3 py-2">{t("User")}</th>
                <th className="px-3 py-2">{t("Email")}</th>
                <th className="px-3 py-2">{t("Roles")}</th>
                <th className="px-3 py-2"></th>
              </tr>
            </thead>
            <tbody>
              {users.data.results.map((u) => (
                <tr
                  key={u.id}
                  onClick={() => setEditing(u)}
                  className="cursor-pointer border-t border-slate-100 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800"
                >
                  <td className="px-3 py-2">
                    <span className="font-medium text-slate-900 dark:text-slate-100">{u.username}</span>
                    {u.full_name && (
                      <span className="text-slate-600 dark:text-slate-300"> · {u.full_name}</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-slate-600 dark:text-slate-300">{u.email || "–"}</td>
                  <td className="px-3 py-2">
                    <RoleBadges user={u} onFilter={setRoleFilter} />
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center justify-end gap-0.5">
                      <EditButton label={t("Details")} onClick={() => setEditing(u)} />
                    </div>
                  </td>
                </tr>
              ))}
              {users.data.results.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-3 py-6 text-center text-slate-600 dark:text-slate-300">
                    {t("No users found.")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      {users.data && !editing && (
        <Pager
          list={{
            page,
            count: users.data?.count ?? 0,
            hasPrev: Boolean(users.data?.previous),
            hasNext: Boolean(users.data?.next),
            setPage,
          }}
        />
      )}
    </div>
  );
}

/** Pools the user lends via the pool's own system group — the ones the
 *  checkboxes edit (pools via other groups aren't toggled here). */
function systemPoolIds(user: ManageUser): number[] {
  return user.managed_pools
    .filter((m) => m.via.some((v) => v.system))
    .map((m) => m.pool);
}

function UserForm({
  user,
  pools,
  groups,
  isSelf,
  onClose,
  onSaved,
}: {
  user: ManageUser;
  pools: ResourcePool[];
  groups: AccessGroup[];
  isSelf: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const { user: me } = useAuth();
  // The toggle edits the Django flags only (not admin via a group); changing
  // it is reserved for admins who hold those flags themselves.
  const canEditAdminFlag = !!me?.admin_via_flag;
  const [isAdmin, setIsAdmin] = useState(user.admin_via_flag);
  const [isActive, setIsActive] = useState(user.is_active);
  const [poolIds, setPoolIds] = useState<number[]>(
    systemPoolIds(user),
  );
  const [groupIds, setGroupIds] = useState<number[]>(
    user.groups.map((g) => g.id),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Pools' system lender groups are edited via the pool checkboxes below.
  // LTI course groups are managed by course launches: only the user's own
  // are listed, read-only.
  const regularGroups = groups.filter(
    (g) => g.system_pool === null && (g.system_course === null || groupIds.includes(g.id)),
  );
  const otherGroupPools = user.managed_pools.filter((m) => !m.via.some((v) => v.system));

  /** Non-system groups that make the user a lender of a pool that also has
   *  a system-group checkbox ticked ("also via group …"). */
  function otherGroupNames(poolId: number): string {
    const grant = user.managed_pools.find((m) => m.pool === poolId);
    if (!grant || !grant.via.some((v) => v.system)) return "";
    return grant.via.filter((v) => !v.system).map((v) => v.group_name).join(", ");
  }

  function togglePool(id: number) {
    setPoolIds((ids) =>
      ids.includes(id) ? ids.filter((p) => p !== id) : [...ids, id],
    );
  }

  function toggleGroup(id: number) {
    setGroupIds((ids) =>
      ids.includes(id) ? ids.filter((g) => g !== id) : [...ids, id],
    );
  }

  function sameSet(a: number[], b: number[]) {
    return a.length === b.length && a.every((x) => b.includes(x));
  }

  const dirty =
    isAdmin !== user.admin_via_flag ||
    isActive !== user.is_active ||
    !sameSet(poolIds, systemPoolIds(user)) ||
    !sameSet(groupIds, user.groups.map((g) => g.id));

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      // Send only the flags that changed: an unchanged admin toggle must not
      // turn a group-only admin into a Django superuser.
      const roleUpdate: { is_admin?: boolean; is_active?: boolean } = {};
      if (isAdmin !== user.admin_via_flag) roleUpdate.is_admin = isAdmin;
      if (isActive !== user.is_active) roleUpdate.is_active = isActive;
      if (Object.keys(roleUpdate).length > 0) {
        await api.updateUserRole(user.id, roleUpdate);
      }
      const originalPools = systemPoolIds(user);
      if (!sameSet(poolIds, originalPools)) {
        await api.setUserPools(user.id, poolIds);
      }
      const originalGroups = user.groups.map((g) => g.id);
      if (!sameSet(groupIds, originalGroups)) {
        await api.setUserGroups(user.id, groupIds);
      }
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("Save failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
    <form
      onSubmit={submit}
      className="mb-5 space-y-4 rounded-xl border border-slate-200 p-4 dark:border-slate-800"
    >
      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
        {user.username} · {t("details")}
        {user.full_name && <span className="text-slate-600 dark:text-slate-300"> ({user.full_name})</span>}
      </h3>

      <div className="space-y-2">
        <label
          className={`flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300 ${
            user.admin_via_oidc || !canEditAdminFlag ? "opacity-50" : ""
          }`}
        >
          <input
            type="checkbox"
            checked={isAdmin}
            disabled={isSelf || user.admin_via_oidc || !canEditAdminFlag}
            onChange={(e) => setIsAdmin(e.target.checked)}
          />
          {t("Admin (full access to all pools and management)")}
        </label>
        {!canEditAdminFlag && !user.admin_via_oidc && (
          <p className="ml-6 text-xs text-slate-600 dark:text-slate-300">
            {t("Only administrators with full system rights can change this. Grant admin rights via the “Administratoren” group instead.")}
          </p>
        )}
        {user.admin_groups.length > 0 && (
          <p className="ml-6 text-xs text-slate-600 dark:text-slate-300">
            {t("Also admin via group {{groups}}", {
              groups: user.admin_groups.join(", "),
            })}
          </p>
        )}
        {user.admin_via_oidc && (
          <p className="ml-6 text-xs text-slate-600 dark:text-slate-300">
            {t("Admin rights come from the identity provider group and can't be changed here.")}
          </p>
        )}
        <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
          <input
            type="checkbox"
            checked={isActive}
            disabled={isSelf}
            onChange={(e) => setIsActive(e.target.checked)}
          />
          {t("Account active (uncheck to block sign-in)")}
        </label>
        {isSelf && (
          <p className="text-xs text-slate-400 dark:text-slate-300">
            {t("You can’t change your own admin status or deactivate yourself.")}
          </p>
        )}
      </div>

      <div>
        <p className="mb-1 text-xs font-medium text-slate-600 dark:text-slate-300">
          {t("Member of access groups ({{count}} selected)", {
            count: groupIds.length,
          })}
        </p>
        <p className="mb-2 text-xs text-slate-400 dark:text-slate-300">
          {t(
            "Membership grants access to the pools assigned to each group. Some users may also match a group automatically via their login claims — information the single sign-on sends at login, such as department or study program.",
          )}
        </p>
        <div className="max-h-40 space-y-1 overflow-y-auto rounded-md border border-slate-200 p-2 dark:border-slate-800">
          {regularGroups.length === 0 && (
            <p className="text-xs text-slate-400 dark:text-slate-300">{t("No access groups defined yet.")}</p>
          )}
          {regularGroups.map((group) => (
            <label
              key={group.id}
              className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300"
            >
              <input
                type="checkbox"
                checked={groupIds.includes(group.id)}
                disabled={group.system_course !== null}
                onChange={() => toggleGroup(group.id)}
              />
              <span className="min-w-0 [overflow-wrap:anywhere]">{group.name}</span>
              {group.system_course !== null && (
                <span className="text-xs text-slate-500 dark:text-slate-400">({t("course group")})</span>
              )}
            </label>
          ))}
        </div>
      </div>

      <details className="rounded-md border border-slate-200 p-3 dark:border-slate-800">
        <summary className="cursor-pointer text-xs font-medium text-slate-600 dark:text-slate-300">
          {t("Lender for {{count}} pools", { count: user.managed_pools.length })}
        </summary>
        <div className="mt-2 space-y-3">
          <p className="text-xs text-slate-400 dark:text-slate-300">
            {t(
              "A user who manages at least one pool is a lender and can run the lending desk for those pools.",
            )}
          </p>
          <div className="max-h-56 space-y-1 overflow-y-auto rounded-md border border-slate-200 p-2 dark:border-slate-800">
            {pools.length === 0 && (
              <p className="text-xs text-slate-400 dark:text-slate-300">{t("No pools available.")}</p>
            )}
            {pools.map((pool) => (
              <label
                key={pool.id}
                className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300"
              >
                <input
                  type="checkbox"
                  checked={poolIds.includes(pool.id)}
                  onChange={() => togglePool(pool.id)}
                />
                {pool.name}
                <span className="text-xs text-slate-400 dark:text-slate-300">({pool.pool_id})</span>
                {otherGroupNames(pool.id) && (
                  <span className="text-xs text-slate-600 dark:text-slate-300">
                    · {t("also via group {{groups}}", { groups: otherGroupNames(pool.id) })}
                  </span>
                )}
              </label>
            ))}
          </div>
          {otherGroupPools.length > 0 && (
            <ul className="space-y-1 text-sm text-slate-700 dark:text-slate-300">
              {otherGroupPools.map((m) => (
                <li key={m.pool}>
                  {m.pool_name}{" "}
                  <span className="text-xs text-slate-600 dark:text-slate-300">
                    (
                    {t("via group {{groups}}", {
                      groups: m.via.filter((v) => !v.system).map((v) => v.group_name).join(", "),
                    })}
                    )
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>

      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}

      <FormActionBar saving={busy} onCancel={onClose} dirty={dirty} />
    </form>
    <section className="mb-5 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
      <h3 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">
        {t("Login data (SSO)")}
      </h3>
      <UserClaims userId={user.id} />
    </section>
    <section className="mb-5 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
      <h3 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">
        {t("Strikes & suspension")}
      </h3>
      <UserStrikes user={user} />
    </section>
    <section className="mb-5 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
      <h3 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">{t("Booking history")}</h3>
      <UserBookingHistory userId={user.id} />
    </section>
    </>
  );
}
