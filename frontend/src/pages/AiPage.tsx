/** Synthèses & recommandations IA — remplace le PPT « Executive Summary » manuel. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { AiReport, Campaign } from "../lib/types";

/** Rendu Markdown volontairement minimal (titres, gras, listes, tableaux simples). */
function Markdown({ text }: { text: string }) {
  const html = text
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/^### (.*)$/gm, "<h3>$1</h3>")
    .replace(/^## (.*)$/gm, "<h2>$1</h2>")
    .replace(/^# (.*)$/gm, "<h1>$1</h1>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/^[-•] (.*)$/gm, "<li>$1</li>")
    .replace(/(<li>[\s\S]*?<\/li>)(?!\s*<li>)/g, "<ul>$1</ul>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\n{2,}/g, "<br/><br/>");
  return <div className="md" dangerouslySetInnerHTML={{ __html: html }} />;
}

export default function AiPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: reports, error, loading, reload } = useAsync<AiReport[]>(
    () => api.get(`/api/campaigns/${id}/ai-reports`), [id],
  );
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [openId, setOpenId] = useState<number | null>(null);

  const generate = async (kind: string) => {
    setBusy(kind); setActionError(null);
    try {
      const r = await api.post<AiReport>(`/api/campaigns/${id}/ai-reports`, { kind });
      reload();
      setOpenId(r.id);
    } catch (e) { setActionError(e); } finally { setBusy(null); }
  };

  const open = reports?.find((r) => r.id === openId) ?? reports?.[0];

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="row" style={{ marginBottom: 12 }}>
        <span className="ai-note">⚠ Contenu généré par IA à partir des chiffres de la campagne — à vérifier avant diffusion.</span>
        <div className="spacer" />
        <button className="primary" disabled={busy !== null} onClick={() => generate("SYNTHESE")}>
          {busy === "SYNTHESE" ? "Génération…" : "📝 Synthèse exécutive"}
        </button>
        <button disabled={busy !== null} onClick={() => generate("RECOMMANDATIONS")}>
          {busy === "RECOMMANDATIONS" ? "Génération…" : "💡 Recommandations & plan d'actions"}
        </button>
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {reports && reports.length === 0 && (
        <div className="card">
          <Empty icon="🤖"
            title="Aucun rapport généré. La synthèse remplace la préparation manuelle du PowerPoint « Inventory Executive Summary »." />
        </div>
      )}
      {reports && reports.length > 0 && (
        <div className="grid" style={{ gridTemplateColumns: "260px 1fr" }}>
          <div className="card">
            <h2>Historique</h2>
            {reports.map((r) => (
              <div key={r.id} className="clickable" style={{ padding: "6px 4px", borderBottom: "1px solid var(--line)" }}
                onClick={() => setOpenId(r.id)}>
                <b>{r.kind === "SYNTHESE" ? "Synthèse" : r.kind === "RECOMMANDATIONS" ? "Recommandations" : "Comparaison"}</b>
                <div className="muted">{fmt.dateTime(r.created_at)} · {r.created_by}</div>
              </div>
            ))}
          </div>
          <div className="card">
            {open ? (
              <>
                <div className="row" style={{ marginBottom: 8 }}>
                  <h2 style={{ margin: 0 }}>{open.title}</h2>
                  <div className="spacer" />
                  <span className="muted">modèle : {open.model ?? "—"}</span>
                </div>
                <Markdown text={open.content_md} />
              </>
            ) : (
              <Empty title="Sélectionnez un rapport." />
            )}
          </div>
        </div>
      )}
    </>
  );
}
