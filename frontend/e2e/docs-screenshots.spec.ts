// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

/** Screenshots for the project website (`website/bilder/`, English:
 *  `website/en/bilder/`), not a test.
 *
 *  Run via `scripts/docs-shots.sh` (brings up the isolated docs stack on
 *  :5183/:8011, seeds it with `seed_docs_demo --reset --language <lang>` and
 *  calls `npm run docs:shots` per language). The `docs-shots` project exists only with
 *  DOCS_SHOTS set, so a plain `npx playwright test` never picks this file up.
 *
 *  Env:
 *  - DOCS_SEED=<file>   seed summary JSON (last line of `seed_docs_demo`; required)
 *  - DOCS_SHOTS_ONLY=a,b  take only these shots (the others are skipped)
 *  - DOCS_SHOTS_LANG=de|en UI language (default: de); the seed must match
 *  - DOCS_SHOTS_DIR=<dir> output directory (default: ../website/bilder, for
 *    English ../website/en/bilder)
 *
 *  Signs in without Keycloak: `docs_session <user>` (guarded to the docs
 *  database) prints a session key that becomes the session cookie. Light
 *  theme, `de-DE` / `en-GB`; desktop 1440×900 @1.5 (most shots clipped to the centred
 *  content column), phone 390×844 @2. Dialogs are opened but never
 *  submitted; the next run reseeds anyway. */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { test, type Browser, type BrowserContext, type Locator, type Page } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../..");
const LANG = process.env.DOCS_SHOTS_LANG ?? "de";
if (LANG !== "de" && LANG !== "en") throw new Error(`DOCS_SHOTS_LANG must be de or en, not "${LANG}".`);
/** The German or the English variant of a UI label / demo text. */
const L = <T,>(de: T, en: T): T => (LANG === "en" ? en : de);
const OUT = path.resolve(
  process.env.DOCS_SHOTS_DIR ?? path.join(REPO, L("website/bilder", "website/en/bilder")),
);
const ONLY = (process.env.DOCS_SHOTS_ONLY ?? "").split(",").map((n) => n.trim()).filter(Boolean);
const LOCALE = L("de-DE", "en-GB");
const DESKTOP = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };
const PHONE_UA =
  "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36";
/** The app's content column is `max-w-3xl` (768 px) centred; desktop shots
 *  keep a margin around it instead of the empty sides of the 1440 viewport. */
const COLUMN_WIDTH = 896;
/** The docs backend (the door preview PNG is fetched from it directly). */
const BACKEND = "http://localhost:8011";
const COMPOSE = ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.docs.yml", "--profile", "docs"];

interface SeedSummary {
  users: Record<string, number>;
  pools: Record<string, number>;
  categories: Record<string, number>;
  products: Record<string, number>;
  resources: Record<string, { id: number; qr: string }>;
  sets: Record<string, number>;
  bookings: Record<string, string>;
  desks: {
    pool: number;
    floor: number;
    rooms: Record<string, number>;
    places: Record<string, { id: number; token: string }>;
    meeting_room: number;
  };
  displays: { room_sign_room: number; board_secret: string; item_sign_resource: number };
  lti: { pool: number };
  checkin_product: string;
}

/** Mika opted out of showing their name at desks: it must never appear in
 *  the desk overview or on the staff board. */
const HIDDEN_HOLDER = /Mika/;

function readSeed(): SeedSummary {
  const file = process.env.DOCS_SEED;
  if (!file) throw new Error("DOCS_SEED=<seed summary JSON file> is required (see scripts/docs-shots.sh).");
  return JSON.parse(fs.readFileSync(file, "utf8")) as SeedSummary;
}

test.use({ viewport: DESKTOP, deviceScaleFactor: 1.5, locale: LOCALE, colorScheme: "light" });

// ---------------------------------------------------------------- helpers

function docsManage(...args: string[]): string {
  return execFileSync("docker", [...COMPOSE, "exec", "-T", "docs-backend", "python", "manage.py", ...args], {
    cwd: REPO,
  })
    .toString()
    .trim();
}

let cookieName: string | null = null;

