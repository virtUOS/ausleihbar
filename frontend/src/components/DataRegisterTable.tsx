// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useTranslation } from "react-i18next";
import { api } from "../api";
import { useFetch } from "../useFetch";
import type { DataRegisterEntry } from "../types";

const FIELDS = [
  ["category", "Category"],
  ["data", "Data"],
  ["purpose", "Purpose"],
  ["legal_basis", "Legal basis"],
  ["retention", "Retention period"],
] as const satisfies ReadonlyArray<readonly [keyof DataRegisterEntry, string]>;

/** Code-maintained overview of the processed personal data, shown below the
 *  prose of the privacy page. The entry texts come from the API in German
 *  only (legal text of a German university); only the column labels are
 *  translated. A failed fetch renders nothing, so the prose still shows. */
export function DataRegisterTable() {
  const { t } = useTranslation();
  const { data } = useFetch(() => api.getDataRegister(), []);
  if (!data) return null;

  return (
    <section className="mt-8">
      <h2 className="text-lg font-semibold tracking-tight text-slate-900 dark:text-slate-100">
        {t("Overview of processed data")}
      </h2>

      <ul className="mt-3 space-y-3">
        {data.collected.map((entry) => (
          <li
            key={entry.key}
            className="rounded-xl border border-slate-200 p-3 text-sm text-slate-800 dark:border-slate-800 dark:text-slate-200"
          >
            <h3 className="font-semibold text-slate-900 dark:text-slate-100">{entry.category}</h3>
            <dl className="mt-2 space-y-2">
              {FIELDS.slice(1).map(([field, label]) => (
                <div key={field} className="sm:grid sm:grid-cols-[10rem_1fr] sm:gap-3">
                  <dt className="text-xs font-semibold text-slate-600 sm:pt-0.5 dark:text-slate-400">{t(label)}</dt>
                  <dd className="min-w-0 break-words">{entry[field]}</dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>

      {data.not_collected.length > 0 && (
        <>
          <h3 className="mt-6 text-base font-semibold text-slate-900 dark:text-slate-100">
            {t("What is not stored")}
          </h3>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-800 dark:text-slate-200">
            {data.not_collected.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
