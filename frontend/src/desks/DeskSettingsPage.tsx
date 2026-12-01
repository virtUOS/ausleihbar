// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { Link, Navigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useAuth } from "../auth";
import { useFetch } from "../useFetch";
import { ErrorBox, Loading } from "../components/Status";
import { ApiError } from "../api";
import { useToast } from "../components/Toast";
import { WarningNotice } from "../components/WarningNotice";
import { ReorderControls } from "../components/ReorderControls";
import { desksApi } from "./api";
import { useDesks } from "./DesksLayout";
import { FeaturesList } from "./admin/FeaturesList";
import { NamePatternSection } from "./admin/NamePatternSection";
import { inputCls, labelCls, primaryBtn, secondaryBtn, sectionTitleCls } from "./components/formStyles";
import { btnIcon } from "./components/reservationActions";
import { pad2, weekdayName } from "./weekdays";
import type { BusinessHours, DeskSettings } from "./types";

const FIRST_HOUR = 6;
const LAST_HOUR = 20;
const hourOptions = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, i) => from + i);
const hh = (h: number) => `${pad2(h)}:00`;
const CYCLE_MONTHS = [1, 2, 3, 4, 6, 12];
const WINDOW_FIELDS = [
  "cycle_months", "transition_weeks", "advance_months", "advance_days", "advance_places",
] as const;
type WindowField = (typeof WINDOW_FIELDS)[number];
const MAX_PRESETS = 20;
const MAX_STATUS_LENGTH = 30;

/** The department's status texts members pick from (ordered): add, remove,
 *  reorder. Saved with the settings form. Texts are shown raw (never
 *  translated). */
