import { Transactions } from "./pages/Transactions";
import "./styles.css";

// One page for now. Plan 2 adds the summary and a nav between the two.
export function App() {
  return (
    <main>
      <Transactions />
    </main>
  );
}
