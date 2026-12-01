// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { X } from "lucide-react";
import { useToast } from "../../components/Toast";
import { formatTime } from "../../dates";
import { desksApi } from "../api";
import { notifyReservationsChanged } from "../checkIn";
import type { MyStatus } from "../types";
import { btn, btnIcon, btnPrimary, compactChip, compactIcon } from "./reservationActions";
import { inputCls } from "./formStyles";

/** Longest status text (as the backend checks it). */
export const STATUS_MAX_LEN = 30;

/** The next local midnight after `now` (ms): the latest end of a status. */
export function nextMidnight(now: number): number {
  // Browser timezone; the server checks against its own (Europe/Berlin).
  // Campus users are assumed to be in that zone.
  const d = new Date(now);
  d.setHours(24, 0, 0, 0);
  return d.getTime();
}

/** "until 13:30", or "until end of day" when the status runs to midnight. */
export function statusUntilLabel(until: string, t: TFunction): string {
  const d = new Date(until);
  if (d.getHours() === 0 && d.getMinutes() === 0) return t("until end of day");
  return t("until {{time}}", { time: formatTime(until) });
}

type Duration = 15 | 30 | 60 | "time" | "end";

/** "HH:MM" of a local time, for the time input. */
function hhmm(ms: number): string {
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** The end of the status for the chosen duration at `now`, or null when the
 *  chosen time is not later today. */
function untilFor(duration: Duration, time: string, now: number): number | null {
  const midnight = nextMidnight(now);
  if (duration === "end") return midnight;
  if (duration === "time") {
    const m = /^(\d{2}):(\d{2})$/.exec(time);
    if (!m) return null;
    const d = new Date(now);
    d.setHours(Number(m[1]), Number(m[2]), 0, 0);
    return d.getTime() > now ? d.getTime() : null;
  }
  return Math.min(now + duration * 60_000, midnight);
}

/** The menu to set the own status: pick a department preset or an own text,
 *  or type one (optionally saved to the own list), then how long it holds
 *  ("until end of day" by default). Shown inline in the status box. */
export function StatusMenu({
  status,
  onDone,
  onOwnChanged,
  compact = false,
}: {
  status: MyStatus;
  /** Called when the menu closes: with the new status after a change,
   *  without one on cancel. */
  onDone: (next?: MyStatus) => void;
  /** Called after an own text was removed, with the saved own list. */
  onOwnChanged?: (own: string[]) => void;
  /** Smaller controls (the status box next to the desk menu). */
  compact?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const toast = useToast();
  const id = useId();
  const [text, setText] = useState(status.current?.text ?? "");
  const [own, setOwn] = useState(status.own);
  const [remember, setRemember] = useState(false);
  const [duration, setDuration] = useState<Duration>("end");
  const [time, setTime] = useState(() => hhmm(Math.min(Date.now() + 60 * 60_000, nextMidnight(Date.now()) - 60_000)));
  const [busy, setBusy] = useState(false);
  // Re-render on Save so a "bis …" time that passed meanwhile shows its error.
  const [, recheck] = useState(0);

  const presets = [...new Set(status.presets)];
  const owns = [...new Set(own)].filter((o) => !presets.includes(o));
  const trimmed = text.trim();
  const known = presets.includes(trimmed) || own.includes(trimmed);
  const timeInvalid = duration === "time" && untilFor("time", time, Date.now()) === null;
  const chip = `${btn} ${compact ? compactChip : ""}`;
  const pressed = "!border-brand-500 !bg-brand-100 dark:!bg-brand-900/50";
  const textSize = compact ? "text-xs" : "text-sm";
  const field = `${inputCls} ${compact ? "!min-h-7 !px-2 !text-xs" : ""}`;

  const durations: { value: Duration; label: string }[] = [
    { value: 15, label: t("{{value}} min", { value: 15 }) },
    { value: 30, label: t("{{value}} min", { value: 30 }) },
    { value: 60, label: t("{{value}} h", { value: (1).toLocaleString(i18n.language) }) },
    { value: "time", label: t("until …") },
    { value: "end", label: t("until end of day") },
  ];

  const removeOwn = async (o: string) => {
    setBusy(true);
    try {
      const res = await desksApi.setOwnStatuses(own.filter((x) => x !== o));
      setOwn(res.own);
      onOwnChanged?.(res.own);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    const now = Date.now();
    const until = untilFor(duration, time, now);
    if (!trimmed) return;
    if (until === null) {
      recheck((n) => n + 1);
      return;
    }
    setBusy(true);
    try {
      const next = await desksApi.setStatus({
        text: trimmed,
        until: new Date(until).toISOString(),
        ...(remember && !known ? { remember: true } : {}),
      });
      toast.success(t("Status set."));
      onDone(next);
      notifyReservationsChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      className={`${compact ? "space-y-2 px-2 pb-2 pt-1" : "space-y-3 px-3 pb-3 pt-1"} ${textSize} text-slate-900 dark:text-slate-100`}
    >
      {(presets.length > 0 || owns.length > 0) && (
        <fieldset>
          <legend className="sr-only">{t("Choose a status")}</legend>
          <div className={`flex flex-wrap ${compact ? "gap-1" : "gap-1.5"}`}>
            {presets.map((p) => (
              <button key={`p:${p}`} type="button" aria-pressed={trimmed === p} onClick={() => setText(p)} className={`${chip} ${trimmed === p ? pressed : ""}`}>
                {p}
              </button>
            ))}
            {owns.map((o) => (
              <span key={`o:${o}`} className="inline-flex items-center gap-0.5">
                <button type="button" aria-pressed={trimmed === o} onClick={() => setText(o)} className={`${chip} ${trimmed === o ? pressed : ""}`}>
                  {o}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void removeOwn(o)}
                  aria-label={t("Remove own status {{text}}", { text: o })}
                  title={t("Remove")}
                  className={compact ? `${btnIcon} ${compactIcon}` : btnIcon}
                >
                  <X aria-hidden className={compact ? "h-3 w-3" : "h-4 w-4"} />
                </button>
              </span>
            ))}
          </div>
        </fieldset>
      )}
      <div>
        <div className="mb-1 flex items-baseline justify-between gap-2">
          <label htmlFor={`${id}-text`} className="font-semibold text-slate-700 dark:text-slate-200">
            {t("Own text")}
          </label>
          <span aria-hidden className="tabular-nums text-slate-500 dark:text-slate-400">
            {text.length}/{STATUS_MAX_LEN}
          </span>
        </div>
        <input
          id={`${id}-text`}
          type="text"
          value={text}
          maxLength={STATUS_MAX_LEN}
          onChange={(e) => setText(e.target.value.replace(/[\r\n]+/g, " "))}
          className={field}
        />
        {trimmed && !known && (
          <label className={`mt-1 flex items-center gap-2 ${compact ? "" : "min-h-[44px]"}`}>
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
              className={compact ? "h-4 w-4" : "h-5 w-5"}
            />
            {t("Save as own status")}
          </label>
        )}
      </div>
      <fieldset>
        <legend className="mb-1 font-semibold text-slate-700 dark:text-slate-200">{t("Until when?")}</legend>
        <div className={`flex flex-wrap items-center ${compact ? "gap-1" : "gap-1.5"}`}>
          {durations.map((d) => (
            <button
              key={d.value}
              type="button"
              aria-pressed={duration === d.value}
              onClick={() => setDuration(d.value)}
              className={`${chip} ${duration === d.value ? pressed : ""}`}
            >
              {d.label}
            </button>
          ))}
          {duration === "time" && (
            <input
              type="time"
              aria-label={t("End time")}
              aria-invalid={timeInvalid}
              value={time}
              min={hhmm(Date.now())}
              onChange={(e) => setTime(e.target.value)}
              className={`${field} !w-auto`}
            />
          )}
        </div>
        {timeInvalid && (
          <p role="alert" className="mt-1 text-red-700 dark:text-red-300">
            {t("Pick a time later today.")}
          </p>
        )}
      </fieldset>
      <div className={`flex flex-wrap justify-end ${compact ? "gap-1" : "gap-1.5"}`}>
        <button type="button" onClick={() => onDone()} className={chip}>
          {t("Cancel")}
        </button>
        <button type="submit" disabled={busy || !trimmed || timeInvalid} className={`${btnPrimary} ${compact ? compactChip : ""}`}>
          {t("Save")}
        </button>
      </div>
    </form>
  );
}
