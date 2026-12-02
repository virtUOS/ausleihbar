// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { Clock, GraduationCap, Mail, MapPin, Phone } from "lucide-react";
import { RichText } from "@basicbar/ui";
import { api } from "../api";
import { useAuth } from "../auth";
import { useFetch } from "../useFetch";
import { useStartDate } from "../startDate";
import { poolHoursCompact } from "../pools";
import { poolAccent } from "../poolAccent";
import { RICH_TEXT_COMPACT } from "../richText";
import { Breadcrumbs, type Crumb } from "../components/Breadcrumbs";
import { Empty, ErrorBox, Loading } from "../components/Status";
import { LendingTypeSections } from "../components/LendingTypeSections";
import { ProductCard } from "../components/ProductCard";
import { SortToggle, sortAlpha, type SortMode } from "../components/SortToggle";
import type { PoolCard, PoolDetail, PoolProductGroup, ProductBrief } from "../types";

/** A resource pool: where & when to pick things up (concept §1.5) plus its
 *  bookable stock — reached from the start page, the cart and bookings. */
export function PoolPage() {
  const { t } = useTranslation();
  const ltiCourse = useAuth().user?.lti_course ?? null;
  const { id } = useParams();
  const { startDate } = useStartDate();
  const [sort, setSort] = useState<SortMode>("manual");
  const [query, setQuery] = useState("");
  const poolFetch = useFetch<PoolDetail>(() => api.getPool(id!), [id]);
  const products = useFetch<PoolProductGroup[]>(
    () => api.getPoolProductsGrouped(id!),
    [id],
  );
  // Position-ordered, eligibility-filtered shop list (#6) — reused here to
  // drive the previous/next pool switcher (#15); no wrap-around at the ends.
  const shopPools = useFetch<PoolCard[]>(() => api.getShopPools(), []);

  const pool = poolFetch.data ?? null;
  // Admin-only personal pools stay out of the switcher, unless the admin is
  // on one of them (then it switches among those).
  const pool0 = poolFetch.data ?? null;
  const onAdminOnly = Boolean(pool0 && shopPools.data?.find((p) => p.id === pool0.id)?.admin_only);
  const poolList = (shopPools.data ?? []).filter((p) => Boolean(p.admin_only) === onAdminOnly);
  const poolIndex = pool ? poolList.findIndex((p) => p.id === pool.id) : -1;
  const prevPool = poolIndex > 0 ? poolList[poolIndex - 1] : undefined;
  const nextPool =
    poolIndex >= 0 && poolIndex < poolList.length - 1 ? poolList[poolIndex + 1] : undefined;
  const groups = products.data ?? [];
  // Flattened for the availability fetch and for search-across-groups (#14);
  // deduplicated, since a product in several top-level categories (#78)
  // appears in each of their groups.
  const items = useMemo(() => {
    const seen = new Map<number, ProductBrief>();
    for (const group of groups) {
      for (const product of group.products) seen.set(product.id, product);
    }
    return [...seen.values()];
  }, [groups]);

  const productIds = useMemo(() => items.map((p) => p.id), [items]);
  const availabilityFetch = useFetch(
    () =>
      startDate && productIds.length
        ? api.getBulkAvailability(startDate, productIds)
        : Promise.resolve(null),
    [startDate, productIds.join(",")],
  );
  const availabilityMap = availabilityFetch.data?.availability ?? {};

  if (poolFetch.loading || products.loading) return <Loading />;
  if (poolFetch.error) return <ErrorBox message={poolFetch.error} />;
  if (!pool) return <Empty label={t("Pool not found.")} />;

  // The pool's curated accent colour (#16), applied throughout this page —
  // header panel, pickup-info card border/icons, category heading dots.
  const accent = poolAccent(pool.accent_color);

  // "Available here" is the only place that lists every product in the pool,
  // so let shoppers filter (issue #27) and re-sort it; the full list is loaded
  // up front, so both happen client-side. Search/sort match across the
  // flattened set (grouped by top-level category, #14/#20/#78); a group keeps
  // only its matching products and disappears once empty.
  const needle = query.trim().toLowerCase();
  const matchedIds = needle
    ? new Set(
        items
          .filter((p) => p.title.toLowerCase().includes(needle))
          .map((p) => p.id),
      )
    : null;
  const displayGroups = groups
    .map((group) => {
      const inGroup = matchedIds
        ? group.products.filter((p) => matchedIds.has(p.id))
        : group.products;
      return {
        ...group,
        products: sort === "alpha" ? sortAlpha(inGroup, (p) => p.title) : inGroup,
      };
    })
    .filter((group) => group.products.length > 0);
  // Distinct products shown: a product in two categories counts once.
  const displayCount = new Set(
    displayGroups.flatMap((g) => g.products.map((p) => p.id)),
  ).size;
  const childCrumbs: Crumb[] = [{ label: pool.name, to: `/pools/${pool.id}` }];
  // Consecutive days with the same hours are summarised (e.g. "Mo–Fr 9–17");
  // closed days are omitted (issue #17).
  const hours = poolHoursCompact(pool.opening_hours, pool.closed_weekdays);
  const showHours = hours.length > 0;
  const hasContact = Boolean(pool.address || pool.phone || pool.email);

  return (
    <div>
      <Breadcrumbs items={[{ label: pool.name }]} />
      {/* Header band: the pool's accent colour (#16) as a clear panel, with
          a left strip mirroring the cart's group header (BookingGroups). */}
      <div className={`mb-4 flex items-center gap-4 overflow-hidden rounded-2xl border ${accent.border} ${accent.tint}`}>
        <div aria-hidden className={`w-1.5 self-stretch ${accent.bar}`} />
        <div className="flex min-w-0 flex-1 items-center gap-4 p-3">
          <div className="flex h-20 w-20 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-slate-100 text-3xl dark:bg-slate-800">
            {pool.image ? (
              <img src={pool.image} alt="" className="h-full w-full object-cover" />
            ) : (
              <span aria-hidden>📍</span>
            )}
          </div>
          <div className="min-w-0">
            <h1 className="flex items-center gap-2 text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
              <span aria-hidden className={`h-2.5 w-2.5 shrink-0 rounded-full ${accent.dot}`} />
              {pool.name}
            </h1>
            {pool.room && <p className="text-sm text-slate-600 dark:text-slate-300">{pool.room}</p>}
          </div>
        </div>
      </div>

      {poolList.length > 1 && (
        <nav aria-label={t("Pool navigation")} className="mb-4 flex items-center justify-between gap-2 text-sm">
          {prevPool ? (
            <Link
              to={`/pools/${prevPool.id}`}
              aria-label={t("Previous pool: {{name}}", { name: prevPool.name })}
              className="flex min-w-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <span aria-hidden>‹</span>
              <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${poolAccent(prevPool.accent_color).dot}`} />
              <span className="truncate">{prevPool.name}</span>
            </Link>
          ) : (
            <span />
          )}
          {nextPool ? (
            <Link
              to={`/pools/${nextPool.id}`}
              aria-label={t("Next pool: {{name}}", { name: nextPool.name })}
              className="flex min-w-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <span className="truncate">{nextPool.name}</span>
              <span aria-hidden className={`h-2 w-2 shrink-0 rounded-full ${poolAccent(nextPool.accent_color).dot}`} />
              <span aria-hidden>›</span>
            </Link>
          ) : (
            <span />
          )}
        </nav>
      )}

      {ltiCourse && ltiCourse.pool_ids.includes(pool.id) && (
        // Instructors opened from a linked course land here directly; the
        // course page (link more pools, switch links on) stays one click away.
        <p className="mb-4 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">
          <GraduationCap aria-hidden className="h-4 w-4 shrink-0 text-brand-600 dark:text-brand-300" />
          <span>{t("Opened from the course {{title}}", { title: ltiCourse.title })}</span>
          <a href={ltiCourse.url} className="font-medium text-brand-700 underline-offset-2 hover:underline dark:text-brand-300">
            {t("Edit course link")}
          </a>
        </p>
      )}

      {pool.description && (
        <RichText
          html={pool.description}
          className={`${RICH_TEXT_COMPACT} mb-4 text-sm text-slate-600 dark:text-slate-300`}
        />
      )}

      {/* Pickup info: opening hours + how to find and reach the pool; left
          out entirely when the pool has none of them (no empty box). */}
      {(showHours || hasContact) && (
      <div className={`mb-6 grid gap-4 rounded-2xl border ${accent.border} bg-slate-50 p-4 dark:bg-slate-800/50 sm:grid-cols-2`}>
        {showHours && (
          <div>
            <h2 className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <Clock aria-hidden className={`h-4 w-4 ${accent.text}`} />
              {t("Service times")}
            </h2>
            <dl className="space-y-0.5 text-sm">
              {hours.map((d) => (
                <div key={d.label} className="flex justify-between gap-4">
                  <dt className="text-slate-600 dark:text-slate-300">{d.label}</dt>
                  <dd className="font-medium text-slate-800 dark:text-slate-200">
                    {d.ranges.join(", ")}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        {hasContact && (
        <div className="space-y-3 text-sm">
          {pool.address && (
            <div>
              <h2 className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
                <MapPin aria-hidden className={`h-4 w-4 ${accent.text}`} />
                {t("Address")}
              </h2>
              <p className="whitespace-pre-line text-slate-700 dark:text-slate-200">{pool.address}</p>
              {pool.directions && (
                <RichText
                  html={pool.directions}
                  className={`${RICH_TEXT_COMPACT} mt-1 text-sm text-slate-600 dark:text-slate-300`}
                />
              )}
            </div>
          )}
          {(pool.phone || pool.email) && (
            <div className="space-y-1">
              {pool.phone && (
                <p className="flex items-center gap-1.5 text-slate-700 dark:text-slate-200">
                  <Phone aria-hidden className="h-4 w-4 text-slate-400 dark:text-slate-300" />
                  <a href={`tel:${pool.phone}`} className="hover:underline">{pool.phone}</a>
                </p>
              )}
              {pool.email && (
                <p className="flex items-center gap-1.5 text-slate-700 dark:text-slate-200">
                  <Mail aria-hidden className="h-4 w-4 text-slate-400 dark:text-slate-300" />
                  <a href={`mailto:${pool.email}`} className="hover:underline">{pool.email}</a>
                </p>
              )}
            </div>
          )}
        </div>
        )}
      </div>
      )}

      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{t("Available here")}</h2>
        {items.length > 1 && (
          <div className="flex items-center gap-2">
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("Search…")}
              aria-label={t("Search products in this pool")}
              className="min-w-0 flex-1 rounded-full border border-slate-300 bg-slate-50 px-4 py-1.5 text-sm placeholder:text-slate-400 focus:border-slate-400 focus:outline-none dark:border-slate-600 dark:bg-slate-800/50 dark:text-slate-200 dark:placeholder:text-slate-500 dark:focus:border-slate-500 sm:w-52 sm:flex-none"
            />
            <div className="shrink-0">
              <SortToggle value={sort} onChange={setSort} />
            </div>
          </div>
        )}
      </div>
      {items.length === 0 ? (
        <Empty label={t("No products in this pool.")} />
      ) : displayCount === 0 ? (
        <Empty label={t("No products found.")} />
      ) : (
        <div className="space-y-5">
          {displayGroups.map((group) => (
            <div key={group.category ? group.category.id : "other"}>
              <h3 className="mb-2 flex items-center text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                <span aria-hidden className={`mr-1.5 inline-block h-2 w-2 rounded-full ${accent.dot}`} />
                {group.category ? group.category.name : t("Other")}
              </h3>
              <LendingTypeSections
                products={group.products}
                renderProducts={(list) => (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {list.map((product) => (
                      <ProductCard
                        key={product.id}
                        product={product}
                        availability={startDate ? availabilityMap[String(product.id)] : undefined}
                        crumbs={childCrumbs}
                      />
                    ))}
                  </div>
                )}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
