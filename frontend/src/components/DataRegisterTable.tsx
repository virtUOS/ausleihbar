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
 *  prose of the privacy page. The texts come localized from the API. A failed
 *  fetch renders nothing, so the prose of the page still shows. */
export function DataRegisterTable() {
  const { t } = useTranslation();
  const { data } = useFetch(() => api.getDataRegister(), []);
  if (!data) return null;

  return (
    <section className="mt-8">
      <h2 className="text-lg font-semibold tracking-tight text-slate-900 dark:text-slate-100">
        {t("Overview of processed data")}
      </h2>

      <div className="mt-3 hidden overflow-x-auto rounded-xl border border-slate-200 sm:block dark:border-slate-800">
        <table className="w-full text-left text-sm text-slate-800 dark:text-slate-200">
          <thead className="bg-slate-50 text-xs font-semibold text-slate-600 dark:bg-slate-900 dark:text-slate-300">
            <tr>
              {FIELDS.map(([field, label]) => (
                <th key={field} scope="col" className="px-3 py-2">
                  {t(label)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {data.collected.map((entry) => (
              <tr key={entry.key} className="align-top">
                {FIELDS.map(([field]) => (
                  <td
                    key={field}
                    className={`px-3 py-2 ${field === "category" ? "font-medium text-slate-900 dark:text-slate-100" : ""}`}
                  >
                    {entry[field]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <ul className="mt-3 space-y-3 sm:hidden">
        {data.collected.map((entry) => (
          <li
            key={entry.key}
            className="rounded-xl border border-slate-200 p-3 text-sm text-slate-800 dark:border-slate-800 dark:text-slate-200"
          >
            <h3 className="font-semibold text-slate-900 dark:text-slate-100">{entry.category}</h3>
            <dl className="mt-2 space-y-2">
              {FIELDS.slice(1).map(([field, label]) => (
                <div key={field}>
                  <dt className="text-xs font-semibold text-slate-600 dark:text-slate-400">{t(label)}</dt>
                  <dd className="break-words">{entry[field]}</dd>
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
