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

/** Comes with every read. `syncing`: a sync is running or about to. `data_version`: goes up when a sync changes rows. */
export type SyncStatus = {
  last_synced_at: string | null; // any good sync, the last 2 days or full
  last_full_synced_at: string | null; // the last good full sync, which checks every transaction
  stale: boolean;
  syncing: boolean;
  data_version: number;
  skipped: number; // rows Ledgerly sent that we couldn't read
};

export type TransactionPage = SyncStatus & {
  results: Transaction[];
  next_cursor: string | null;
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
    lastStatus = body;
    window.dispatchEvent(new CustomEvent(SYNCED, { detail: body }));
  }
  return body as T;
}

/** Fired with a SyncStatus whenever a response carries one, so the top bar can show it. */
export const SYNCED = "synced";
let lastStatus: SyncStatus | null = null;
export const getLastStatus = () => lastStatus;

export type SyncJob = { id: number; state: "queued" | "running" | "succeeded" | "failed"; error: string };

/** Ask for a full sync with Ledgerly. A worker runs it: poll getSyncJob for the result. */
export function startSync() {
  return request<SyncJob>("/api/sync", { method: "POST" });
}

export function getSyncJob(id: number) {
  return request<SyncJob>(`/api/sync/jobs/${id}`);
}

export function getSyncStatus() {
  return request<SyncStatus>("/api/sync/status");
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

export type Summary = SyncStatus & {
  month: string;
  spend_cents: number;
  income_cents: number;
  net_cents: number;
  pending_spend_cents: number;
  pending_income_cents: number;
  uncategorized_cents: number;
  unclassified_credit_cents: number;
  by_category: { category: string | null; spend_cents: number }[];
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
/** One page of rows. `count` and `total_cents` cover every uncategorized row, not just these. */
export type Review = SyncStatus & {
  results: ReviewRow[];
  next_cursor: string | null;
  count: number;
  total_cents: number;
};

export function getReview(cursor?: string | null) {
  return request<Review>(cursor ? `/api/review?cursor=${encodeURIComponent(cursor)}` : "/api/review");
}

export function getReviewCount() {
  return request<{ count: number; total_cents: number }>("/api/review/count");
}

/** Fired after any category change, so the "To categorize" badge can refresh. */
export const CATEGORY_CHANGED = "category-changed";