/** A browser context signed in as `username` (docs DB session cookie). */
async function asUser(browser: Browser, username: string, phone = false): Promise<BrowserContext> {
  cookieName ??= docsManage("docs_session", "--cookie-name");
  const context = await browser.newContext(
    phone
      ? {
          viewport: PHONE,
          deviceScaleFactor: 2,
          isMobile: true,
          hasTouch: true,
          userAgent: PHONE_UA,
          locale: LOCALE,
          colorScheme: "light",
        }
      : { viewport: DESKTOP, deviceScaleFactor: 1.5, locale: LOCALE, colorScheme: "light" },
  );
  context.setDefaultTimeout(15_000);
  await context.addCookies([
    { name: cookieName, value: docsManage("docs_session", username), domain: "localhost", path: "/" },
  ]);
  await context.addInitScript((lang) => {
    try {
      // UI language (i18next detector) — the API follows Accept-Language.
      localStorage.setItem("i18nextLng", lang);
    } catch {
      /* ignore */
    }
  }, LANG);
  return context;
}

/** Settled page: fonts loaded, no running finite animations, a short pause
 *  for layout transitions. */
async function settle(page: Page, ms = 600) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(ms);
  await page
    .evaluate(() =>
      Promise.all(
        document
          .getAnimations()
          .filter((a) => {
            const timing = a.effect?.getComputedTiming();
            return timing && timing.endTime !== Infinity && a.playState === "running";
          })
          .map((a) => a.finished.catch(() => undefined)),
      ).then(() => undefined),
    )
    .catch(() => undefined);
  await page.waitForTimeout(150);
}

/** Caret, toasts and the Vite dev overlay never belong in a picture. */
const HIDE_TRANSIENT = `
  *, *::before, *::after { caret-color: transparent !important; }
  div[aria-live="polite"].fixed { display: none !important; }
  vite-error-overlay { display: none !important; }
`;

/** Wait until no loading indicator is left in the main area. */
async function loaded(page: Page) {
  await page.waitForLoadState("networkidle").catch(() => undefined);
  await page
    .waitForFunction(() => !/(Lädt|Laden|Loading)…/.test(document.querySelector("main")?.textContent ?? ""), null, {
      timeout: 10_000,
    })
    .catch(() => undefined);
}

interface ShotOptions {
  /** Shoot the region of this element (plus `pad` around it). */
  element?: Locator;
  /** Extend the region downwards to the bottom of this element. */
  until?: Locator;
  /** End the region at the top of this element instead. */
  before?: Locator;
  pad?: number;
  /** Region spans the content column horizontally (element shots). */
  column?: boolean;
  /** Full viewport instead of the content column. */
  full?: boolean;
  /** Content column from the current scroll position, this high (default: viewport). */
  height?: number;
}

/** Public placeholder host shown instead of the docs stack's localhost URLs. */
const PUBLIC_ORIGIN = "https://ausleihbar.example.org";

async function shot(page: Page, name: string, opts: ShotOptions = {}) {
  await loaded(page);
  await page.mouse.move(0, 0);
  await page.addStyleTag({ content: HIDE_TRANSIENT });
  await page.evaluate((origin) => {
    (document.activeElement as HTMLElement | null)?.blur?.();
    // Mail previews and links print the docs stack's URL; show a public one.
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.nodeValue?.includes("localhost:")) {
        node.nodeValue = node.nodeValue.replace(/https?:\/\/localhost:\d+/g, origin);
      }
    }
  }, PUBLIC_ORIGIN);
  await settle(page);
  const viewport = page.viewportSize()!;
  const columnX = (viewport.width - COLUMN_WIDTH) / 2;
  const scrollY = await page.evaluate(() => window.scrollY);
  let clip: { x: number; y: number; width: number; height: number } | undefined;
  let fullPage = false;
  if (opts.element) {
    const pad = opts.pad ?? 16;
    const box = await docBox(opts.element);
    let bottom = opts.before ? (await docBox(opts.before)).y - 8 : box.y + box.height + pad;
    if (opts.until) {
      const u = await docBox(opts.until);
      bottom = Math.max(bottom, u.y + u.height + pad);
    }
    const top = Math.max(0, box.y - pad);
    const x = opts.column && viewport.width > COLUMN_WIDTH ? columnX : Math.max(0, box.x - pad);
    const width = opts.column && viewport.width > COLUMN_WIDTH ? COLUMN_WIDTH : Math.min(viewport.width - x, box.width + 2 * pad);
    if (top >= scrollY && bottom <= scrollY + viewport.height) {
      // Already in view (open menus close on scroll): clip the viewport.
      clip = { x, y: top - scrollY, width, height: bottom - top };
    } else {
      // Taller than the viewport: a full-page capture renders sticky bars at
      // the current scroll position, so scroll to the top first.
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.waitForTimeout(150);
      clip = { x, y: top, width, height: bottom - top };
      fullPage = true;
    }
  } else if (!opts.full && viewport.width > COLUMN_WIDTH) {
    let height = Math.min(opts.height ?? viewport.height, viewport.height);
    // Never cut through the footer: stop above it when it is only half in view.
    const footer = await page.evaluate(() => {
      const r = document.querySelector("footer")?.getBoundingClientRect();
      return r ? { top: r.top, bottom: r.bottom } : null;
    });
    if (footer && footer.top < height && footer.bottom > height) height = Math.floor(footer.top);
    clip = { x: columnX, y: 0, width: COLUMN_WIDTH, height };
  }
  const png = await page.screenshot({ animations: "disabled", clip, fullPage });
  const file = path.join(OUT, `${name}.png`);
  fs.writeFileSync(file, png);
  console.log(`  ${name}.png  ${Math.round(png.length / 1024)} KB`);
}

