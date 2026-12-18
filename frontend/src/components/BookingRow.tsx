// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { usePrompt } from "./PromptDialog";
import { CancelItemsDialog, isCancellableItem } from "./CancelItemsDialog";
import { StrikeDialog } from "./StrikeDialog";
import { HandoutDialog } from "./HandoutDialog";
import { useToast } from "./Toast";
import { useModal } from "./useModal";
import { ListX, MapPin, Mail, MessageSquarePlus, Trash2, TriangleAlert, Wrench } from "lucide-react";
import { RichText, isEmptyHtml } from "@basicbar/ui";
import { api } from "../api";
import { RICH_TEXT_COMPACT } from "../richText";
import { OnsiteTag } from "./OnsiteTag";
import { EndUseButton, useConfirmEndUse } from "./EndUseButton";
import { CheckinBadge, checkinErrorMessage, droppedLabel } from "./CheckinBadge";
import { KebabMenu, type KebabItem } from "./KebabMenu";
import type { BookingItem, HandoutSwap, ManagedBooking } from "../types";
import { formatPeriod, todayIso } from "../manage";
import { poolAccent } from "../poolAccent";
import { bookingStatusLabel, bookingUseKind } from "../bookingStatus";

/** One device line in a booking: product · inventory number (+ handed-out /
 *  returned state), its read-only resource status and — when the appointment
 *  is actionable — a per-device ⋮ menu to mark it defective (asks for a short
 *  note in an inline editor) or repaired. Blocked/retired are managed
 *  elsewhere and only shown. */
