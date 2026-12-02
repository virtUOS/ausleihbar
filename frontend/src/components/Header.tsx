// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { Link, useLocation, useNavigate } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  LampDesk,
  ArrowLeft,
  CalendarCheck,
  Check,
  ChevronDown,
  Handshake,
  Heart,
  QrCode,
  Search,
  Settings,
  ShoppingCart,
  Store,
  X,
} from "lucide-react";
import { useAuth } from "../auth";
import { useCart } from "../cart";
import { useStartDate } from "../startDate";
import { AppearanceControl, LanguageOptions, PreferencesMenu } from "@basicbar/ui";
import { useFetch } from "../useFetch";
import { useOutsideClose } from "../useOutsideClose";
import { api } from "../api";
import type { Branding } from "../types";
import { DateField } from "./DateField";
import { usePersistLanguage } from "./LanguageSwitcher";
import { getLastAdminPath } from "../lastAdminPath";

/** The wordmark "ausleihBAR": the pun carried by case, "BAR" in the accent. */
function Wordmark({ className = "" }: { className?: string }) {
  return (
    <span
      className={`whitespace-nowrap text-lg font-extrabold tracking-tight text-slate-900 dark:text-slate-100 ${className}`}
    >
      ausleih<span className="text-brand-700 dark:text-brand-400">BAR</span>
    </span>
  );
}

/** Closes a popover on outside click. */
/** Visible area switcher for lenders/admins: shows the current area (Shop /
 *  Lending / Admin) and switches in one click each. Hidden for plain
 *  borrowers — their whole app is the shop. */
