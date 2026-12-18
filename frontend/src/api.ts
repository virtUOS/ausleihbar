// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

// Thin client for the catalog and booking API.
import type {
  HandoutOption,
  HandoutSwap,
  AccessGroup,
  AccessGroupInput,
  AccessGroupMember,
  MaintainableGroup,
  AttributeDef,
  CategorySuggestion,
  Availability,
  BlockDay,
  BlockDayInput,
  Booking,
  BorrowerProfile,
  DefectRow,
  DefectTicketConfig,
  ImportSummary,
  CapacityStats,
  DefectStats,
  FeaturedProducts,
  CartSetting,
  CategoryDetail,
  ShopSetting,
  NotificationSetting,
  HolidaySetting,
  WelcomeData,
  WelcomeSetting,
  OverviewStats,
  ProductStatsResponse,
  ProductTimeseries,
  BorrowerCandidate,
  HandoutResource,
  ScanResult,
  WalkinPool,
  WalkinProduct,
  WalkinResource,
  WalkinPeriodIssue,
  SetAvailability,
  SetImage,
  SetDetail,
  MyStrike,
  Strike,
  RetentionSetting,
  StrikeInput,
  StrikePreview,
  StrikeSetting,
  TrashItem,
  TrashSetting,
  DayAvailability,
  DayOverview,
  HourlyAvailability,
  HourlyCalendarDay,
  ManageCalendarDay,
  ManagedBooking,
  QrCheckinState,
  Paginated,
  ManageProduct,
  ManageProductInput,
  ManageResource,
  ProductItemSummary,
  ManageResourceInput,
  ManageCategory,
  ManageCategoryInput,
  ManageSection,
  ManageSectionInput,
  ManageSet,
  SetPoolProduct,
  ManageSetInput,
  ManageUser,
  PoolLender,
  Branding,
  PageLink,
  PageDetail,
  DataRegister,
  DataRegisterStatus,
  CmsPage,
  CmsPageInput,
  PoolAvailability,
  PoolCard,
  PoolDetail,
  PoolProductGroup,
  ProductBrief,
  ProductDetail,
  ProductImage,
  ProductType,
  ProductTypeInput,
  ResourceDetail,
  ResourcePool,
  ResourcePoolInput,
  LtiPlatform,
  LtiRegistrationLink,
  LtiPlatformInput,
  LtiSetting,
  LtiToolInfo,
  PoolCourse,
  SearchResults,
  SectionDetail,
  SectionListItem,
} from "./types";
import i18n from "./i18n";
import { poolScopeHeaders } from "./poolScope";

// Same-origin relative requests by default — correct for the released image,
// where Caddy proxies /api on the same domain as the SPA (no VITE_API_BASE_URL
// is ever set at its GHCR build time). Falls back to the documented dev
// backend port only for `vite`/`vite build` runs outside docker compose,
// which otherwise sets VITE_API_BASE_URL itself.
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? (import.meta.env.DEV ? "http://localhost:8000" : "");

// Tell the API which language to serve translated catalog content in (issue
// #6). The backend's ActiveLanguageMiddleware reads Accept-Language and
// django-modeltranslation returns the matching translation (falling back when a
// field is untranslated), so the shop content follows the chosen UI language.
function langHeaders(): Record<string, string> {
  const lang = i18n.resolvedLanguage;
  return lang ? { "Accept-Language": lang } : {};
}

// Headers every API request carries: the content language plus the
// lending-area pool scope (`X-Pool-Scope: all` while an admin has the "All
// pools" support view on — see `poolScope.ts`; the backend ignores it for
// non-admins and outside the lending-area lists).
function commonHeaders(): Record<string, string> {
  return { ...langHeaders(), ...poolScopeHeaders() };
}

// Common list query params: page-number pagination + server-side search.
// `pageSize` lets pickers fetch the full option list in one go.
export interface ListParams {
  page?: number;
  search?: string;
  pageSize?: number;
}

/** Filter items by a date device property (#88): `attr` is the property key,
 *  combined with `attrBefore` (YYYY-MM-DD, "older than") or `attrEmpty`. */
export interface ItemPropertyFilter {
  attr?: string;
  attrBefore?: string;
  attrEmpty?: boolean;
}

function setPropertyFilter(q: URLSearchParams, f: ItemPropertyFilter) {
  if (!f.attr) return;
  q.set("attr", f.attr);
  if (f.attrBefore) q.set("attr_before", f.attrBefore);
  if (f.attrEmpty) q.set("attr_empty", "1");
}

function listQuery(params: ListParams = {}): string {
  const q = new URLSearchParams();
  if (params.page) q.set("page", String(params.page));
  if (params.search) q.set("search", params.search);
  if (params.pageSize) q.set("page_size", String(params.pageSize));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** Matches `CSRF_COOKIE_NAME` in backend/config/settings.py. App-specific, so
 *  other Django apps on the same host (cookies ignore ports) can't clobber it. */
const CSRF_COOKIE_NAME = "ausleihbar_csrftoken";

function getCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp("(^|;)\\s*" + name + "=([^;]+)"));
  return match ? decodeURIComponent(match[2]) : null;
}

/** An error from a failed API request; carries the HTTP status so callers can
 *  react (e.g. a 404 means "not found" → show an empty state, a 401/403 means
 *  the session is gone → prompt to sign in). */
export class ApiError extends Error {
  status: number;
  /** Parsed JSON error body, when there was one (e.g. walk-in duration
   *  violations carry `duration_limit_exceeded` + `duration_limits`). */
  data?: unknown;
  constructor(message: string, status: number, data?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

/** Fired on `window` when a request is refused because the account is blocked
 *  (403 `code: account_blocked`); the auth provider re-fetches whoami so the
 *  block banner and disabled states appear without a reload. */
export const ACCOUNT_BLOCKED_EVENT = "ausleihbar:account-blocked";

function isAccountBlockedBody(status: number, data: unknown): boolean {
  return status === 403 && (data as { code?: unknown } | null)?.code === "account_blocked";
}

export async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: commonHeaders(),
    credentials: "include",
  });
  if (!response.ok) {
    let data: unknown;
    try {
      data = await response.json();
    } catch {
      /* no JSON body */
    }
    throw new ApiError(`Request failed (${response.status}): ${path}`, response.status, data);
  }
  return response.json() as Promise<T>;
}

/** Flatten any DRF error body into individual messages: handles `{detail}`,
 *  `{non_field_errors: [...]}` and field-keyed `{field: ["msg", …]}` shapes. */
function messagesFrom(value: unknown): string[] {
  if (value == null) return [];
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.flatMap(messagesFrom);
  if (typeof value === "object")
    return Object.values(value as Record<string, unknown>).flatMap(messagesFrom);
  return [String(value)];
}

/** Turn an error response into a readable, localized message. Backend strings
 *  are stable English; `t()` translates the ones present in the catalog and
 *  passes the rest through unchanged. */
