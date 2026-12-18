import { useCallback, useEffect, useState } from "react";
import { ApiError, Summary as SummaryData, formatMoney, getReviewCount, getSummary, listSummaryMonths } from "../api";
import { navigate } from "../nav";

const usd = (cents: number) => formatMoney(cents, "USD").replace(/^\+/, "");

function monthLabel(m: string) {
  const [y, mo] = m.split("-").map(Number);
  return new Date(y, mo - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

function monthRange(m: string) {
  const [y, mo] = m.split("-").map(Number);
  const last = new Date(y, mo, 0).getDate();
  return { from: `${m}-01`, to: `${m}-${String(last).padStart(2, "0")}` };
}

function setMonthInUrl(m: string) {
  window.history.replaceState(null, "", `?month=${m}`);
}

type State = { kind: "loading" } | { kind: "error"; message: string } | { kind: "ready"; data: SummaryData };

export function Summary() {
  const [months, setMonths] = useState<string[] | null>(null);
  const [month, setMonth] = useState<string | null>(() => new URLSearchParams(window.location.search).get("month"));
  const [state, setState] = useState<State>({ kind: "loading" });
  const [todo, setTodo] = useState<{ count: number; total: number } | null>(null);

  // The review badge covers every month. If it fails to load, the summary is still fine without it.
  useEffect(() => {
    getReviewCount().then((r) => setTodo({ count: r.count, total: r.total_cents }), () => setTodo(null));
  }, []);

  // Default to the latest month that has data, not the current month.
  const loadMonths = useCallback(() => {
    setState({ kind: "loading" });
    listSummaryMonths().then(
      (ms) => {
        setMonths(ms);
        if (!month && ms.length) {
          setMonth(ms[0]);
          setMonthInUrl(ms[0]);
        }
        if (!ms.length && !month) setState({ kind: "error", message: "No transactions yet." });
      },
      // With a month already chosen, the summary itself still loads; the picker just shows that month.
      (e: ApiError) => (month ? setMonths([]) : setState({ kind: "error", message: e.message })),
    );
  }, [month]);

  useEffect(loadMonths, []); // eslint-disable-line react-hooks/exhaustive-deps

  const load = useCallback(() => {
    if (!month) return;
    let cancelled = false;
    setState({ kind: "loading" });
    getSummary(month).then(
      (data) => !cancelled && setState({ kind: "ready", data }),
      (e: ApiError) => !cancelled && setState({ kind: "error", message: e.message }),
    );
    return () => {
      cancelled = true;
    };
  }, [month]);

  useEffect(load, [load]);

  function pick(m: string) {
    setMonthInUrl(m);
    setMonth(m);
  }

  function openCategory(category: string | null) {
    if (category === null) return navigate("/categorize"); // uncategorized goes to the "To categorize" page
    const { from, to } = monthRange(month!);
    navigate(`/?category=${category}&from=${from}&to=${to}`);
  }

  const options = months && month && !months.includes(month) ? [month, ...months] : months ?? [];

  return (
    <section>
      <h1>Monthly summary</h1>

      <div className="filters">
        <label>
          Month
          <select value={month ?? ""} onChange={(e) => pick(e.target.value)} disabled={!options.length}>
            {options.map((m) => (
              <option key={m} value={m}>
                {monthLabel(m)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {todo && todo.count > 0 && (
        <p className="badge-banner">
          <a
            href="/categorize"
            onClick={(e) => {
              e.preventDefault();
              navigate("/categorize");
            }}
          >
            {todo.count} uncategorized, {usd(todo.total)} not in a category. Categorize them →
          </a>
        </p>
      )}

      {state.kind === "ready" && state.data.stale && (
        <p className="banner" role="status">
          Ledgerly isn't responding, so these numbers may be out of date.
          {state.data.last_synced_at && ` Last synced ${new Date(state.data.last_synced_at).toLocaleString()}.`}
        </p>
      )}

      {state.kind === "loading" && <p className="muted">Loading summary…</p>}

      {state.kind === "error" && (
        <div className="error" role="alert">
          <p>Couldn't load the summary. {state.message}</p>
          <button onClick={month ? load : loadMonths}>Retry</button>
        </div>
      )}

      {state.kind === "ready" && <SummaryBody data={state.data} onOpen={openCategory} />}
    </section>
  );
}

function PendingNote({ cents }: { cents: number }) {
  return (
    <small className="pending-note" title="Pending transactions can still change amount before they post.">
      incl. {usd(cents)} pending
    </small>
  );
}

function SummaryBody({ data, onOpen }: { data: SummaryData; onOpen: (c: string | null) => void }) {
  if (data.by_category.length === 0 && data.income_cents === 0 && data.unclassified_credit_cents === 0) {
    return (
      <div className="empty">
        <p>No transactions in {monthLabel(data.month)}.</p>
      </div>
    );
  }

  const max = Math.max(1, ...data.by_category.map((g) => Math.abs(g.spend_cents)));

  return (
    <>
      <div className="totals">
        <div>
          <span className="muted">Spend</span>
          <strong>{usd(data.spend_cents)}</strong>
          {data.pending_spend_cents !== 0 && <PendingNote cents={data.pending_spend_cents} />}
        </div>
        <div>
          <span className="muted">Income</span>
          <strong>{usd(data.income_cents)}</strong>
          {data.pending_income_cents !== 0 && <PendingNote cents={data.pending_income_cents} />}
        </div>
        <div>
          <span className="muted">Net</span>
          <strong className={data.net_cents < 0 ? "debit" : "credit"}>{formatMoney(data.net_cents, "USD")}</strong>
          {(data.pending_spend_cents !== 0 || data.pending_income_cents !== 0) && (
            <small className="pending-note">May change while items are pending</small>
          )}
        </div>
      </div>

      {data.unclassified_credit_cents > 0 && (
        <p className="banner">
          {usd(data.unclassified_credit_cents)} of money in has no category, so it isn't counted as income or as a refund.{" "}
          <a href="#" onClick={(e) => (e.preventDefault(), onOpen(null))}>
            Review it
          </a>
        </p>
      )}

      <h2>Spend by category</h2>
      <ul className="bars">
        {data.by_category.map((g) => (
          <li key={g.category ?? "uncategorized"}>
            <button className="bar-row" onClick={() => onOpen(g.category)} title="Show these transactions">
              <span className="bar-label">
                {g.category ?? <span className="chip uncategorized">Uncategorized</span>}
              </span>
              <span className="bar-track">
                <span
                  className={`bar ${g.spend_cents < 0 ? "refund" : ""}`}
                  style={{ width: `${(Math.abs(g.spend_cents) / max) * 100}%` }}
                />
              </span>
              <span className="num">{usd(g.spend_cents)}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
