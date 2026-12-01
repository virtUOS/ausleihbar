// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useCallback, useEffect, useId, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CircleCheck, LogOut, MapPinCheck, MessageCircle, Trash2, X } from "lucide-react";
import { useToast } from "../../components/Toast";
import { useFetch } from "../../useFetch";
import { formatTime } from "../../dates";
import { desksApi } from "../api";
import { currentState, notifyReservationsChanged, useMinuteNow, useOnReservationsChanged } from "../checkIn";
import type { MyStatus, Reservation } from "../types";
import { activeLateUntil, btnIcon, compactIcon, LateControls, useReservationActions, type ActionDone } from "./reservationActions";
import { StatusMenu, statusUntilLabel } from "./StatusMenu";

export interface CheckInState {
  now: number;
  /** Own reservations to check in now or checked in and running, by start. */
  current: Reservation[];
  /** After a row's action: switch it at once, then reload. */
  changed: (id: number, done: ActionDone) => void;
  /** The own personal status and whether one may be set (null while
   *  loading); an expired current status is already dropped. */
  status: MyStatus | null;
  /** Reload the status, or show `next` (an API answer) at once (the
   *  change event that follows reloads it anyway). */
  reloadStatus: (next?: MyStatus) => void;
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
  // The own personal status, reloaded with the list.
  const [statusReload, setStatusReload] = useState(0);
  const { data: statusData } = useFetch(() => desksApi.myStatus(), [pathname, slot, reload, statusReload]);
  const [status, setStatus] = useState(statusData);
  useEffect(() => {
    if (statusData) setStatus(statusData);
  }, [statusData]);
  const reloadStatus = useCallback((next?: MyStatus) => {
    if (next) setStatus(next);
    else setStatusReload((n) => n + 1);
  }, []);
  // Hide an expired status at once (the server drops it on the next load).
  const shownStatus =
    status?.current && new Date(status.current.until).getTime() <= now ? { ...status, current: null } : (status ?? null);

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
  return { now, current, changed, status: shownStatus, reloadStatus };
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
  const { now, current, changed, status } = state;
  if (current.length === 0 && !status?.may_set) return null;
  // One box per colour, its state named once: the places to check in now,
  // then those checked in.
  const due = current.filter((r) => !r.checked_in_at);
  const checkedIn = current.filter((r) => r.checked_in_at);
  const sz = sizes(compact);
  return (
    <section aria-label={t("Current bookings")} className={`${compact ? "space-y-1" : "space-y-2"} print:hidden ${className}`}>
      {due.length > 0 && (
        <StatusBox
          compact={compact}
          title={t("Check in now")}
          icon={<MapPinCheck className={sz.badgeIcon} />}
          box="border-brand-400 bg-brand-50 dark:border-brand-500/60 dark:bg-brand-900/30"
          badge="bg-brand-500 text-slate-900"
          divide="divide-brand-300 dark:divide-brand-500/40"
        >
          {due.map((r) => (
            <BannerRow key={r.id} r={r} now={now} compact={compact} onChanged={changed} />
          ))}
        </StatusBox>
      )}
      {checkedIn.length > 0 && (
        <StatusBox
          compact={compact}
          title={t("Checked in")}
          icon={<CircleCheck className={sz.badgeIcon} />}
          box="border-emerald-300 bg-emerald-50 dark:border-emerald-700/60 dark:bg-emerald-900/20"
          badge="bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-900"
          divide="divide-emerald-200 dark:divide-emerald-700/40"
        >
          {checkedIn.map((r) => (
            <CheckedInRow key={r.id} r={r} now={now} compact={compact} onChanged={changed} />
          ))}
        </StatusBox>
      )}
      {status?.may_set && <PersonalStatusBox state={state} status={status} compact={compact} />}
    </section>
  );
}

/** The own personal status ("Status: In der Mensa · bis 13:30") with a
 *  clear button, or a "Set status" button; both open the menu inline. */
function PersonalStatusBox({ state, status, compact }: { state: CheckInState; status: MyStatus; compact: boolean }) {
  const { t } = useTranslation();
  const toast = useToast();
  const sz = sizes(compact);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const cur = status.current;
  const menuId = useId();

  const clear = async () => {
    setBusy(true);
    try {
      await desksApi.clearStatus();
      toast.success(t("Status cleared."));
      state.reloadStatus({ ...status, current: null });
      notifyReservationsChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className={`overflow-hidden border ${compact ? "rounded-lg" : "rounded-xl"} border-slate-300 bg-slate-50 dark:border-slate-600 dark:bg-slate-800/60`}
    >
      <div className={`relative flex items-center ${sz.row} transition-colors duration-150 hover:bg-slate-100 dark:hover:bg-slate-800`}>
        <span
          aria-hidden
          className={`mr-1 inline-flex shrink-0 items-center justify-center rounded-full ${sz.badge} bg-slate-600 text-white dark:bg-slate-400 dark:text-slate-900`}
        >
          <MessageCircle className={sz.badgeIcon} />
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={menuId}
          onClick={() => setOpen((o) => !o)}
          className={`${stretched} min-w-0 flex-1 truncate text-left text-slate-900 dark:text-slate-100 ${sz.text} ${
            compact ? "" : "min-h-[44px]"
          }`}
        >
          {cur ? (
            <>
              <span className="font-semibold">{t("Status: {{status}}", { status: cur.shown_text })}</span>
              <span className="text-slate-600 dark:text-slate-300"> · {statusUntilLabel(cur.until, t)}</span>
            </>
          ) : (
            <span className="font-semibold">{t("Set status")}</span>
          )}
        </button>
        {cur && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void clear()}
            aria-label={t("Clear status")}
            title={t("Clear status")}
            className={`${sz.action} relative z-10 shrink-0 bg-white dark:bg-slate-900`}
          >
            <X aria-hidden className={sz.actionIcon} />
          </button>
        )}
      </div>
      {open && (
        <div id={menuId} className="border-t border-slate-200 dark:border-slate-700">
          <StatusMenu
            status={status}
            compact={compact}
            onOwnChanged={(own) => state.reloadStatus({ ...status, own })}
            onDone={(next) => {
              setOpen(false);
              if (next) state.reloadStatus(next);
            }}
          />
        </div>
      )}
    </div>
  );
}

