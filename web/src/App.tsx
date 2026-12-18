import { useEffect, useState } from "react";
import { CATEGORY_CHANGED, getReviewCount } from "./api";
import { navigate } from "./nav";
import { Categorize } from "./pages/Categorize";
import { Summary } from "./pages/Summary";
import { Transactions } from "./pages/Transactions";
import "./styles.css";

const ROUTES = [
  { path: "/", label: "Transactions", page: Transactions },
  { path: "/summary", label: "Summary", page: Summary },
  { path: "/categorize", label: "To categorize", page: Categorize },
];

export function App() {
  const [href, setHref] = useState(window.location.href);
  const [todoCount, setTodoCount] = useState<number | null>(null);

  useEffect(() => {
    const onPop = () => setHref(window.location.href);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // The badge refreshes on every navigation and after any category change.
  useEffect(() => {
    const refresh = () => getReviewCount().then((r) => setTodoCount(r.count), () => setTodoCount(null));
    refresh();
    window.addEventListener(CATEGORY_CHANGED, refresh);
    return () => window.removeEventListener(CATEGORY_CHANGED, refresh);
  }, [href]);

  const route = ROUTES.find((r) => r.path === new URL(href).pathname) ?? ROUTES[0];
  const Page = route.page;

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
        </div>
      </header>
      <main>
        {/* key: remount on every navigation so the page re-reads its params from the URL */}
        <Page key={href} />
      </main>
    </>
  );
}
