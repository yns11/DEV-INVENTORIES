import { NavLink, Navigate, Route, Routes, useParams } from "react-router-dom";
import { api } from "./lib/api";
import type { Campaign, WhoAmI } from "./lib/types";
import { Loading, ErrorBox, useAsync } from "./components/ui";

import CampaignsPage from "./pages/CampaignsPage";
import DashboardPage from "./pages/DashboardPage";
import ReferentialsPage from "./pages/ReferentialsPage";
import CountsPage from "./pages/CountsPage";
import ScansPage from "./pages/ScansPage";
import ControlsPage from "./pages/ControlsPage";
import RecountsPage from "./pages/RecountsPage";
import JournalPage from "./pages/JournalPage";
import VariancesPage from "./pages/VariancesPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import AiPage from "./pages/AiPage";
import AuditPage from "./pages/AuditPage";
import ComparePage from "./pages/ComparePage";
import AdminPage from "./pages/AdminPage";

function CampaignShell() {
  const { id } = useParams();
  const campaignId = Number(id);
  const { data: campaign, error, loading, reload } = useAsync<Campaign>(
    () => api.get(`/api/campaigns/${campaignId}`),
    [campaignId],
  );
  if (loading) return <Loading />;
  if (error || !campaign) return <ErrorBox error={error ?? "Campagne introuvable"} onRetry={reload} />;
  return (
    <Routes>
      <Route index element={<DashboardPage campaign={campaign} reloadCampaign={reload} />} />
      <Route path="referentiels" element={<ReferentialsPage campaign={campaign} />} />
      <Route path="comptages" element={<CountsPage campaign={campaign} />} />
      <Route path="scans" element={<ScansPage campaign={campaign} />} />
      <Route path="controles" element={<ControlsPage campaign={campaign} />} />
      <Route path="recomptages" element={<RecountsPage campaign={campaign} />} />
      <Route path="journal" element={<JournalPage campaign={campaign} />} />
      <Route path="ecarts" element={<VariancesPage campaign={campaign} />} />
      <Route path="analyses" element={<AnalyticsPage campaign={campaign} />} />
      <Route path="ia" element={<AiPage campaign={campaign} />} />
      <Route path="audit" element={<AuditPage campaign={campaign} />} />
      <Route path="*" element={<Navigate to="." replace />} />
    </Routes>
  );
}

function CampaignNav() {
  const { data: campaigns } = useAsync<Campaign[]>(() => api.get("/api/campaigns"), []);
  const current = campaigns?.filter((c) => c.status !== "CLOTUREE").slice(0, 4) ?? [];
  return (
    <>
      <div className="section">Campagnes actives</div>
      {current.map((c) => (
        <NavLink key={c.id} to={`/c/${c.id}`} className="nav" end>
          {c.code}
        </NavLink>
      ))}
    </>
  );
}

export default function App() {
  const { data: me } = useAsync<WhoAmI>(() => api.get("/api/whoami"), []);
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="logo">
          Inventaires industriels
          <small>Site de Trémery — Databricks App</small>
        </div>
        <NavLink to="/" className="nav" end>
          🗂️ Toutes les campagnes
        </NavLink>
        <NavLink to="/compare" className="nav">
          🔀 Comparer deux inventaires
        </NavLink>
        <NavLink to="/admin" className="nav">
          ⚙️ Administration
        </NavLink>
        <CampaignNav />
        <div className="grow" />
        <div className="foot">
          {me ? (
            <>
              {me.display_name}
              <br />
              <span style={{ opacity: 0.8 }}>{me.role}</span> · {me.environment}
            </>
          ) : (
            "…"
          )}
        </div>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<CampaignsPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/admin" element={<AdminPage />} />
          <Route path="/c/:id/*" element={<CampaignShell />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