function AreaSwitcher() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const ref = useOutsideClose(open, () => setOpen(false));
  useEffect(() => setOpen(false), [location.pathname]);

  // App admins also before the first department (setup page).
  const hasDesks = (user?.desk_pool_ids?.length ?? 0) > 0 || (user?.desk_setup_pools?.length ?? 0) > 0;
  if (!user || (!user.is_lender && !user.is_staff && !hasDesks)) return null;

  const areas = [
    {
      to: "/",
      label: t("Lending"),
      icon: Store,
      active:
        !location.pathname.startsWith("/manage") &&
        !location.pathname.startsWith("/admin") &&
        !location.pathname.startsWith("/desks") &&
        !location.pathname.startsWith("/qr"),
    },
    ...(hasDesks
      ? [{ to: "/desks", label: t("Desks"), icon: LampDesk, active: location.pathname.startsWith("/desks") }]
      : []),
    ...(user.is_lender
      ? [{ to: "/manage", label: t("Lending desk"), icon: Handshake, active: location.pathname.startsWith("/manage") }]
      : []),
    ...(user.is_lender || user.is_staff
      ? [{ to: "/qr", label: t("QR codes"), icon: QrCode, active: location.pathname.startsWith("/qr") }]
      : []),
    ...(user.is_staff
      ? [{ to: getLastAdminPath(), label: t("Admin"), icon: Settings, active: location.pathname.startsWith("/admin") }]
      : []),
  ];
  const current = areas.find((a) => a.active) ?? areas[0];

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("Switch area")}
        className="flex h-9 sm:h-10 items-center gap-1.5 rounded-full px-2.5 text-sm font-medium text-slate-600 transition-colors duration-150 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100 sm:px-3"
      >
        <current.icon aria-hidden className="h-4 w-4" />
        <span className="hidden sm:inline">{current.label}</span>
        <ChevronDown aria-hidden className="h-3.5 w-3.5 text-slate-400" />
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 z-30 mt-2 w-44 animate-fade-up overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-lg shadow-slate-900/5 dark:border-slate-700 dark:bg-slate-800"
        >
          {areas.map((area) => (
            <Link
              key={area.to}
              to={area.to}
              role="menuitemradio"
              aria-checked={area.active}
              className="flex items-center gap-2 px-3 py-2.5 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <area.icon aria-hidden className="h-4 w-4 text-slate-400" />
              <span className="flex-1">{area.label}</span>
              {area.active && <Check aria-hidden className="h-4 w-4 text-brand-600" />}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Persistent, mobile-first shop header (concept §4.1). Everything stays
 * visible and one click away: area switcher (for lenders/admins), the cart in
 * a fixed spot beside the account menu (which holds language and appearance);
 * guests get "Sign in" plus a preferences button; search expands on small
 * screens.
 */
export function Header() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const { user, login, logout } = useAuth();
  const persistLanguage = usePersistLanguage();
  const { count } = useCart();
  const { startDate, setStartDate } = useStartDate();
  const branding = useFetch<Branding>(() => api.getBranding(), []);
  const location = useLocation();
  const [accountOpen, setAccountOpen] = useState(false);
  const accountRef = useOutsideClose(accountOpen, () => setAccountOpen(false));
  // The person's name, not the internal account key: LTI accounts have
  // generated usernames like "lti-1-3" that mean nothing to anyone.
  const displayName =
    [user?.first_name, user?.last_name].filter(Boolean).join(" ").trim() || user?.username || "";
  const mobileSearchRef = useRef<HTMLInputElement>(null);
  // The "available from" date filters a product LISTING by availability, so the
  // bar belongs on the catalog listing pages only — not the cart, "my bookings",
  // or the management/admin areas, where it confused testers (#13), and not on
  // the start page or a single product page (#12): the start page has no listing
  // to filter and the product page carries its own booking calendar.
  const path = location.pathname;
  const isShopBrowsing =
    path === "/search" ||
    ["/sections/", "/categories/", "/pools/", "/sets/"].some((prefix) =>
      path.startsWith(prefix),
    );

  function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = query.trim();
    if (trimmed) {
      navigate(`/search?q=${encodeURIComponent(trimmed)}`);
      setSearchOpen(false);
    }
  }

  useEffect(() => {
    setAccountOpen(false);
    setSearchOpen(false);
  }, [location.pathname]);
  useEffect(() => {
    if (searchOpen) mobileSearchRef.current?.focus();
  }, [searchOpen]);

  return (
    <header className="sticky top-0 z-20 border-b border-slate-200 bg-white print:hidden dark:border-slate-800 dark:bg-slate-900">
      {searchOpen && user?.authenticated ? (
        /* Expanded mobile search: takes over the header row, Esc/✕ closes. */
        <form
          onSubmit={onSubmit}
          role="search"
          className="mx-auto flex max-w-3xl items-center gap-2 px-3 py-3 sm:px-4"
        >
          <button
            type="button"
            onClick={() => setSearchOpen(false)}
            aria-label={t("Back to menu")}
            title={t("Back to menu")}
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            <ArrowLeft aria-hidden className="h-5 w-5" />
          </button>
          <div className="relative min-w-0 flex-1">
            <Search
              aria-hidden
              className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
            />
            <input
              ref={mobileSearchRef}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setSearchOpen(false)}
              placeholder={t("Search…")}
              aria-label={t("Search the catalog")}
              className="w-full rounded-full border border-slate-200 bg-slate-50 py-2 pl-9 pr-4 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-300 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:placeholder:text-slate-500 dark:focus:border-slate-600 dark:focus:bg-slate-800"
            />
          </div>
        </form>
      ) : (
        <div className="mx-auto flex max-w-3xl items-center gap-2 px-3 py-3 sm:px-4">
          <Link
            to="/"
            className="flex shrink-0 items-center gap-2.5 rounded-md"
            aria-label={t("Home")}
          >
            {branding.data?.logo && (
              <img
                src={branding.data.logo}
                alt=""
                className="h-8 w-auto max-w-[110px] object-contain sm:max-w-[140px]"
              />
            )}
            {/* With a logo, the wordmark yields on small screens so the
                controls keep room. */}
            <Wordmark className={branding.data?.logo ? "hidden md:inline" : ""} />
          </Link>
          {user?.authenticated ? (
            <form
              onSubmit={onSubmit}
              className="relative hidden min-w-0 flex-1 sm:block"
              role="search"
            >
              <Search
                aria-hidden
                className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
              />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("Search…")}
                aria-label={t("Search the catalog")}
                className="w-full rounded-full border border-slate-200 bg-slate-50 py-2 pl-9 pr-4 text-sm text-slate-900 placeholder:text-slate-400 transition-colors duration-150 focus:border-slate-300 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:placeholder:text-slate-500 dark:focus:border-slate-600 dark:focus:bg-slate-800"
              />
            </form>
          ) : (
            <div className="flex-1" />
          )}
          <div className="ml-auto flex shrink-0 items-center gap-0.5 sm:gap-1">
            {user?.authenticated && (
              <button
                type="button"
                onClick={() => setSearchOpen(true)}
                aria-label={t("Search the catalog")}
                className="flex h-9 w-9 items-center justify-center rounded-full sm:h-10 sm:w-10 text-slate-600 transition-colors duration-150 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100 sm:hidden"
              >
                <Search aria-hidden className="h-5 w-5" />
              </button>
            )}
            {user?.authenticated && <AreaSwitcher />}
            {user?.authenticated && (
              <Link
                to="/favorites"
                aria-label={t("Favorites")}
                title={t("Favorites")}
                className="flex h-9 w-9 items-center justify-center rounded-full sm:h-10 sm:w-10 text-slate-600 transition-colors duration-150 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100"
              >
                <Heart aria-hidden className="h-5 w-5" />
              </Link>
            )}
            {user?.authenticated && (
              <Link
                to="/cart"
                aria-label={
                  count > 0 ? t("Cart ({{count}} items)", { count }) : t("Cart")
                }
                title={t("Cart")}
                className="relative flex h-9 w-9 items-center justify-center rounded-full sm:h-10 sm:w-10 text-slate-600 transition-colors duration-150 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100"
              >
                <ShoppingCart aria-hidden className="h-5 w-5" />
                {count > 0 && (
                  <span
                    key={count}
                    className="absolute right-0 top-0 flex h-[18px] min-w-[18px] animate-pop items-center justify-center rounded-full bg-brand-400 px-1 text-[11px] font-bold tabular-nums text-slate-900"
                  >
                    {count}
                  </span>
                )}
              </Link>
            )}
            {user?.authenticated ? (
              <div className="relative" ref={accountRef}>
                <button
                  type="button"
                  onClick={() => setAccountOpen((open) => !open)}
                  aria-haspopup="menu"
                  aria-expanded={accountOpen}
                  aria-label={t("Account menu")}
                  className="flex items-center rounded-full p-1 transition-colors duration-150 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-400 text-sm font-bold text-slate-900 sm:h-8 sm:w-8">
                    {(displayName[0] ?? "?").toUpperCase()}
                  </span>
                </button>
                {accountOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 z-30 mt-2 w-56 animate-fade-up overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-lg shadow-slate-900/5 dark:border-slate-700 dark:bg-slate-800"
                  >
                    <p className="truncate px-3 py-2 text-xs text-slate-400 dark:text-slate-300">
                      {t("Signed in as")}{" "}
                      <span className="font-medium text-slate-600 dark:text-slate-300">
                        {displayName}
                      </span>
                    </p>
                    <Link
                      to="/bookings"
                      role="menuitem"
                      className="flex items-center gap-2 px-3 py-2.5 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700"
                    >
                      <CalendarCheck aria-hidden className="h-4 w-4 text-slate-500 dark:text-slate-300" />
                      {t("My bookings")}
                    </Link>
                    <Link
                      to="/settings"
                      role="menuitem"
                      className="flex items-center gap-2 px-3 py-2.5 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700"
                    >
                      <Settings aria-hidden className="h-4 w-4 text-slate-500 dark:text-slate-300" />
                      {t("Settings")}
                    </Link>
                    <div role="separator" className="my-1 border-t border-slate-100 dark:border-slate-700" />
                    <LanguageOptions onChange={persistLanguage} />
                    <div role="separator" className="my-1 border-t border-slate-100 dark:border-slate-700" />
                    <AppearanceControl />
                    <div role="separator" className="my-1 border-t border-slate-100 dark:border-slate-700" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={logout}
                      className="block w-full px-3 py-2.5 text-left text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700"
                    >
                      {t("Sign out")}
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <>
                <button
                  type="button"
                  onClick={login}
                  className="ml-1 shrink-0 rounded-full bg-brand-400 px-4 py-2 text-sm font-bold text-slate-900 transition-colors duration-150 hover:bg-brand-500"
                >
                  {t("Sign in")}
                </button>
                <PreferencesMenu onLanguageChange={persistLanguage} />
              </>
            )}
          </div>
        </div>
      )}
      {user?.authenticated && isShopBrowsing && !searchOpen && (
        <div className="border-t border-slate-100 bg-slate-50 dark:border-slate-800 dark:bg-slate-900">
          <div className="mx-auto flex max-w-3xl items-center gap-2 px-4 py-2 text-sm">
            <label htmlFor="start-date" className="shrink-0 whitespace-nowrap text-slate-600 dark:text-slate-300">
              {t("Available from")}
            </label>
            <DateField
              id="start-date"
              ariaLabel={t("Available from")}
              value={startDate ?? ""}
              onChange={(v) => setStartDate(v || null)}
            />
            {startDate && (
              <button
                type="button"
                onClick={() => setStartDate(null)}
                aria-label={`${t("Available from")}: ${t("clear")}`}
                title={t("clear")}
                className="-my-2 flex min-h-[44px] min-w-[44px] shrink-0 sm:my-0 sm:min-h-0 items-center justify-center gap-1 rounded-full px-2 py-1 text-slate-500 transition-colors duration-150 hover:bg-slate-200 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-700 dark:hover:text-slate-100"
              >
                <X aria-hidden className="h-3.5 w-3.5" />
                {/* Phones: the ✕ alone, so the row never overflows (#222). */}
                <span aria-hidden className="hidden sm:inline">
                  {t("clear")}
                </span>
              </button>
            )}
          </div>
        </div>
      )}
    </header>
  );
}
