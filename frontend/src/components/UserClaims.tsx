// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useTranslation } from "react-i18next";
import { api } from "../api";
import { useFetch } from "../useFetch";
import { ErrorBox, Loading } from "./Status";

/** A claim as the list of values a claim rule compares with. The backend
 *  compares Python strings, so booleans read "True" / "False". */
function claimValues(value: unknown): string[] {
  const list = Array.isArray(value) ? value : [value];
  return list.map((v) => {
    if (typeof v === "boolean") return v ? "True" : "False";
    return typeof v === "object" && v !== null ? JSON.stringify(v) : String(v);
  });
}

/** What the single sign-on sent about a person at their last sign-in — the
 *  keys and values claim rules of access groups can use. */
export function UserClaims({ userId }: { userId: number }) {
  const { t } = useTranslation();
  const { data, loading, error } = useFetch(() => api.getUserClaims(userId), [userId]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  const entries = Object.entries(data?.claims ?? {}).sort(([a], [b]) => a.localeCompare(b));
  if (entries.length === 0) {
    return (
      <p className="text-sm text-slate-600 dark:text-slate-300">
        {t("No login data stored – this person has not signed in via the single sign-on yet.")}
      </p>
    );
  }
  return (
    <>
      <p className="mb-3 text-xs text-slate-600 dark:text-slate-300">
        {t(
          "Sent by the single sign-on at the last sign-in. Access group rules compare against exactly these keys and values; changes there take effect at the next sign-in.",
        )}
      </p>
      <dl className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
        {entries.map(([key, value]) => (
          <div key={key} className="grid gap-x-4 gap-y-1 py-2 sm:grid-cols-[12rem_1fr]">
            <dt className="break-words font-mono text-xs text-slate-600 dark:text-slate-300">{key}</dt>
            <dd className="min-w-0 space-y-0.5 text-slate-900 dark:text-slate-100">
              {claimValues(value).map((v, i) => (
                <div key={i} className="break-words">{v}</div>
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </>
  );
}
