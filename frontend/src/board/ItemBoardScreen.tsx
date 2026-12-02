// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { pageRanges } from "./paging";
import { formatLongDate, formatTime, formatTimeOrWeekday } from "./time";
import { timelineScale, type TimelineScale } from "./timeline";
import type { BoardItem, ItemBoardData, ItemState } from "./types";

const ROTATE_MS = 15_000;
/** Fixed height of one unit row (incl. its top border); paging divides by it. */
const ITEM_ROW_PX = 96;
/** Height of the hour axis above the rows. */
const AXIS_PX = 40;

const COLUMNS = "grid grid-cols-[20rem_9rem_23rem_1fr] gap-x-6";

/** Literal classes per state (no interpolation, Tailwind keeps them). */
const STATE_CLS: Record<ItemState, string> = {
  free: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-300",
  reserved: "bg-brand-200 text-slate-900",
  late: "bg-amber-400 text-slate-950",
  in_use: "bg-sky-100 text-sky-900 dark:bg-sky-950/60 dark:text-sky-300",
  closed: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  out_of_service: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
};

function stateLabel(item: BoardItem, date: string, t: TFunction, language: string): string {
  switch (item.state) {
    case "free":
      return item.free_until
        ? t("Free until {{time}}", { time: formatTime(new Date(item.free_until), language) })
        : t("Free");
    case "reserved":
      return t("Reserved");
    case "late":
      return t("Late {{minutes}} min", { minutes: item.late_minutes ?? 0 });
    case "in_use":
      return t("Item in use");
    case "closed":
      return item.next_open
        ? t("Closed · opens {{time}}", { time: formatTimeOrWeekday(new Date(item.next_open), date, language) })
        : t("Closed");
    case "out_of_service":
      return t("Out of service");
  }
}

/** The item board layout: every self-service unit of the board's lending
 *  pools with its state and today's bookings. Pure — data and clock come in
 *  as props; fills its parent (kiosk page and admin preview). Without
 *  ``interactive`` it does not rotate pages. No touch interaction. */
export default function ItemBoardScreen({
  data,
  now,
  interactive = true,
  offlineAsOf = null,
}: {
  data: ItemBoardData;
  now: Date;
  interactive?: boolean;
  /** Set while the connection is lost: time of the data shown. */
  offlineAsOf?: Date | null;
}) {
  const { t, i18n } = useTranslation();
  const listRef = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(0);
  const [page, setPage] = useState(0);

  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const measure = () => setAvailable(Math.max(1, el.clientHeight - AXIS_PX));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const pages = useMemo(() => pageRanges(data.items.length, available, ITEM_ROW_PX), [data.items.length, available]);
  const shown = Math.min(page, Math.max(0, pages.length - 1));

  useEffect(() => {
    if (!interactive || pages.length < 2) return;
    const id = window.setInterval(() => setPage((p) => (p + 1) % pages.length), ROTATE_MS);
    return () => window.clearInterval(id);
  }, [interactive, pages.length]);

  const scale = timelineScale(data.hours, data.date, now);
  const [from, to] = pages[shown] ?? [0, 0];
  const rows = data.items.slice(from, to);

  const subtitle = [data.pools.join(" · "), formatLongDate(data.date, i18n.language)].filter(Boolean).join(" · ");

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="flex shrink-0 items-baseline gap-6 border-b border-slate-200 bg-white px-8 py-4 dark:border-slate-800 dark:bg-slate-900">
        <h1 className="text-3xl font-extrabold tracking-tight">{t("What is free?")}</h1>
        <span className="min-w-0 truncate text-xl text-slate-500 dark:text-slate-400">{subtitle}</span>
        <span className="ml-auto text-5xl font-bold tabular-nums">{formatTime(now, i18n.language)}</span>
      </header>

      <div className="flex min-h-0 flex-1 flex-col px-8 py-3">
        <div ref={listRef} className="min-h-0 flex-1 overflow-hidden pr-5">
          {data.items.length === 0 ? (
            <p className="py-6 text-2xl text-slate-500 dark:text-slate-400">{t("There are no self-service items here.")}</p>
          ) : (
            <>
              <div className={`${COLUMNS} items-end`} style={{ height: AXIS_PX }}>
                <span className="col-span-3" />
                <div className="relative h-7 text-base tabular-nums text-slate-500 dark:text-slate-400">
                  {scale.labelled.map((h) => (
                    <span key={h} className="absolute -translate-x-1/2" style={{ left: `${scale.tickPct(h)}%` }}>
                      {h}
                    </span>
                  ))}
                </div>
              </div>
              <ul>
                {rows.map((item, i) => {
                  const index = from + i;
                  // The title opens a product group and every page.
                  const groupStart = i === 0 || data.items[index - 1].title !== item.title;
                  return (
                    <ItemRow
                      key={item.id}
                      item={item}
                      showTitle={groupStart}
                      groupStart={groupStart && i > 0}
                      label={stateLabel(item, data.date, t, i18n.language)}
                      scale={scale}
                      now={now}
                      language={i18n.language}
                    />
                  );
                })}
              </ul>
            </>
          )}
        </div>
      </div>

      <footer className="flex min-h-11 shrink-0 items-center gap-2 border-t border-slate-200 bg-white px-8 py-2 text-base text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
        {pages.length > 1 && (
          <>
            {pages.map((_, i) => (
              <span
                key={i}
                aria-hidden
                className={`size-2.5 rounded-full ${i === shown ? "bg-brand-400" : "bg-slate-300 dark:bg-slate-700"}`}
              />
            ))}
            <span className="ml-2">
              {[
                t("Page {{page}} of {{pages}}", { page: shown + 1, pages: pages.length }),
                ...(interactive ? [t("turns pages automatically")] : []),
              ].join(" · ")}
            </span>
          </>
        )}
        {offlineAsOf && (
          <span role="status" className="ml-auto font-medium text-red-700 dark:text-red-400">
            {t("No connection – as of {{time}}", { time: formatTime(offlineAsOf, i18n.language) })}
          </span>
        )}
      </footer>
    </div>
  );
}

