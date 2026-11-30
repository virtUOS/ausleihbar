// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

import { useEffect, type ReactNode } from "react";
import { Outlet, useLocation, useOutletContext } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LampDesk } from "lucide-react";
import { useAuth } from "../auth";
import { Empty, Loading } from "../components/Status";
import { DeskSetupPage } from "./DeskSetupPage";
import { DeskTabs } from "./DeskTabs";
import { CheckInStrip, useCheckInState } from "./components/CheckInStrip";
import { useDeskPools, type DeskPool } from "./pools";

export interface DesksContext {
  pool: number;
  pools: DeskPool[];
  isAdmin: boolean;
  isAssistant: boolean;
  /** Switch the current department (one of `pools`). */
  select: (id: number) => void;
}

/** Page context of the desksharing area (current department). */
export function useDesks(): DesksContext {
  return useOutletContext<DesksContext>();
}

/** Shell of every `/desks/*` page: menu, department picker, access gate. */
export function DesksLayout() {
  const { t } = useTranslation();
  const { user, refresh } = useAuth();
  const { pools, current, select, isAdmin, isAssistant } = useDeskPools();
  // Departments come from whoami, fetched once per page load: reload it on
  // entering the area, so a pool created or opened up meanwhile (e.g. in
  // another tab) is offered without a page reload.
  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const location = useLocation();
  const hasAccess = (user?.desk_pool_ids?.length ?? 0) > 0;
  const canSetUp = (user?.desk_setup_pools?.length ?? 0) > 0;

  // App admins switch desksharing on here — also before any department
  // exists, when the area would otherwise be closed to them.
  if (canSetUp && (!hasAccess || location.pathname.startsWith("/desks/setup"))) {
    return <DeskSetupPage />;
  }
  if (!hasAccess) {
    return <Empty icon={LampDesk} label={t("Desks are not available to you.")} />;
  }
  if (current === null) return <Loading />;

  return (
    <div>
      {/* The visible title is the menu group heading (TabMenu). */}
      <h1 className="sr-only print:hidden">{t("Desks")}</h1>
      <DeskMenu
        isAdmin={isAdmin}
        isAssistant={isAssistant}
        department={
          <>
            {pools.length > 1 ? (
              <div className="mb-4 print:hidden">
                <label
                  htmlFor="desk-pool"
                  className="mb-1 block text-xs font-semibold text-slate-600 dark:text-slate-300"
                >
                  {t("Department")}
                </label>
                <select
                  id="desk-pool"
                  value={current}
                  onChange={(e) => select(Number(e.target.value))}
                  className="min-h-[44px] w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
                >
                  {pools.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <p className="mb-4 text-sm text-slate-600 dark:text-slate-300 print:hidden">{pools[0]?.name}</p>
            )}
          </>
        }
      />
      <Outlet context={{ pool: current, pools, isAdmin, isAssistant, select } satisfies DesksContext} />
    </div>
  );
}

/** The area menu with the department above it and the own check-in status
 *  (#281): on wide screens a compact box at the right of department and
 *  menu headings, on phones a strip below the menu. */
function DeskMenu({
  isAdmin,
  isAssistant,
  department,
}: {
  isAdmin: boolean;
  isAssistant: boolean;
  department: ReactNode;
}) {
  const checkIn = useCheckInState();
  return (
    <>
      <div className="print:hidden">
        <DeskTabs
          isAdmin={isAdmin}
          isAssistant={isAssistant}
          lead={department}
          aside={<CheckInStrip state={checkIn} compact className="mb-2 hidden w-96 max-w-[50%] shrink-0 self-start lg:block" />}
        />
      </div>
      <CheckInStrip state={checkIn} className="mb-4 lg:hidden" />
    </>
  );
}
