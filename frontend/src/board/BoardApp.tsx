// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { API_BASE_URL } from "../api";
import BoardScreen from "./BoardScreen";
import ItemBoardScreen from "./ItemBoardScreen";
import type { BoardState, BoardTheme } from "./types";

const SECRET_KEY = "ausleihbar.board.secret";
const PAIRING_POLL_MS = 15_000; // server allows 12 pairing requests/min per IP
const BOARD_POLL_MS = 60_000;
const RATE_LIMIT_FALLBACK_MS = 60_000;
const OFFLINE_AFTER_FAILURES = 3;

function newSecret(): string {
  const bytes = new Uint8Array(64);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Stored secret, created on first use; null when storage is unavailable
 *  (a fresh secret per reload would register a new display every time). */
function loadSecret(): string | null {
  try {
    const stored = localStorage.getItem(SECRET_KEY);
    if (stored && /^[0-9a-f]{64,512}$/i.test(stored)) return stored;
    return storeSecret(newSecret());
  } catch {
    return null;
  }
}

function storeSecret(secret: string): string | null {
  try {
    localStorage.setItem(SECRET_KEY, secret);
    return localStorage.getItem(SECRET_KEY) === secret ? secret : null;
  } catch {
    return null;
  }
}

/** light/dark set or remove `dark` on <html>; auto follows the system live. */
function useBoardTheme(theme: BoardTheme) {
  useEffect(() => {
    const root = document.documentElement;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const dark = theme === "dark" || (theme === "auto" && media.matches);
      root.classList.toggle("dark", dark);
      root.style.colorScheme = dark ? "dark" : "light";
    };
    apply();
    if (theme !== "auto") return;
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);
}

/** Kiosk page `/board`: identifies itself with a stored random secret, polls
 *  the board endpoint and shows the pairing code or the board. */
export default function BoardApp() {
  const { t } = useTranslation();
  const [secret] = useState(loadSecret);
  const [state, setState] = useState<BoardState | null>(null);
  const [failures, setFailures] = useState(0);
  const [lastOk, setLastOk] = useState<Date | null>(null);
  const [now, setNow] = useState(() => new Date());

  useBoardTheme(state?.state === "board" ? state.theme : "auto");

  const items = state?.state === "board" && state.content === "items";
  useEffect(() => {
    document.title = items ? t("What is free?") : t("Who is here today?");
  }, [t, items]);

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!secret) return;
    let current = secret;
    let etag: string | null = null;
    let kind: BoardState["state"] | null = null;
    let failed = 0;
    let timer: number | undefined;
    const controller = new AbortController();

    const fail = () => {
      failed += 1;
      setFailures(failed);
    };

    const tick = async () => {
      let delay = kind === "board" ? BOARD_POLL_MS : PAIRING_POLL_MS;
      try {
        const headers: Record<string, string> = { Authorization: `Bearer ${current}` };
        // Only when the ETag was readable (same origin, or exposed via CORS).
        if (etag) headers["If-None-Match"] = etag;
        const response = await fetch(`${API_BASE_URL}/api/displays/board/`, {
          headers,
          credentials: "omit",
          cache: "no-store",
          signal: controller.signal,
        });
        if (response.status === 200 || response.status === 304) {
          if (response.status === 200) {
            const body = (await response.json()) as BoardState;
            etag = response.headers.get("ETag");
            kind = body.state;
            setState(body);
          }
          failed = 0;
          setFailures(0);
          setLastOk(new Date());
          delay = kind === "board" ? BOARD_POLL_MS : PAIRING_POLL_MS;
        } else if (response.status === 409 || response.status === 400) {
          // The secret belongs to a door sign or is malformed: start over.
          current = storeSecret(newSecret()) ?? newSecret();
          etag = null;
          kind = null;
          setState(null);
        } else if (response.status === 429) {
          const seconds = Number(response.headers.get("Retry-After"));
          delay = seconds > 0 ? seconds * 1000 : RATE_LIMIT_FALLBACK_MS;
        } else {
          fail();
        }
      } catch {
        if (controller.signal.aborted) return;
        fail();
      }
      if (!controller.signal.aborted) timer = window.setTimeout(tick, delay);
    };

    void tick();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [secret]);

  const offline = failures >= OFFLINE_AFTER_FAILURES;

  if (!secret) {
    return (
      <Centered>
        <p className="max-w-3xl text-center text-3xl font-semibold">
          {t("This browser does not store data – please use a kiosk profile with storage.")}
        </p>
      </Centered>
    );
  }

  if (state?.state === "board") {
    return (
      <div className="h-screen w-screen">
        {state.content === "items" ? (
          <ItemBoardScreen data={state} now={now} offlineAsOf={offline ? lastOk : null} />
        ) : (
          <BoardScreen data={state} now={now} offlineAsOf={offline ? lastOk : null} />
        )}
      </div>
    );
  }

  if (state?.state === "pairing") {
    const code = state.code.length === 8 ? `${state.code.slice(0, 4)}-${state.code.slice(4)}` : state.code;
    return (
      <Centered>
        <h1 className="text-3xl font-extrabold tracking-tight">{t("Connect this board")}</h1>
        <p className="rounded-2xl border border-slate-200 bg-white px-12 py-8 font-mono text-8xl font-bold tracking-widest dark:border-slate-800 dark:bg-slate-900">
          {code}
        </p>
        <p className="text-2xl text-slate-600 dark:text-slate-300">
          {t("Enter this code under Connections → Door signs.")}
        </p>
        {offline && <OfflineNote />}
      </Centered>
    );
  }

  return (
    <Centered>
      <span
        aria-hidden
        className="size-10 animate-spin rounded-full border-4 border-slate-200 border-t-brand-500 dark:border-slate-700"
      />
      <p className="text-xl text-slate-500 dark:text-slate-400">{t("Connecting…")}</p>
      {offline && <OfflineNote />}
    </Centered>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <main className="flex h-screen w-screen flex-col items-center justify-center gap-8 bg-slate-50 p-8 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      {children}
    </main>
  );
}

function OfflineNote() {
  const { t } = useTranslation();
  return (
    <p role="status" className="text-lg font-medium text-red-700 dark:text-red-400">
      {t("No connection")}
    </p>
  );
}