/** One coloured box: the state with its icon once, then a line per place. */
function StatusBox({
  compact,
  title,
  icon,
  box,
  badge,
  divide,
  children,
}: {
  compact: boolean;
  title: string;
  icon: ReactNode;
  box: string;
  badge: string;
  divide: string;
  children: ReactNode;
}) {
  const sz = sizes(compact);
  return (
    <div className={`overflow-hidden border ${compact ? "rounded-lg" : "rounded-xl"} ${box}`}>
      <p className={`flex items-center font-semibold text-slate-900 dark:text-slate-100 ${sz.head}`}>
        <span aria-hidden className={`inline-flex shrink-0 items-center justify-center rounded-full ${sz.badge} ${badge}`}>
          {icon}
        </span>
        {title}
      </p>
      <ul className={`divide-y ${divide}`}>{children}</ul>
    </div>
  );
}

/** Class sets of a strip row in its normal or compact size. */
function sizes(compact: boolean) {
  return compact
    ? {
        head: "gap-2 px-2 pt-1.5 text-xs",
        row: "gap-1 py-0.5 pl-2 pr-1",
        badge: "h-5 w-5",
        badgeIcon: "h-3 w-3",
        text: "text-xs",
        action: `${btnIcon} ${compactIcon}`,
        actionIcon: "h-3.5 w-3.5",
      }
    : {
        head: "gap-2 px-3 pt-2 text-sm",
        row: "gap-1.5 py-1 pl-3 pr-1.5",
        badge: "h-7 w-7",
        badgeIcon: "h-4 w-4",
        text: "text-sm",
        action: btnIcon,
        actionIcon: "h-5 w-5",
      };
}

/** Stretches a row's main action over the whole row (the other buttons
 *  sit above it with `relative z-10`). */
const stretched = "before:absolute before:inset-0 before:content-['']";

/** Place and time of a row (the state is the box's title). */
function placeTime(r: Reservation) {
  return `${r.place.name} · ${formatTime(r.start)}–${formatTime(r.end)}`;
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
  const { t } = useTranslation();
  const sz = sizes(compact);
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));
  // Checked in early (up to 15 min before the start): leaving now cancels
  // the whole booking, so offer delete instead of check-out.
  const started = new Date(r.start).getTime() <= now;
  return (
    <li
      className={`relative flex items-center ${sz.row} ${
        started ? "transition-colors duration-150 hover:bg-emerald-100 dark:hover:bg-emerald-900/40" : ""
      }`}
    >
      <p className={`min-w-0 flex-1 text-slate-900 dark:text-slate-100 ${sz.text}`}>{placeTime(r)}</p>
      {started ? (
        <button
          type="button"
          disabled={actions.busy}
          onClick={actions.checkOut}
          aria-label={t("Check out of {{name}}", { name: r.place.name })}
          title={t("Check out")}
          className={`${sz.action} ${stretched} shrink-0 bg-white dark:bg-slate-900`}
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
    </li>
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
  const { t } = useTranslation();
  const sz = sizes(compact);
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));
  const lateUntil = activeLateUntil(r, now);
  return (
    <li
      className={`relative flex flex-wrap items-center transition-colors duration-150 hover:bg-brand-100 dark:hover:bg-brand-900/50 ${sz.row}`}
    >
      <p className={`min-w-0 flex-1 text-slate-900 dark:text-slate-100 ${sz.text}`}>
        {placeTime(r)}
        {lateUntil && (
          <span className="text-slate-600 dark:text-slate-300">
            {" "}
            · {t("Late until {{time}}", { time: formatTime(lateUntil) })}
          </span>
        )}
      </p>
      <div className={`flex flex-wrap items-center ${compact ? "gap-1" : "gap-1.5"} ${actions.late.open ? "basis-full justify-end" : ""}`}>
        <button
          type="button"
          disabled={actions.busy}
          onClick={actions.checkIn}
          aria-label={t("Check in at {{name}}", { name: r.place.name })}
          title={t("Check in")}
          className={`${sz.action} ${stretched} !border-brand-500 !bg-brand-500 text-slate-900 hover:!bg-brand-400`}
        >
          <MapPinCheck aria-hidden className={sz.actionIcon} />
        </button>
        <span className="relative z-10 flex flex-wrap items-center gap-1">
          <LateControls actions={actions} compact={compact} />
        </span>
        <button
          type="button"
          disabled={actions.busy}
          aria-label={t("Delete")}
          title={t("Delete")}
          onClick={actions.remove}
          className={`${sz.action} relative z-10 bg-white dark:bg-slate-900`}
        >
          <Trash2 aria-hidden className={sz.actionIcon} />
        </button>
      </div>
    </li>
  );
}
