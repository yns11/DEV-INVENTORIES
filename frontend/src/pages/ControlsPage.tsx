/** Contrôles : anomalies de saisie détectées par le moteur, avec drill par type. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { AnomalySummary, Campaign, CountLine } from "../lib/types";

export default function ControlsPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: summary, error, loading, reload } = useAsync<AnomalySummary>(
    () => api.get(`/api/campaigns/${id}/anomalies`), [id],
  );
  const [code, setCode] = useState<string | null>(null);
  const { data: lines, loading: linesLoading } = useAsync<CountLine[]>(
    () => api.get(`/api/campaigns/${id}/anomalies/lines${code ? `?code=${code}` : ""}`),
    [id, code],
  );
  const [busy, setBusy] = useState(false);
  const [recomputeInfo, setRecomputeInfo] = useState<string | null>(null);

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="row" style={{ marginBottom: 12 }}>
        <span className="muted">
          Les contrôles sont recalculés à chaque action contenant des lignes de comptage.
        </span>
        <div className="spacer" />
        <button disabled={busy}
          onClick={async () => {
            setBusy(true); setRecomputeInfo(null);
            try {
              const r = await api.post<Record<string, unknown>>(`/api/campaigns/${id}/recompute`);
              setRecomputeInfo(
                `Recalcul terminé : ${r.lines_checked} lignes contrôlées, ${r.lines_with_anomalies} en anomalie, ` +
                `${r.variances_computed} écarts, ${r.recounts_proposed} recomptages proposés.`,
              );
              reload();
            } finally { setBusy(false); }
          }}>
          🔄 Recalculer maintenant
        </button>
      </div>
      {recomputeInfo && <div className="info-box">{recomputeInfo}</div>}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {summary && summary.total === 0 && (
        <div className="card"><Empty icon="✅" title="Aucune anomalie de saisie détectée." /></div>
      )}
      {summary && summary.total > 0 && (
        <div className="grid" style={{ gridTemplateColumns: "300px 1fr" }}>
          <div className="card">
            <h2>{fmt.int(summary.total)} anomalies</h2>
            <table className="tbl">
              <tbody>
                <tr className="clickable" onClick={() => setCode(null)}>
                  <td><b>Toutes</b></td><td className="num"></td>
                </tr>
                {summary.items.map((i) => (
                  <tr key={i.code} className="clickable" onClick={() => setCode(i.code)}
                    style={code === i.code ? { background: "#eef4fa" } : undefined}>
                    <td>
                      <span className={`badge ${i.blocking ? "red" : "orange"}`}>{i.code}</span>
                      <div className="muted">{i.label}</div>
                    </td>
                    <td className="num"><b>{fmt.int(i.count)}</b></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="muted" style={{ marginTop: 6 }}>
              Badge rouge = bloquant pour la génération du journal.
            </div>
          </div>
          <div className="card">
            <h2>Lignes en anomalie {code ? `— ${code}` : ""}</h2>
            {linesLoading && <Loading />}
            {lines && lines.length === 0 && <Empty title="Aucune ligne pour ce filtre." />}
            {lines && lines.length > 0 && (
              <div className="tbl-wrap" style={{ maxHeight: "60vh", border: "none" }}>
                <table className="tbl">
                  <thead>
                    <tr><th>Zone</th><th>Passe</th><th>Feuille</th><th>Référence saisie</th>
                      <th className="num">Quantité</th><th>Source</th><th>Anomalies</th><th>Saisi par</th></tr>
                  </thead>
                  <tbody>
                    {lines.map((l) => (
                      <tr key={l.id}>
                        <td>{l.zone}</td>
                        <td>{l.pass_no}</td>
                        <td>#{l.sheet_id} / l.{l.line_no}</td>
                        <td className="mono">{l.ref_raw}</td>
                        <td className="num">{fmt.qty(l.qty)} {l.unit ?? ""}</td>
                        <td>{l.count_source}</td>
                        <td>{(l.anomalies ?? []).map((a) => <span key={a} className="badge red" style={{ marginRight: 3 }}>{a}</span>)}</td>
                        <td className="muted">{l.created_by}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="muted" style={{ marginTop: 6 }}>
              Corriger dans Comptages → ouvrir la feuille concernée (le recalcul est automatique).
            </div>
          </div>
        </div>
      )}
    </>
  );
}
