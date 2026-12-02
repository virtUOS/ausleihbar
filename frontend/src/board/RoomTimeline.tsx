// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useTranslation } from "react-i18next";
import { dayStart } from "./format";
import type { BoardRoom } from "./types";

const HOUR_MS = 3_600_000;

/** "10–12", or "10:30–12" when a bound is not on the full hour. */
function spanLabel(start: Date, end: Date): string {
  const label = (d: Date) =>
    d.getMinutes() === 0 ? String(d.getHours()) : `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
  return `${label(start)}–${label(end)}`;
}

/** Today's meeting rooms as tall bars over the ``hours`` span with a now-line. */
export default function RoomTimeline({
  rooms,
  hours,
  date,
  now,
}: {
  rooms: BoardRoom[];
  hours: [number, number];
  date: string;
  now: Date;
}) {
  const { t } = useTranslation();
  const [first, last] = hours[1] > hours[0] ? hours : [8, 18];
  const origin = dayStart(date).getTime() + first * HOUR_MS;
  const span = (last - first) * HOUR_MS;
  const pct = (ms: number) => Math.min(100, Math.max(0, ((ms - origin) / span) * 100));
  const nowMs = now.getTime();
  const nowPct = nowMs > origin && nowMs < origin + span ? pct(nowMs) : null;
  const step = last - first > 10 ? 2 : 1;
  const ticks: number[] = [];
  for (let h = first; h <= last; h += 1) ticks.push(h);

  return (
    <section className="flex min-h-0 flex-1 flex-col gap-3 border-l border-slate-200 bg-white px-6 py-4 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="text-sm font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
        {t("Meeting rooms today")}
      </h2>
      {rooms.length === 0 ? (
        <p className="text-lg text-slate-500 dark:text-slate-400">{t("No meeting rooms.")}</p>
      ) : (
        <>
          <div className="grid grid-cols-[10rem_1fr] gap-4">
            <span />
            <div className="relative h-5 text-sm tabular-nums text-slate-500 dark:text-slate-400">
              {ticks
                .filter((h) => (h - first) % step === 0)
                .map((h) => (
                  <span
                    key={h}
                    className="absolute -translate-x-1/2"
                    style={{ left: `${((h - first) / (last - first)) * 100}%` }}
                  >
                    {h}
                  </span>
                ))}
            </div>
          </div>
          <ul className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
            {rooms.map((room) => (
              <li key={room.id} className="grid max-h-28 min-h-12 flex-1 grid-cols-[10rem_1fr] items-center gap-4">
                <div className="min-w-0">
                  <div className="truncate text-xl font-semibold">{room.name}</div>
                  {room.capacity != null && (
                    <div className="text-sm text-slate-500 dark:text-slate-400">
                      {t("{{count}} seats", { count: room.capacity })}
                    </div>
                  )}
                </div>
                <div className="relative h-full rounded-lg bg-slate-100 dark:bg-slate-800">
                  {ticks.slice(1, -1).map((h) => (
                    <div
                      key={h}
                      aria-hidden
                      className="absolute inset-y-0 w-px bg-slate-200 dark:bg-slate-700"
                      style={{ left: `${((h - first) / (last - first)) * 100}%` }}
                    />
                  ))}
                  {room.slots.map((slot) => {
                    const start = new Date(slot.start);
                    const end = new Date(slot.end);
                    const left = pct(start.getTime());
                    const width = pct(end.getTime()) - left;
                    if (width <= 0) return null;
                    const past = end.getTime() <= nowMs;
                    return (
                      <div
                        key={slot.start}
                        className={`absolute inset-y-0 overflow-hidden rounded-lg border border-white/60 bg-brand-400 px-2 py-1 leading-tight text-slate-900 dark:border-slate-900/60 ${
                          past ? "opacity-40" : ""
                        }`}
                        style={{ left: `${left}%`, width: `${width}%` }}
                      >
                        <div className="truncate text-base font-semibold">{slot.text}</div>
                        <div className="truncate text-sm tabular-nums opacity-75">{spanLabel(start, end)}</div>
                      </div>
                    );
                  })}
                  {nowPct != null && (
                    <div
                      aria-hidden
                      className="absolute -inset-y-1 w-0.5 bg-red-600"
                      style={{ left: `${nowPct}%` }}
                    />
                  )}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
