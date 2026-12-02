// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import LetterBar from "./LetterBar";
import PeopleTable, { HEAD_ROW_PX, LETTER_ROW_PX, PERSON_ROW_PX } from "./PeopleTable";
import RoomTimeline from "./RoomTimeline";
import { formatLongDate, formatTime } from "./format";
import { pageOfLetter, paginate } from "./paging";
import type { BoardData } from "./types";

const ROTATE_MS = 15_000;
const RESUME_MS = 30_000;

/** The staff board layout: who is here today (paged table with an A–Z bar)
 *  and today's meeting rooms. Pure — data and clock come in as props; fills
 *  its parent (the kiosk page and the admin preview). Without
 *  ``interactive`` it neither rotates pages nor reacts to letter taps. */
export default function BoardScreen({
  data,
  now,
  interactive = true,
  offlineAsOf = null,
}: {
  data: BoardData;
  now: Date;
  interactive?: boolean;
  /** Set while the connection is lost: time of the data shown. */
  offlineAsOf?: Date | null;
}) {
  const { t, i18n } = useTranslation();
  const listRef = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(0);
  const [page, setPage] = useState(0);
  const [highlight, setHighlight] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const resumeTimer = useRef<number | undefined>(undefined);

  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const measure = () => setAvailable(Math.max(1, el.clientHeight - HEAD_ROW_PX));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const pages = useMemo(
    () => paginate(data.people, available, PERSON_ROW_PX, LETTER_ROW_PX),
    [data.people, available],
  );
  const shown = Math.min(page, Math.max(0, pages.length - 1));
  const present = useMemo(() => new Set(data.people.map((p) => p.letter)), [data.people]);

  useEffect(() => {
    if (!interactive || paused || pages.length < 2) return;
    const id = window.setInterval(() => setPage((p) => (p + 1) % pages.length), ROTATE_MS);
    return () => window.clearInterval(id);
  }, [interactive, paused, pages.length]);

  useEffect(() => () => window.clearTimeout(resumeTimer.current), []);

  const armResume = () => {
    window.clearTimeout(resumeTimer.current);
    resumeTimer.current = window.setTimeout(() => {
      setPaused(false);
      setHighlight(null);
    }, RESUME_MS);
  };

  const pick = (letter: string) => {
    const target = pageOfLetter(pages, letter);
    if (target < 0) return;
    setPage(target);
    setHighlight(letter);
    setPaused(true);
    armResume();
  };

  const subtitle = [data.pools.join(" · "), formatLongDate(data.date, i18n.language)]
    .filter(Boolean)
    .join(" · ");

  return (
    <div
      className="flex h-full w-full flex-col overflow-hidden bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100"
      onPointerDown={interactive && paused ? armResume : undefined}
    >
      <header className="flex shrink-0 items-baseline gap-6 border-b border-slate-200 bg-white px-8 py-4 dark:border-slate-800 dark:bg-slate-900">
        <h1 className="text-3xl font-extrabold tracking-tight">{t("Who is here today?")}</h1>
        <span className="min-w-0 truncate text-xl text-slate-500 dark:text-slate-400">{subtitle}</span>
        <span className="ml-auto text-5xl font-bold tabular-nums">{formatTime(now, i18n.language)}</span>
      </header>

      <div className="flex min-h-0 flex-1">
        <LetterBar present={present} active={highlight} interactive={interactive} onPick={pick} />
        <div className="flex w-1/2 shrink-0 flex-col px-5 py-3">
          <div ref={listRef} className="min-h-0 flex-1 overflow-hidden">
            {data.people.length === 0 ? (
              <p className="px-3 py-6 text-xl text-slate-500 dark:text-slate-400">
                {t("Nobody is signed up today.")}
              </p>
            ) : (
              <PeopleTable rows={pages[shown] ?? []} highlight={highlight} date={data.date} />
            )}
          </div>
        </div>
        <RoomTimeline rooms={data.rooms} hours={data.hours} date={data.date} now={now} />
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
                ...(interactive ? [t("turns pages automatically"), t("tap a letter to jump")] : []),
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
