// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useTranslation } from "react-i18next";

export const LETTERS = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ", "#"];

/** A–Z(+#) jump bar in two columns, so every target stays ≥ 44 px on a
 *  1080p screen (27 × 44 px would not fit one column). Letters without
 *  people are greyed out and disabled. */
export default function LetterBar({
  present,
  active,
  interactive,
  onPick,
}: {
  present: Set<string>;
  active: string | null;
  interactive: boolean;
  onPick: (letter: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <nav
      aria-label={t("Jump to a letter")}
      className="grid shrink-0 grid-flow-col grid-cols-2 grid-rows-[repeat(14,minmax(2.75rem,1fr))] gap-x-1 border-r border-slate-200 bg-white px-1.5 py-2 dark:border-slate-800 dark:bg-slate-900"
    >
      {LETTERS.map((letter) => {
        const on = present.has(letter);
        const className = `flex min-h-11 min-w-11 items-center justify-center rounded-lg text-lg font-bold ${
          letter === active
            ? "bg-brand-400 text-slate-900"
            : on
              ? "text-slate-800 dark:text-slate-100"
              : "text-slate-300 dark:text-slate-700"
        }`;
        if (!interactive) {
          return (
            <span key={letter} className={className}>
              {letter}
            </span>
          );
        }
        return (
          <button
            key={letter}
            type="button"
            disabled={!on}
            aria-pressed={letter === active}
            aria-label={t("Jump to {{letter}}", { letter })}
            onClick={() => onPick(letter)}
            className={`${className} ${on && letter !== active ? "active:bg-brand-100 dark:active:bg-brand-900/30" : ""}`}
          >
            {letter}
          </button>
        );
      })}
    </nav>
  );
}
