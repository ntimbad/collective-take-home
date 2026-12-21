import { useEffect, useState } from "react";
import { SYNCED, SyncStatus, getLastStatus, getSyncJob, getSyncStatus, startSync } from "./api";

const JOB_POLL_MS = 1000;
const JOB_TIMEOUT_MS = 60_000;
const STATUS_POLL_MS = 2000;
const STALE_POLL_MS = 15_000; // between retries, which are 30s to 10 minutes apart

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type State = { kind: "idle" } | { kind: "syncing" } | { kind: "failed"; message: string };

/** "Synced 10:42 AM" today, "Synced Dec 17, 10:42 AM" otherwise. */
function formatSynced(iso: string) {
  const d = new Date(iso);
  const time: Intl.DateTimeFormatOptions = { hour: "numeric", minute: "2-digit" };
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString([], time)
    : d.toLocaleString([], { month: "short", day: "numeric", ...time });
}

/** Asks for a sync and waits for its result. Null if it's still going after a minute. */
async function runSync(): Promise<"succeeded" | "failed" | null> {
  const deadline = Date.now() + JOB_TIMEOUT_MS;
  let job = await startSync();
  while (job.state === "queued" || job.state === "running") {
    if (Date.now() > deadline) return null;
    await sleep(JOB_POLL_MS);
    job = await getSyncJob(job.id);
  }
  return job.state;
}

/** The latest status from any response, including the ones we poll for. */
function useSyncStatus() {
  const [status, setStatus] = useState(getLastStatus);
  useEffect(() => {
    const onStatus = (e: Event) => setStatus((e as CustomEvent<SyncStatus>).detail);
    window.addEventListener(SYNCED, onStatus);
    return () => window.removeEventListener(SYNCED, onStatus);
  }, []);
  return status;
}

/** Warns that the data is out of date, or that some rows are missing. Follows the live status, so it appears if the sync this page asked for fails, and goes when one works. */
export function StaleBanner({ what }: { what: string }) {
  const status = useSyncStatus();
  if (!status) return null;
  if (!status.stale) {
    if (!status.skipped) return null;
    return (
      <p className="banner" role="status">
        {status.skipped === 1 ? "1 transaction" : `${status.skipped} transactions`} from Ledgerly couldn't be read, so{" "}
        {what} may be incomplete. We'll keep trying.
      </p>
    );
  }
  return (
    <p className="banner" role="status">
      We can't get the latest from Ledgerly right now, so {what} may be out of date.
      {status.last_synced_at && ` Last synced ${new Date(status.last_synced_at).toLocaleString()}.`}
    </p>
  );
}

const unsettled = (s: SyncStatus) => s.syncing || s.stale;

/** Pages show our saved copy right away. If a sync was under way, or the last one failed, keep watching, and
 * offer the changes instead of moving rows under the member. Mount with a new key for each page load. */
export function NewDataLink({ onShow }: { onShow: () => void }) {
  const [loaded, setLoaded] = useState<SyncStatus | null>(null);
  const [hasNew, setHasNew] = useState(false);

  useEffect(() => {
    // While watching, keep the first version we saw, to compare against.
    const onStatus = (e: Event) =>
      setLoaded((s) => (s && unsettled(s) ? s : (e as CustomEvent<SyncStatus>).detail));
    window.addEventListener(SYNCED, onStatus);
    return () => window.removeEventListener(SYNCED, onStatus);
  }, []);

  useEffect(() => {
    if (!loaded || !unsettled(loaded)) return;
    let cancelled = false;
    (async () => {
      let syncing = loaded.syncing;
      while (!cancelled) {
        await sleep(syncing ? STATUS_POLL_MS : STALE_POLL_MS);
        if (cancelled) return;
        const now = await getSyncStatus().catch(() => null); // a blip: check again
        if (!now || cancelled) continue;
        syncing = now.syncing;
        if (now.data_version > loaded.data_version) setHasNew(true);
        if (!unsettled(now)) return setLoaded(now); // settled; a later load may start another
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loaded]);

  if (!hasNew) return null;
  return (
    <span className="new-data" role="status">
      New data available. <button onClick={onShow}>Show</button>
    </span>
  );
}

/** Syncs the last 2 days from Ledgerly now, instead of waiting for the next page load to ask. Older changes arrive
 * with the nightly full crawl, so the label says "last 2 days" rather than promising everything. */
export function RefreshButton({ onSynced }: { onSynced: () => void }) {
  const status = useSyncStatus();
  const [state, setState] = useState<State>({ kind: "idle" });

  async function refresh() {
    setState({ kind: "syncing" });
    try {
      const result = await runSync();
      if (result === "succeeded") {
        setState({ kind: "idle" });
        onSynced();
      } else {
        getSyncStatus().catch(() => {}); // shows the banner, and watches for the sync to finish later
        setState({
          kind: "failed",
          message: result
            ? "Couldn't get the latest from Ledgerly. Showing saved data."
            : "This is taking longer than usual. Showing saved data.",
        });
      }
    } catch {
      setState({ kind: "failed", message: "Sync failed. Try again." });
    }
  }

  const syncing = state.kind === "syncing";
  return (
    <>
      <span className={state.kind === "failed" ? "refresh-status failed" : "refresh-status"} role="status">
        {syncing
          ? "Syncing the last 2 days from Ledgerly…"
          : state.kind === "failed"
            ? state.message
            : status?.last_synced_at && (
                <>
                  <span title="New and changed transactions from the last 2 days">
                    Last 2 days synced {formatSynced(status.last_synced_at)}
                  </span>
                  <span title="Every transaction, including edits and deletions of older ones. Runs nightly.">
                    Full sync {status.last_full_synced_at ? formatSynced(status.last_full_synced_at) : "not yet"}
                  </span>
                </>
              )}
      </span>
      <button
        type="button"
        onClick={refresh}
        disabled={syncing}
        title="Gets new and changed transactions from the last 2 days. Older changes sync overnight."
      >
        {syncing ? "Syncing…" : "Sync last 2 days"}
      </button>
    </>
  );
}
