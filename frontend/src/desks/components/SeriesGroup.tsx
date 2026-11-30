// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronRight, LogOut, MapPinCheck, Pencil, Repeat, Trash2 } from "lucide-react";
import { formatDate, formatDayWithWeekday } from "../../dates";
import { useConfirm } from "../../components/ConfirmDialog";
import { useToast } from "../../components/Toast";
import { desksApi } from "../api";
import type { Reservation, Series } from "../types";
import { pad2, weekdayName } from "../weekdays";
import { ReservationCard } from "./ReservationCard";
import { currentState, useMinuteNow } from "../checkIn";
import { btnPrimary, useReservationActions } from "./reservationActions";

const btnIcon =
  "inline-flex h-11 w-11 items-center justify-center rounded-full border border-slate-300 text-slate-700 transition-colors duration-150 hover:bg-slate-100 disabled:opacity-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800";

interface Props {
  series: Series;
  /** The series' upcoming own reservations, ordered by start. */
  occurrences: Reservation[];
  /** Reservation ids just booked (highlighted). */
  justBooked: Set<number>;
  expanded: boolean;
  onToggle: () => void;
  onChanged: () => void;
}

/** A recurring booking as a group: summary row with manage/delete actions,
 *  the upcoming dates as cards when expanded. */
export function SeriesGroup({ series: sr, occurrences, justBooked, expanded, onToggle, onChanged }: Props) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const listId = `series-${sr.id}-dates`;
  const next = occurrences[0];
  // Today's date to check in now or checked in and running (#281): marked
  // on the summary row, with check-in/out there while collapsed.
  const now = useMinuteNow();
  const current = occurrences.find((r) => currentState(r, now) !== null);
  const currentIs = current ? currentState(current, now) : null;

  async function remove() {
    const ok = await confirm({
      title: t("Delete series?"),
      message: t("Delete the series at {{place}}? Upcoming dates are deleted. Past dates stay.", {
        place: sr.place.name,
      }),
      confirmLabel: t("Delete"),
      cancelLabel: t("Keep"),
      danger: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await desksApi.cancelSeries(sr.id);
      toast.success(t("Series deleted."));
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  }

  const toggleLabel = expanded ? t("Hide dates") : t("Show dates");
  const Chevron = expanded ? ChevronDown : ChevronRight;

  return (
    <li
      className={`rounded-xl border bg-white dark:bg-slate-900 ${
        currentIs === "checked_in"
          ? "border-emerald-300 dark:border-emerald-700/60"
          : currentIs === "due"
            ? "border-brand-400 dark:border-brand-500/60"
            : "border-slate-200 dark:border-slate-800"
      }`}
    >
      <div className="flex items-center gap-2 px-3 py-1">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={expanded}
          aria-controls={expanded ? listId : undefined}
          title={toggleLabel}
          className="flex min-h-[44px] min-w-0 flex-1 items-center gap-2 rounded-lg py-2 text-left"
        >
          <Chevron aria-hidden className="h-4 w-4 shrink-0 text-slate-600 dark:text-slate-300" />
          <Repeat aria-hidden className="h-4 w-4 shrink-0 text-brand-600 dark:text-brand-400" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium text-slate-900 dark:text-slate-100">
              {sr.place.name} · {sr.weekdays.map((d) => weekdayName(d)).join(", ")} {pad2(sr.start_hour)}–
              {pad2(sr.end_hour)}
            </span>
            <span className="block truncate text-xs text-slate-600 dark:text-slate-300">
              {t("until {{date}}", { date: formatDate(sr.valid_until) })}
              {next && ` · ${t("Next: {{date}}", { date: formatDayWithWeekday(next.day) })}`}
            </span>
            {current && (
              <span
                className={`mt-1 inline-flex whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                  currentIs === "checked_in"
                    ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300"
                    : "bg-brand-100 text-brand-900 dark:bg-brand-900/40 dark:text-brand-200"
                }`}
              >
                {currentIs === "checked_in" ? t("Checked in") : t("Check in now")}
              </span>
            )}
          </span>
        </button>
        {current && !expanded && <SeriesNowAction key={current.id} r={current} now={now} onChanged={onChanged} />}
        <Link to={`/desks/series/${sr.id}`} aria-label={t("Manage series")} title={t("Manage series")} className={btnIcon}>
          <Pencil aria-hidden className="h-4 w-4" />
        </Link>
        <button
          type="button"
          disabled={busy}
          onClick={remove}
          aria-label={t("Delete series")}
          title={t("Delete series")}
          className={btnIcon}
        >
          <Trash2 aria-hidden className="h-4 w-4" />
        </button>
      </div>
      {expanded && (
        <ul id={listId} className="space-y-2 border-t border-slate-200 p-3 dark:border-slate-800">
          {occurrences.map((r) => (
            <ReservationCard key={r.id} reservation={r} onChanged={onChanged} justBooked={justBooked.has(r.id)} showDay inSeries />
          ))}
        </ul>
      )}
    </li>
  );
}

/** Check in or out of the series' current date from the collapsed row. */
function SeriesNowAction({ r, now, onChanged }: { r: Reservation; now: number; onChanged: () => void }) {
  const { t } = useTranslation();
  const actions = useReservationActions(r, now, onChanged);
  if (!r.checked_in_at) {
    return (
      <button
        type="button"
        disabled={actions.busy}
        onClick={actions.checkIn}
        aria-label={t("Check in at {{name}}", { name: r.place.name })}
        title={t("Check in")}
        className={`${btnPrimary} inline-flex h-11 w-11 shrink-0 items-center justify-center !px-0`}
      >
        <MapPinCheck aria-hidden className="h-5 w-5" />
      </button>
    );
  }
  // Checked in early, before the start: no check-out (it would cancel).
  if (new Date(r.start).getTime() > now) return null;
  return (
    <button
      type="button"
      disabled={actions.busy}
      onClick={actions.checkOut}
      aria-label={t("Check out of {{name}}", { name: r.place.name })}
      title={t("Check out")}
      className={btnIcon}
    >
      <LogOut aria-hidden className="h-4 w-4" />
    </button>
  );
}