/** Bounding box in document coordinates (independent of the scroll position). */
async function docBox(locator: Locator) {
  await locator.first().waitFor();
  return locator.first().evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
  });
}

/** The booking calendar card on a product or set page. */
const bookingCard = (page: Page) =>
  page.getByText(L("Verfügbarkeit & Buchung", "Availability & booking"), { exact: true }).locator("xpath=ancestor::section[1]");

/** Open a kebab menu. It closes on scroll, so scroll it into view first
 *  (Playwright's own scroll-into-view during the click would close it). */
async function openMenu(page: Page, trigger: Locator, scroll = true) {
  if (scroll) await scrollTo(page, trigger, 300);
  await page.waitForTimeout(300);
  await trigger.click();
  await page.getByRole("menu").waitFor();
}

/** Scroll so that `locator` sits `offset` px below the top of the viewport. */
async function scrollTo(page: Page, locator: Locator, offset = 24) {
  const box = await docBox(locator);
  await page.evaluate((y) => window.scrollTo(0, y), Math.max(0, box.y - offset));
}

const isoDay = (offset: number) => {
  const d = new Date();
  d.setHours(12, 0, 0, 0);
  d.setDate(d.getDate() + offset);
  return d;
};
const isWeekend = (d: Date) => d.getDay() === 0 || d.getDay() === 6;
/** The first weekday at least `offset` days ahead. */
function workday(offset: number): Date {
  let d = isoDay(offset);
  while (isWeekend(d)) d = new Date(d.getTime() + 86_400_000);
  return d;
}
/** Long date as the calendars use it in aria-labels ("27. Oktober 2026" /
 *  "27 October 2026" with the en-GB locale). */
const longDate = (d: Date) =>
  LANG === "en"
    ? d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })
    : `${d.getDate()}. ${d.toLocaleDateString("de-DE", { month: "long" })} ${d.getFullYear()}`;

/** The start page headline "<greeting>, <first name>!" — matched without the
 *  greeting word itself, which may differ between the languages. */
const greeting = (name: string) => new RegExp(`^\\S+, ${name}!$`);

/** Click a calendar day (switching months forward if needed). */
async function pickDay(scope: Locator, d: Date) {
  const day = scope.locator(`button[aria-label*="${longDate(d)}"]`);
  for (let i = 0; i < 3 && !(await day.count()); i++) {
    await scope.getByRole("button", { name: L("Nächster Monat", "Next month") }).click();
  }
  await day.first().click();
}

// ---------------------------------------------------------------- the run