function DeviceLine({
  item,
  active: activeProp,
  onChanged,
  onCheckIn,
  busyExternal,
}: {
  item: BookingItem;
  active: boolean;
  onChanged: () => void;
  /** Lending desk checks the item in for the borrower (open/late flagged items). */
  onCheckIn?: (item: BookingItem) => void;
  busyExternal?: boolean;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");
  const status = item.resource_status;
  // A dropped item (never handed out, #116) is history only: no actions.
  const active = activeProp && !item.dropped;
  const toggleable = status === "available" || status === "defective";

  async function markDefective() {
    setBusy(true);
    try {
      const res = await api.markResourceDefective(item.resource, note.trim());
      setEditing(false);
      setNote("");
      if (res.unfulfilled) {
        toast.warning(
          t(
            "{{rebooked}} booking(s) moved; {{unfulfilled}} could not be moved — those borrowers were notified.",
            { rebooked: res.rebooked, unfulfilled: res.unfulfilled },
          ),
        );
      }
      onChanged();
    } finally {
      setBusy(false);
    }
  }

  async function markRepaired() {
    setBusy(true);
    try {
      await api.markResourceAvailable(item.resource);
      onChanged();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className={
        item.dropped ? "text-slate-400 dark:text-slate-500" : "text-slate-700 dark:text-slate-200"
      }
    >
      <div className="flex items-start gap-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 break-words">
            {item.product_title} · {item.inventory_number}
            {item.self_service || item.dropped
              ? ""
              : item.returned_at
                ? ` · ${t("returned")}`
                : item.handed_out_at
                  ? ` · ${t("out")}`
                  : ""}
          </span>
          {item.use_type === "onsite" && <OnsiteTag short />}
          <CheckinBadge item={item} />
          {onCheckIn &&
            item.checkin_required &&
            !item.dropped &&
            (item.checkin_state === "open" || item.checkin_state === "late") && (
              <button
                type="button"
                disabled={busyExternal}
                onClick={() => onCheckIn(item)}
                className="rounded-full border border-slate-300 px-2.5 py-0.5 text-xs font-medium text-slate-700 transition-colors duration-150 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
              >
                {t("Check in")}
              </button>
            )}
          {item.dropped ? (
            // A released item's "Not used" comes from the CheckinBadge above.
            !item.released && (
              <span className="text-xs text-slate-500 dark:text-slate-400">{t("Cancelled")}</span>
            )
          ) : (
            item.self_service && (
              <span className="text-xs text-slate-500 dark:text-slate-400">{t("No handout")}</span>
            )
          )}
          {active && status === "defective" && (
            <span
              className="min-w-0 max-w-full break-words rounded-lg bg-red-100 px-2 py-0.5 text-xs font-medium text-red-700 dark:bg-red-950/50 dark:text-red-300"
              title={item.defect_note || undefined}
            >
              ⚠ {t("defective")}{item.defect_note ? `: ${item.defect_note}` : ""}
            </span>
          )}
          {active && !toggleable && (
            <span className="min-w-0 break-words text-xs text-slate-400 dark:text-slate-300">{status}</span>
          )}
        </div>
        {active && toggleable && (
          <div className="shrink-0">
            <KebabMenu
              label={t("Item actions")}
              items={[
                status === "defective"
                  ? { label: t("Mark repaired"), icon: Wrench, disabled: busy, onClick: markRepaired }
                  : { label: t("Mark defective"), icon: Wrench, danger: true, disabled: busy, onClick: () => setEditing(true) },
              ]}
            />
          </div>
        )}
      </div>
      {active && editing && status === "available" && (
        <div className="mt-1 w-full rounded-md border border-red-200 bg-red-50 p-2.5 dark:border-red-900/50 dark:bg-red-950/40">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-red-800 dark:text-red-300">
            <Wrench aria-hidden className="h-4 w-4" />
            {t("Mark defective")}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input
              autoFocus
              value={note}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") markDefective();
                if (e.key === "Escape") setEditing(false);
              }}
              placeholder={t("What's wrong?")}
              className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-400 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100 dark:focus:border-slate-500"
            />
            <button
              type="button"
              disabled={busy}
              onClick={markDefective}
              className="rounded-full bg-red-600 px-4 py-2 text-sm font-semibold text-white transition-colors duration-150 hover:bg-red-700 disabled:opacity-40"
            >
              {t("Save")}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setEditing(false)}
              className="text-sm text-slate-500 hover:underline dark:text-slate-300"
            >
              {t("cancel")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The card frame shared by every booking mode: the pool's accent bar and a
 *  tinted header with the pool name. A reservation belongs to exactly one pool
 *  (#26), so the pool comes from its first item; lenders of several pools tell
 *  them apart by the accent colour, as in the cart (#16). */
function PoolCard({
  booking,
  overdue,
  children,
}: {
  booking: ManagedBooking;
  overdue?: boolean;
  children: React.ReactNode;
}) {
  const poolItem = booking.items[0];
  const accent = poolAccent(poolItem?.accent_color);
  return (
    <div
      className={`flex overflow-hidden rounded-lg border text-sm ${
        overdue
          ? "border-red-300 bg-red-50 dark:border-red-900/50 dark:bg-red-950/40"
          : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900"
      }`}
    >
      <div aria-hidden className={`w-1.5 shrink-0 ${accent.bar}`} />
      <div className="min-w-0 flex-1">
        {poolItem && (
          <div className={`flex items-center gap-2 border-b border-slate-100 px-3 py-2 dark:border-slate-800 ${accent.tint}`}>
            <MapPin aria-hidden className={`h-4 w-4 shrink-0 ${accent.text}`} />
            <span className="min-w-0 break-words font-semibold text-slate-900 dark:text-slate-100">{poolItem.pool}</span>
          </div>
        )}
        <div className="p-3">{children}</div>
      </div>
    </div>
  );
}

type ReturnChoice = { defect: boolean; note: string };

/** Return-check dialog. Opens when at least one item being returned has return
 *  information on its product. Per device the lender confirms it's fine or flags
 *  a defect (with a note); the whole return can also be cancelled. */
export function ReturnDialog({
  items,
  busy,
  onCancel,
  onConfirm,
}: {
  items: BookingItem[];
  busy: boolean;
  onCancel: () => void;
  onConfirm: (defects: { resource: number; note: string }[]) => void;
}) {
  const { t } = useTranslation();
  const [state, setState] = useState<Record<number, ReturnChoice>>(() =>
    Object.fromEntries(items.map((i) => [i.id, { defect: false, note: "" }])),
  );

  function setChoice(id: number, patch: Partial<ReturnChoice>) {
    setState((s) => ({ ...s, [id]: { ...s[id], ...patch } }));
  }

  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  useModal(true, panelRef, () => {
    if (!busy) onCancel();
  });

  function confirm() {
    const defects = items
      .filter((i) => state[i.id]?.defect)
      .map((i) => ({ resource: i.resource, note: state[i.id].note.trim() }));
    onConfirm(defects);
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="fixed inset-0 z-30 flex items-center justify-center bg-black/40 p-4 print:hidden"
    >
      <div
        ref={panelRef}
        className="max-h-[85vh] w-full max-w-md overflow-auto rounded-xl bg-white p-4 shadow-xl dark:bg-slate-800"
      >
        <h3 id={titleId} className="text-sm font-semibold text-slate-900 dark:text-slate-100">{t("Check the return")}</h3>
        <div className="mt-3 space-y-3">
          {items.map((item) => {
            const choice = state[item.id];
            return (
              <div key={item.id} className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                  {item.product_title}{" "}
                  <span className="font-normal text-slate-400 dark:text-slate-300">· {item.inventory_number}</span>
                </p>
                {item.return_info && !isEmptyHtml(item.return_info) && (
                  <RichText
                    html={item.return_info}
                    className={`${RICH_TEXT_COMPACT} mt-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950/50 dark:text-amber-300`}
                  />
                )}
                <div className="mt-2 flex gap-2">
                  <button
                    type="button"
                    onClick={() => setChoice(item.id, { defect: false })}
                    className={`rounded-full px-3 py-1 text-xs font-medium ${
                      !choice.defect
                        ? "bg-green-600 text-white"
                        : "border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
                    }`}
                  >
                    {t("All good")}
                  </button>
                  <button
                    type="button"
                    onClick={() => setChoice(item.id, { defect: true })}
                    className={`rounded-full px-3 py-1 text-xs font-medium ${
                      choice.defect
                        ? "bg-red-600 text-white"
                        : "border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
                    }`}
                  >
                    {t("Report defect")}
                  </button>
                </div>
                {choice.defect && (
                  <input
                    autoFocus
                    value={choice.note}
                    onChange={(e) => setChoice(item.id, { note: e.target.value })}
                    placeholder={t("What's wrong?")}
                    className="mt-2 w-full rounded-md border border-slate-300 px-2 py-1 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
                  />
                )}
              </div>
            );
          })}
        </div>
        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onCancel}
            className="rounded-full border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            {t("Cancel return")}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={confirm}
            className="rounded-full bg-brand-400 px-4 py-1.5 text-sm font-bold text-slate-900 transition-colors duration-150 hover:bg-brand-500 disabled:opacity-40"
          >
            {t("Complete return")}
          </button>
        </div>
      </div>
    </div>
  );
}

type Mode = "to_confirm" | "pickups" | "returns" | "overdue" | "browse";

const localDate = (iso: string | null): string | null =>
  iso ? new Date(iso).toLocaleDateString("en-CA") : null;

/** Last booked day = the inclusive end (exclusive upper minus a tick). */
function lastDay(iso: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  d.setMilliseconds(d.getMilliseconds() - 1);
  return d.toLocaleDateString("en-CA");
}

interface PeriodGroup {
  key: string;
  start: string | null;
  end: string | null;
  items: BookingItem[];
}

/** Items per appointment, earliest first. */
function groupByPeriod(items: BookingItem[]): PeriodGroup[] {
  const map = new Map<string, PeriodGroup>();
  for (const item of items) {
    const key = `${item.start}|${item.end}`;
    if (!map.has(key)) map.set(key, { key, start: item.start, end: item.end, items: [] });
    map.get(key)!.items.push(item);
  }
  return [...map.values()].sort((a, b) => (a.start ?? "").localeCompare(b.start ?? ""));
}

/** A booking in the lending desk. Items are grouped by appointment (period);
 *  the appointment matching the selected day gets the Hand out / Return action,
 *  the others are greyed out. */
export function BookingRow({
  booking,
  mode,
  date,
  onActed,
}: {
  booking: ManagedBooking;
  mode: Mode;
  date?: string;
  onActed: () => void;
}) {
  const { t } = useTranslation();
  const prompt = usePrompt();
  const toast = useToast();
  const confirmEndUse = useConfirmEndUse();
  const [busy, setBusy] = useState(false);
  const [strikeOpen, setStrikeOpen] = useState(false);
  const [strikeIssued, setStrikeIssued] = useState(false);
  const [returnItems, setReturnItems] = useState<BookingItem[] | null>(null);
  // Items of the appointment being handed out (#330); null = dialog closed.
  const [handoutItems, setHandoutItems] = useState<BookingItem[] | null>(null);
  const [handoutRefused, setHandoutRefused] = useState(0);
  const [cancelItemsOpen, setCancelItemsOpen] = useState(false);
  // Optional one-off note added to this confirmation email (issue #29): hidden
  // until the lender explicitly chooses to add one.
  const [addMessage, setAddMessage] = useState(false);
  const [confirmMessage, setConfirmMessage] = useState("");
  const overdue = mode === "overdue";

  async function act(run: () => Promise<unknown>) {
    setBusy(true);
    try {
      await run();
      onActed();
    } finally {
      setBusy(false);
    }
  }

  // Ending started self-service uses early, e.g. for someone who forgot (#167).
  async function endUse(items: BookingItem[]) {
    const title = [...new Set(items.map((i) => i.product_title))].join(", ");
    if (!(await confirmEndUse(title))) return;
    act(async () => {
      try {
        await api.endManagedUse(booking.id, items.map((i) => i.id));
      } catch (e) {
        toast.error(e instanceof Error ? e.message : String(e));
      }
    });
  }

  // The desk checks an on-site item in for the borrower (item check-in).
  function checkIn(item: BookingItem) {
    act(async () => {
      try {
        await api.manageCheckIn(booking.id, item.id);
        toast.success(t("Checked in."));
      } catch (e) {
        toast.error(checkinErrorMessage(e, t));
      }
    });
  }

  // Returning: if any device has return information, open the check dialog
  // (confirm / report defect / cancel); otherwise return straight away.
  function startReturn(out: BookingItem[]) {
    if (out.some((i) => !isEmptyHtml(i.return_info))) {
      setReturnItems(out);
    } else {
      act(() => api.returnBooking(booking.id, out.map((i) => i.id)));
    }
  }

  async function completeReturn(defects: { resource: number; note: string }[]) {
    const out = returnItems!;
    setBusy(true);
    try {
      await api.returnBooking(booking.id, out.map((i) => i.id));
      let unfulfilled = 0;
      for (const d of defects) {
        const res = await api.markResourceDefective(d.resource, d.note);
        unfulfilled += res.unfulfilled;
      }
      if (unfulfilled) {
        toast.warning(
          t("{{count}} later booking(s) could not be moved — those borrowers were notified.", {
            count: unfulfilled,
          }),
        );
      }
      setReturnItems(null);
      onActed();
    } finally {
      setBusy(false);
    }
  }

  async function completeHandout(itemIds: number[], swaps: HandoutSwap[]) {
    setBusy(true);
    try {
      await api.handoutBooking(booking.id, itemIds, swaps);
      setHandoutItems(null);
      toast.success(t("Handed out {{count}} item.", { count: itemIds.length }));
      onActed();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
      // Something changed meanwhile: reload the units in the open dialog.
      setHandoutRefused((n) => n + 1);
    } finally {
      setBusy(false);
    }
  }

  const hasItemsOut = booking.items.some(
    (i) => !i.self_service && i.handed_out_at && !i.returned_at,
  );
  const canCancel =
    !hasItemsOut &&
    booking.status !== "cancelled" &&
    booking.status !== "returned";

  async function cancel() {
    // The borrower is mailed about it; the team may add a message (#150).
    const message = await prompt({
      title: t("Cancel booking {{code}}?", { code: booking.code }),
      message: t("{{name}} will get an email about the cancellation. You can add a message (optional).", {
        name: booking.borrower_name || booking.borrower,
      }),
      label: t("Message to the person (optional)"),
      multiline: true,
      confirmLabel: t("Cancel booking"),
      cancelLabel: t("Keep booking"),
      danger: true,
    });
    if (message !== null) {
      act(() => api.cancelManagedBooking(booking.id, message.trim()));
    }
  }

  // Cancel single items (#220): needs a cancellable item and more than one
  // active one — with a single item "Cancel booking" is the way.
  const cancellableItems = booking.items.filter(isCancellableItem);
  const canCancelItems =
    booking.status !== "cancelled" &&
    booking.status !== "returned" &&
    cancellableItems.length > 0 && booking.items.filter((i) => !i.dropped).length > 1;

  async function cancelItems(itemIds: number[], message: string) {
    setBusy(true);
    try {
      await api.cancelManagedItems(booking.id, itemIds, message);
      setCancelItemsOpen(false);
      onActed();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function strike() {
    setStrikeIssued(false);
    setStrikeOpen(true);
  }

  // Every booking shows the confirm view while it is pending (lending desk
  // "to confirm", and pending reservations in the list).
  const confirmView = mode === "to_confirm" || (mode === "browse" && booking.status === "pending");

  // Secondary booking actions live in the ⋮ menu; only Hand out / Return /
  // Confirm stay visible as buttons.
  const menuItems: KebabItem[] = [];
  if (overdue) {
    menuItems.push({
      label: t("Remind"),
      icon: Mail,
      disabled: busy,
      onClick: () => act(() => api.remindBooking(booking.id)),
    });
  }
  if (confirmView) {
    // Toggles the optional message; hiding it discards the text so a hidden
    // message is never sent with the confirmation.
    menuItems.push({
      label: addMessage ? t("Hide message") : t("Add a message"),
      icon: MessageSquarePlus,
      onClick: () => {
        if (addMessage) setConfirmMessage("");
        setAddMessage(!addMessage);
      },
    });
  }
  menuItems.push({ label: t("Give a strike"), icon: TriangleAlert, disabled: busy, onClick: strike });
  if (canCancelItems) {
    menuItems.push({
      label: t("Cancel items…"),
      icon: ListX,
      danger: true,
      disabled: busy,
      onClick: () => setCancelItemsOpen(true),
    });
  }
  if (canCancel) {
    menuItems.push({ label: t("Cancel booking"), icon: Trash2, danger: true, disabled: busy, onClick: cancel });
  }

  const header = (
    <div className="flex items-start justify-between gap-2">
      <p className="flex min-w-0 flex-wrap items-center gap-2 font-medium text-slate-900 dark:text-slate-100">
        <Link
          to={`/manage/users/${booking.borrower_id}`}
          className="min-w-0 break-words text-slate-900 hover:underline dark:text-slate-100"
          title={t("Open borrower profile")}
        >
          {booking.borrower_name || booking.borrower}
        </Link>
        <span className="text-xs font-normal text-slate-400 dark:text-slate-300">{booking.code}</span>
        {overdue ? (
          <span className="rounded-full bg-red-600 px-2 py-0.5 text-xs font-medium text-white">
            {t("overdue")}
          </span>
        ) : (
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-normal text-slate-500 dark:bg-slate-800 dark:text-slate-300">
            {bookingStatusLabel(booking.status, bookingUseKind(booking))}
          </span>
        )}
        {booking.duration_override && (
          <span
            className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
            title={t("Created at the lending desk outside the lending-duration limit.")}
          >
            {t("Outside the lending-duration limit")}
          </span>
        )}
      </p>
      <div className="shrink-0">
        <KebabMenu label={t("Booking actions")} items={menuItems} />
      </div>
    </div>
  );

  const reminderInfo = booking.reminders?.length ? (
    <p
      className="mt-1 text-xs text-amber-700 dark:text-amber-300"
      title={booking.reminders
        .map((r) => new Date(r.sent_at).toLocaleString())
        .join("\n")}
    >
      🔔 {t("Reminded {{count}}× · last {{date}}", {
        count: booking.reminders.length,
        date: new Date(booking.reminders[0].sent_at).toLocaleString(),
      })}
    </p>
  ) : null;

  const cancelItemsDialog = cancelItemsOpen && (
    <CancelItemsDialog
      code={booking.code}
      items={cancellableItems}
      busy={busy}
      onCancel={() => setCancelItemsOpen(false)}
      onConfirm={cancelItems}
    />
  );

  const strikeDialog = (
    <>
      {strikeIssued && (
        <p role="status" className="mt-1 text-sm text-green-700 dark:text-green-300">
          {t("Strike issued.")}
        </p>
      )}
      <StrikeDialog
        target={{ booking: booking.id }}
        borrowerName={booking.borrower_name || booking.borrower}
        open={strikeOpen}
        onClose={() => setStrikeOpen(false)}
        onIssued={() => {
          setStrikeIssued(true);
          onActed();
        }}
      />
    </>
  );

  const groups = groupByPeriod(booking.items);

  if (confirmView) {
    return (
      <>
      <PoolCard booking={booking}>
        {header}
        {reminderInfo}
        <div className="mt-2 space-y-2">
          {groups.map((group) => (
            <div
              key={group.key}
              className="rounded-md border border-slate-200 p-2 dark:border-slate-700"
            >
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                {formatPeriod(group.start, group.end, group.items[0]?.lending_type)}
              </p>
              <ul className="mt-1 space-y-1">
                {group.items.map((item) => (
                  <li
                    key={item.id}
                    className={`break-words ${
                      item.dropped
                        ? "text-slate-400 dark:text-slate-500"
                        : "text-slate-600 dark:text-slate-300"
                    }`}
                  >
                    {item.product_title} · {item.inventory_number}
                    {item.use_type === "onsite" && (
                      <>
                        {" "}
                        <OnsiteTag short />
                      </>
                    )}
                    {item.dropped && (
                      <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
                        {droppedLabel(item, t)}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        {booking.note && (
          <p className="mt-1 break-words text-xs text-slate-600 dark:text-slate-300">{t("Message: {{note}}", { note: booking.note })}</p>
        )}
        {addMessage && (
          <label className="mt-2 block text-xs text-slate-600 dark:text-slate-300">
            {t("Message to the borrower (optional)")}
            <textarea
              autoFocus
              rows={2}
              value={confirmMessage}
              onChange={(e) => setConfirmMessage(e.target.value)}
              placeholder={t("e.g. suggest a pickup time — added to the confirmation email")}
              className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100 dark:placeholder:text-slate-500"
            />
          </label>
        )}
        <div className="mt-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => act(() => api.confirmBooking(booking.id, confirmMessage.trim()))}
            className="rounded-full bg-brand-400 px-3 py-1.5 text-sm font-bold text-slate-900 transition-colors duration-150 hover:bg-brand-500 disabled:opacity-40"
          >
            {t("Confirm")}
          </button>
        </div>
      </PoolCard>
      {strikeDialog}
      {cancelItemsDialog}
      </>
    );
  }

  const today = todayIso();

  return (
    <>
      <PoolCard booking={booking} overdue={overdue}>
        {header}
        {reminderInfo}
        {booking.note && (
          <p className="mt-1 break-words text-xs text-slate-600 dark:text-slate-300">{t("Message: {{note}}", { note: booking.note })}</p>
        )}
        <div className="mt-2 space-y-2">
          {groups.map((group) => {
            const startDay = localDate(group.start);
            const endDay = lastDay(group.end);
            const desk = group.items.filter((i) => !i.self_service && !i.dropped);
            const awaiting = desk.filter((i) => !i.handed_out_at && !i.returned_at);
            const out = desk.filter((i) => i.handed_out_at && !i.returned_at);

            let action: {
              label: string;
              run?: () => Promise<unknown>;
              returnOut?: BookingItem[];
              handout?: BookingItem[];
            } | null = null;
            if (mode === "pickups" && startDay === date && awaiting.length) {
              action = { label: t("Hand out"), handout: awaiting };
            } else if (mode === "returns" && endDay === date && out.length) {
              const ids = out.map((i) => i.id);
              action = {
                label: t("Return"),
                run: () => api.returnBooking(booking.id, ids),
                returnOut: out,
              };
            } else if (mode === "overdue" && awaiting.length && startDay && startDay < today) {
              action = { label: t("Hand out"), handout: awaiting };
            } else if (mode === "overdue" && out.length && endDay && endDay < today) {
              const ids = out.map((i) => i.id);
              action = {
                label: t("Return"),
                run: () => api.returnBooking(booking.id, ids),
                returnOut: out,
              };
            } else if (
              mode === "browse" &&
              awaiting.length &&
              (booking.status === "confirmed" || booking.status === "handed_out")
            ) {
              action = { label: t("Hand out"), handout: awaiting };
            } else if (mode === "browse" && out.length) {
              const ids = out.map((i) => i.id);
              action = {
                label: t("Return"),
                run: () => api.returnBooking(booking.id, ids),
                returnOut: out,
              };
            }
            // Self-service on-site groups have no action; they stay live until closed.
            const openSelfService =
              (booking.status === "confirmed" || booking.status === "handed_out") &&
              group.items.some((i) => i.self_service && !i.dropped && !i.returned_at);
            const active = action !== null || openSelfService;
            // Server-side rule (`can_end_use`), never re-derived here (#167).
            const endable = group.items.filter((i) => i.can_end_use);

            return (
              <div
                key={group.key}
                className={`rounded-md border p-2 ${
                  active ? "border-slate-300 dark:border-slate-600" : "border-slate-100 opacity-50 dark:border-slate-800"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 text-xs text-slate-600 dark:text-slate-300">
                    {formatPeriod(group.start, group.end, group.items[0]?.lending_type)}
                  </span>
                  {(action || endable.length > 0) && (
                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
                      {endable.length > 0 && (
                        <EndUseButton disabled={busy} onClick={() => endUse(endable)} />
                      )}
                      {action && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            action.returnOut
                              ? startReturn(action.returnOut)
                              : action.handout
                                ? setHandoutItems(action.handout)
                                : action.run && act(action.run)
                          }
                          className="shrink-0 rounded-full bg-brand-400 px-3 py-1 text-xs font-bold text-slate-900 transition-colors duration-150 hover:bg-brand-500 disabled:opacity-40"
                        >
                          {action.label}
                        </button>
                      )}
                    </div>
                  )}
                </div>
                <div className="mt-1 space-y-1">
                  {group.items.map((item) => (
                    <DeviceLine
                      key={item.id}
                      item={item}
                      active={active}
                      onChanged={onActed}
                      onCheckIn={checkIn}
                      busyExternal={busy}
                    />
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </PoolCard>
      {strikeDialog}
      {handoutItems && (
        <HandoutDialog
          booking={booking}
          items={handoutItems}
          busy={busy}
          error={handoutRefused}
          onCancel={() => setHandoutItems(null)}
          onConfirm={completeHandout}
        />
      )}
      {returnItems && (
        <ReturnDialog
          items={returnItems}
          busy={busy}
          onCancel={() => setReturnItems(null)}
          onConfirm={completeReturn}
        />
      )}
      {cancelItemsDialog}
    </>
  );
}
