import { useCallback, useEffect, useState } from "react";
import { ApiError, Filters, Transaction, formatMoney, listCategories, listTransactions } from "../api";
import { CategorySelect, Toast, useRecategorize } from "../recategorize";

const FILTER_KEYS = ["category", "from", "to"] as const;

function readFilters(): Filters {
  const q = new URLSearchParams(window.location.search);
  const f: Filters = {};
  for (const k of FILTER_KEYS) {
    const v = q.get(k);
    if (v) f[k] = v;
  }
  return f;
}

function writeFilters(f: Filters) {
  const q = new URLSearchParams();
  for (const k of FILTER_KEYS) if (f[k]) q.set(k, f[k]!);
  const qs = q.toString();
  window.history.pushState(null, "", qs ? `?${qs}` : window.location.pathname);
}

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; rows: Transaction[]; nextCursor: string | null; stale: boolean; lastSyncedAt: string | null };

export function Transactions() {
  const [filters, setFilters] = useState<Filters>(readFilters);
  const [categories, setCategories] = useState<string[]>([]);
  const [state, setState] = useState<State>({ kind: "loading" });
  const [loadingMore, setLoadingMore] = useState(false);

  // A recategorized row stays in view even if it no longer matches the filter, so it doesn't vanish mid-click.
  const recat = useRecategorize((id, row) =>
    setState((s) =>
      s.kind !== "ready"
        ? s
        : { ...s, rows: row ? s.rows.map((r) => (r.id === id ? row : r)) : s.rows.filter((r) => r.id !== id) },
    ),
  );

  useEffect(() => {
    listCategories().then(setCategories, () => setCategories([]));
  }, []);

  const load = useCallback(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    listTransactions(filters).then(
      (p) => !cancelled && setState({ kind: "ready", rows: p.results, nextCursor: p.next_cursor, stale: p.stale, lastSyncedAt: p.last_synced_at }),
      (e: ApiError) => !cancelled && setState({ kind: "error", message: e.message }),
    );
    return () => {
      cancelled = true;
    };
  }, [filters]);

  useEffect(load, [load]);

  function update(next: Filters) {
    writeFilters(next);
    setFilters(next);
  }

  async function loadMore() {
    if (state.kind !== "ready" || !state.nextCursor) return;
    setLoadingMore(true);
    try {
      const p = await listTransactions(filters, state.nextCursor);
      setState({ ...state, rows: [...state.rows, ...p.results], nextCursor: p.next_cursor });
    } catch (e) {
      setState({ kind: "error", message: (e as ApiError).message });
    } finally {
      setLoadingMore(false);
    }
  }

  const hasFilters = FILTER_KEYS.some((k) => filters[k]);
  const clear = () => update({});

  return (
    <section>
      <Toast message={recat.toast} onDismiss={recat.dismissToast} />
      <h1>Transactions</h1>

      <form className="filters" onSubmit={(e) => e.preventDefault()}>
        <label>
          Category
          <select value={filters.category ?? ""} onChange={(e) => update({ ...filters, category: e.target.value || undefined })}>
            <option value="">All</option>
            <option value="uncategorized">Uncategorized</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input type="date" value={filters.from ?? ""} max={filters.to} onChange={(e) => update({ ...filters, from: e.target.value || undefined })} />
        </label>
        <label>
          To
          <input type="date" value={filters.to ?? ""} min={filters.from} onChange={(e) => update({ ...filters, to: e.target.value || undefined })} />
        </label>
        <button type="button" onClick={clear} disabled={!hasFilters}>
          Clear
        </button>
      </form>

      {state.kind === "ready" && state.stale && (
        <p className="banner" role="status">
          Ledgerly isn't responding, so this list may be out of date.
          {state.lastSyncedAt && ` Last synced ${new Date(state.lastSyncedAt).toLocaleString()}.`}
        </p>
      )}

      {state.kind === "loading" && <p className="muted">Loading transactions…</p>}

      {state.kind === "error" && (
        <div className="error" role="alert">
          <p>Couldn't load transactions. {state.message}</p>
          <button onClick={load}>Retry</button>
        </div>
      )}

      {state.kind === "ready" && state.rows.length === 0 && (
        <div className="empty">
          <p>{hasFilters ? "No transactions match these filters." : "No transactions yet."}</p>
          {hasFilters && <button onClick={clear}>Clear filters</button>}
        </div>
      )}

      {state.kind === "ready" && state.rows.length > 0 && (
        <>
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Merchant</th>
                <th>Description</th>
                <th>Category</th>
                <th>Status</th>
                <th className="num">Amount</th>
              </tr>
            </thead>
            <tbody>
              {state.rows.map((t) => (
                <tr key={t.id}>
                  <td className="nowrap">{t.posted_on}</td>
                  <td className="truncate" title={t.merchant}>
                    {t.merchant}
                  </td>
                  <td className="truncate muted" title={t.description}>
                    {t.description}
                  </td>
                  <td>
                    <CategorySelect
                      value={t.category}
                      categories={categories}
                      disabled={recat.busy.has(t.id)}
                      onChange={(c) => recat.change(t, c)}
                    />
                  </td>
                  <td>{t.status === "pending" ? <span className="chip pending">Pending</span> : "Posted"}</td>
                  <td className={`num ${t.direction}`}>
                    {formatMoney(t.signed_amount_cents, t.currency)}
                    {t.currency !== "USD" && <span className="muted"> {t.currency}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {state.nextCursor && (
            <button className="more" onClick={loadMore} disabled={loadingMore}>
              {loadingMore ? "Loading…" : "Load more"}
            </button>
          )}
        </>
      )}
    </section>
  );
}