function extractApiError(data: unknown, status: number): string {
  // A body with structured extras next to its `detail` (a machine-readable
  // `code` such as `account_blocked`, or the walk-in duration violations,
  // #109) reads as just the detail — the extras are not for display.
  const detail = (data as { detail?: unknown } | null)?.detail;
  const structured =
    typeof detail === "string" &&
    !!data &&
    typeof data === "object" &&
    Object.keys(data).some((key) => key !== "detail");
  const messages = messagesFrom(structured ? detail : data)
    .map((m) => m.trim())
    .filter(Boolean);
  if (messages.length) {
    return Array.from(new Set(messages.map((m) => i18n.t(m)))).join(" ");
  }
  return i18n.t("The request failed ({{status}}).", { status });
}

/** Message for an upload that was rejected as too large: the reverse proxy
 *  (Caddy, #122) answers 413 with an empty body before Django sees it. */
function tooLargeMessage(): string {
  return i18n.t("The file is too large to upload.");
}

/** Readable message for a failed multipart upload: 413 → "too large", else the
 *  JSON `detail` (optionally translated), else `fallback`. */
async function uploadErrorMessage(
  response: Response,
  fallback: string,
  translateDetail = false,
): Promise<string> {
  if (response.status === 413) return tooLargeMessage();
  try {
    const data = await response.json();
    if (data?.detail) return translateDetail ? i18n.t(data.detail) : data.detail;
  } catch {
    // keep the generic message
  }
  return fallback;
}

export async function mutate<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "",
      ...commonHeaders(),
    },
    credentials: "include",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    if (response.status === 413) throw new ApiError(tooLargeMessage(), 413);
    let message: string;
    let data: unknown;
    try {
      data = await response.json();
      message = extractApiError(data, response.status);
    } catch {
      message = i18n.t("The request failed ({{status}}).", { status: response.status });
    }
    if (isAccountBlockedBody(response.status, data)) {
      window.dispatchEvent(new Event(ACCOUNT_BLOCKED_EVENT));
    }
    throw new ApiError(message, response.status, data);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

/** Catalog entities that carry an uploadable image. */
export type ImageEntity = "products" | "categories" | "sections" | "pools";

/** Pending image change produced by the crop component. */
export type ImageAction =
  | { kind: "set"; blob: Blob }
  | { kind: "clear" }
  | null;

async function imageRequest(path: string, method: string, blob?: Blob): Promise<void> {
  let body: FormData | undefined;
  if (blob) {
    body = new FormData();
    body.append("image", blob, "image.jpg");
  }
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...commonHeaders() },
    credentials: "include",
    body,
  });
  if (!response.ok) {
    throw new Error(
      await uploadErrorMessage(
        response,
        `Image upload failed (${response.status})`,
      ),
    );
  }
}

/** GET a binary response (e.g. an admin-only image) with the session cookie,
 *  for use as an object URL — an `<img src>` to the API would not carry the
 *  credentials when the SPA runs on another origin (dev). */
export async function getBlob(path: string): Promise<Blob> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: commonHeaders(),
    credentials: "include",
  });
  if (!response.ok) {
    throw new ApiError(`Request failed (${response.status}): ${path}`, response.status);
  }
  return response.blob();
}

/** POST one file as multipart field `field`; returns the JSON response. Error
 *  messages: 413 → "too large", else the (translated) `detail`. */
export async function postFile<T>(path: string, field: string, file: File): Promise<T> {
  const body = new FormData();
  body.append(field, file, file.name);
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...commonHeaders() },
    credentials: "include",
    body,
  });
  if (!response.ok) {
    throw new ApiError(
      await uploadErrorMessage(
        response,
        i18n.t("The request failed ({{status}}).", { status: response.status }),
        true,
      ),
      response.status,
    );
  }
  return response.json() as Promise<T>;
}

/** Pending PDF change for a product's `pdf` attribute, keyed by attribute. */
export type PdfAction = { kind: "set"; file: File } | { kind: "clear" };

/** Turn a stored media path (e.g. "/media/…") into an absolute URL the SPA can
 *  link to (same-origin in prod, the API host in dev). Absolute URLs pass through. */
export function mediaUrl(path: string): string {
  if (!path) return path;
  if (/^https?:\/\//.test(path)) return path;
  return `${API_BASE_URL}${path.startsWith("/") ? "" : "/"}${path}`;
}

/** POST one file (field `image`) to a gallery's `images/` action; returns
 *  the created gallery image. */
export async function uploadGalleryImage(path: string, file: File): Promise<ProductImage> {
  const body = new FormData();
  body.append("image", file, file.name);
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...commonHeaders() },
    credentials: "include",
    body,
  });
  if (!response.ok) {
    throw new Error(
      await uploadErrorMessage(
        response,
        `Image upload failed (${response.status})`,
      ),
    );
  }
  return response.json() as Promise<ProductImage>;
}

