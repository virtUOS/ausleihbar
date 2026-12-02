// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

/** The board always shows Europe/Berlin time, whatever the device's zone.
 *  Every time computation of the kiosk goes through this module. */
export const BOARD_TZ = "Europe/Berlin";

const partsFormat = new Intl.DateTimeFormat("en-GB", {
  timeZone: BOARD_TZ,
  hourCycle: "h23",
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "numeric",
  minute: "numeric",
  second: "numeric",
});

interface Wall {
  y: number;
  m: number;
  d: number;
  hour: number;
  minute: number;
  second: number;
}

/** Berlin wall-clock fields of an instant. */
function wall(date: Date): Wall {
  const get: Record<string, number> = {};
  for (const p of partsFormat.formatToParts(date)) {
    if (p.type !== "literal") get[p.type] = Number(p.value);
  }
  return { y: get.year, m: get.month, d: get.day, hour: get.hour, minute: get.minute, second: get.second };
}

const dayNumber = (y: number, m: number, d: number) => Date.UTC(y, m - 1, d) / 86_400_000;

/** "HH:MM" Berlin time in the given language. */
export function formatTime(date: Date, language: string): string {
  return date.toLocaleTimeString(language, { hour: "2-digit", minute: "2-digit", timeZone: BOARD_TZ });
}

/** Long weekday + day + month of a "YYYY-MM-DD" day. */
export function formatLongDate(day: string, language: string): string {
  const [y, m, d] = day.split("-").map(Number);
  // Noon UTC is the same calendar day in Berlin.
  return new Date(Date.UTC(y, m - 1, d, 12)).toLocaleDateString(language, {
    weekday: "long",
    day: "numeric",
    month: "long",
    timeZone: BOARD_TZ,
  });
}

/** Minutes of ``date`` since Berlin midnight of the "YYYY-MM-DD" ``day``
 *  (negative before it, ≥ 1440 after it; fractional with seconds). */
export function minutesSinceDayStart(date: Date, day: string): number {
  const [y, m, d] = day.split("-").map(Number);
  const w = wall(date);
  const days = dayNumber(w.y, w.m, w.d) - dayNumber(y, m, d);
  return days * 1440 + w.hour * 60 + w.minute + w.second / 60;
}

/** Berlin hour and minute of an instant. */
export function hourMinute(date: Date): { hour: number; minute: number } {
  const w = wall(date);
  return { hour: w.hour, minute: w.minute };
}

/** Whether ``date`` falls on the Berlin day "YYYY-MM-DD" ``day``. */
export function isOnDay(date: Date, day: string): boolean {
  const minutes = minutesSinceDayStart(date, day);
  return minutes >= 0 && minutes < 1440;
}

/** "HH:MM" on ``day``, else short weekday + "HH:MM" (e.g. "Mi. 08:00"). */
export function formatTimeOrWeekday(date: Date, day: string, language: string): string {
  if (isOnDay(date, day)) return formatTime(date, language);
  const weekday = date.toLocaleDateString(language, { weekday: "short", timeZone: BOARD_TZ });
  return `${weekday} ${formatTime(date, language)}`;
}
