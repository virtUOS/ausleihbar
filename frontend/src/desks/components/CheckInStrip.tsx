// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useCallback, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CircleCheck, LogOut, MapPinCheck, Trash2 } from "lucide-react";
import { useFetch } from "../../useFetch";
import { formatTime } from "../../dates";
import { desksApi } from "../api";
import { currentState, useMinuteNow, useOnReservationsChanged } from "../checkIn";
import type { Reservation } from "../types";
import { activeLateUntil, btnIcon, compactIcon, LateControls, useReservationActions, type ActionDone } from "./reservationActions";

export interface CheckInState {
  now: number;
  /** Own reservations to check in now or checked in and running, by start. */
  current: Reservation[];
  /** After a row's action: switch it at once, then reload. */
  changed: (id: number, done: ActionDone) => void;
}

/** The own current reservations for the check-in strip (#281). Reloads on
 *  navigation, every 5 minutes, when the tab becomes visible and whenever a
 *  desk view reports a changed reservation. */
export function useCheckInState(): CheckInState {
  const { pathname } = useLocation();
  const now = useMinuteNow();
  const [reload, setReload] = useState(0);
  // `now` changes every minute; reload the list every fifth minute only.
  const slot = Math.floor(now / 300_000);
  const { data } = useFetch(() => desksApi.myReservations(), [pathname, slot, reload]);
  // Keep the last list while reloading, so the strip doesn't flicker.
  const [rows, setRows] = useState(data);
  useEffect(() => {
    if (data) setRows(data);
  }, [data]);
  const bump = useCallback(() => setReload((n) => n + 1), []);
  useOnReservationsChanged(bump);

  const current = (rows ?? [])
    .filter((r) => currentState(r, now) !== null)
    .sort((a, b) => new Date(a.start).getTime() - new Date(b.start).getTime());

  // A checked-in booking switches to its "checked in" row at once, a deleted
  // or checked-out one drops out; the reload follows via the change event.
  const changed = (id: number, done: ActionDone) => {
    if (done === "deleted") setRows((cur) => cur?.filter((r) => r.id !== id) ?? cur);
    if (done === "checked_in") {
      const at = new Date().toISOString();
      setRows((cur) => cur?.map((r) => (r.id === id ? { ...r, checked_in_at: r.checked_in_at ?? at } : r)) ?? cur);
    }
  };
  return { now, current, changed };
}

/** The own current reservations as a strip: those that can be checked in
 *  right now (the strip itself checks in; "I'll be late" and delete sit
 *  next to it) and, after check-in until their end, a "checked in" row with
 *  a check-out button. The layout shows it next to the menu on wide
 *  screens and below it on phones. */
