// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import type { BoardPerson } from "./types";

export type BoardRow =
  | { kind: "letter"; letter: string }
  | { kind: "person"; person: BoardPerson; index: number };

/** Splits the people into pages of letter-header and person rows that fit
 *  ``available`` pixels. Every page starts with the header of its first
 *  person's letter (repeated when a group continues), so a header is never
 *  the last row of a page. ``available`` ≤ 0 (not measured yet) → one page. */
export function paginate(
  people: BoardPerson[],
  available: number,
  personHeight: number,
  letterHeight: number,
): BoardRow[][] {
  const limit = available > 0 ? available : Number.POSITIVE_INFINITY;
  const pages: BoardRow[][] = [];
  let page: BoardRow[] = [];
  let used = 0;
  let letter: string | null = null;
  people.forEach((person, index) => {
    const header = person.letter !== letter || page.length === 0;
    const need = personHeight + (header ? letterHeight : 0);
    if (page.length > 0 && used + need > limit) {
      pages.push(page);
      page = [];
      used = 0;
    }
    if (page.length === 0 || person.letter !== letter) {
      page.push({ kind: "letter", letter: person.letter });
      used += letterHeight;
    }
    page.push({ kind: "person", person, index });
    used += personHeight;
    letter = person.letter;
  });
  if (page.length > 0) pages.push(page);
  return pages;
}

/** Index of the first page holding a person with ``letter``, or -1. */
export function pageOfLetter(pages: BoardRow[][], letter: string): number {
  return pages.findIndex((rows) =>
    rows.some((row) => row.kind === "person" && row.person.letter === letter),
  );
}

/** Splits ``count`` fixed-height rows into pages of index ranges that fit
 *  ``available`` pixels (at least one row per page); ``available`` ≤ 0 (not
 *  measured yet) → one page. */
export function pageRanges(count: number, available: number, rowHeight: number): [number, number][] {
  const size = available > 0 ? Math.max(1, Math.floor(available / rowHeight)) : Math.max(1, count);
  const pages: [number, number][] = [];
  for (let start = 0; start < count; start += size) pages.push([start, Math.min(count, start + size)]);
  return pages;
}
