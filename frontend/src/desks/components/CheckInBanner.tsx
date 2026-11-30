// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CircleCheck, LogOut, MapPinCheck, Trash2 } from "lucide-react";
import { useFetch } from "../../useFetch";
import { formatTime } from "../../dates";
import { desksApi } from "../api";
import { canCheckIn, useMinuteNow } from "../checkIn";
import type { Reservation } from "../types";
import { activeLateUntil, btn, btnIcon, LateControls, useReservationActions, type ActionDone } from "./reservationActions";

/** The own current reservations as a strip above every desk page (except
 *  "Meine Buchungen", whose cards carry the same actions): those that can be
 *  checked in right now (the strip itself checks in; "I'll be late" and
 *  delete sit next to it) and, after check-in until their end, a
 *  "checked in" row with a check-out button (#281). Reloads on navigation,
 *  every 5 minutes and when the tab becomes visible. */
export function CheckInBanner() {
  const { t } = useTranslation();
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

  if (pathname.startsWith("/desks/mine")) return null;
  const current = (rows ?? [])
    .filter((r) => r.status === "active" && (canCheckIn(r, now) || isCheckedInNow(r, now)))
    .sort((a, b) => new Date(a.start).getTime() - new Date(b.start).getTime());
  if (current.length === 0) return null;

  // After an action the list reloads; a checked-in booking switches to its
  // "checked in" row at once, a deleted or checked-out one drops out.
  const changed = (id: number, done: ActionDone) => {
    if (done === "deleted") setRows((cur) => cur?.filter((r) => r.id !== id) ?? cur);
    if (done === "checked_in") {
      const at = new Date().toISOString();
      setRows((cur) => cur?.map((r) => (r.id === id ? { ...r, checked_in_at: r.checked_in_at ?? at } : r)) ?? cur);
    }
    setReload((n) => n + 1);
  };

  return (
    <section aria-label={t("Current bookings")} className="mb-4 space-y-2 print:hidden">
      {current.map((r) =>
        r.checked_in_at ? (
          <CheckedInRow key={r.id} r={r} now={now} onChanged={changed} />
        ) : (
          <BannerRow key={r.id} r={r} now={now} onChanged={changed} />
        ),
      )}
    </section>
  );
}

/** Checked in and not yet over. */
function isCheckedInNow(r: Reservation, now: number): boolean {
  return !!r.checked_in_at && now < new Date(r.end).getTime();
}

function CheckedInRow({
  r,
  now,
  onChanged,
}: {
  r: Reservation;
  now: number;
  onChanged: (id: number, done: ActionDone) => void;
}) {
  const { t } = useTranslation();
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-emerald-300 bg-emerald-50 p-1.5 dark:border-emerald-700/60 dark:bg-emerald-900/20">
      <div className="flex min-h-[44px] min-w-0 grow basis-56 items-center gap-3 px-1.5">
        <span
          aria-hidden
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-900"
        >
          <CircleCheck className="h-5 w-5" />
        </span>
        <p className="min-w-0 text-sm text-slate-900 dark:text-slate-100">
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
          className={`${btn} inline-flex items-center gap-2 bg-white dark:bg-slate-900`}
        >
          <LogOut aria-hidden className="h-4 w-4" />
          {t("Check out")}
        </button>
      ) : (
        <button
          type="button"
          disabled={actions.busy}
          aria-label={t("Delete")}
          title={t("Delete")}
          onClick={actions.remove}
          className={`${btnIcon} bg-white dark:bg-slate-900`}
        >
          <Trash2 aria-hidden className="h-5 w-5" />
        </button>
      )}
    </div>
  );
}

function BannerRow({
  r,
  now,
  onChanged,
}: {
  r: Reservation;
  now: number;
  onChanged: (id: number, done: ActionDone) => void;
}) {
  const { t } = useTranslation();
  const actions = useReservationActions(r, now, (done) => onChanged(r.id, done));
  const lateUntil = activeLateUntil(r, now);

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-brand-400 bg-brand-50 p-1.5 dark:border-brand-500/60 dark:bg-brand-900/30">
      <button
        type="button"
        disabled={actions.busy}
        onClick={actions.checkIn}
        aria-label={t("Check in at {{name}}", { name: r.place.name })}
        title={t("Check in")}
        className="flex min-h-[44px] min-w-0 grow basis-56 items-center gap-3 rounded-lg px-1.5 text-left transition-colors duration-150 hover:bg-brand-100 disabled:opacity-50 dark:hover:bg-brand-900/50"
      >
        <span
          aria-hidden
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-brand-500 text-slate-900"
        >
          <MapPinCheck className="h-5 w-5" />
        </span>
        <span className="min-w-0 text-sm text-slate-900 dark:text-slate-100">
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
      <div className={`flex flex-wrap items-center gap-1.5 ${actions.late.open ? "basis-full justify-end" : ""}`}>
        <LateControls actions={actions} />
        <button
          type="button"
          disabled={actions.busy}
          aria-label={t("Delete")}
          title={t("Delete")}
          onClick={actions.remove}
          className={`${btnIcon} bg-white dark:bg-slate-900`}
        >
          <Trash2 aria-hidden className="h-5 w-5" />
        </button>
      </div>
    </div>
  );
}