export const api = {
  /** Apply a pending image change to a saved entity (no-op when null). */
  applyImage: async (entity: ImageEntity, id: number, action: ImageAction) => {
    if (!action) return;
    const path = `/api/manage/${entity}/${id}/image/`;
    if (action.kind === "set") await imageRequest(path, "POST", action.blob);
    else await imageRequest(path, "DELETE");
  },
  /** Append one image to a product's gallery; returns the created image. */
  uploadProductImage: (productId: number, file: File): Promise<ProductImage> =>
    uploadGalleryImage(`/api/manage/products/${productId}/images/`, file),
  /** Append one image to a set's gallery; returns the created image. */
  uploadSetImage: (setId: number, file: File): Promise<SetImage> =>
    uploadGalleryImage(`/api/manage/product-sets/${setId}/images/`, file),
  deleteSetImage: (setId: number, imageId: number) =>
    mutate<void>(`/api/manage/product-sets/${setId}/images/${imageId}/`, "DELETE"),
  reorderSetImages: (setId: number, ids: number[]) =>
    mutate<SetImage[]>(
      `/api/manage/product-sets/${setId}/images/reorder/`,
      "POST",
      { order: ids },
    ),
  /** Extract product fields (title/description/attributes) from an uploaded
   *  PDF manual, to pre-fill the product form (AI feature 2). Nothing is
   *  persisted — the caller merges the result into local form state. */
  extractProductFromPdf: async (
    productTypeId: number,
    file: File,
  ): Promise<{
    title: Record<string, string>;
    description: Record<string, string>;
    short_description: Record<string, string>;
    attributes: Record<string, unknown>;
  }> => {
    const body = new FormData();
    body.append("product_type", String(productTypeId));
    body.append("file", file, file.name);
    const response = await fetch(
      `${API_BASE_URL}/api/manage/products/extract-from-pdf/`,
      {
        method: "POST",
        headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...poolScopeHeaders() },
        credentials: "include",
        body,
      },
    );
    if (!response.ok) {
      throw new Error(
        await uploadErrorMessage(
          response,
          `Extraction failed (${response.status})`,
          true,
        ),
      );
    }
    return response.json();
  },
  deleteProductImage: (productId: number, imageId: number) =>
    mutate<void>(`/api/manage/products/${productId}/images/${imageId}/`, "DELETE"),
  reorderProductImages: (productId: number, ids: number[]) =>
    mutate<ProductImage[]>(
      `/api/manage/products/${productId}/images/reorder/`,
      "POST",
      { order: ids },
    ),
  /** Apply a pending PDF change to a product's `pdf` attribute. */
  applyProductPdf: async (id: number, key: string, action: PdfAction) => {
    const path = `/api/manage/products/${id}/attribute-pdf/?key=${encodeURIComponent(key)}`;
    let body: FormData | undefined;
    if (action.kind === "set") {
      body = new FormData();
      body.append("file", action.file, action.file.name);
    }
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method: action.kind === "set" ? "POST" : "DELETE",
      headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...poolScopeHeaders() },
      credentials: "include",
      body,
    });
    if (!response.ok) {
      throw new Error(
        await uploadErrorMessage(
          response,
          `PDF upload failed (${response.status})`,
        ),
      );
    }
  },
  /** Upload an image dropped/pasted into a rich-text editor (issue #5); returns
   *  its relative URL (e.g. "/media/rich/x.png") for the editor to insert. */
  uploadRichImage: async (file: File): Promise<string> => {
    const body = new FormData();
    body.append("file", file, file.name);
    const response = await fetch(`${API_BASE_URL}/api/manage/rich-images/`, {
      method: "POST",
      headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...poolScopeHeaders() },
      credentials: "include",
      body,
    });
    if (!response.ok) {
      throw new Error(
        await uploadErrorMessage(
          response,
          `Image upload failed (${response.status})`,
        ),
      );
    }
    const data = await response.json();
    return data.url as string;
  },
  /** Machine-translate a snippet for the editor's pre-fill (basicbar contract:
   *  `{text, source, target, format?}` → `{translated}`). */
  translate: (
    text: string,
    source: string,
    target: string,
    format: "text" | "html" = "text",
  ) =>
    mutate<{ translated: string }>("/api/manage/translate/", "POST", {
      text,
      source,
      target,
      format,
    }),
  listSections: () => getJson<Paginated<SectionListItem>>("/api/sections/"),
  getSection: (id: number | string) => getJson<SectionDetail>(`/api/sections/${id}/`),
  /** A shop category page: subtree products, children, breadcrumb data (#78). */
  getCategory: (id: number | string) => getJson<CategoryDetail>(`/api/categories/${id}/`),
  getProduct: (id: number | string) => getJson<ProductDetail>(`/api/products/${id}/`),
  getFeatured: () => getJson<FeaturedProducts>("/api/products/featured/"),
  /** Resource pools the current user may access (shop browse-by-pool). */
  getShopPools: () => getJson<PoolCard[]>("/api/pools/"),
  /** One pool's public info page (opening hours, address, contact). */
  getPool: (poolId: number | string) =>
    getJson<PoolDetail>(`/api/pools/${poolId}/`),
  /** Bookable products that have a unit in the given pool. */
  getPoolProducts: (poolId: number | string) =>
    getJson<Paginated<ProductBrief>>(`/api/products/?pool=${poolId}&page_size=2000`),
  /** The same stock, clustered by top-level category for the pool page (#14, #78). */
  getPoolProductsGrouped: (poolId: number | string) =>
    getJson<PoolProductGroup[]>(`/api/pools/${poolId}/products-grouped/`),
  // Borrower-facing sets (§4.5).
  getSet: (id: number | string) => getJson<SetDetail>(`/api/sets/${id}/`),
  getSetAvailability: (setId: number, start: string, end: string) =>
    getJson<SetAvailability>(
      `/api/sets/${setId}/availability/?start=${encodeURIComponent(start)}` +
        `&end=${encodeURIComponent(end)}`,
    ),
  // Set booking reuses the same calendar shapes as products (§5.5).
  getSetCalendar: (setId: number | string, from: string, to: string) =>
    getJson<{ days: DayAvailability[] }>(
      `/api/sets/${setId}/availability/calendar/?from=${from}&to=${to}`,
    ),
  getSetHourlyAvailability: (setId: number | string, date: string) =>
    getJson<HourlyAvailability>(
      `/api/sets/${setId}/availability/hours/?date=${date}`,
    ),
  getSetHourlyCalendar: (setId: number | string, from: string, to: string) =>
    getJson<{ days: HourlyCalendarDay[] }>(
      `/api/sets/${setId}/availability/hours/calendar/?from=${from}&to=${to}`,
    ),
  addSetToCart: (set: number, start: string, end: string) =>
    mutate<Booking>("/api/cart/sets/", "POST", { set, start, end }),
  searchProducts: (query: string) =>
    getJson<Paginated<ProductBrief>>(`/api/products/?search=${encodeURIComponent(query)}`),
  search: (query: string) =>
    getJson<SearchResults>(`/api/search/?q=${encodeURIComponent(query)}`),
  getAvailability: (productId: number | string, start: string, end: string, pool?: number) =>
    getJson<Availability>(
      `/api/products/${productId}/availability/?start=${encodeURIComponent(start)}` +
        `&end=${encodeURIComponent(end)}${pool ? `&pool=${pool}` : ""}`,
    ),
  getPoolAvailability: (productId: number | string, start: string, end: string) =>
    getJson<{ pools: PoolAvailability[] }>(
      `/api/products/${productId}/availability/pools/?start=${encodeURIComponent(start)}` +
        `&end=${encodeURIComponent(end)}`,
    ),
  getAvailabilityCalendar: (
    productId: number | string, from: string, to: string, pool?: number,
  ) =>
    getJson<{ days: DayAvailability[] }>(
      `/api/products/${productId}/availability/calendar/?from=${from}&to=${to}` +
        (pool ? `&pool=${pool}` : ""),
    ),
  getHourlyAvailability: (productId: number | string, date: string, pool?: number) =>
    getJson<HourlyAvailability>(
      `/api/products/${productId}/availability/hours/?date=${date}` +
        (pool ? `&pool=${pool}` : ""),
    ),
  getHourlyCalendar: (productId: number | string, from: string, to: string, pool?: number) =>
    getJson<{ days: HourlyCalendarDay[] }>(
      `/api/products/${productId}/availability/hours/calendar/?from=${from}&to=${to}` +
        (pool ? `&pool=${pool}` : ""),
    ),
  getBulkAvailability: (date: string, productIds: number[]) =>
    getJson<{ date: string; availability: Record<string, { available: number; total: number }> }>(
      `/api/availability/?date=${date}&products=${productIds.join(",")}`,
    ),
  // Remember the user's UI/email language (so notification emails match).
  setLanguage: (language: string) =>
    mutate<{ language: string }>("/api/whoami/language/", "POST", { language }),
  listMyBookings: () => getJson<Paginated<Booking>>("/api/bookings/"),
  /** The user's overdue bookings, unpaginated (#133). */
  myOverdueBookings: () => getJson<Booking[]>("/api/bookings/overdue/"),
  myStrikes: () => getJson<MyStrike[]>("/api/strikes/mine/"),
  myBookingsCurrentCount: () =>
    getJson<{ count: number }>("/api/bookings/current-count/"),
  getMyBookingByCode: (code: string) =>
    getJson<Booking>(`/api/bookings/by-code/?code=${encodeURIComponent(code)}`),
  cancelBooking: (id: number) => mutate<void>(`/api/bookings/${id}/`, "DELETE"),
  /** End a started self-service on-site use early (#167). */
  endBookingUse: (bookingId: number, itemId: number) =>
    mutate<Booking>(`/api/bookings/${bookingId}/end-use/`, "POST", { item: itemId }),
  // Favorites (borrower's saved products).
  getFavorites: () => getJson<ProductBrief[]>("/api/favorites/"),
  addFavorite: (product: number) =>
    mutate<{ product: number; is_favorite: boolean }>("/api/favorites/", "POST", {
      product,
    }),
  removeFavorite: (product: number) =>
    mutate<void>(`/api/favorites/${product}/`, "DELETE"),
  // Cart (a held, not-yet-submitted reservation).
  getCart: () => getJson<{ cart: Booking | null }>("/api/cart/"),
  addToCart: (product: number, start: string, end: string, pool?: number) =>
    mutate<Booking>(
      "/api/cart/items/",
      "POST",
      pool ? { product, start, end, pool } : { product, start, end },
    ),
  // Add one more of an existing line (same product + period, fresh resource).
  duplicateCartItem: (itemId: number) =>
    mutate<Booking>(`/api/cart/items/${itemId}/`, "POST"),
  removeCartItem: (itemId: number) =>
    mutate<Booking>(`/api/cart/items/${itemId}/`, "DELETE"),
  submitCart: (note: string) =>
    mutate<{ bookings: Booking[] }>("/api/cart/submit/", "POST", { note }),
  clearCart: () => mutate<void>("/api/cart/", "DELETE"),
  // Lending desk (lenders/admins).
  listManagedBookings: (
    params: {
      status?: string;
      search?: string;
      pool?: number | null;
      ordering?: "start" | "created";
      from?: string;
      to?: string;
      page?: number;
    } = {},
  ) => {
    const q = new URLSearchParams();
    if (params.status) q.set("status", params.status);
    if (params.search) q.set("search", params.search);
    if (params.pool) q.set("pool", String(params.pool));
    if (params.ordering) q.set("ordering", params.ordering);
    if (params.from) q.set("from", params.from);
    if (params.to) q.set("to", params.to);
    if (params.page && params.page > 1) q.set("page", String(params.page));
    const qs = q.toString();
    return getJson<Paginated<ManagedBooking>>(
      `/api/manage/bookings/${qs ? `?${qs}` : ""}`,
    );
  },
  getDayOverview: (date: string, pool?: number | null) =>
    getJson<DayOverview>(
      `/api/manage/bookings/day/?date=${date}${pool ? `&pool=${pool}` : ""}`,
    ),
  getManageCalendar: (from: string, to: string, pool?: number | null) =>
    getJson<{ days: ManageCalendarDay[]; closed_days: string[] }>(
      `/api/manage/bookings/calendar/?from=${from}&to=${to}${pool ? `&pool=${pool}` : ""}`,
    ),
  confirmBooking: (id: number, message?: string) =>
    mutate<ManagedBooking>(
      `/api/manage/bookings/${id}/confirm/`,
      "POST",
      message ? { message } : undefined,
    ),
  /** ``swaps`` move items to other units of the same product first (#318);
   *  units that can't go out refuse the whole hand-out (409, #330). */
  handoutBooking: (id: number, itemIds?: number[], swaps?: HandoutSwap[]) =>
    mutate<ManagedBooking>(
      `/api/manage/bookings/${id}/handout/`,
      "POST",
      itemIds || swaps?.length
        ? { ...(itemIds ? { item_ids: itemIds } : {}), ...(swaps?.length ? { swaps } : {}) }
        : undefined,
    ),
  /** Per open item its unit (with a ``problem``) and the units it could move to. */
  getHandoutOptions: (id: number) =>
    getJson<{ items: HandoutOption[] }>(`/api/manage/bookings/${id}/handout-options/`),
  returnBooking: (id: number, itemIds?: number[]) =>
    mutate<ManagedBooking>(
      `/api/manage/bookings/${id}/return/`,
      "POST",
      itemIds ? { item_ids: itemIds } : undefined,
    ),
  /** ``message`` (optional) goes into the borrower's cancellation mail (#150). */
  cancelManagedBooking: (id: number, message?: string) =>
    mutate<ManagedBooking>(
      `/api/manage/bookings/${id}/cancel/`,
      "POST",
      message ? { message } : undefined,
    ),
  /** Cancel single never-handed-out items of a booking; one mail (#220). */
  cancelManagedItems: (id: number, itemIds: number[], message?: string) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${id}/cancel-items/`, "POST", {
      item_ids: itemIds,
      ...(message ? { message } : {}),
    }),
  /** End started self-service on-site uses for the borrower (#167). */
  endManagedUse: (bookingId: number, itemIds: number[]) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${bookingId}/end-use/`, "POST", {
      item_ids: itemIds,
    }),
  remindBooking: (id: number) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${id}/remind/`, "POST"),
  // QR device handout (concept §6.2).
  resolveScan: (value: string) =>
    getJson<ScanResult>(
      `/api/manage/bookings/scan/?value=${encodeURIComponent(value)}`,
    ),
  getBookingByCode: (code: string) =>
    getJson<ManagedBooking>(
      `/api/manage/bookings/by-code/?code=${encodeURIComponent(code)}`,
    ),
  resolveHandoutResource: (qr: string) =>
    getJson<HandoutResource>(
      `/api/manage/bookings/resolve-resource/?qr=${encodeURIComponent(qr)}`,
    ),
  swapBookingItem: (bookingId: number, itemId: number, resource: number) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${bookingId}/swap/`, "POST", {
      item_id: itemId,
      resource,
    }),
  addBookingItem: (bookingId: number, resource: number) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${bookingId}/add-item/`, "POST", {
      resource,
    }),
  // Public: resolve a device QR sticker to its product (for the /r redirect).
  resolveResourceByQr: (qrId: string) =>
    getJson<{
      product: number;
      product_title: string;
      inventory_number: string;
      checkin_required?: boolean;
    }>(
      `/api/resources/by-qr/${encodeURIComponent(qrId)}/`,
    ),
  /** The signed-in user's own item at a scanned unit, for the check-in page. */
  qrCheckinState: (qrId: string) =>
    getJson<QrCheckinState>(`/api/resources/by-qr/${encodeURIComponent(qrId)}/checkin/`),
  /** Check in an own on-site item by scanning its QR code. */
  qrCheckIn: (qrId: string, itemId: number) =>
    mutate<QrCheckinState>(
      `/api/resources/by-qr/${encodeURIComponent(qrId)}/checkin/`,
      "POST",
      { item: itemId },
    ),
  /** The lending desk checks an item in for the borrower. */
  manageCheckIn: (bookingId: number, itemId: number) =>
    mutate<ManagedBooking>(`/api/manage/bookings/${bookingId}/check-in/`, "POST", {
      item: itemId,
    }),
  // Walk-in lending (lenders create a booking on a borrower's behalf, §6.4).
  getWalkinContext: () =>
    getJson<{ pools: WalkinPool[] }>("/api/manage/walkin/context/"),
  getWalkinProducts: (pool: number) =>
    getJson<{ products: WalkinProduct[] }>(
      `/api/manage/walkin/products/?pool=${pool}`,
    ),
  // The units of a product for a period, plus why the pool can't serve it
  // (closed pickup/return day, outside opening hours; #87).
  getWalkinResources: (
    pool: number,
    product: number,
    start: string,
    end: string,
  ) =>
    getJson<{ resources: WalkinResource[]; issues: WalkinPeriodIssue[] }>(
      `/api/manage/walkin/resources/?pool=${pool}&product=${product}` +
        `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
    ),
  searchBorrowers: (q: string) =>
    getJson<BorrowerCandidate[]>(
      `/api/manage/borrower-search/?q=${encodeURIComponent(q)}`,
    ),
  createWalkin: (payload: {
    borrower: number;
    pool: number;
    hand_out: boolean;
    note?: string;
    items: { product: number; resource: number; start: string; end: string }[];
  }) => mutate<ManagedBooking>("/api/manage/walkin/", "POST", payload),
  markResourceDefective: (id: number, note: string) =>
    mutate<{
      id: number;
      inventory_number: string;
      status: string;
      defect_note: string;
      rebooked: number;
      unfulfilled: number;
    }>(`/api/manage/resources/${id}/defective/`, "POST", { note }),
  markResourceAvailable: (id: number) =>
    mutate<{ id: number; inventory_number: string; status: string; defect_note: string }>(
      `/api/manage/resources/${id}/available/`,
      "POST",
    ),
  // Admin: resource-pool management.
  // `lending: true` opts a lending-area pool picker into the admin's pool
  // scope ("My pools"); the admin area's pool management omits it (all pools).
  listPools: (params?: ListParams & { lending?: boolean }) => {
    const { lending, ...rest } = params ?? {};
    const qs = listQuery(rest);
    const scope = lending ? `${qs ? "&" : "?"}scope=lending` : "";
    return getJson<Paginated<ResourcePool>>(`/api/manage/pools/${qs}${scope}`);
  },
  createPool: (data: ResourcePoolInput) =>
    mutate<ResourcePool>("/api/manage/pools/", "POST", data),
  updatePool: (id: number, data: Partial<ResourcePoolInput>) =>
    mutate<ResourcePool>(`/api/manage/pools/${id}/`, "PATCH", data),
  /** One managed pool (lenders: only their pools). */
  getManagePool: (id: number) => getJson<ResourcePool>(`/api/manage/pools/${id}/`),
  // LTI course pools: courses linked to a pool (its lenders/owner + admins).
  listPoolCourses: (poolId: number) =>
    getJson<PoolCourse[]>(`/api/manage/pools/${poolId}/courses/`),
  updatePoolCourse: (poolId: number, linkId: number, data: { is_active: boolean }) =>
    mutate<PoolCourse>(`/api/manage/pools/${poolId}/courses/${linkId}/`, "PATCH", data),
  deletePoolCourse: (poolId: number, linkId: number) =>
    mutate<void>(`/api/manage/pools/${poolId}/courses/${linkId}/`, "DELETE"),
  deletePool: (id: number) => mutate<void>(`/api/manage/pools/${id}/`, "DELETE"),
  getPoolLenders: (poolId: number) =>
    getJson<PoolLender[]>(`/api/manage/pools/${poolId}/lenders/`),
  setPoolLenders: (poolId: number, userIds: number[]) =>
    mutate<PoolLender[]>(`/api/manage/pools/${poolId}/lenders/`, "PUT", {
      user_ids: userIds,
    }),
  reorderPools: (order: number[]) =>
    mutate<{ status: string; count: number }>(
      "/api/manage/pools/reorder/",
      "POST",
      { order },
    ),
  // Admin: data import/export (whole system or a single pool) as a ZIP archive.
  exportData: async (poolId?: number): Promise<void> => {
    const qs = poolId ? `?pool=${poolId}` : "";
    const response = await fetch(`${API_BASE_URL}/api/manage/export/${qs}`, {
      headers: poolScopeHeaders(),
      credentials: "include",
    });
    if (!response.ok) throw new ApiError(i18n.t("Export failed."), response.status);
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const match = disposition.match(/filename="?([^"]+)"?/);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = match ? match[1] : "ausleihbar-export.zip";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },
  importData: async (file: File, dryRun: boolean): Promise<ImportSummary> => {
    const body = new FormData();
    body.append("file", file);
    if (dryRun) body.append("dry_run", "1");
    const response = await fetch(`${API_BASE_URL}/api/manage/import/`, {
      method: "POST",
      credentials: "include",
      headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...poolScopeHeaders() },
      body,
    });
    if (response.status === 413) throw new ApiError(tooLargeMessage(), 413);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new ApiError(
        extractApiError(data, response.status),
        response.status,
      );
    }
    return data as ImportSummary;
  },
  // Admin: product-type management.
  listProductTypes: (params?: ListParams) =>
    getJson<Paginated<ProductType>>(`/api/manage/product-types/${listQuery(params)}`),
  getProductType: (id: number) => getJson<ProductType>(`/api/manage/product-types/${id}/`),
  createProductType: (data: ProductTypeInput) =>
    mutate<ProductType>("/api/manage/product-types/", "POST", data),
  updateProductType: (id: number, data: Partial<ProductTypeInput>) =>
    mutate<ProductType>(`/api/manage/product-types/${id}/`, "PATCH", data),
  deleteProductType: (id: number) =>
    mutate<void>(`/api/manage/product-types/${id}/`, "DELETE"),
  // Per-attribute count of products with a non-empty, non-default value (§5.2).
  getAttributeUsage: (id: number) =>
    getJson<Record<string, number>>(
      `/api/manage/product-types/${id}/attribute-usage/`,
    ),
  /** AI-generated attribute-schema suggestions for a product type. The type's
   *  name/description give context; `hints` are optional extra guidance.
   *  `existingKeys` is excluded to avoid duplicates. */
  suggestAttributes: (
    input: { name?: string; description?: string; hints?: string; existingKeys: string[] },
  ) =>
    mutate<{ attributes: AttributeDef[] }>(
      "/api/manage/product-types/suggest-attributes/",
      "POST",
      {
        name: input.name ?? "",
        description: input.description ?? "",
        hints: input.hints ?? "",
        existing_keys: input.existingKeys,
      },
    ),
  /** AI: suggest up to 3 existing categories for a product from its texts
   *  (#98). `description` may be HTML (the backend strips it). */
  suggestCategories: (input: {
    title: string;
    shortDescription: string;
    description: string;
    productType?: number | null;
  }) =>
    mutate<{ suggestions: CategorySuggestion[] }>(
      "/api/manage/products/suggest-categories/",
      "POST",
      {
        title: input.title,
        short_description: input.shortDescription,
        description: input.description,
        ...(input.productType ? { product_type: input.productType } : {}),
      },
    ),
  // Admin: product management.
  listManagedProducts: (params: ListParams & { productType?: string } = {}) => {
    const base = listQuery(params);
    const type = params.productType
      ? `${base ? "&" : "?"}product_type=${encodeURIComponent(params.productType)}`
      : "";
    return getJson<Paginated<ManageProduct>>(`/api/manage/products/${base}${type}`);
  },
  createProduct: (data: ManageProductInput) =>
    mutate<ManageProduct>("/api/manage/products/", "POST", data),
  updateProduct: (id: number, data: Partial<ManageProductInput>) =>
    mutate<ManageProduct>(`/api/manage/products/${id}/`, "PATCH", data),
  getManagedProduct: (id: number) =>
    getJson<ManageProduct>(`/api/manage/products/${id}/`),
  deleteProduct: (id: number) =>
    mutate<void>(`/api/manage/products/${id}/`, "DELETE"),
  // Admin: set management (products lent together, §5.5).
  listSets: (params?: ListParams) =>
    getJson<Paginated<ManageSet>>(`/api/manage/product-sets/${listQuery(params)}`),
  createSet: (data: ManageSetInput) =>
    mutate<ManageSet>("/api/manage/product-sets/", "POST", data),
  updateSet: (id: number, data: Partial<ManageSetInput>) =>
    mutate<ManageSet>(`/api/manage/product-sets/${id}/`, "PATCH", data),
  deleteSet: (id: number) =>
    mutate<void>(`/api/manage/product-sets/${id}/`, "DELETE"),
  /** Products a set in `pool` may contain, with their unit count (#93). */
  listSetPoolProducts: (pool: number, set?: number | null) =>
    getJson<{ products: SetPoolProduct[] }>(
      `/api/manage/product-sets/pool-products/?pool=${pool}${set ? `&set=${set}` : ""}`,
    ),
  // Admin: section ("Sparte") management.
  listManagedSections: (params?: ListParams) =>
    getJson<Paginated<ManageSection>>(`/api/manage/sections/${listQuery(params)}`),
  createSection: (data: ManageSectionInput) =>
    mutate<ManageSection>("/api/manage/sections/", "POST", data),
  updateSection: (id: number, data: Partial<ManageSectionInput>) =>
    mutate<ManageSection>(`/api/manage/sections/${id}/`, "PATCH", data),
  deleteSection: (id: number) =>
    mutate<void>(`/api/manage/sections/${id}/`, "DELETE"),
  reorderSections: (ids: number[]) =>
    mutate<{ status: string; count: number }>(
      "/api/manage/sections/reorder/",
      "POST",
      { order: ids },
    ),
  // Admin: categories (#78). The list is a plain array in tree pre-order.
  listManagedCategories: () => getJson<ManageCategory[]>("/api/manage/categories/"),
  createCategory: (data: ManageCategoryInput) =>
    mutate<ManageCategory>("/api/manage/categories/", "POST", data),
  updateCategory: (id: number, data: Partial<ManageCategoryInput>) =>
    mutate<ManageCategory>(`/api/manage/categories/${id}/`, "PATCH", data),
  deleteCategory: (id: number) =>
    mutate<void>(`/api/manage/categories/${id}/`, "DELETE"),
  /** Reorder the children of `parent` (null = top level); `ids` must list
   *  every live sibling exactly once. */
  reorderCategories: (parent: number | null, ids: number[]) =>
    mutate<{ status: string; count: number }>(
      "/api/manage/categories/reorder/",
      "POST",
      { parent, order: ids },
    ),
  // Admin: inventory (resource) management.
  listInventory: (
    params: {
      pool?: number;
      status?: string;
      created_after?: string;
      page?: number;
      search?: string;
      pageSize?: number;
      /** Field name, `-field`, or `attr:<key>` / `-attr:<key>` for a device property. */
      ordering?: string;
      product?: number;
    } & ItemPropertyFilter = {},
  ) => {
    const q = new URLSearchParams();
    if (params.pool) q.set("pool", String(params.pool));
    if (params.status) q.set("status", params.status);
    if (params.created_after) q.set("created_after", params.created_after);
    if (params.product) q.set("product", String(params.product));
    setPropertyFilter(q, params);
    if (params.page) q.set("page", String(params.page));
    if (params.search) q.set("search", params.search);
    if (params.pageSize) q.set("page_size", String(params.pageSize));
    if (params.ordering) q.set("ordering", params.ordering);
    const qs = q.toString();
    return getJson<Paginated<ManageResource>>(
      `/api/manage/inventory/${qs ? `?${qs}` : ""}`,
    );
  },
  /** Products with per-status item counts and return dates (items page, #88).
   *  Item filters (pool/status/property) hide products without matching items. */
  listInventoryByProduct: (
    params: {
      page?: number;
      search?: string;
      pool?: number;
      status?: string;
      productType?: number;
    } & ItemPropertyFilter = {},
  ) => {
    const q = new URLSearchParams();
    if (params.page) q.set("page", String(params.page));
    if (params.search) q.set("search", params.search);
    if (params.pool) q.set("pool", String(params.pool));
    if (params.status) q.set("status", params.status);
    if (params.productType) q.set("product_type", String(params.productType));
    setPropertyFilter(q, params);
    const qs = q.toString();
    return getJson<Paginated<ProductItemSummary>>(
      `/api/manage/inventory/by-product/${qs ? `?${qs}` : ""}`,
    );
  },
  createResource: (data: ManageResourceInput) =>
    mutate<ManageResource>("/api/manage/inventory/", "POST", data),
  updateResource: (id: number, data: Partial<ManageResourceInput>) =>
    mutate<ManageResource>(`/api/manage/inventory/${id}/`, "PATCH", data),
  deleteResource: (id: number) =>
    mutate<void>(`/api/manage/inventory/${id}/`, "DELETE"),
  getInventoryItem: (id: number | string) =>
    getJson<ResourceDetail>(`/api/manage/inventory/${id}/`),
  getInventoryDefects: () =>
    getJson<{ resources: DefectRow[] }>("/api/manage/inventory/defects/"),
  // Per-pool GitLab defect-ticket settings (lender-scoped). The token is
  // write-only: never read back, only `defect_gitlab_token_set` reports it.
  getDefectTickets: () =>
    getJson<DefectTicketConfig[]>("/api/manage/defect-tickets/"),
  updateDefectTicket: (
    poolId: number,
    body: { defect_gitlab_url: string; defect_gitlab_token?: string },
  ) =>
    mutate<DefectTicketConfig>(
      `/api/manage/defect-tickets/${poolId}/`,
      "PATCH",
      body,
    ),
  // Device QR sticker image (authenticated) — returns an object URL.
  getInventoryQr: async (id: number): Promise<string> => {
    const response = await fetch(`${API_BASE_URL}/api/manage/inventory/${id}/qr/`, {
      headers: poolScopeHeaders(),
      credentials: "include",
    });
    if (!response.ok) throw new Error(`QR image failed (${response.status})`);
    return URL.createObjectURL(await response.blob());
  },
  suggestInventoryNumber: (pool: number) =>
    getJson<{ inventory_number: string; qr_code_id: string }>(
      `/api/manage/inventory/suggest-number/?pool=${pool}`,
    ),
  // Admin: user management (roles & lender pool memberships).
  listUsers: (
    params: { search?: string; role?: string; page?: number; active?: boolean } = {},
  ) => {
    const q = new URLSearchParams();
    if (params.search) q.set("search", params.search);
    if (params.active) q.set("active", "1");
    if (params.role) q.set("role", params.role);
    if (params.page) q.set("page", String(params.page));
    const qs = q.toString();
    return getJson<Paginated<ManageUser>>(
      `/api/manage/users/${qs ? `?${qs}` : ""}`,
    );
  },
  getUser: (id: number) => getJson<ManageUser>(`/api/manage/users/${id}/`),
  /** Login claims (SSO) stored at the user's last sign-in (admin only). */
  getUserClaims: (id: number) =>
    getJson<{ claims: Record<string, unknown> }>(`/api/manage/users/${id}/claims/`),
  updateUserRole: (
    id: number,
    data: { is_admin?: boolean; is_active?: boolean },
  ) => mutate<ManageUser>(`/api/manage/users/${id}/`, "PATCH", data),
  setUserPools: (id: number, poolIds: number[]) =>
    mutate<ManageUser>(`/api/manage/users/${id}/pools/`, "PUT", {
      pool_ids: poolIds,
    }),
  setUserGroups: (id: number, groupIds: number[]) =>
    mutate<ManageUser>(`/api/manage/users/${id}/groups/`, "PUT", {
      group_ids: groupIds,
    }),
  getUserBookings: (
    id: number,
    group: "upcoming" | "handed_out" | "completed",
    page = 1,
  ) =>
    getJson<Paginated<Booking>>(
      `/api/manage/users/${id}/bookings/?group=${group}&page=${page}`,
    ),
  // Lending-desk borrower profile (lenders + admins): identity, status, history.
  getBorrowerProfile: (id: number) =>
    getJson<BorrowerProfile>(`/api/manage/borrower-profiles/${id}/`),
  getBorrowerBookings: (
    id: number,
    group: "upcoming" | "handed_out" | "completed",
    page = 1,
  ) =>
    getJson<Paginated<Booking>>(
      `/api/manage/borrower-profiles/${id}/bookings/?group=${group}&page=${page}`,
    ),
  // Strikes (lenders issue via a booking; admins manage).
  createStrike: (data: StrikeInput) =>
    mutate<Strike>("/api/manage/strikes/", "POST", data),
  previewStrike: (data: StrikeInput) =>
    mutate<StrikePreview>("/api/manage/strikes/preview/", "POST", data),
  deleteStrike: (id: number) => mutate<void>(`/api/manage/strikes/${id}/`, "DELETE"),
  unblockUser: (id: number) =>
    mutate<ManageUser>(`/api/manage/users/${id}/unblock/`, "POST"),
  getStrikeSetting: () => getJson<StrikeSetting>("/api/manage/strike-setting/"),
  updateStrikeSetting: (data: StrikeSetting) =>
    mutate<StrikeSetting>("/api/manage/strike-setting/", "PUT", data),
  getRetentionSetting: () =>
    getJson<RetentionSetting>("/api/manage/retention-setting/"),
  updateRetentionSetting: (data: { enabled: boolean; retention_days: number }) =>
    mutate<RetentionSetting>("/api/manage/retention-setting/", "PUT", data),
  // Admin: central trash bin (soft-deleted catalog items).
  listTrash: () => getJson<TrashItem[]>("/api/manage/trash/"),
  restoreTrash: (type: string, id: number) =>
    mutate<{ detail: string }>(`/api/manage/trash/${type}/${id}/restore/`, "POST"),
  purgeTrashItem: (type: string, id: number) =>
    mutate<void>(`/api/manage/trash/${type}/${id}/`, "DELETE"),
  emptyTrash: () => mutate<void>("/api/manage/trash/", "DELETE"),
  getTrashSetting: () => getJson<TrashSetting>("/api/manage/trash-setting/"),
  updateTrashSetting: (data: { retention_days: number }) =>
    mutate<TrashSetting>("/api/manage/trash-setting/", "PUT", data),
  // Admin: access groups (pool eligibility rules).
  // The full list (pickers and the groups page need every group).
  listAccessGroups: () =>
    getJson<Paginated<AccessGroup>>("/api/manage/access-groups/?page_size=2000"),
  createAccessGroup: (data: AccessGroupInput) =>
    mutate<AccessGroup>("/api/manage/access-groups/", "POST", data),
  updateAccessGroup: (id: number, data: Partial<AccessGroupInput>) =>
    mutate<AccessGroup>(`/api/manage/access-groups/${id}/`, "PATCH", data),
  listAccessGroupMembers: (id: number) =>
    getJson<AccessGroupMember[]>(`/api/manage/access-groups/${id}/members/`),
  deleteAccessGroup: (id: number) =>
    mutate<void>(`/api/manage/access-groups/${id}/`, "DELETE"),
  // Lending desk: manual members of the pure access groups of the caller's
  // pools (#171; lenders and admins).
  listMaintainableGroups: () =>
    getJson<MaintainableGroup[]>("/api/manage/access-groups/maintainable/"),
  addGroupMember: (groupId: number, userId: number) =>
    mutate<MaintainableGroup>(`/api/manage/access-groups/${groupId}/members/`, "POST", {
      user: userId,
    }),
  removeGroupMember: (groupId: number, userId: number) =>
    mutate<void>(`/api/manage/access-groups/${groupId}/members/${userId}/`, "DELETE"),
  importHolidays: (country: string, subdiv: string, year: number) =>
    mutate<{ created: { date: string; name: string }[]; count: number }>(
      "/api/manage/holidays/import/",
      "POST",
      { country, subdiv, year },
    ),
  // Admin/lender: block days (Sperrtage).
  // ``when`` splits upcoming (incl. running today) from past blocks (#136);
  // ``pageSize`` defaults to the server's 25 — the managers ask for all.
  listBlocks: (pool?: number, when?: "upcoming" | "past", pageSize?: number) => {
    const params = new URLSearchParams();
    if (pool) params.set("pool", String(pool));
    if (when) params.set("when", when);
    if (pageSize) params.set("page_size", String(pageSize));
    const qs = params.toString();
    return getJson<Paginated<BlockDay>>(`/api/manage/blocks/${qs ? `?${qs}` : ""}`);
  },
  createBlock: (data: BlockDayInput) =>
    mutate<BlockDay>("/api/manage/blocks/", "POST", data),
  deleteBlock: (id: number) => mutate<void>(`/api/manage/blocks/${id}/`, "DELETE"),
  // Lenders/admins: per-product lending statistics.
  getProductStats: (
    params: { from?: string; to?: string; pool?: number } = {},
  ) => {
    const q = new URLSearchParams();
    if (params.from) q.set("from", params.from);
    if (params.to) q.set("to", params.to);
    if (params.pool) q.set("pool", String(params.pool));
    const qs = q.toString();
    return getJson<ProductStatsResponse>(
      `/api/manage/stats/products/${qs ? `?${qs}` : ""}`,
    );
  },
  getOverviewStats: (
    params: { from?: string; to?: string; pool?: number } = {},
  ) => {
    const q = new URLSearchParams();
    if (params.from) q.set("from", params.from);
    if (params.to) q.set("to", params.to);
    if (params.pool) q.set("pool", String(params.pool));
    const qs = q.toString();
    return getJson<OverviewStats>(
      `/api/manage/stats/overview/${qs ? `?${qs}` : ""}`,
    );
  },
  getDefectStats: (pool?: number) =>
    getJson<DefectStats>(
      `/api/manage/stats/defects/${pool ? `?pool=${pool}` : ""}`,
    ),
  getCapacityStats: () =>
    getJson<CapacityStats>("/api/manage/stats/capacity/"),
  getProductTimeseries: (
    productId: number,
    params: { from?: string; to?: string; pool?: number; bucket?: string } = {},
  ) => {
    const q = new URLSearchParams();
    if (params.from) q.set("from", params.from);
    if (params.to) q.set("to", params.to);
    if (params.pool) q.set("pool", String(params.pool));
    if (params.bucket) q.set("bucket", params.bucket);
    const qs = q.toString();
    return getJson<ProductTimeseries>(
      `/api/manage/stats/products/${productId}/timeseries/${qs ? `?${qs}` : ""}`,
    );
  },
  // Admin: public-holiday region (auto-loads holidays across the horizon).
  getHolidaySetting: () =>
    getJson<HolidaySetting>("/api/manage/holiday-setting/"),
  updateHolidaySetting: (data: { country: string; subdivision: string }) =>
    mutate<HolidaySetting>("/api/manage/holiday-setting/", "PUT", data),
  // Admin: LTI (LMS platforms, tool endpoints, self-service pool switch).
  getLtiSetting: () => getJson<LtiSetting>("/api/manage/lti-setting/"),
  updateLtiSetting: (data: Partial<LtiSetting>) =>
    mutate<LtiSetting>("/api/manage/lti-setting/", "PATCH", data),
  listLtiPlatforms: () =>
    getJson<Paginated<LtiPlatform>>("/api/manage/lti/platforms/?page_size=1000"),
  createLtiPlatform: (data: LtiPlatformInput) =>
    mutate<LtiPlatform>("/api/manage/lti/platforms/", "POST", data),
  updateLtiPlatform: (id: number, data: Partial<LtiPlatformInput>) =>
    mutate<LtiPlatform>(`/api/manage/lti/platforms/${id}/`, "PATCH", data),
  deleteLtiPlatform: (id: number) =>
    mutate<void>(`/api/manage/lti/platforms/${id}/`, "DELETE"),
  listLtiRegistrationLinks: () =>
    getJson<Paginated<LtiRegistrationLink>>("/api/manage/lti/registration-links/?page_size=1000"),
  createLtiRegistrationLink: (note: string) =>
    mutate<LtiRegistrationLink>("/api/manage/lti/registration-links/", "POST", { note }),
  revokeLtiRegistrationLink: (id: number) =>
    mutate<void>(`/api/manage/lti/registration-links/${id}/`, "DELETE"),
  getLtiToolInfo: () => getJson<LtiToolInfo>("/api/manage/lti/tool/"),
  getCartSetting: () => getJson<CartSetting>("/api/manage/cart-setting/"),
  updateCartSetting: (data: { hold_minutes: number }) =>
    mutate<CartSetting>("/api/manage/cart-setting/", "PUT", data),
  getShopSetting: () => getJson<ShopSetting>("/api/manage/shop-setting/"),
  updateShopSetting: (data: Partial<ShopSetting>) =>
    mutate<ShopSetting>("/api/manage/shop-setting/", "PUT", data),
  getNotificationSetting: () =>
    getJson<NotificationSetting>("/api/manage/notification-setting/"),
  updateNotificationSetting: (data: Partial<NotificationSetting>) =>
    mutate<NotificationSetting>("/api/manage/notification-setting/", "PUT", data),
  // Public welcome page (for not-yet-logged-in visitors).
  getWelcome: () => getJson<WelcomeData>("/api/welcome/"),
  getWelcomeSetting: () => getJson<WelcomeSetting>("/api/manage/welcome-setting/"),
  updateWelcomeSetting: (data: { text: string }) =>
    mutate<WelcomeSetting>("/api/manage/welcome-setting/", "PUT", data),
  /** Public shop branding (institution logo) for the header. */
  getBranding: () => getJson<Branding>("/api/branding/"),
  /** Admin: upload the shop logo (image or SVG). */
  uploadShopLogo: async (file: File): Promise<Branding> => {
    const body = new FormData();
    body.append("logo", file, file.name);
    const response = await fetch(
      `${API_BASE_URL}/api/manage/welcome-setting/logo/`,
      {
        method: "POST",
        headers: { "X-CSRFToken": getCookie(CSRF_COOKIE_NAME) ?? "", ...commonHeaders() },
        credentials: "include",
        body,
      },
    );
    if (!response.ok) {
      throw new Error(
        await uploadErrorMessage(
          response,
          `Logo upload failed (${response.status})`,
        ),
      );
    }
    return response.json() as Promise<Branding>;
  },
  deleteShopLogo: () =>
    mutate<Branding>("/api/manage/welcome-setting/logo/", "DELETE"),

  // --- Content pages (CMS): footer links + admin CRUD ---
  /** Public footer links (published, footer-flagged pages). */
  getFooterPages: () => getJson<PageLink[]>("/api/pages/"),
  /** Public read of one published page by slug. */
  getPage: (slug: string) => getJson<PageDetail>(`/api/pages/${slug}/`),
  /** Public data register shown on the privacy page. */
  getDataRegister: () => getJson<DataRegister>("/api/data-register/"),
  /** App admins: has the register changed since it was last confirmed? */
  getDataRegisterStatus: () =>
    getJson<DataRegisterStatus>("/api/manage/data-register/status/"),
  acknowledgeDataRegister: (fingerprint: string) =>
    mutate<DataRegisterStatus>("/api/manage/data-register/acknowledge/", "POST", { fingerprint }),
  listPages: () => getJson<Paginated<CmsPage>>("/api/manage/pages/?page_size=2000"),
  createPage: (data: CmsPageInput) =>
    mutate<CmsPage>("/api/manage/pages/", "POST", data),
  updatePage: (id: number, data: Partial<CmsPageInput>) =>
    mutate<CmsPage>(`/api/manage/pages/${id}/`, "PATCH", data),
  deletePage: (id: number) => mutate<void>(`/api/manage/pages/${id}/`, "DELETE"),
  reorderPages: (ids: number[]) =>
    mutate<{ status: string; count: number }>(
      "/api/manage/pages/reorder/",
      "POST",
      { order: ids },
    ),
};