function ItemRow({
  item,
  showTitle,
  groupStart,
  label,
  scale,
  now,
  language,
}: {
  item: BoardItem;
  showTitle: boolean;
  /** A new product group below another one on this page: stronger divider. */
  groupStart: boolean;
  label: string;
  scale: TimelineScale;
  now: Date;
  language: string;
}) {
  const outOfService = item.state === "out_of_service";
  return (
    <li
      className={`${COLUMNS} items-center border-t ${
        groupStart ? "border-slate-300 dark:border-slate-700" : "border-transparent"
      }`}
      style={{ height: ITEM_ROW_PX }}
    >
      <div className="truncate text-2xl font-semibold">{showTitle ? item.title : ""}</div>
      <div className="truncate text-lg tabular-nums text-slate-500 dark:text-slate-400">{item.inventory_number}</div>
      <div>
        <span className={`inline-block max-w-full truncate rounded-full px-4 py-1.5 text-xl font-bold ${STATE_CLS[item.state]}`}>
          {label}
        </span>
      </div>
      <div
        className={`relative h-[68px] overflow-hidden rounded-lg bg-slate-100 dark:bg-slate-800 ${outOfService ? "opacity-50" : ""}`}
      >
        {/* Elapsed part of the day (clamped: none before, all after the span). */}
        <div
          aria-hidden
          className="absolute inset-y-0 left-0 bg-slate-200/80 dark:bg-slate-900/70"
          style={{ width: `${scale.pct(now)}%` }}
        />
        {scale.ticks.slice(1, -1).map((h) => (
          <div
            key={h}
            aria-hidden
            className="absolute inset-y-0 w-px bg-slate-200 dark:bg-slate-700"
            style={{ left: `${scale.tickPct(h)}%` }}
          />
        ))}
        {item.slots.map((slot) => {
          const start = new Date(slot.start);
          const end = new Date(slot.end);
          const left = scale.pct(start);
          const width = scale.pct(end) - left;
          if (width <= 0) return null;
          const past = slot.past || end.getTime() <= now.getTime();
          return (
            <div
              key={slot.start}
              className={`absolute inset-y-1 flex flex-col justify-center overflow-hidden rounded-md border border-white/60 bg-brand-400 px-2 leading-tight text-slate-900 dark:border-slate-900/60 ${
                past ? "opacity-40" : ""
              }`}
              style={{ left: `${left}%`, width: `${width}%` }}
            >
              {/* Two lines: one hour is only ~115 px wide on a 09–17 day. */}
              <span className="truncate text-base font-semibold">{slot.code}</span>
              <span className="truncate text-sm tabular-nums opacity-75">
                {`${formatTime(start, language)}–${formatTime(end, language)}`}
              </span>
            </div>
          );
        })}
        {scale.nowPct != null && (
          <div aria-hidden className="absolute inset-y-0 w-0.5 bg-red-600" style={{ left: `${scale.nowPct}%` }} />
        )}
      </div>
    </li>
  );
}
