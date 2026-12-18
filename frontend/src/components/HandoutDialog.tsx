// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useModal } from "./useModal";
import { ApiError, api } from "../api";
import { formatPeriod } from "../manage";
import type { BookingItem, HandoutOption, HandoutSwap, HandoutUnit, ManagedBooking } from "../types";

function problemLabel(problem: HandoutUnit["problem"], t: TFunction): string | null {
  switch (problem) {
    case "blocked":
      return t("blocked");
    case "defective":
      return t("defective");
    case "retired":
      return t("retired");
    case "lent_out":
      return t("still lent out");
    default:
      return null;
  }
}

/** A failed hand-out's message plus the refused units' inventory numbers. */
export function handoutErrorText(e: unknown): string {
  const message = e instanceof Error ? e.message : String(e);
  const items = e instanceof ApiError ? (e.data as { items?: unknown } | undefined)?.items : undefined;
  return Array.isArray(items) && items.length ? `${message} (${items.join(", ")})` : message;
}

type Row = { selected: boolean; unit: number };

/** Only the unit's status stops a hand-out; "still lent out" only warns (a
 *  return may not have been recorded while the unit is on the desk). */
const stops = (u?: HandoutUnit) => !!u?.problem && u.problem !== "lent_out";

/** Confirm a hand-out (#330): who, when and which items, with the unit of
 *  each item swappable for another free unit of the same product (#318).
 *  Blocked, defective or retired units can't be confirmed; a unit still
 *  recorded as lent out is flagged as a warning. The backend re-checks. */
