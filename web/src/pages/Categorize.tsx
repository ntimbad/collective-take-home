import { useCallback, useEffect, useState } from "react";
import { ApiError, ReviewRow, Transaction, formatMoney, getReview, listCategories } from "../api";
import { CategoryEditor } from "../recategorize";
import { StaleBanner } from "../refresh";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; rows: ReviewRow[]; nextCursor: string | null; count: number; total: number };

export function Categorize() {
  const [categories, setCategories] = useState<string[]>([]);
  const [state, setState] = useState<State>({ kind: "loading" });
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);

  // A row leaves the list once Ledgerly confirms it has a category. The totals cover rows we haven't loaded, so
  // take this one off them instead of adding up what's on screen.
  const removeRow = (row: Transaction) =>
    setState((s) => {
      if (s.kind !== "ready" || row.category === null || !s.rows.some((r) => r.id === row.id)) return s;
      return {
        ...s,
        rows: s.rows.filter((r) => r.id !== row.id),
        count: Math.max(0, s.count - 1),
        total: Math.max(0, s.total - row.amount_cents),
      };
    });

  useEffect(() => {
    listCategories().then(setCategories, () => setCategories([]));
  }, []);

  const load = useCallback(() => {
    setState({ kind: "loading" });
    getReview().then(
      (r) =>
        setState({ kind: "ready", rows: r.results, nextCursor: r.next_cursor, count: r.count, total: r.total_cents }),
      (e: ApiError) => setState({ kind: "error", message: e.message }),
    );
  }, []);

  useEffect(load, [load]);

  const nextCursor = state.kind === "ready" ? state.nextCursor : null;
  const loadMore = useCallback(async () => {
    setLoadingMore(true);
    setMoreError(null);
    try {
      const r = await getReview(nextCursor);
      setState((s) =>
        s.kind !== "ready" || s.nextCursor !== nextCursor // this page is already in
          ? s
          : { kind: "ready", rows: [...s.rows, ...r.results], nextCursor: r.next_cursor, count: r.count, total: r.total_cents },
      );
    } catch (e) {
      setMoreError((e as ApiError).message);
    } finally {
      setLoadingMore(false);
    }
  }, [nextCursor]);

  const rows = state.kind === "ready" ? state.rows : [];
  const count = state.kind === "ready" ? state.count : 0;

  // Cleared this page and there are more: bring in the next one without a click.
  const pageCleared = nextCursor !== null && rows.length === 0;
  useEffect(() => {
    if (pageCleared) loadMore();
  }, [pageCleared, loadMore]);

  return (
    <section>
      <header className="page-header">
        <h1>
          To categorize
          {count > 0 && <span className="count-pill">{count}</span>}
        </h1>
        {state.kind === "ready" && count > 0 && (
          <p className="muted">
            {count} {count === 1 ? "transaction" : "transactions"} to review ·{" "}
            {formatMoney(state.total, "USD").replace(/^\+/, "")} not in a category
          </p>
        )}
      </header>

      {state.kind === "ready" && <StaleBanner what="this list" />}

      {state.kind === "loading" && <p className="muted">Loading…</p>}

      {state.kind === "error" && (
        <div className="error" role="alert">
          <p>Couldn't load transactions to categorize. {state.message}</p>
          <button onClick={load}>Retry</button>
        </div>
      )}

      {state.kind === "ready" && rows.length === 0 && nextCursor === null && (
        <div className="empty all-sorted">
          <p className="all-sorted-mark" aria-hidden="true">✓</p>
          <p>
            <strong>All sorted.</strong> Every transaction has a category.
          </p>
        </div>
      )}

      {rows.length > 0 && (
        <ul className="review-list">
          {rows.map((t) => (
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
                  onSaved={removeRow}
                />
              </div>
            </li>
          ))}
        </ul>
      )}

      {moreError && (
        <p className="banner" role="alert">
          Couldn't load more. {moreError}
        </p>
      )}
      {nextCursor !== null && (
        <button className="more" onClick={loadMore} disabled={loadingMore}>
          {loadingMore ? "Loading…" : "Load more"}
        </button>
      )}
    </section>
  );
}
