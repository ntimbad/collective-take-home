import { useEffect, useState } from "react";
import { navigate } from "./nav";
import { Summary } from "./pages/Summary";
import { Transactions } from "./pages/Transactions";
import "./styles.css";

const ROUTES = [
  { path: "/", label: "Transactions", page: Transactions },
  { path: "/summary", label: "Summary", page: Summary },
];

export function App() {
  const [href, setHref] = useState(window.location.href);

  useEffect(() => {
    const onPop = () => setHref(window.location.href);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const route = ROUTES.find((r) => r.path === new URL(href).pathname) ?? ROUTES[0];
  const Page = route.page;

  return (
    <main>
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
          </a>
        ))}
      </nav>
      {/* key: remount on every navigation so the page re-reads its params from the URL */}
      <Page key={href} />
    </main>
  );
}
