// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { hourMinute, minutesSinceDayStart } from "./time";

/** Geometry of a board day timeline over the ``hours`` span (Berlin time),
 *  shared by the staff board's meeting rooms and the item board. */
export interface TimelineScale {
  first: number;
  last: number;
  /** Full hours from ``first`` to ``last`` (both included). */
  ticks: number[];
  /** Hours that carry a label (every hour, every 2nd on long days). */
  labelled: number[];
  /** Left offset in % of a full hour tick. */
  tickPct: (hour: number) => number;
  /** Left offset in % of an instant, clamped to 0–100. */
  pct: (date: Date) => number;
  /** Position of ``now`` in %, or null outside the span. */
  nowPct: number | null;
}

/** Scale for ``hours`` ([first, end), [8, 18] when empty) on ``date`` at ``now``. */
export function timelineScale(hours: [number, number], date: string, now: Date): TimelineScale {
  const [first, last] = hours[1] > hours[0] ? hours : [8, 18];
  const origin = first * 60;
  const span = (last - first) * 60;
  const pctOfMinutes = (min: number) => Math.min(100, Math.max(0, ((min - origin) / span) * 100));
  const nowMin = minutesSinceDayStart(now, date);
  const step = last - first > 10 ? 2 : 1;
  const ticks: number[] = [];
  for (let h = first; h <= last; h += 1) ticks.push(h);
  return {
    first,
    last,
    ticks,
    labelled: ticks.filter((h) => (h - first) % step === 0),
    tickPct: (hour) => ((hour - first) / (last - first)) * 100,
    pct: (d) => pctOfMinutes(minutesSinceDayStart(d, date)),
    nowPct: nowMin > origin && nowMin < origin + span ? pctOfMinutes(nowMin) : null,
  };
}

/** "10–12", or "10:30–12" when a bound is not on the full hour. */
export function spanLabel(start: Date, end: Date): string {
  const label = (d: Date) => {
    const { hour, minute } = hourMinute(d);
    return minute === 0 ? String(hour) : `${hour}:${String(minute).padStart(2, "0")}`;
  };
  return `${label(start)}–${label(end)}`;
}