function StatusPresetsField({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState("");
  const text = draft.trim();
  const duplicate = value.includes(text);
  const full = value.length >= MAX_PRESETS;
  const canAdd = !!text && !duplicate && !full;

  function add() {
    if (!canAdd) return;
    onChange([...value, text]);
    setDraft("");
  }
  function move(index: number, delta: number) {
    const to = index + delta;
    if (to < 0 || to >= value.length) return;
    const next = [...value];
    [next[index], next[to]] = [next[to], next[index]];
    onChange(next);
  }

  return (
    <section aria-labelledby="set-status">
      <h2 id="set-status" className={sectionTitleCls}>
        {t("Status texts")}
      </h2>
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
        {t(
          "Members with a booking today can show a short status to colleagues (e.g. “At lunch”). They pick one of these texts or type their own.",
        )}
      </p>
      {value.length > 0 ? (
        <ul className="mb-3 divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-700">
          {value.map((p, i) => (
            <li key={p} className="flex items-center justify-between gap-2 px-3 py-1.5 text-sm">
              <span className="min-w-0 break-words text-slate-800 dark:text-slate-100">{p}</span>
              <span className="flex shrink-0 items-center gap-1.5">
                <ReorderControls
                  label={p}
                  isFirst={i === 0}
                  isLast={i === value.length - 1}
                  onUp={() => move(i, -1)}
                  onDown={() => move(i, 1)}
                />
                <button
                  type="button"
                  onClick={() => onChange(value.filter((x) => x !== p))}
                  aria-label={t("Remove status text {{text}}", { text: p })}
                  className={btnIcon}
                >
                  <X aria-hidden className="h-4 w-4" />
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">{t("No status texts yet.")}</p>
      )}
      <label htmlFor="set-status-new" className={labelCls}>
        {t("New status text")}
      </label>
      <div className="flex flex-wrap items-start gap-2">
        <input
          id="set-status-new"
          type="text"
          value={draft}
          maxLength={MAX_STATUS_LENGTH}
          disabled={full}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Enter adds the text instead of submitting the whole settings form.
            if (e.key === "Enter") {
              e.preventDefault();
              add();
            }
          }}
          aria-describedby="set-status-hint"
          className={`${inputCls} min-w-0 flex-1 basis-48`}
        />
        <button type="button" onClick={add} disabled={!canAdd} className={secondaryBtn}>
          {t("Add")}
        </button>
      </div>
      <p id="set-status-hint" className="mt-1 text-xs text-slate-600 dark:text-slate-300">
        {full
          ? t("At most 20 texts are allowed.")
          : text && duplicate
            ? t("This text is already in the list.")
            : t("Up to 30 characters. Changes take effect when you save the settings.")}
      </p>
    </section>
  );
}

function NumberField({
  id,
  label,
  value,
  onChange,
  min = 0,
  max,
  error,
}: {
  error?: string;
  id: string;
  label: string;
  value: number;
  onChange: (n: number) => void;
  min?: number;
  max?: number;
}) {
  return (
    <div>
      <label htmlFor={id} className={labelCls}>
        {label}
      </label>
      <input
        id={id}
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        value={Number.isNaN(value) ? "" : value}
        onChange={(e) => onChange(e.target.value === "" ? NaN : Number(e.target.value))}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        className={inputCls}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

/** Department settings: enable, assistant group, business hours per weekday,
 *  grace periods and scarcity threshold per kind, retention. Below them the
 *  campus-wide settings: place name pattern (app admins) and equipment. */
export function DeskSettingsPage() {
  const { t } = useTranslation();
  const { pool, isAdmin } = useDesks();
  const { user } = useAuth();
  if (!isAdmin) return <Navigate to="/desks" replace />;
  const appAdmin = !!user?.is_staff;
  return (
    <div className="flex max-w-2xl flex-col gap-8">
      {appAdmin && (user?.desk_setup_pools?.length ?? 0) > 0 && (
        <p className="text-sm text-slate-600 dark:text-slate-300">
          <Link to="/desks/setup" className="font-medium text-slate-900 underline underline-offset-2 dark:text-slate-100">
            {t("Enable desksharing for another pool")}
          </Link>
        </p>
      )}
      <SettingsForm key={pool} pool={pool} />
      {appAdmin && <NamePatternSection />}
      <FeaturesList appAdmin={appAdmin} />
    </div>
  );
}

/** The settings of one department. `onSaved`: after a successful save (the
 *  setup page switches into the area once desksharing is on). */
export function SettingsForm({ pool, onSaved }: { pool: number; onSaved?: (s: DeskSettings) => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const { data, error } = useFetch(() => desksApi.settings(pool), [pool]);
  const groups = useFetch(() => desksApi.accessGroups(pool, "assistants"), [pool]);
  const [form, setForm] = useState<DeskSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  // Field-keyed messages from the server (booking window), cleared on edit.
  const [serverErrors, setServerErrors] = useState<Partial<Record<WindowField, string>>>({});

  useEffect(() => {
    if (data) setForm(data);
  }, [data]);

  if (error) return <ErrorBox message={error} />;
  if (!form || !groups.data) return <Loading />;

  const poolHasGroup = groups.data.some((g) => g.in_pool);
  const set = <K extends keyof DeskSettings>(key: K, value: DeskSettings[K]) => {
    setForm((f) => (f ? { ...f, [key]: value } : f));
    setServerErrors({});
  };

  function setDay(day: number, span: [number, number] | null) {
    const hours: BusinessHours = { ...(form as DeskSettings).business_hours };
    hours[String(day)] = span;
    set("business_hours", hours);
  }

  // Field-level validation (whole numbers; retention at least 1 day).
  const bad = (n: number, min: number, max: number) =>
    !Number.isInteger(n) || n < min || n > max;
  const errors: Partial<Record<keyof DeskSettings, string>> = {};
  for (const key of [
    "desk_grace_normal_min", "desk_grace_short_min", "room_grace_normal_min", "room_grace_short_min",
  ] as const) {
    if (bad(form[key], 0, 600)) errors[key] = t("Enter a whole number from {{min}} to {{max}}.", { min: 0, max: 600 });
  }
  for (const key of ["desk_scarcity_free_below", "room_scarcity_free_below"] as const) {
    if (bad(form[key], 0, 1000)) errors[key] = t("Enter a whole number from {{min}} to {{max}}.", { min: 0, max: 1000 });
  }
  if (bad(form.retention_days, 1, 3650)) {
    errors.retention_days = t("Enter a whole number from {{min}} to {{max}}.", { min: 1, max: 3650 });
  }
  // Booking window: same rules as the backend (`window_errors`).
  const range = (min: number, max: number) => t("Enter a whole number from {{min}} to {{max}}.", { min, max });
  if (bad(form.transition_weeks, 0, 26)) errors.transition_weeks = range(0, 26);
  else if (form.transition_weeks * 7 >= form.cycle_months * 28)
    errors.transition_weeks = t("The transition must be shorter than a cycle.");
  if (bad(form.advance_months, 1, 24)) errors.advance_months = range(1, 24);
  else if (form.advance_months < form.cycle_months)
    errors.advance_months = t("Advance booking must cover at least one cycle.");
  if (bad(form.advance_days, 1, 366)) errors.advance_days = range(1, 366);
  if (bad(form.advance_places, 1, 50)) errors.advance_places = range(1, 50);
  const numbersValid = Object.keys(errors).length === 0;
  const windowError = (key: WindowField) => errors[key] ?? serverErrors[key];

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!form) return;
    setSaving(true);
    setFieldError(null);
    setServerErrors({});
    try {
      const body: Partial<DeskSettings> = { ...form };
      delete body.pool; // read-only
      const saved = await desksApi.updateSettings(pool, body);
      setForm(saved);
      toast.success(t("Settings saved."));
      onSaved?.(saved);
    } catch (err) {
      const msg = err instanceof Error ? err.message : t("The request failed.");
      const data = err instanceof ApiError ? (err.data as Record<string, unknown> | undefined) : undefined;
      const byField: Partial<Record<WindowField, string>> = {};
      for (const key of WINDOW_FIELDS) {
        const value = data?.[key];
        const first = Array.isArray(value) ? value[0] : value;
        if (typeof first === "string") byField[key] = t(first);
      }
      setServerErrors(byField);
      setFieldError(msg);
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="flex flex-col gap-8">
      <section aria-labelledby="set-general">
        <h2 id="set-general" className={sectionTitleCls}>
          {t("Desksharing in this department")}
        </h2>
        <label className="mt-3 flex min-h-[44px] items-center gap-3 text-sm text-slate-900 dark:text-slate-100">
          <input
            type="checkbox"
            checked={form.enabled}
            disabled={!form.enabled && !poolHasGroup}
            onChange={(e) => set("enabled", e.target.checked)}
            className="h-5 w-5"
          />
          {t("Desksharing is enabled")}
        </label>
        {!poolHasGroup && !form.enabled && (
          <div className="mt-2">
            <WarningNotice
              message={t(
                "Enabling needs at least one access group on the department (pool). Add one in the pool settings first.",
              )}
            />
          </div>
        )}
        <div className="mt-4">
          <label htmlFor="set-assistants" className={labelCls}>
            {t("Assistant group")}
          </label>
          <select
            id="set-assistants"
            value={form.assistant_group ?? ""}
            onChange={(e) => set("assistant_group", e.target.value ? Number(e.target.value) : null)}
            className={inputCls}
          >
            <option value="">{t("No assistants")}</option>
            {/* "Alle Angemeldeten" is never an assistant group (refused on save). */}
            {groups.data.filter((g) => !g.system_all).map((g) => (
              <option key={g.id} value={g.id}>
                {g.name}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
            {t("Members may mark absences and book places for others.")}
          </p>
        </div>
      </section>

      <fieldset>
        <legend className={sectionTitleCls}>{t("Business hours")}</legend>
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
          {t("Whole hours between 06:00 and 20:00. Closed days cannot be booked.")}
        </p>
        <ul className="flex flex-col gap-2">
          {[0, 1, 2, 3, 4, 5, 6].map((day) => {
            const span = form.business_hours[String(day)] ?? null;
            const name = weekdayName(day, "long");
            return (
              <li
                key={day}
                className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-slate-200 p-3 dark:border-slate-700"
              >
                <span className="w-28 text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {name}
                </span>
                <label className="flex min-h-[44px] items-center gap-2 text-sm text-slate-700 dark:text-slate-200">
                  <input
                    type="checkbox"
                    checked={span !== null}
                    onChange={(e) => setDay(day, e.target.checked ? [8, 18] : null)}
                    className="h-5 w-5"
                  />
                  {t("Open")}
                </label>
                {span && (
                  <span className="flex items-center gap-2">
                    <select
                      aria-label={t("{{day}}: opens", { day: name })}
                      value={span[0]}
                      onChange={(e) => {
                        const from = Number(e.target.value);
                        setDay(day, [from, Math.max(from + 1, span[1])]);
                      }}
                      className={inputCls + " !w-auto"}
                    >
                      {hourOptions(FIRST_HOUR, LAST_HOUR - 1).map((h) => (
                        <option key={h} value={h}>
                          {hh(h)}
                        </option>
                      ))}
                    </select>
                    <span aria-hidden>–</span>
                    <select
                      aria-label={t("{{day}}: closes", { day: name })}
                      value={span[1]}
                      onChange={(e) => setDay(day, [span[0], Number(e.target.value)])}
                      className={inputCls + " !w-auto"}
                    >
                      {hourOptions(span[0] + 1, LAST_HOUR).map((h) => (
                        <option key={h} value={h}>
                          {hh(h)}
                        </option>
                      ))}
                    </select>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </fieldset>

      {(
        [
          ["desk", t("Desks"), "desk"],
          ["room", t("Meeting rooms"), "room"],
        ] as const
      ).map(([key, title]) => (
        <fieldset key={key}>
          <legend className={sectionTitleCls}>{title}</legend>
          <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-3">
            <NumberField
              id={`set-${key}-grace-normal`}
              label={t("Grace period, normal (minutes)")}
              value={form[`${key}_grace_normal_min`]}
              onChange={(n) => set(`${key}_grace_normal_min`, n)}
              error={errors[`${key}_grace_normal_min`]}
              max={600}
            />
            <NumberField
              id={`set-${key}-grace-short`}
              label={t("Grace period, scarce (minutes)")}
              value={form[`${key}_grace_short_min`]}
              onChange={(n) => set(`${key}_grace_short_min`, n)}
              error={errors[`${key}_grace_short_min`]}
              max={600}
            />
            <NumberField
              id={`set-${key}-scarcity`}
              label={t("Scarce when fewer than … are free")}
              value={form[`${key}_scarcity_free_below`]}
              onChange={(n) => set(`${key}_scarcity_free_below`, n)}
              error={errors[`${key}_scarcity_free_below`]}
              max={1000}
            />
          </div>
        </fieldset>
      ))}

      <section aria-labelledby="set-retention">
        <h2 id="set-retention" className={sectionTitleCls}>
          {t("Retention")}
        </h2>
        <div className="max-w-xs">
          <NumberField
            id="set-retention-days"
            label={t("Anonymise reservation holders after (days)")}
            value={form.retention_days}
            onChange={(n) => set("retention_days", n)}
            error={errors.retention_days}
            min={1}
            max={3650}
          />
        </div>
      </section>

      <section aria-labelledby="set-window">
        <h2 id="set-window" className={sectionTitleCls}>
          {t("Booking window")}
        </h2>
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
          {t(
            "Bookings are open until the end of the current cycle; in the transition weeks before the next cycle starts, that cycle opens too. Beyond that, each person may book a limited number of days in advance.",
          )}
        </p>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="set-cycle-months" className={labelCls}>
              {t("Cycle length (months)")}
            </label>
            <select
              id="set-cycle-months"
              value={form.cycle_months}
              onChange={(e) => set("cycle_months", Number(e.target.value))}
              aria-invalid={windowError("cycle_months") ? true : undefined}
              aria-describedby={windowError("cycle_months") ? "set-cycle-months-error" : undefined}
              className={inputCls}
            >
              {CYCLE_MONTHS.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
            {windowError("cycle_months") && (
              <p id="set-cycle-months-error" role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
                {windowError("cycle_months")}
              </p>
            )}
          </div>
          <NumberField
            id="set-transition-weeks"
            label={t("Transition before the next cycle (weeks)")}
            value={form.transition_weeks}
            onChange={(n) => set("transition_weeks", n)}
            error={windowError("transition_weeks")}
            max={26}
          />
          <NumberField
            id="set-advance-months"
            label={t("Advance booking up to (months ahead)")}
            value={form.advance_months}
            onChange={(n) => set("advance_months", n)}
            error={windowError("advance_months")}
            min={1}
            max={24}
          />
          <NumberField
            id="set-advance-days"
            label={t("Advance booking: days per person")}
            value={form.advance_days}
            onChange={(n) => set("advance_days", n)}
            error={windowError("advance_days")}
            min={1}
            max={366}
          />
          <NumberField
            id="set-advance-places"
            label={t("Advance booking: places per day")}
            value={form.advance_places}
            onChange={(n) => set("advance_places", n)}
            error={windowError("advance_places")}
            min={1}
            max={50}
          />
        </div>
      </section>

      <StatusPresetsField value={form.status_presets ?? []} onChange={(v) => set("status_presets", v)} />

      {fieldError && (
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          {fieldError}
        </p>
      )}
      <div>
        <button type="submit" disabled={saving || !numbersValid} className={primaryBtn}>
          {t("Save settings")}
        </button>
      </div>
    </form>
  );
}
