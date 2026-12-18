// Recategorize a row: show the change at once, roll back with a toast if Ledgerly doesn't save it.
// Shared by the transactions page and the review inbox (plan 4).
import { useCallback, useEffect, useState } from "react";
import { ApiError, Transaction, recategorize } from "./api";

/** `replace(id, row)` swaps a row in the caller's list; `row: null` removes it. */
export function useRecategorize(replace: (id: string, row: Transaction | null) => void) {
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [toast, setToast] = useState<string | null>(null);

  async function change(t: Transaction, category: string | null) {
    if (category === t.category) return;
    setBusy((b) => new Set(b).add(t.id));
    replace(t.id, { ...t, category });
    try {
      replace(t.id, await recategorize(t.id, category));
    } catch (e) {
      const err = e as ApiError;
      if (err.status === 404) {
        replace(t.id, null);
        setToast(`${t.merchant} was deleted in Ledgerly, so it's been removed here.`);
      } else {
        replace(t.id, t);
        setToast(`Couldn't change ${t.merchant}'s category. ${err.message}`);
      }
    } finally {
      setBusy((b) => {
        const next = new Set(b);
        next.delete(t.id);
        return next;
      });
    }
  }

  const dismissToast = useCallback(() => setToast(null), []); // stable, so the toast timer doesn't reset
  return { busy, toast, dismissToast, change };
}

export function CategorySelect(props: {
  value: string | null;
  categories: string[];
  disabled: boolean;
  onChange: (category: string | null) => void;
}) {
  return (
    <select
      className={`category-select ${props.value ? "" : "uncategorized"}`}
      value={props.value ?? ""}
      disabled={props.disabled}
      aria-label="Category"
      onChange={(e) => props.onChange(e.target.value || null)}
    >
      <option value="">Uncategorized</option>
      {props.value && !props.categories.includes(props.value) && <option value={props.value}>{props.value}</option>}
      {props.categories.map((c) => (
        <option key={c} value={c}>
          {c}
        </option>
      ))}
    </select>
  );
}

export function Toast({ message, onDismiss }: { message: string | null; onDismiss: () => void }) {
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(onDismiss, 6000);
    return () => clearTimeout(timer);
  }, [message, onDismiss]);
  if (!message) return null;
  return (
    <div className="toast" role="alert">
      <span>{message}</span>
      <button onClick={onDismiss} aria-label="Dismiss">
        ×
      </button>
    </div>
  );
}
