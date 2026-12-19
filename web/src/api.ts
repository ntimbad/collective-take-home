// The only module that calls our API.

export type Transaction = {
  id: string;
  posted_on: string;
  merchant: string;
  description: string;
  amount_cents: number;
  signed_amount_cents: number;
  direction: "debit" | "credit";
  currency: string;
  category: string | null;
  status: "pending" | "posted";
};

export type TransactionPage = {
  results: Transaction[];
  next_cursor: string | null;
  last_synced_at: string | null;
  stale: boolean;
};

export type Filters = { category?: string; from?: string; to?: string };

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError(0, "network", "Can't reach the server.");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    // No error body means our API never answered (e.g. the dev proxy couldn't reach it).
    const err = body?.error ?? { code: "network", message: "Can't reach the server." };
    throw new ApiError(res.status, err.code, err.message);
  }
  if (body && typeof body === "object" && "last_synced_at" in body) {
    window.dispatchEvent(new CustomEvent(SYNCED, { detail: body.last_synced_at }));
  }
  return body as T;
}

/** Fired whenever a response says when we last synced, so the Refresh button can show it. */
export const SYNCED = "synced";

/** Full sync with Ledgerly now. 502 means Ledgerly failed and nothing changed. */
export function syncNow() {
  return request<{ upserted: number; deleted: number; seen: number; last_synced_at: string | null; stale: boolean }>(
    "/api/sync",
    { method: "POST" },
  );
}

export function listTransactions(filters: Filters, cursor?: string | null) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(filters)) if (v) q.set(k, v);
  if (cursor) q.set("cursor", cursor);
  return request<TransactionPage>(`/api/transactions?${q}`);
}

export async function listCategories() {
  return (await request<{ categories: string[] }>("/api/categories")).categories;
}

export function formatMoney(cents: number, currency: string) {
  return new Intl.NumberFormat("en-US", { style: "currency", currency, signDisplay: "always" }).format(cents / 100);
}

export type Summary = {
  month: string;
  spend_cents: number;
  income_cents: number;
  net_cents: number;
  pending_spend_cents: number;
  pending_income_cents: number;
  uncategorized_cents: number;
  unclassified_credit_cents: number;
  by_category: { category: string | null; spend_cents: number }[];
  last_synced_at: string | null;
  stale: boolean;
};

export function getSummary(month: string) {
  return request<Summary>(`/api/summary?month=${encodeURIComponent(month)}`);
}

export async function listSummaryMonths() {
  return (await request<{ months: string[] }>("/api/summary/months")).months;
}

export function recategorize(id: string, category: string | null) {
  return request<Transaction>(`/api/transactions/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ category }),
  });
}

export type Suggestion = { category: string; source: "history" | "rule" | "llm"; reason: string };
export type ReviewRow = Transaction & { suggestion: Suggestion | null };
export type Review = {
  results: ReviewRow[];
  count: number;
  total_cents: number;
  last_synced_at: string | null;
  stale: boolean;
};

export function getReview() {
  return request<Review>("/api/review");
}

export function getReviewCount() {
  return request<{ count: number; total_cents: number }>("/api/review/count");
}

/** Fired after any category change, so the "To categorize" badge can refresh. */
export const CATEGORY_CHANGED = "category-changed";
