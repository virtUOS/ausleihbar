// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Eye, EyeOff, Pencil, RefreshCw, Trash2 } from "lucide-react";
import { SegmentedControl } from "@basicbar/ui";
import { useAuth } from "../auth";
import i18n from "../i18n";
import { useFetch } from "../useFetch";
import { BottomSheet } from "../components/BottomSheet";
import { useConfirm } from "../components/ConfirmDialog";
import { Empty, ErrorBox, Loading } from "../components/Status";
import { useToast } from "../components/Toast";
import { AccessGroupPicker } from "../components/AccessGroupPicker";
import { AdminTabs } from "../components/AdminTabs";
import BoardScreen from "../board/BoardScreen";
import ItemBoardScreen from "../board/ItemBoardScreen";
import { desksApi } from "../desks/api";
import { dangerBtn, inputCls, labelCls, primaryBtn, secondaryBtn, sectionTitleCls } from "../desks/components/formStyles";
import type { DoorDisplay, DoorPanel, Floor, Room } from "../desks/types";

const PANELS: DoorPanel[] = ["2.1", "5.79"];
/** A display that was not seen for this long is flagged (it wakes up far more often). */
const STALE_MS = 30 * 60 * 1000;

/** "3 minutes ago" in the UI language. */
function relativeTime(iso: string, now: number): string {
  const diffSec = Math.round((new Date(iso).getTime() - now) / 1000);
  const rtf = new Intl.RelativeTimeFormat(i18n.language, { numeric: "auto" });
  const abs = Math.abs(diffSec);
  if (abs < 60) return rtf.format(0, "second");
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), "hour");
  return rtf.format(Math.round(diffSec / 86400), "day");
}

interface RoomChoice {
  id: number;
  label: string;
}

/** All rooms as "Building Floor · Room" choices, sorted by that label. */
function roomChoices(rooms: Room[], floors: Floor[]): RoomChoice[] {
  const floorMap = new Map(floors.map((f) => [f.id, f]));
  return rooms
    .map((r) => {
      const f = floorMap.get(r.floor);
      const where = [f?.building_code, f?.name].filter(Boolean).join(" ");
      return { id: r.id, label: where ? `${where} · ${r.name}` : r.name };
    })
    .sort((a, b) => a.label.localeCompare(b.label));
}

function RoomSelect({
  id,
  value,
  choices,
  onChange,
}: {
  id: string;
  value: number | null;
  choices: RoomChoice[];
  onChange: (id: number | null) => void;
}) {
  const { t } = useTranslation();
  return (
    <select
      id={id}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      className={inputCls}
    >
      <option value="">{t("Choose a room")}</option>
      {choices.map((c) => (
        <option key={c.id} value={c.id}>
          {c.label}
        </option>
      ))}
    </select>
  );
}

