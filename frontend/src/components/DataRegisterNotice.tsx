// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";
import { api, ApiError } from "../api";
import { useToast } from "./Toast";
import type { DataRegisterStatus } from "../types";

/** Admin hint: the code-maintained data register of the privacy page changed
 *  and the hand-written privacy text should be reviewed. Renders nothing for
 *  non-admins (403), on errors, or when nothing changed. */
export function DataRegisterNotice() {
  const { t } = useTranslation();
  const toast = useToast();
  const [status, setStatus] = useState<DataRegisterStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .getDataRegisterStatus()
      .then((s) => {
        if (!cancelled) setStatus(s);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  if (!status?.changed) return null;

  const lines: [string, string[]][] = [
    [t("New: {{items}}", { items: status.added.join(", ") }), status.added],
    [t("Removed: {{items}}", { items: status.removed.join(", ") }), status.removed],
    [t("Changed: {{items}}", { items: status.updated.join(", ") }), status.updated],
  ];

  async function acknowledge() {
    setBusy(true);
    try {
      setStatus(await api.acknowledgeDataRegister(status!.fingerprint));
      toast.success(t("Data register marked as reviewed."));
    } catch (err) {
      const fresh = (err instanceof ApiError && err.status === 409
        ? (err.data as { status?: DataRegisterStatus } | undefined)?.status
        : undefined);
      if (fresh) {
        setStatus(fresh);
        toast.warning(t("The data register has changed in the meantime - please review it again."));
        return;
      }
      toast.error(err instanceof Error ? err.message : t("Failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      role="status"
      className="mb-4 flex items-start gap-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
    >
      <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{t("The data register of the privacy page has changed")}</p>
        {status.acknowledged_at === null ? (
          <p className="mt-1">{t("The data register has not been reviewed yet.")}</p>
        ) : (
          <ul className="mt-1 space-y-0.5 break-words">
            {lines.map(([text, items]) => (items.length > 0 ? <li key={text}>{text}</li> : null))}
          </ul>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <Link to="/pages/privacy" className="rounded underline underline-offset-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-400">
            {t("Open privacy page")}
          </Link>
          <button
            type="button"
            onClick={acknowledge}
            disabled={busy}
            className="rounded-md border border-amber-300 px-2 py-1 font-medium hover:bg-amber-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-400 disabled:opacity-60 dark:border-amber-700 dark:hover:bg-amber-900/50"
          >
            {t("Reviewed")}
          </button>
        </div>
      </div>
    </div>
  );
}
