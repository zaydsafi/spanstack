// spanstack:generated sha256=26bca3a2d15d31490f17b948897e5fa1eff4cb04a2abf7a806f0e41a4c8f426e — edit with care; regeneration refuses to overwrite manual edits without force
import HomePage from "./pages/Home";
import LoginPage from "./pages/Login";
import DashboardPage from "./pages/Dashboard";

import "./styles.css";

export default function App() {
  switch (window.location.pathname) {
    case "/": return <HomePage />;
    case "/login": return <LoginPage />;
    case "/dashboard": return <DashboardPage />;
    default: return <HomePage />;
  }
}
