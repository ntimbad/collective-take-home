import { useEffect, useState } from "react";
import { ApiError, SYNCED, syncNow } from "./api";

type State = { kind: "idle" } | { kind: "syncing" } | { kind: "failed"; message: string };

/** "Synced 10:42 AM" today, "Synced Dec 17, 10:42 AM" otherwise. */
function formatSynced(iso: string) {
  const d = new Date(iso);
  const time: Intl.DateTimeFormatOptions = { hour: "numeric", minute: "2-digit" };
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString([], time)
    : d.toLocaleString([], { month: "short", day: "numeric", ...time });
}

/** Pulls the latest from Ledgerly now, instead of waiting for the 60s lazy sync. */
export function RefreshButton({ onSynced }: { onSynced: () => void }) {
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);
  const [state, setState] = useState<State>({ kind: "idle" });

  // Every API response that carries last_synced_at reports it here (see api.ts).
  useEffect(() => {
    const onSynced = (e: Event) => setLastSyncedAt((e as CustomEvent<string | null>).detail);
    window.addEventListener(SYNCED, onSynced);
    return () => window.removeEventListener(SYNCED, onSynced);
  }, []);

  async function refresh() {
    setState({ kind: "syncing" });
    try {
      await syncNow();
      setState({ kind: "idle" });
      onSynced();
    } catch (e) {
      const vendorDown = e instanceof ApiError && e.status === 502;
      setState({
        kind: "failed",
        message: vendorDown ? "Couldn't reach Ledgerly. Showing saved data." : "Refresh failed. Try again.",
      });
    }
  }

  const syncing = state.kind === "syncing";
  return (
    <div className="refresh">
      <span className={state.kind === "failed" ? "refresh-status failed" : "refresh-status"} role="status">
        {syncing
          ? "Getting the latest from Ledgerly…"
          : state.kind === "failed"
            ? state.message
            : lastSyncedAt && `Synced ${formatSynced(lastSyncedAt)}`}
      </span>
      <button type="button" onClick={refresh} disabled={syncing}>
        {syncing ? "Refreshing…" : "Refresh"}
      </button>
    </div>
  );
}