export function HandoutDialog({
  booking,
  items,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  booking: ManagedBooking;
  items: BookingItem[];
  busy: boolean;
  /** Bumped by the caller after a refused hand-out to reload the options. */
  error?: number;
  onCancel: () => void;
  onConfirm: (itemIds: number[], swaps: HandoutSwap[]) => void;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  useModal(true, panelRef, () => {
    if (!busy) onCancel();
  });
  const [options, setOptions] = useState<Record<number, HandoutOption> | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [rows, setRows] = useState<Record<number, Row>>({});

  useEffect(() => {
    let stale = false;
    setLoadError(null);
    api
      .getHandoutOptions(booking.id)
      .then(({ items: list }) => {
        if (stale) return;
        const byItem = Object.fromEntries(list.map((o) => [o.item, o]));
        setOptions(byItem);
        // A unit that can't go out is replaced by the first free one; with
        // none free the item starts deselected.
        const taken = new Set<number>();
        const next: Record<number, Row> = {};
        for (const item of items) {
          const o = byItem[item.id];
          if (!o) continue;
          let unit = o.current.id;
          if (o.current.problem) {
            const free = o.options.find((u) => !taken.has(u.id));
            unit = free ? free.id : o.current.id;
          }
          taken.add(unit);
          next[item.id] = { selected: !(stops(o.current) && unit === o.current.id), unit };
        }
        setRows(next);
      })
      .catch((e) => {
        if (!stale) setLoadError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      stale = true;
    };
  }, [booking.id, items, error]);

  const shown = options ? items.filter((i) => options[i.id]) : [];
  const unitOf = (item: BookingItem): HandoutUnit | undefined => {
    const o = options?.[item.id];
    const id = rows[item.id]?.unit;
    if (!o) return undefined;
    return o.current.id === id ? o.current : o.options.find((u) => u.id === id);
  };
  const selected = shown.filter((i) => rows[i.id]?.selected);
  const chosenUnits = selected.map((i) => rows[i.id].unit);
  const duplicate = new Set(chosenUnits.filter((u, idx) => chosenUnits.indexOf(u) !== idx));
  const blocked = selected.some((i) => stops(unitOf(i)));
  const canConfirm = !busy && selected.length > 0 && !blocked && duplicate.size === 0;

  function update(id: number, patch: Partial<Row>) {
    setRows((r) => ({ ...r, [id]: { ...r[id], ...patch } }));
  }

  function confirm() {
    const swaps = selected
      .filter((i) => rows[i.id].unit !== options![i.id].current.id)
      .map((i) => ({ item: i.id, resource: rows[i.id].unit }));
    onConfirm(selected.map((i) => i.id), swaps);
  }

  const first = items[0];
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="fixed inset-0 z-30 flex items-center justify-center bg-black/40 p-4 print:hidden"
    >
      <div
        ref={panelRef}
        className="max-h-[85vh] w-full max-w-lg overflow-auto rounded-xl bg-white p-4 shadow-xl dark:bg-slate-800"
      >
        <h3 id={titleId} className="text-sm font-semibold text-slate-900 dark:text-slate-100">
          {t("Hand out to {{name}}?", { name: booking.borrower_name || booking.borrower })}
        </h3>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
          {booking.code}
          {first && <> · {formatPeriod(first.start, first.end, first.lending_type)}</>}
        </p>

        {loadError && (
          <p role="alert" className="mt-3 text-sm text-red-600 dark:text-red-300">
            {loadError}
          </p>
        )}
        {!options && !loadError && (
          <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">…</p>
        )}

        {options && (
          <div className="mt-3 space-y-2">
            {shown.map((item) => {
              const o = options[item.id];
              const row = rows[item.id];
              if (!row) return null;
              const unit = unitOf(item);
              const problem = row.selected && stops(unit) ? problemLabel(unit!.problem, t) : null;
              const stillOut = row.selected && unit?.problem === "lent_out";
              const dup = row.selected && duplicate.has(row.unit);
              const units = [o.current, ...o.options];
              return (
                <div
                  key={item.id}
                  className={`rounded-lg border p-2.5 text-sm ${
                    problem || dup
                      ? "border-red-300 bg-red-50 dark:border-red-900/60 dark:bg-red-950/30"
                      : "border-slate-200 dark:border-slate-700"
                  }`}
                >
                  <label className="flex cursor-pointer items-start gap-2 text-slate-800 dark:text-slate-100">
                    <input
                      type="checkbox"
                      checked={row.selected}
                      disabled={busy}
                      onChange={(e) => update(item.id, { selected: e.target.checked })}
                      className="mt-0.5 h-4 w-4 shrink-0"
                    />
                    <span className="min-w-0 break-words font-medium">{item.product_title}</span>
                  </label>
                  <div className="ml-6 mt-1.5 flex flex-wrap items-center gap-2">
                    {units.length > 1 ? (
                      <select
                        aria-label={t("Item for {{title}}", { title: item.product_title })}
                        value={row.unit}
                        disabled={busy || !row.selected}
                        onChange={(e) => update(item.id, { unit: Number(e.target.value) })}
                        className="rounded-md border border-slate-300 px-2 py-1 text-sm text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-400 disabled:opacity-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
                      >
                        {units.map((u) => {
                          const label = problemLabel(u.problem, t);
                          return (
                            <option key={u.id} value={u.id}>
                              {u.inventory_number}
                              {u.id === o.current.id ? ` (${t("assigned")})` : ""}
                              {label ? ` – ${label}` : ""}
                            </option>
                          );
                        })}
                      </select>
                    ) : (
                      <span className="text-slate-700 dark:text-slate-200">{o.current.inventory_number}</span>
                    )}
                    {problem && (
                      <span className="text-xs font-medium text-red-700 dark:text-red-300">
                        {o.options.length
                          ? t("{{state}} – choose another item.", { state: problem })
                          : t("{{state}} – no other item is free.", { state: problem })}
                      </span>
                    )}
                    {!problem && row.unit !== o.current.id && o.current.problem && (
                      <span className="text-xs text-amber-700 dark:text-amber-300">
                        {t("Assigned {{inventory}} is {{state}}.", {
                          inventory: o.current.inventory_number,
                          state: problemLabel(o.current.problem, t),
                        })}
                      </span>
                    )}
                    {stillOut && (
                      <span className="text-xs font-medium text-amber-700 dark:text-amber-300">
                        {t("Still recorded as lent out – please record its return.")}
                      </span>
                    )}
                    {dup && (
                      <span className="text-xs font-medium text-red-700 dark:text-red-300">
                        {t("Chosen twice.")}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onCancel}
            className="rounded-full border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            {t("Cancel")}
          </button>
          <button
            type="button"
            disabled={!canConfirm}
            onClick={confirm}
            className="rounded-full bg-brand-400 px-4 py-1.5 text-sm font-bold text-slate-900 transition-colors duration-150 hover:bg-brand-500 disabled:opacity-40"
          >
            {t("Hand out {{count}} item", { count: selected.length })}
          </button>
        </div>
      </div>
    </div>
  );
}
