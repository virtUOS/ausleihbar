// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useTranslation } from "react-i18next";
import { dayStart, formatTime } from "./format";
import type { BoardRow } from "./paging";

/** Fixed row heights (px) — the paging arithmetic relies on them. */
export const HEAD_ROW_PX = 40;
export const PERSON_ROW_PX = 48;
export const LETTER_ROW_PX = 34;

/** One page of the people table (Name | Place | Status). */
export default function PeopleTable({
  rows,
  highlight,
  date,
}: {
  rows: BoardRow[];
  highlight: string | null;
  /** Board day (YYYY-MM-DD): a status lasting past it shows no end time. */
  date: string;
}) {
  const { t, i18n } = useTranslation();
  const dayEnd = dayStart(date).getTime() + 24 * 3600 * 1000;
  const time = (iso: string) => formatTime(new Date(iso), i18n.language);
  return (
    <table className="w-full table-fixed border-collapse text-left">
      <colgroup>
        <col className="w-[42%]" />
        <col className="w-[24%]" />
        <col />
      </colgroup>
      <thead>
        <tr style={{ height: HEAD_ROW_PX }} className="border-b border-slate-200 dark:border-slate-800">
          {[t("Name"), t("Place"), t("Status")].map((label) => (
            <th
              key={label}
              scope="col"
              className="px-3 text-sm font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) =>
          row.kind === "letter" ? (
            <tr key={`letter-${row.letter}`} style={{ height: LETTER_ROW_PX }}>
              <th
                colSpan={3}
                scope="rowgroup"
                className="px-3 pt-2 align-bottom text-base font-extrabold text-brand-700 dark:text-brand-400"
              >
                {row.letter}
              </th>
            </tr>
          ) : (
            <tr
              key={`person-${row.index}`}
              style={{ height: PERSON_ROW_PX }}
              className={`border-b border-slate-200 dark:border-slate-800 ${
                row.person.letter === highlight ? "bg-brand-100 dark:bg-brand-900/30" : ""
              }`}
            >
              <td className="truncate px-3 text-xl font-semibold">{row.person.name}</td>
              <td className="truncate px-3 text-lg tabular-nums">
                {row.person.place}
                {row.person.from && (
                  <span className="ml-2 text-base text-slate-500 dark:text-slate-400">
                    {t("from {{time}}", { time: time(row.person.from) })}
                  </span>
                )}
              </td>
              <td className="truncate px-3 text-lg text-brand-700 dark:text-brand-400">
                {row.person.status}
                {row.person.status && row.person.status_until && new Date(row.person.status_until).getTime() < dayEnd && (
                  <> · {t("until {{time}}", { time: time(row.person.status_until) })}</>
                )}
              </td>
            </tr>
          ),
        )}
      </tbody>
    </table>
  );
}
