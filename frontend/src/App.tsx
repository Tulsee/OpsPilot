import { Link, NavLink, Route, Routes } from "react-router-dom";
import { Evaluation, Knowledge } from "./Admin";
import { IncidentPage, Incidents } from "./Incidents";
import { InvestigationPage } from "./Investigation";
import { Overview } from "./Overview";

export function App() {
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <Link to="/" className="brand">OpsPilot</Link>
        <nav aria-label="Main">
          <NavLink to="/" end>Services</NavLink>
          <NavLink to="/incidents">Incidents</NavLink>
          <NavLink to="/knowledge">Knowledge</NavLink>
          <NavLink to="/evaluation">Evaluation</NavLink>
        </nav>
        <span className="mode">Read-only. Nothing here can change a running system.</span>
      </header>
      <main id="main">
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/incidents" element={<Incidents />} />
          <Route path="/incidents/:id" element={<IncidentPage />} />
          <Route path="/investigations/:id" element={<InvestigationPage />} />
          <Route path="/knowledge" element={<Knowledge />} />
          <Route path="/evaluation" element={<Evaluation />} />
          <Route path="*" element={<><h1>Page not found</h1><p><Link to="/">Go to services</Link></p></>} />
        </Routes>
      </main>
    </>
  );
}