test("website screenshots", async ({ browser }) => {
  test.setTimeout(15 * 60_000);
  fs.mkdirSync(OUT, { recursive: true });
  const seed = readSeed();
  const failures: string[] = [];
  const contexts: BrowserContext[] = [];

  /** One shot: skipped unless selected via DOCS_SHOTS_ONLY; a failure is
   *  reported at the end instead of stopping the whole run. */
  const take = async (names: string | string[], page: Page, fn: () => Promise<void>) => {
    const list = Array.isArray(names) ? names : [names];
    if (ONLY.length && !list.some((n) => ONLY.includes(n))) return;
    try {
      await fn();
    } catch (err) {
      const message = err instanceof Error ? err.message.split("\n").slice(0, 3).join(" ") : String(err);
      failures.push(`${list.join("/")}: ${message}`);
      console.log(`  ✗ ${list.join("/")} failed: ${message}`);
    } finally {
      await page.keyboard.press("Escape").catch(() => undefined);
    }
  };
  const want = (name: string) => !ONLY.length || ONLY.includes(name);
  const open = async (user: string, phone = false) => {
    const context = await asUser(browser, user, phone);
    contexts.push(context);
    return context.newPage();
  };
  const go = async (page: Page, url: string, text: string | RegExp) => {
    await page.goto(url);
    await page.getByText(text).filter({ visible: true }).first().waitFor({ timeout: 20_000 });
    await loaded(page);
  };
  const b = seed.bookings;

  try {
    // ------------------------------------------------ borrower (Alex)
    const alex = await open("alex");

    await take("start", alex, async () => {
      await go(alex, "/", greeting("Alex"));
      await alex.getByText(L("Gerade beliebt", "Popular right now")).waitFor();
      await shot(alex, "start");
    });

    await take("kategorie", alex, async () => {
      await go(alex, `/categories/${seed.categories["foto-video"]}`, "Sony Alpha 7 IV");
      await shot(alex, "kategorie");
    });

    await take("suche", alex, async () => {
      await go(alex, `/search?q=${L("Kamera", "camera")}`, "Sony Alpha 7 IV");
      await shot(alex, "suche");
    });

    await take(["produkt", "produkt-kalender"], alex, async () => {
      await go(alex, `/products/${seed.products["sony-alpha-7-iv"]}`, L("Vollformat-Systemkamera", "Full-frame mirrorless camera"));
      await bookingCard(alex).waitFor();
      if (want("produkt")) await shot(alex, "produkt");
      const card = bookingCard(alex);
      const start = workday(3);
      await pickDay(card, start);
      await pickDay(card, new Date(start.getTime() + 2 * 86_400_000));
      if (want("produkt-kalender"))
        await shot(alex, "produkt-kalender", { element: alex.getByText(L("Verfügbarkeit", "Availability"), { exact: true }).locator(".."), until: card });
    });

    await take("produkt-stunden", alex, async () => {
      await go(alex, `/products/${seed.products["gopro-hero12-black"]}`, L("Action-Kamera", "Action camera"));
      const card = bookingCard(alex);
      await card.waitFor();
      await pickDay(card, workday(1));
      await alex.getByText(L(/^Stunden am /, /^Hours on /)).waitFor();
      const freeTitle = `button[title*='${L(" frei", " free")}']`;
      await card.locator(freeTitle).first().waitFor();
      const free = card.locator(`${freeTitle}:not([disabled])`);
      const n = await free.count();
      await free.nth(Math.min(n - 1, n - 3)).click();
      await free.nth(n - 1).click();
      await shot(alex, "produkt-stunden", { element: card, pad: 24 });
    });

    await take("set", alex, async () => {
      await go(alex, `/sets/${seed.sets["interview-set"]}`, L("Interview-Set", "Interview kit"));
      await shot(alex, "set");
    });

    await take("warenkorb", alex, async () => {
      await go(alex, "/cart", "Shure SM7B");
      await shot(alex, "warenkorb");
    });

    await take("meine-buchungen", alex, async () => {
      await go(alex, "/bookings", L("Überfällig", "Overdue"));
      await shot(alex, "meine-buchungen");
    });

    await take("buchung-detail", alex, async () => {
      await go(alex, `/bookings/${b.alex_pickup_today}`, b.alex_pickup_today);
      await shot(alex, "buchung-detail", { height: 720 });
    });

    // ------------------------------------------------ phone (Alex)
    const phone = await open("alex", true);
    await take("handy-start", phone, async () => {
      await go(phone, "/", greeting("Alex"));
      await shot(phone, "handy-start");
    });
    await take("handy-produkt", phone, async () => {
      await go(phone, `/products/${seed.products["sony-alpha-7-iv"]}`, L("Vollformat-Systemkamera", "Full-frame mirrorless camera"));
      await shot(phone, "handy-produkt");
    });

    // ------------------------------------------------ blocked borrower (Robin)
    const robin = await open("robin");
    await take("gesperrt", robin, async () => {
      await go(robin, "/", greeting("Robin"));
      await robin.getByText(L(/gesperrt/, /blocked/)).first().waitFor();
      await shot(robin, "gesperrt", { height: 560 });
    });

    // ------------------------------------------------ lending desk (Kim)
    const kim = await open("kim");
    /** The "Booking actions" kebab of the booking `code` in a lending list. */
    const actions = L("Buchungsaktionen", "Booking actions");
    const bookingMenu = (code: string) =>
      kim
        .locator("main div")
        .filter({ has: kim.getByText(code, { exact: true }) })
        .filter({ has: kim.getByRole("button", { name: actions }) })
        .last()
        .getByRole("button", { name: actions });

    await take("theke-tagesuebersicht", kim, async () => {
      await go(kim, "/manage/day", L("Zu bestätigen", "To confirm"));
      await shot(kim, "theke-tagesuebersicht");
    });

    await take("theke-ausgabe", kim, async () => {
      await go(kim, "/manage/day", L("Abholungen", "Pickups"));
      const section = kim.getByText(L(/^Abholungen \(/, /^Pickups \(/));
      await scrollTo(kim, section, 96); // below the sticky header
      // The second pickup's menu, so the first one still shows "Aushändigen".
      await openMenu(kim, bookingMenu(b.jona_pickup_today), false);
      await shot(kim, "theke-ausgabe", {
        element: section,
        before: kim.getByText(L(/^Fällige Rückgaben \(/, /^Returns due \(/)),
        until: kim.getByRole("menu"),
        column: true,
      });
    });

    await take("theke-strike", kim, async () => {
      // The dialog with its mail preview is taller than 900 px.
      await kim.setViewportSize({ width: DESKTOP.width, height: 1300 });
      await go(kim, "/manage/day", L("Überfällig", "Overdue"));
      await openMenu(kim, bookingMenu(b.strike_target));
      await kim.getByRole("menuitem", { name: L("Strike vergeben", "Give a strike") }).click();
      const dialog = kim.getByRole("dialog");
      await dialog.waitFor();
      await dialog
        .getByLabel(L("Grund", "Reason"))
        .fill(L("Reservierung nicht abgeholt und nicht abgesagt", "Reservation neither picked up nor cancelled"));
      await dialog.getByText(L("E-Mail-Vorschau", "Email preview")).waitFor();
      await kim.waitForTimeout(1200); // preview request is debounced
      // The dialog panel with a margin of the dimmed page around it.
      const panel = dialog.locator("form");
      await shot(kim, "theke-strike", { element: panel, column: true, pad: 48 });
      await dialog.getByRole("button", { name: L("Abbrechen", "Cancel") }).click();
      await kim.setViewportSize(DESKTOP);
    });

    await take("theke-qr", kim, async () => {
      await go(kim, "/qr", L("QR-Codes", "QR codes"));
      const stop = kim.getByRole("button", { name: L("Kamera stoppen", "Stop camera") });
      if (await stop.isVisible()) await stop.click();
      await kim.getByPlaceholder(L("Abhol-Code oder Gegenstands-QR", "Pickup code or item QR")).fill(b.alex_pickup_today);
      await kim.getByRole("button", { name: L("Eingeben", "Enter"), exact: true }).click();
      await kim.getByText(L(/geladen\./, /^Loaded .+ for /)).first().waitFor();
      const device = kim.getByPlaceholder(L("Gegenstands-QR-ID oder URL", "Item QR id or URL"));
      await device.fill(seed.resources["MED-0015"].qr);
      await device.press("Enter");
      await kim.getByText(L(/zugeordnet/, /matched\./)).first().waitFor();
      await shot(kim, "theke-qr", { height: 640 });
    });

    await take("theke-direktausleihe", kim, async () => {
      await go(kim, "/manage/walk-in", L("Direktausleihe", "Walk-in"));
      const who = kim.getByPlaceholder(L(/Nach Name/, /Search by name/));
      await who.fill("Alex");
      await kim.getByRole("button", { name: /Alex Beispiel/ }).first().click();
      // Kim also runs the desk department (no items): pick the Medienlabor.
      await kim.locator("main select").filter({ has: kim.locator(`option[value="${seed.pools.medienlabor}"]`) })
        .selectOption(String(seed.pools.medienlabor));
      await kim.getByRole("button", { name: /Canon EOS R6 Mark II/ }).first().click();
      await kim.getByText(L("3. Zeitraum", "3. Period")).waitFor();
      const ret = workday(3);
      const iso = `${ret.getFullYear()}-${String(ret.getMonth() + 1).padStart(2, "0")}-${String(ret.getDate()).padStart(2, "0")}`;
      await kim.locator("main input[type=date]").first().fill(iso);
      await kim.waitForTimeout(1200); // availability check
      await shot(kim, "theke-direktausleihe", { element: kim.locator("main"), column: true, pad: 0 });
    });

    await take("theke-buchungen", kim, async () => {
      await go(kim, "/manage/list", L("Alle Buchungen", "All bookings"));
      await shot(kim, "theke-buchungen");
    });

    await take("theke-gegenstaende", kim, async () => {
      await go(kim, "/manage/items", "Sony Alpha 7 IV");
      await kim.getByText("Sony Alpha 7 IV").first().click(); // expands its items
      await kim.getByText("MED-0003").first().waitFor();
      await shot(kim, "theke-gegenstaende", { element: kim.locator("main"), column: true, pad: 0 });
    });

    await take("theke-defekte", kim, async () => {
      await go(kim, "/manage/defects", "MED-0003");
      await shot(kim, "theke-defekte", { height: 640 });
    });

    await take("theke-qr-etiketten", kim, async () => {
      await go(kim, "/manage/qr-labels", L("QR-Etiketten", "QR labels"));
      await shot(kim, "theke-qr-etiketten");
    });

    await take("theke-statistik", kim, async () => {
      await go(kim, "/manage/stats", L("Auswertung", "Analytics"));
      await shot(kim, "theke-statistik");
    });

    await take("produktformular", kim, async () => {
      await go(kim, "/manage/items", "Sony Alpha 7 IV");
      const row = kim.locator("main li").filter({ hasText: "Sony Alpha 7 IV" }).first();
      await row.getByRole("button", { name: L("Aktionen", "Actions") }).click();
      await kim.getByRole("menuitem", { name: L("Produkt bearbeiten", "Edit product") }).click();
      await kim.getByText(L("Produktdetails", "Product details")).first().waitFor();
      await shot(kim, "produktformular");
    });

    await take("set-formular", kim, async () => {
      const setName = L("Interview-Set", "Interview kit");
      await go(kim, "/manage/sets", setName);
      await kim.getByText(setName).first().click();
      await kim.getByText(L(/Interview-Set bearbeiten/, /^Edit Interview/)).waitFor();
      await shot(kim, "set-formular");
    });

    // ------------------------------------------------ admin (Sam)
    const sam = await open("sam");

    await take("admin-menue", sam, async () => {
      await go(sam, "/admin", "Administration");
      await sam.getByRole("button", { name: L("Bereich wechseln", "Switch area") }).click();
      await sam.getByRole("menu").waitFor();
      await shot(sam, "admin-menue", { height: 420 });
    });

    await take("admin-sperrtage", sam, async () => {
      await go(sam, "/admin", L("Inventur", "Stocktaking"));
      await shot(sam, "admin-sperrtage");
    });

    await take("admin-pools", sam, async () => {
      await go(sam, "/admin/pools", "Makerspace");
      await sam.getByText("Makerspace").first().click();
      await sam.getByText(L(/Makerspace bearbeiten/, /Edit Makerspace/)).waitFor();
      // The access section: which groups may see and book the pool.
      const access = sam.locator("section").filter({ has: sam.locator("#pool-access-heading") }).last();
      await scrollTo(sam, access, 120);
      await shot(sam, "admin-pools", { element: access, column: true, pad: 24 });
    });

    await take("admin-kategorien", sam, async () => {
      await go(sam, "/admin/categories", L("Kameras", "Cameras"));
      await shot(sam, "admin-kategorien");
    });

    await take("admin-produkttypen", sam, async () => {
      const camera = L("Kamera", "Camera");
      await go(sam, "/admin/product-types", camera);
      await sam.getByText(camera, { exact: true }).first().click();
      await sam.getByText(L(/Kamera bearbeiten/, /^Edit (Camera|Kamera)$/)).waitFor();
      await shot(sam, "admin-produkttypen");
    });

    await take("admin-benachrichtigungen", sam, async () => {
      await go(sam, "/admin/notifications", L("Benachrichtigungen", "Notifications"));
      if (LANG === "en") {
        // The mail preview defaults to the content language (German).
        await sam.getByRole("group", { name: "Preview language" }).getByRole("button", { name: "EN" }).click();
        await sam.waitForTimeout(500);
      }
      await shot(sam, "admin-benachrichtigungen");
    });

    await take("admin-nutzer", sam, async () => {
      await go(sam, "/admin/users", "Alex Beispiel");
      await shot(sam, "admin-nutzer");
    });

    await take("admin-zugriffsgruppen", sam, async () => {
      await go(sam, "/admin/access-groups", L("Lehrende", "Teaching staff"));
      await shot(sam, "admin-zugriffsgruppen");
    });

    await take("admin-funktionen", sam, async () => {
      await go(sam, "/functions", L(/^Funktionen$/, /^Functions$/));
      await shot(sam, "admin-funktionen");
    });

    await take("admin-datenschutz", sam, async () => {
      await go(sam, "/admin", "Administration");
      const card = sam
        .getByText(L("Das Datenverzeichnis der Datenschutzseite hat sich geändert", "The data register of the privacy page has changed"))
        .locator("xpath=ancestor::*[self::section or self::div][.//button][1]");
      await shot(sam, "admin-datenschutz", { element: card, column: true, pad: 24 });
    });

    await take("admin-lms", sam, async () => {
      await go(sam, "/admin/lms", L("Moodle (Beispiel)", "Moodle (example)"));
      await shot(sam, "admin-lms");
    });

    await take("admin-anzeigen", sam, async () => {
      await go(sam, "/admin/displays", L("Infotafel Sekretariat", "Staff board office"));
      // The element shot spans the whole list, so the third card is never cut off.
      await shot(sam, "admin-anzeigen", { element: sam.locator("main"), column: true, pad: 0 });
    });

    await take("tuerschild-vorschau", sam, async () => {
      // The server-rendered frame of the meeting room's door sign (no hardware).
      const url = `${BACKEND}/api/desks/manage/rooms/${seed.displays.room_sign_room}/door-preview.png?panel=5.79`;
      const res = await sam.request.get(url);
      const type = res.headers()["content-type"] ?? "";
      if (!res.ok() || !type.startsWith("image/png")) throw new Error(`door preview: ${res.status()} ${type}`);
      const png = await res.body();
      fs.writeFileSync(path.join(OUT, "tuerschild-vorschau.png"), png);
      console.log(`  tuerschild-vorschau.png  ${Math.round(png.length / 1024)} KB`);
    });

    // ------------------------------------------------ desks (Alex, Sam, Kim)
    const desks = seed.desks;
    /** The overview in list view on tomorrow (seeded with bookings incl. the
     *  opted-out holder's): looks the same at any hour the shots run. */
    const deskHours = () =>
      alex.getByRole("group", { name: L("Stunden für D/1.01 C wählen", "Choose hours for D/1.01 C") });
    const deskOverviewTomorrow = async () => {
      await go(alex, "/desks", L("Institut für Beispielkunde", "Institute of Example Studies"));
      await alex.getByRole("button", { name: L("Nächster Tag", "Next day") }).click();
      await loaded(alex);
      await alex
        .getByRole("radio", { name: L("Liste", "List") })
        .or(alex.getByRole("button", { name: L("Liste", "List"), exact: true }))
        .first()
        .click();
      await deskHours().getByRole("button", { name: "09:00–10:00" }).waitFor();
      await loaded(alex);
      const main = (await alex.locator("main").innerText()) ?? "";
      if (HIDDEN_HOLDER.test(main)) throw new Error("the opted-out holder's name is visible in the desk overview");
      // Non-vacuous: Mika's reservation on D/1.01 B is there, shown as taken.
      const row = alex.locator("main li").filter({ has: alex.getByText("D/1.01 B", { exact: true }) }).first();
      await row.getByText(L("Gebucht", "Booked"), { exact: true }).first().waitFor();
    };

    await take("arbeitsplaetze-uebersicht", alex, async () => {
      await deskOverviewTomorrow();
      await shot(alex, "arbeitsplaetze-uebersicht", { element: alex.locator("main"), column: true, pad: 0 });
    });

    await take("arbeitsplaetze-buchen", alex, async () => {
      await deskOverviewTomorrow();
      const hours = deskHours();
      await hours.getByRole("button", { name: "09:00–10:00" }).click();
      await hours.getByRole("button", { name: "14:00–15:00" }).click();
      await alex.getByText(L("Weitere Optionen", "More options")).waitFor();
      await shot(alex, "arbeitsplaetze-buchen", {
        element: alex.locator("main"),
        before: alex.locator("main").getByRole("heading", { name: "D/1.02", exact: true }),
        column: true,
        pad: 0,
      });
    });

    await take("arbeitsplaetze-meine", alex, async () => {
      await go(alex, "/desks/mine", "D/1.01 A");
      await shot(alex, "arbeitsplaetze-meine", { height: 640 });
    });

    await take("arbeitsplaetze-qr", alex, async () => {
      // Scanning the QR code of Alex's place (check-in / spontaneous booking).
      await alex.goto(`/desks/q/${desks.places["d-1-01-a"].token}`);
      // The sr-only <h2> "Check in" is always there; wait for the result block
      // (its <h3>) and refuse the "Not possible" / error state.
      const block = alex.locator('section[aria-labelledby="checkin-title"] h3').first();
      await block.waitFor({ timeout: 20_000 });
      await loaded(alex);
      const role = await block.locator("xpath=..").getAttribute("role");
      if (role !== "status") {
        throw new Error(`the QR page shows a non-success state: ${(await block.innerText()).slice(0, 80)}`);
      }
      await shot(alex, "arbeitsplaetze-qr", { height: 560 });
    });

    await take("checkin-qr", alex, async () => {
      // The booth's QR code during Alex's booking: check in to keep it.
      const booth = Object.values(seed.resources).find((r) => r.id === seed.displays.item_sign_resource);
      if (!booth) throw new Error("check-in unit missing from the seed summary");
      await go(alex, `/r/${booth.qr}`, b.alex_checkin_today);
      await alex.getByRole("button", { name: L("Einchecken", "Check in"), exact: true }).waitFor();
      await shot(alex, "checkin-qr", { height: 560 });
    });

    await take("arbeitsplaetze-plaetze", sam, async () => {
      await go(sam, "/desks/manage/places", "D/1.10");
      await sam.getByRole("button", { name: L("Alle aufklappen", "Expand all") }).click();
      await sam.getByText("D/1.01 A").first().waitFor();
      await shot(sam, "arbeitsplaetze-plaetze");
    });

    await take("arbeitsplaetze-plan", sam, async () => {
      await go(sam, `/desks/manage/plans/${desks.floor}`, L("Grundriss bearbeiten", "Edit floor plan"));
      await sam.locator("main svg").first().waitFor();
      await shot(sam, "arbeitsplaetze-plan", { element: sam.locator("main"), pad: 0 }); // the editor uses the full width
    });

    await take("arbeitsplaetze-einstellungen", kim, async () => {
      await go(kim, "/desks/manage/settings", L("Desksharing in diesem Pool", "Desksharing in this department"));
      await shot(kim, "arbeitsplaetze-einstellungen");
    });

    await take("arbeitsplaetze-statistik", kim, async () => {
      await go(
        kim,
        "/desks/manage/stats",
        L("Normale Plätze werden als Quote", "Standard places are counted as a quota"),
      );
      await shot(kim, "arbeitsplaetze-statistik", { element: kim.locator("main"), column: true, pad: 0 });
    });

    // ------------------------------------------------ course pool (Lea)
    const lea = await open("lea");
    await take("kurs-pool", lea, async () => {
      await go(lea, `/manage/pools/${seed.lti.pool}/courses`, L("Medienpraxis WiSe 2026/27", "Media practice, winter term 2026/27"));
      await shot(lea, "kurs-pool", { height: 560 });
    });

    // ------------------------------------------------ staff board (kiosk, no sign-in)
    if (want("infotafel")) {
      const kiosk = await browser.newContext({ viewport: DESKTOP, deviceScaleFactor: 1.5, locale: LOCALE, colorScheme: "light" });
      contexts.push(kiosk);
      await kiosk.addInitScript(
        ([secret, lang]) => {
          try {
            localStorage.setItem("ausleihbar.board.secret", secret); // key of src/board/BoardApp.tsx
            localStorage.setItem("i18nextLng", lang);
          } catch {
            /* ignore */
          }
        },
        [seed.displays.board_secret, LANG],
      );
      const board = await kiosk.newPage();
      await take("infotafel", board, async () => {
        await board.goto("/board");
        await board.getByText(L("Wer ist heute da?", "Who is here today?")).waitFor({ timeout: 20_000 });
        await settle(board, 1200);
        if (HIDDEN_HOLDER.test(await board.locator("body").innerText()))
          throw new Error("the opted-out holder's name is visible on the staff board");
        // Positive control, so the check above is not vacuous: while the seeded
        // bookings of today (Mika 9-17, Kim 8-16, Alex 10-15) are still ahead or
        // running, the board must list the visible members (Kim, Alex) — and
        // only Mika is missing. At night nothing is current: warn, don't fail.
        const hour = new Date().getHours();
        const bodyText = await board.locator("body").innerText();
        if (hour >= 8 && hour < 15) {
          if (!/Beispiel|Verleih/.test(bodyText))
            throw new Error("the staff board lists none of today's visible members (positive control failed)");
        } else {
          console.warn("  ! infotafel: today's seeded desk bookings are not current; skipped the positive control");
        }
        await shot(board, "infotafel", { full: true });
      });
    }
  } finally {
    for (const context of contexts) await context.close();
  }
  if (failures.length) throw new Error(`Screenshots failed:\n${failures.join("\n")}`);
});
