import { useCallback, useEffect, useState } from "react";
import { ApiError, ReviewRow, Transaction, formatMoney, getReview, listCategories } from "../api";
import { CategoryEditor } from "../recategorize";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; rows: ReviewRow[]; stale: boolean; lastSyncedAt: string | null };

export function Categorize() {
  const [categories, setCategories] = useState<string[]>([]);
  const [state, setState] = useState<State>({ kind: "loading" });

  // A row leaves the list once Ledgerly confirms it has a category.
  const replaceRow = (row: Transaction) =>
    setState((s) =>
      s.kind !== "ready" ? s : { ...s, rows: s.rows.map((r) => (r.id === row.id ? { ...r, ...row } : r)) },
    );

  useEffect(() => {
    listCategories().then(setCategories, () => setCategories([]));
  }, []);

  const load = useCallback(() => {
    setState({ kind: "loading" });
    getReview().then(
      (r) => setState({ kind: "ready", rows: r.results, stale: r.stale, lastSyncedAt: r.last_synced_at }),
      (e: ApiError) => setState({ kind: "error", message: e.message }),
    );
  }, []);

  useEffect(load, [load]);

  const open = state.kind === "ready" ? state.rows.filter((r) => r.category === null) : [];
  const total = open.reduce((sum, r) => sum + r.amount_cents, 0);

  return (
    <section>
      <header className="page-header">
        <h1>
          To categorize
          {open.length > 0 && <span className="count-pill">{open.length}</span>}
        </h1>
        {state.kind === "ready" && open.length > 0 && (
          <p className="muted">
            {open.length} {open.length === 1 ? "transaction" : "transactions"} to review ·{" "}
            {formatMoney(total, "USD").replace(/^\+/, "")} not in a category
          </p>
        )}
      </header>

      {state.kind === "ready" && state.stale && (
        <p className="banner" role="status">
          Ledgerly isn't responding, so this list may be out of date.
          {state.lastSyncedAt && ` Last synced ${new Date(state.lastSyncedAt).toLocaleString()}.`}
        </p>
      )}

      {state.kind === "loading" && <p className="muted">Loading…</p>}

      {state.kind === "error" && (
        <div className="error" role="alert">
          <p>Couldn't load transactions to categorize. {state.message}</p>
          <button onClick={load}>Retry</button>
        </div>
      )}

      {state.kind === "ready" && open.length === 0 && (
        <div className="empty all-sorted">
          <p className="all-sorted-mark" aria-hidden="true">✓</p>
          <p>
            <strong>All sorted.</strong> Every transaction has a category.
          </p>
        </div>
      )}

      {open.length > 0 && (
        <ul className="review-list">
          {open.map((t) => (
            <li key={t.id} className="review-item">
              <span className="unread-dot" aria-hidden="true" />
              <div className="review-main">
                <strong className="truncate" title={t.merchant}>
                  {t.merchant}
                </strong>
                <span className="muted truncate" title={t.description}>
                  {t.posted_on} · {t.description}
                  {t.status === "pending" && <span className="chip pending">Pending</span>}
                </span>
              </div>
              <span className={`num ${t.direction}`}>{formatMoney(t.signed_amount_cents, t.currency)}</span>
              <div className="review-actions">
                {t.suggestion ? (
                  <span className="suggestion" title={t.suggestion.reason}>
                    Suggested: <strong>{t.suggestion.category}</strong>
                    <span className="muted"> · {t.suggestion.reason}</span>
                  </span>
                ) : (
                  <span className="muted">No suggestion</span>
                )}
                <CategoryEditor
                  txn={t}
                  categories={categories}
                  suggestion={t.suggestion?.category}
                  onSaved={replaceRow}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
