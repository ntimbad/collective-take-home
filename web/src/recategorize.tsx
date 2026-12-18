// Change a row's category. Picking a category only marks it as edited; nothing is saved until the
// member presses Update, and the row only changes once Ledgerly confirms. Shared by the transactions
// page and the "To categorize" page.
import { useEffect, useState } from "react";
import { ApiError, CATEGORY_CHANGED, Transaction, recategorize } from "./api";

type Status =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved" }
  | { kind: "error"; message: string }
  | { kind: "gone" };

export function CategoryEditor(props: {
  txn: Transaction;
  categories: string[];
  /** Shows an Accept button that saves this category in one click ("To categorize" page). */
  suggestion?: string;
  onSaved: (row: Transaction) => void;
}) {
  const { txn } = props;
  const [draft, setDraft] = useState<string | null | undefined>(undefined); // undefined = unchanged
  const [status, setStatus] = useState<Status>({ kind: "idle" });

  const value = draft === undefined ? txn.category : draft;
  // Only money coming in can be income (the API enforces this too).
  const options = props.categories.filter((c) => !(c === "income" && txn.direction === "debit"));
  const edited = draft !== undefined;
  const saving = status.kind === "saving";
  const gone = status.kind === "gone";

  useEffect(() => {
    if (status.kind !== "saved") return;
    const timer = setTimeout(() => setStatus({ kind: "idle" }), 3000);
    return () => clearTimeout(timer);
  }, [status]);

  async function save(category: string | null) {
    setStatus({ kind: "saving" });
    try {
      const row = await recategorize(txn.id, category);
      setDraft(undefined);
      setStatus({ kind: "saved" });
      props.onSaved(row);
      window.dispatchEvent(new Event(CATEGORY_CHANGED));
    } catch (e) {
      const err = e as ApiError;
      if (err.status === 404) setStatus({ kind: "gone" });
      else if (err.status === 400) setStatus({ kind: "error", message: err.message });
      else setStatus({ kind: "error", message: "Update failed. Ledgerly didn't save it, try again later." });
    }
  }

  function pick(category: string | null) {
    setDraft(category === txn.category ? undefined : category);
    setStatus({ kind: "idle" });
  }

  return (
    <div className="category-editor">
      {props.suggestion && !edited && (
        <button onClick={() => save(props.suggestion!)} disabled={saving || gone}>
          {saving ? "Saving…" : "Accept"}
        </button>
      )}
      <select
        className={`category-select ${value ? "" : "uncategorized"}`}
        value={value ?? ""}
        disabled={saving || gone}
        aria-label="Category"
        onChange={(e) => pick(e.target.value || null)}
      >
        <option value="">Uncategorized</option>
        {value && !options.includes(value) && <option value={value}>{value}</option>}
        {options.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
      {edited && (
        <>
          <button className="primary" onClick={() => save(draft!)} disabled={saving}>
            {saving ? "Updating…" : "Update"}
          </button>
          <button onClick={() => pick(txn.category)} disabled={saving}>
            Cancel
          </button>
        </>
      )}
      {status.kind === "saved" && <span className="saved">Updated</span>}
      {status.kind === "error" && (
        <span className="update-error" role="alert">
          {status.message}
        </span>
      )}
      {gone && (
        <span className="update-error" role="alert">
          This transaction was deleted in Ledgerly. Reload to remove it.
        </span>
      )}
    </div>
  );
}