export function CheckInStrip({
  state,
  compact = false,
  className = "",
}: {
  state: CheckInState;
  /** Smaller text and controls, for the box next to the menu (several
   *  places may be checked in at once). */
  compact?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  const { now, current, changed } = state;
  if (current.length === 0) return null;
  // One box per colour: the places to check in now, then those checked in.
  const due = current.filter((r) => !r.checked_in_at);
  const checkedIn = current.filter((r) => r.checked_in_at);
  const box = `overflow-hidden border ${compact ? "rounded-lg" : "rounded-xl"}`;
  return (
    <section aria-label={t("Current bookings")} className={`${compact ? "space-y-1" : "space-y-2"} print:hidden ${className}`}>
      {due.length > 0 && (
        <div
          className={`${box} divide-y divide-brand-300 border-brand-400 bg-brand-50 dark:divide-brand-500/40 dark:border-brand-500/60 dark:bg-brand-900/30`}
        >
          {due.map((r) => (
            <BannerRow key={r.id} r={r} now={now} compact={compact} onChanged={changed} />
          ))}
        </div>
      )}
      {checkedIn.length > 0 && (
        <div
          className={`${box} divide-y divide-emerald-200 border-emerald-300 bg-emerald-50 dark:divide-emerald-700/40 dark:border-emerald-700/60 dark:bg-emerald-900/20`}
        >
          {checkedIn.map((r) => (
            <CheckedInRow key={r.id} r={r} now={now} compact={compact} onChanged={changed} />
          ))}
        </div>
      )}
    </section>
  );
}

/** Class sets of a strip row in its normal or compact size. */
function sizes(compact: boolean) {
  return compact
    ? {
        row: "gap-1.5 p-1",
        body: "min-h-8 gap-2 px-1",
        badge: "h-6 w-6",
        badgeIcon: "h-3.5 w-3.5",
        text: "text-xs",
        action: `${btnIcon} ${compactIcon}`,
        actionIcon: "h-4 w-4",
      }
    : {
        row: "gap-2 p-1.5",
        body: "min-h-[44px] gap-3 px-1.5",
        badge: "h-9 w-9",
        badgeIcon: "h-5 w-5",
        text: "text-sm",
        action: btnIcon,
        actionIcon: "h-5 w-5",
      };
}

function CheckedInRow({
  r,
  now,
  compact,
  onChanged,
}: {
  r: Reservation;
  now: number;
  compact: boolean;
  onChanged: (id: number, done: ActionDone) => void;
}) {
  const sz = sizes(compact);
  const { t } = useTranslation();
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));

  return (
    <div className={`flex items-center ${sz.row}`}>
      <div className={`flex min-w-0 flex-1 items-center ${sz.body}`}>
        <span
          aria-hidden
          className={`inline-flex shrink-0 items-center justify-center rounded-full bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-900 ${sz.badge}`}
        >
          <CircleCheck className={sz.badgeIcon} />
        </span>
        <p className={`min-w-0 text-slate-900 dark:text-slate-100 ${sz.text}`}>
          <span className="font-semibold">{t("Checked in")}:</span> {r.place.name} · {formatTime(r.start)}–
          {formatTime(r.end)}
        </p>
      </div>
      {/* Checked in early (up to 15 min before the start): leaving now
          cancels the whole booking, so offer delete instead of check-out. */}
      {new Date(r.start).getTime() <= now ? (
        <button
          type="button"
          disabled={actions.busy}
          onClick={actions.checkOut}
          aria-label={t("Check out of {{name}}", { name: r.place.name })}
          title={t("Check out")}
          className={`${sz.action} shrink-0 bg-white dark:bg-slate-900`}
        >
          <LogOut aria-hidden className={sz.actionIcon} />
        </button>
      ) : (
        <button
          type="button"
          disabled={actions.busy}
          aria-label={t("Delete")}
          title={t("Delete")}
          onClick={actions.remove}
          className={`${sz.action} shrink-0 bg-white dark:bg-slate-900`}
        >
          <Trash2 aria-hidden className={sz.actionIcon} />
        </button>
      )}
    </div>
  );
}

function BannerRow({
  r,
  now,
  compact,
  onChanged,
}: {
  r: Reservation;
  now: number;
  compact: boolean;
  onChanged: (id: number, done: ActionDone) => void;
}) {
  const sz = sizes(compact);
  const { t } = useTranslation();
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));
  const lateUntil = activeLateUntil(r, now);

  return (
    <div className={`flex flex-wrap items-center ${sz.row}`}>
      <button
        type="button"
        disabled={actions.busy}
        onClick={actions.checkIn}
        aria-label={t("Check in at {{name}}", { name: r.place.name })}
        title={t("Check in")}
        className={`flex min-w-0 grow ${compact ? "basis-40" : "basis-56"} items-center rounded-lg text-left transition-colors duration-150 hover:bg-brand-100 disabled:opacity-50 dark:hover:bg-brand-900/50 ${sz.body}`}
      >
        <span
          aria-hidden
          className={`inline-flex shrink-0 items-center justify-center rounded-full bg-brand-500 text-slate-900 ${sz.badge}`}
        >
          <MapPinCheck className={sz.badgeIcon} />
        </span>
        <span className={`min-w-0 text-slate-900 dark:text-slate-100 ${sz.text}`}>
          <span className="font-semibold">{t("Check in now")}:</span> {r.place.name} · {formatTime(r.start)}–
          {formatTime(r.end)}
          {lateUntil && (
            <span className="text-slate-600 dark:text-slate-300">
              {" "}
              · {t("Late until {{time}}", { time: formatTime(lateUntil) })}
            </span>
          )}
        </span>
      </button>
      <div className={`flex flex-wrap items-center ${compact ? "gap-1" : "gap-1.5"} ${actions.late.open ? "basis-full justify-end" : ""}`}>
        <LateControls actions={actions} compact={compact} />
        <button
          type="button"
          disabled={actions.busy}
          aria-label={t("Delete")}
          title={t("Delete")}
          onClick={actions.remove}
          className={`${sz.action} bg-white dark:bg-slate-900`}
        >
          <Trash2 aria-hidden className={sz.actionIcon} />
        </button>
      </div>
    </div>
  );
}