/** Loads an image through the API (session cookie) as an object URL. */
function useBlobUrl(load: () => Promise<Blob>, deps: unknown[]): { url: string | null; failed: boolean } {
  const [state, setState] = useState<{ url: string | null; failed: boolean }>({ url: null, failed: false });
  useEffect(() => {
    let cancelled = false;
    let created: string | null = null;
    setState((s) => ({ ...s, failed: false }));
    load()
      .then((blob) => {
        created = URL.createObjectURL(blob);
        if (cancelled) URL.revokeObjectURL(created);
        else setState({ url: created, failed: false });
      })
      .catch(() => {
        if (!cancelled) setState({ url: null, failed: true });
      });
    return () => {
      cancelled = true;
      if (created) URL.revokeObjectURL(created);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}

/** Preview image (1-bit PNG, scaled with crisp pixels); click enlarges. */
function Preview({
  load,
  deps,
  alt,
  enlargeable = true,
}: {
  load: () => Promise<Blob>;
  deps: unknown[];
  alt: string;
  enlargeable?: boolean;
}) {
  const { t } = useTranslation();
  const { url, failed } = useBlobUrl(load, deps);
  const [big, setBig] = useState(false);
  if (failed) return <p className="text-xs text-slate-500 dark:text-slate-300">{t("Preview not available.")}</p>;
  if (!url) return <div className="h-16 w-28 animate-pulse rounded bg-slate-200 dark:bg-slate-700" aria-hidden />;
  const img = (cls: string) => (
    <img src={url} alt={alt} className={`${cls} border border-slate-300 bg-white dark:border-slate-600`} style={{ imageRendering: "pixelated" }} />
  );
  if (!enlargeable) return img("max-w-full");
  return (
    <>
      <button type="button" onClick={() => setBig(true)} className="block rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500" aria-label={t("Enlarge preview")}>
        {img("max-h-24 w-auto")}
      </button>
      <BottomSheet open={big} title={alt} onClose={() => setBig(false)}>
        {img("w-full")}
      </BottomSheet>
    </>
  );
}

/** Round 44 px icon-only variant of the form buttons (label via aria-label/title). */
const iconOnly = "w-11 !px-0";

const BOARD_W = 1920;
const BOARD_H = 1080;

/** Live preview of a board (staff or items): the real screen (non-interactive) in a
 *  1920×1080 box scaled to the card width. It follows the admin page's own
 *  appearance (the chosen theme only applies on the screen itself). */
function BoardPreview({ display, stamp }: { display: DoorDisplay; stamp: number }) {
  const { t } = useTranslation();
  const { data, error } = useFetch(
    () => desksApi.boardPreview(display.id),
    [display.id, stamp, display.theme, display.content],
  );
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const scale = width / BOARD_W;
  return (
    <div className="w-full min-w-full basis-full">
      <div
        ref={box}
        className="w-full overflow-hidden rounded border border-slate-300 bg-slate-100 dark:border-slate-600 dark:bg-slate-800"
        // Width is fixed by the card; the height follows from the ratio only.
        // A height derived from the measured width made aspect-ratio derive
        // the width from that height, shrinking the box by its border on
        // every measure until it vanished.
        style={{ aspectRatio: `${BOARD_W} / ${BOARD_H}` }}
      >
        {error ? (
          <p className="p-3 text-xs text-slate-500 dark:text-slate-300">{t("Preview not available.")}</p>
        ) : data && width > 0 ? (
          <div aria-label={t("Preview of {{name}}", { name: display.name })} role="img">
            <div
              className="bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100"
              style={{ width: BOARD_W, height: BOARD_H, transform: `scale(${scale})`, transformOrigin: "top left" }}
              aria-hidden
            >
              {data.content === "items" ? (
                <ItemBoardScreen data={data} now={new Date()} interactive={false} />
              ) : (
                <BoardScreen data={data} now={new Date()} interactive={false} />
              )}
            </div>
          </div>
        ) : null}
      </div>
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-300">
        {t("Preview in this page's appearance; the screen uses the chosen theme.")}
      </p>
    </div>
  );
}

/** Admin "Verbindungen" > door displays (app admins): pair with the code the
 *  device shows (to a room or a single item), rename / retarget / revoke, see
 *  last contact and battery, and preview any room's sign without hardware.
 *  Large colour screens (`/board`) are paired as "Übersicht" (staff or item board). */
export function AdminDisplaysPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  if (user && !user.is_staff) {
    return <div className="py-10 text-center text-slate-600 dark:text-slate-300">{t("Not authorized.")}</div>;
  }
  return (
    <div>
      <h1 className="mb-3 text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100">{t("Administration")}</h1>
      <AdminTabs />
      <Displays />
    </div>
  );
}

function Displays() {
  const { t } = useTranslation();
  const toast = useToast();
  const confirm = useConfirm();
  const [reload, setReload] = useState(0);
  // Bumped by "Refresh": reloads the list and every preview image.
  const [stamp, setStamp] = useState(0);
  const [pairing, setPairing] = useState(false);
  const [editing, setEditing] = useState<DoorDisplay | null>(null);
  // Previews stay closed until asked for: a long list stays scannable and
  // nothing is rendered or fetched for closed cards.
  const [openPreviews, setOpenPreviews] = useState<Set<number>>(() => new Set());
  const togglePreview = (id: number) =>
    setOpenPreviews((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const { data, error } = useFetch(
    async () => {
      const [displays, rooms, floors] = await Promise.all([desksApi.displays(), desksApi.rooms(), desksApi.floors()]);
      return { displays, choices: roomChoices(rooms, floors) };
    },
    [reload],
  );

  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading />;
  const { displays, choices } = data;
  const now = Date.now();

  async function revoke(d: DoorDisplay) {
    const ok = await confirm({
      title: t("Remove door display"),
      message: t("Remove door display? The device shows a pairing code again afterwards."),
      confirmLabel: t("Remove"),
      danger: true,
    });
    if (!ok) return;
    try {
      await desksApi.deleteDisplay(d.id);
      toast.success(t("Door display removed."));
      setReload((n) => n + 1);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    }
  }

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className={sectionTitleCls}>{t("Door displays")}</h2>
          <p className="max-w-prose text-sm text-slate-600 dark:text-slate-300">
            {t("E-ink signs at room doors show the room's current state. A new sign shows a pairing code: enter it here and choose its room or item. A large colour screen showing the page /board is paired the same way, as “Overview”.")}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={secondaryBtn}
            onClick={() => {
              setStamp((n) => n + 1);
              setReload((n) => n + 1);
            }}
          >
            <RefreshCw className="h-4 w-4" aria-hidden />
            {t("Refresh")}
          </button>
          <button type="button" className={primaryBtn} onClick={() => setPairing(true)}>
            {t("Pair display")}
          </button>
        </div>
      </div>

      {displays.length === 0 ? (
        <Empty label={t("No door displays paired yet.")} />
      ) : (
        <ul className="flex flex-col gap-3">
          {displays.map((d) => {
            const stale = !d.last_seen_at || now - new Date(d.last_seen_at).getTime() > STALE_MS;
            const where = d.room ? [d.room.building, d.room.floor].filter(Boolean).join(" ") : "";
            const isBoard = d.kind === "board";
            const previewOpen = openPreviews.has(d.id);
            const target = isBoard
              ? `${d.content === "items" ? t("Items overview") : t("Board overview")} · ${d.pools.map((p) => p.name).join(", ")}`
              : d.resource
              ? `${d.resource.product_title} · ${d.resource.inventory_number}`
              : d.room
                ? where
                  ? `${where} · ${d.room.name}`
                  : d.room.name
                : "";
            return (
              <li key={d.id} className="flex flex-wrap items-start gap-4 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
                <div className="min-w-[15rem] flex-1">
                  <p className="font-semibold text-slate-900 dark:text-slate-100">{d.name}</p>
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    {target}
                  </p>
                  <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm text-slate-700 dark:text-slate-200">
                    {!isBoard && (
                      <>
                        <dt className="text-slate-500 dark:text-slate-300">{t("Pool")}</dt>
                        <dd>{d.pool_name ?? "—"}</dd>
                        <dt className="text-slate-500 dark:text-slate-300">{t("Panel")}</dt>
                        <dd>{d.panel}″</dd>
                      </>
                    )}
                    <dt className="text-slate-500 dark:text-slate-300">{t("Last contact")}</dt>
                    <dd className="flex flex-wrap items-center gap-2">
                      {d.last_seen_at ? relativeTime(d.last_seen_at, now) : t("never")}
                      {stale && (
                        <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-900 dark:bg-amber-900/40 dark:text-amber-200">
                          {t("No recent contact")}
                        </span>
                      )}
                    </dd>
                    {!isBoard && (
                      <>
                        <dt className="text-slate-500 dark:text-slate-300">{t("Battery")}</dt>
                        <dd>{d.battery_mv == null ? "—" : `${(d.battery_mv / 1000).toFixed(1)} V`}</dd>
                        <dt className="text-slate-500 dark:text-slate-300">{t("Firmware")}</dt>
                        <dd>{d.firmware || "—"}</dd>
                      </>
                    )}
                  </dl>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={`${secondaryBtn} ${iconOnly}`}
                    aria-expanded={previewOpen}
                    aria-controls={`display-preview-${d.id}`}
                    aria-label={previewOpen ? t("Hide preview") : t("Show preview")}
                    title={previewOpen ? t("Hide preview") : t("Show preview")}
                    onClick={() => togglePreview(d.id)}
                  >
                    {previewOpen ? <EyeOff className="h-4 w-4" aria-hidden /> : <Eye className="h-4 w-4" aria-hidden />}
                  </button>
                  <button
                    type="button"
                    className={`${secondaryBtn} ${iconOnly}`}
                    aria-label={t("Edit")}
                    title={t("Edit")}
                    onClick={() => setEditing(d)}
                  >
                    <Pencil className="h-4 w-4" aria-hidden />
                  </button>
                  <button
                    type="button"
                    className={`${dangerBtn} ${iconOnly}`}
                    aria-label={t("Remove")}
                    title={t("Remove")}
                    onClick={() => void revoke(d)}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden />
                  </button>
                </div>
                {previewOpen && (
                  <div id={`display-preview-${d.id}`} className="w-full min-w-full basis-full">
                    {isBoard ? (
                      <BoardPreview display={d} stamp={stamp} />
                    ) : (
                      <Preview
                        load={() => desksApi.displayPreviewUrl(d.id)}
                        deps={[d.id, d.room?.id, d.resource?.id, stamp]}
                        alt={t("Preview of {{name}}", { name: d.name })}
                      />
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <RoomPreviewSection choices={choices} />

      <BottomSheet open={pairing} title={t("Pair display")} onClose={() => setPairing(false)}>
        <PairForm
          choices={choices}
          onClose={() => setPairing(false)}
          onDone={() => {
            setPairing(false);
            setReload((n) => n + 1);
          }}
        />
      </BottomSheet>
      <BottomSheet open={!!editing} title={editing?.kind === "board" ? t("Edit board") : t("Edit door display")} onClose={() => setEditing(null)}>
        {editing && (
          <EditForm
            key={editing.id}
            display={editing}
            choices={choices}
            onClose={() => setEditing(null)}
            onDone={() => {
              setEditing(null);
              setReload((n) => n + 1);
            }}
          />
        )}
      </BottomSheet>
    </div>
  );
}

type TargetKind = "room" | "resource" | "board";
type BoardTheme = "light" | "dark" | "auto";
type BoardContent = "staff" | "items";

interface Target {
  kind: TargetKind;
  room: number | null;
  resource: number | null;
  /** Label of the chosen item; kept here so it survives a room/item toggle. */
  resourceLabel: string | null;
  /** Board ("Übersicht"): what it lists, colour scheme. */
  content: BoardContent;
  theme: BoardTheme;
  /** Staff board: departments and the groups whose members are listed. */
  pools: number[];
  groups: number[];
  /** Item board: lending pools (kept apart from the departments so a content toggle loses nothing). */
  itemPools: number[];
}

/** Searchable list of items usable on site without hand-out (server search). */
function ItemPicker({
  id,
  value,
  selectedLabel,
  onChange,
}: {
  id: string;
  value: number | null;
  /** Label of the selected item (it may not be part of the current results). */
  selectedLabel: string | null;
  onChange: (id: number | null, label: string) => void;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  useEffect(() => {
    const h = window.setTimeout(() => setTerm(search.trim()), 250);
    return () => window.clearTimeout(h);
  }, [search]);
  const { data, error } = useFetch(() => desksApi.displayResources(term), [term]);
  return (
    <div>
      <input
        id={id}
        type="search"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder={t("Search item")}
        autoComplete="off"
        className={inputCls}
        aria-describedby={`${id}-selected`}
      />
      <p id={`${id}-selected`} className="mt-1 text-xs text-slate-500 dark:text-slate-300">
        {value !== null && selectedLabel
          ? t("Selected: {{item}}", { item: selectedLabel })
          : t("No item selected.")}
      </p>
      {error ? (
        <ErrorBox message={error} />
      ) : !data ? (
        <Loading />
      ) : data.length === 0 ? (
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{t("No matching items.")}</p>
      ) : (
        <ul className="mt-2 max-h-56 overflow-y-auto rounded-md border border-slate-200 dark:border-slate-700">
          {data.map((r) => {
            const text = `${r.product_title} · ${r.inventory_number}`;
            const selected = r.id === value;
            return (
              <li key={r.id}>
                <button
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onChange(r.id, text)}
                  className={`flex w-full flex-wrap items-baseline justify-between gap-x-3 px-3 py-2 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand-500 ${
                    selected
                      ? "bg-brand-100 font-semibold text-slate-900 dark:bg-brand-900/40 dark:text-slate-100"
                      : "text-slate-800 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-800"
                  }`}
                >
                  <span>{text}</span>
                  <span className="text-xs text-slate-500 dark:text-slate-300">{r.pool_name}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

const toggleId = (ids: number[], id: number) => (ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id]);

/** Fields of a board: content (staff | items); for staff departments
 *  (checkboxes) and the groups whose members appear, for items lending
 *  pools; theme. */
function BoardFields({ idPrefix, target, onChange }: { idPrefix: string; target: Target; onChange: (t: Target) => void }) {
  const { t } = useTranslation();
  const { data, error } = useFetch(() => desksApi.boardOptions(), []);
  // Drop selected pools that are not offered (e.g. switched off), so they
  // neither count for validity nor linger until submit.
  useEffect(() => {
    if (!data) return;
    const lending = new Set(data.lending_pools.map((p) => p.id));
    const staff = new Set(data.pools.map((p) => p.id));
    const itemPools = target.itemPools.filter((id) => lending.has(id));
    const pools = target.pools.filter((id) => staff.has(id));
    if (itemPools.length !== target.itemPools.length || pools.length !== target.pools.length) {
      onChange({ ...target, itemPools, pools });
    }
  }, [data, target, onChange]);
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading />;
  const items = target.content === "items";
  const pools = items ? data.lending_pools : data.pools;
  const selected = items ? target.itemPools : target.pools;
  const toggle = (id: number) =>
    onChange(items ? { ...target, itemPools: toggleId(target.itemPools, id) } : { ...target, pools: toggleId(target.pools, id) });
  return (
    <>
      <div>
        <span className={labelCls} id={`${idPrefix}-content`}>{t("Content")}</span>
        <SegmentedControl
          size="md"
          ariaLabel={t("Content")}
          value={target.content}
          onChange={(v) => onChange({ ...target, content: v as BoardContent })}
          options={[
            { value: "staff" as BoardContent, label: t("Staff") },
            { value: "items" as BoardContent, label: t("Items") },
          ]}
          className="w-full sm:w-max"
        />
      </div>
      <fieldset>
        <legend className={labelCls}>{items ? t("Lending pools") : t("Departments")}</legend>
        {pools.length === 0 ? (
          <p className="text-sm text-slate-600 dark:text-slate-300">
            {items ? t("No lending pools available.") : t("No desk departments available.")}
          </p>
        ) : (
          <div className="flex flex-col">
            {pools.map((p) => (
              <label key={p.id} className="flex min-h-[44px] items-center gap-3 text-sm text-slate-800 dark:text-slate-200">
                <input type="checkbox" className="h-5 w-5" checked={selected.includes(p.id)} onChange={() => toggle(p.id)} />
                {p.name}
              </label>
            ))}
          </div>
        )}
      </fieldset>
      {!items && (
        <AccessGroupPicker
          legend={t("Groups")}
          hint={t("Only members of these groups appear by name; guests and other people do not.")}
          groups={data.groups}
          selected={target.groups}
          onToggle={(id) => onChange({ ...target, groups: toggleId(target.groups, id) })}
          emptyText={t("No group selected")}
        />
      )}
      <div>
        <span className={labelCls} id={`${idPrefix}-theme`}>{t("Colour scheme")}</span>
        <SegmentedControl
          size="md"
          ariaLabel={t("Colour scheme")}
          value={target.theme}
          onChange={(v) => onChange({ ...target, theme: v as BoardTheme })}
          options={[
            { value: "light" as BoardTheme, label: t("Light") },
            { value: "dark" as BoardTheme, label: t("Dark") },
            { value: "auto" as BoardTheme, label: t("Automatic") },
          ]}
          className="w-full sm:w-max"
        />
      </div>
    </>
  );
}

/** Target switch (room | item | overview) with the matching picker. */
function TargetFields({
  idPrefix,
  target,
  onChange,
  choices,
  allowBoard = false,
}: {
  idPrefix: string;
  target: Target;
  onChange: (t: Target) => void;
  choices: RoomChoice[];
  /** Offer "Übersicht" (pairing only: a sign's kind never changes). */
  allowBoard?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <>
      {(allowBoard || target.kind !== "board") && (
      <div>
        <span className={labelCls} id={`${idPrefix}-kind`}>{t("Target")}</span>
        <SegmentedControl
          size="md"
          ariaLabel={t("Target")}
          value={target.kind}
          onChange={(v) => onChange({ ...target, kind: v as TargetKind })}
          options={[
            { value: "room" as TargetKind, label: t("Room") },
            { value: "resource" as TargetKind, label: t("Item") },
            ...(allowBoard ? [{ value: "board" as TargetKind, label: t("Board overview") }] : []),
          ]}
          className="w-full sm:w-max"
        />
      </div>
      )}
      {target.kind === "board" ? (
        <BoardFields idPrefix={idPrefix} target={target} onChange={onChange} />
      ) : target.kind === "room" ? (
        <div>
          <label htmlFor={`${idPrefix}-room`} className={labelCls}>{t("Room")}</label>
          <RoomSelect id={`${idPrefix}-room`} value={target.room} choices={choices} onChange={(room) => onChange({ ...target, room })} />
        </div>
      ) : (
        <div>
          <label htmlFor={`${idPrefix}-item`} className={labelCls}>{t("Item")}</label>
          <ItemPicker
            id={`${idPrefix}-item`}
            value={target.resource}
            selectedLabel={target.resourceLabel}
            onChange={(resource, resourceLabel) => onChange({ ...target, resource, resourceLabel })}
          />
        </div>
      )}
    </>
  );
}

const targetReady = (tg: Target) =>
  tg.kind === "board"
    ? tg.content === "items"
      ? tg.itemPools.length > 0
      : tg.pools.length > 0 && tg.groups.length > 0
    : tg.kind === "room"
      ? tg.room !== null
      : tg.resource !== null;

function PairForm({ choices, onClose, onDone }: { choices: RoomChoice[]; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const [code, setCode] = useState("");
  const [target, setTarget] = useState<Target>({
    kind: "room",
    room: null,
    resource: null,
    resourceLabel: null,
    content: "staff",
    pools: [],
    groups: [],
    itemPools: [],
    theme: "auto",
  });
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  // The backend normalises case, spaces and dashes; 8 characters are needed.
  const normalized = code.replace(/[\s-]/g, "");
  const valid = normalized.length === 8 && targetReady(target);

  async function submit() {
    if (!valid) return;
    setBusy(true);
    try {
      const nm = name.trim() || undefined;
      await desksApi.claimDisplay(
        target.kind === "board"
          ? {
              code: normalized,
              name: nm,
              kind: "board",
              content: target.content,
              theme: target.theme,
              ...(target.content === "items"
                ? { pools: target.itemPools, groups: [] }
                : { pools: target.pools, groups: target.groups }),
            }
          : {
              code: normalized,
              ...(target.kind === "room" ? { room: target.room! } : { resource: target.resource! }),
              name: nm,
            },
      );
      toast.success(t("Door display paired."));
      onDone();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="flex flex-col gap-4">
        <div>
          <label htmlFor="display-code" className={labelCls}>{t("Pairing code")}</label>
          <input
            id="display-code"
            required
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            maxLength={12}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="XXXX-XXXX"
            className={`${inputCls} font-mono uppercase tracking-widest`}
            aria-describedby="display-code-hint"
          />
          <p id="display-code-hint" className="mt-1 text-xs text-slate-500 dark:text-slate-300">
            {t("The 8-character code shown on the display (XXXX-XXXX).")}
          </p>
        </div>
        <TargetFields idPrefix="display" target={target} onChange={setTarget} choices={choices} allowBoard />
        <div>
          <label htmlFor="display-name" className={labelCls}>{t("Name (optional)")}</label>
          <input id="display-name" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} className={inputCls} />
        </div>
      </div>
      <div className="mt-5 flex flex-wrap gap-2">
        <button type="submit" disabled={busy || !valid} className={primaryBtn}>{t("Pair display")}</button>
        <button type="button" onClick={onClose} className={secondaryBtn}>{t("Cancel")}</button>
      </div>
    </form>
  );
}

function EditForm({ display, choices, onClose, onDone }: { display: DoorDisplay; choices: RoomChoice[]; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const [name, setName] = useState(display.name);
  const [target, setTarget] = useState<Target>({
    kind: display.kind === "board" ? "board" : display.target_kind,
    content: display.content,
    pools: display.content === "staff" ? display.pools.map((p) => p.id) : [],
    groups: display.groups.map((g) => g.id),
    itemPools: display.content === "items" ? display.pools.map((p) => p.id) : [],
    theme: display.theme,
    room: display.room?.id ?? null,
    resource: display.resource?.id ?? null,
    resourceLabel: display.resource
      ? `${display.resource.product_title} · ${display.resource.inventory_number}`
      : null,
  });
  const [busy, setBusy] = useState(false);
  // Keep the current room selectable even if the room list lacks it.
  const options =
    !display.room || choices.some((c) => c.id === display.room!.id)
      ? choices
      : [{ id: display.room.id, label: display.room.name }, ...choices];
  const valid = targetReady(target);

  async function submit() {
    if (!valid) return;
    setBusy(true);
    try {
      const changes: Parameters<typeof desksApi.updateDisplay>[1] = {};
      if (name.trim() && name.trim() !== display.name) changes.name = name.trim();
      if (target.kind === "board") {
        // Only pools still offered (a switched-off one is rejected). The
        // pools always go along with the content (required when it changes).
        const options = await desksApi.boardOptions();
        const items = target.content === "items";
        const offered = (items ? options.lending_pools : options.pools).map((p) => p.id);
        changes.content = target.content;
        changes.pools = (items ? target.itemPools : target.pools).filter((id) => offered.includes(id));
        changes.groups = items ? [] : target.groups;
        changes.theme = target.theme;
      } else if (target.kind === "room" && (display.target_kind !== "room" || target.room !== display.room?.id)) {
        changes.room = target.room;
        changes.resource = null;
      } else if (target.kind === "resource" && (display.target_kind !== "resource" || target.resource !== display.resource?.id)) {
        changes.resource = target.resource;
        changes.room = null;
      }
      if (Object.keys(changes).length) await desksApi.updateDisplay(display.id, changes);
      toast.success(display.kind === "board" ? t("Board saved.") : t("Door display saved."));
      onDone();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("The request failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="flex flex-col gap-4">
        <div>
          <label htmlFor="edit-display-name" className={labelCls}>{t("Name")}</label>
          <input id="edit-display-name" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} className={inputCls} />
        </div>
        <TargetFields idPrefix="edit-display" target={target} onChange={setTarget} choices={options} />
      </div>
      <div className="mt-5 flex flex-wrap gap-2">
        <button type="submit" disabled={busy || !valid} className={primaryBtn}>{t("Save")}</button>
        <button type="button" onClick={onClose} className={secondaryBtn}>{t("Cancel")}</button>
      </div>
    </form>
  );
}

/** Preview of a room's sign for a panel size, no hardware needed. */
function RoomPreviewSection({ choices }: { choices: RoomChoice[] }) {
  const { t } = useTranslation();
  const [room, setRoom] = useState<number | null>(null);
  const [panel, setPanel] = useState<DoorPanel>("5.79");
  return (
    <section className="mt-8" aria-labelledby="room-preview-title">
      <h3 id="room-preview-title" className={sectionTitleCls}>{t("Preview without a device")}</h3>
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
        {t("Shows how a room's sign looks on a display size.")}
      </p>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1 sm:max-w-sm">
          <label htmlFor="preview-room" className={labelCls}>{t("Room")}</label>
          <RoomSelect id="preview-room" value={room} choices={choices} onChange={setRoom} />
        </div>
        <div>
          <label htmlFor="preview-panel" className={labelCls}>{t("Panel")}</label>
          <select id="preview-panel" value={panel} onChange={(e) => setPanel(e.target.value as DoorPanel)} className={inputCls}>
            {PANELS.map((p) => (
              <option key={p} value={p}>{p}″</option>
            ))}
          </select>
        </div>
      </div>
      {room !== null && (
        <Preview
          key={`${room}-${panel}`}
          load={() => desksApi.roomDoorPreviewUrl(room, panel)}
          deps={[room, panel]}
          alt={t("Door sign preview")}
          enlargeable={false}
        />
      )}
    </section>
  );
}
