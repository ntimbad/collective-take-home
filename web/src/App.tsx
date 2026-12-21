import { useEffect, useState } from "react";
import { CATEGORY_CHANGED, getReviewCount } from "./api";
import { navigate } from "./nav";
import { Categorize } from "./pages/Categorize";
import { Summary } from "./pages/Summary";
import { Transactions } from "./pages/Transactions";
import { NewDataLink, RefreshButton } from "./refresh";
import "./styles.css";

const ROUTES = [
  { path: "/", label: "Transactions", page: Transactions },
  { path: "/summary", label: "Summary", page: Summary },
  { path: "/categorize", label: "To categorize", page: Categorize },
];

export function App() {
  const [href, setHref] = useState(window.location.href);
  const [todoCount, setTodoCount] = useState<number | null>(null);
  // Bumped after a successful "Sync last 2 days", so the page refetches and the badge recounts.
  const [syncCount, setSyncCount] = useState(0);

  useEffect(() => {
    const onPop = () => setHref(window.location.href);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // The badge refreshes on every navigation, after any category change, and after a sync from the button.
  useEffect(() => {
    const refresh = () => getReviewCount().then((r) => setTodoCount(r.count), () => setTodoCount(null));
    refresh();
    window.addEventListener(CATEGORY_CHANGED, refresh);
    return () => window.removeEventListener(CATEGORY_CHANGED, refresh);
  }, [href, syncCount]);

  const route = ROUTES.find((r) => r.path === new URL(href).pathname) ?? ROUTES[0];
  const Page = route.page;
  // Remount on every navigation (to re-read URL params) and after a sync from the button (to refetch).
  const pageKey = `${href}#${syncCount}`;
  const reload = () => setSyncCount((n) => n + 1);

  return (
    <>
      <header className="app-bar">
        <div className="app-bar-inner">
          <span className="brand">Ledger</span>
          <nav>
            {ROUTES.map((r) => (
              <a
                key={r.path}
                href={r.path}
                aria-current={r === route ? "page" : undefined}
                onClick={(e) => {
                  e.preventDefault();
                  navigate(r.path);
                }}
              >
                {r.label}
                {r.page === Categorize && !!todoCount && (
                  <span className="count-badge" aria-label={`${todoCount} to categorize`}>
                    {todoCount}
                  </span>
                )}
              </a>
            ))}
          </nav>
          <div className="refresh">
            <NewDataLink key={pageKey} onShow={reload} />
            <RefreshButton onSynced={reload} />
          </div>
        </div>
      </header>
      <main>
        <Page key={pageKey} />
      </main>
    </>
  );
}
