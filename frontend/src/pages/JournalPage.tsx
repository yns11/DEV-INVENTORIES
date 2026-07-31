/** Journal VRAC GENERIQUE : génération, revue des lignes, approbation Finance,
 *  export D365, marquage comptabilisé. Remplace la chaîne Power Query historique. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, StatusBadge, useAsync } from "../components/ui";
import { api, fmt, signClass } from "../lib/api";
import type { Campaign, JournalLine, JournalRun } from "../lib/types";

function RunDetail({ campaign, run, onChanged }: { campaign: Campaign; run: JournalRun; onChanged: () => void }) {
  const [onlyGaps, setOnlyGaps] = useState(true);
  const { data: lines, error, loading } = useAsync<JournalLine[]>(
    () => api.get(`/api/campaigns/${campaign.id}/journal/${run.id}/lines?only_gaps=${onlyGaps}`),
    [campaign.id, run.id, onlyGaps],
  );
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true); setActionError(null);
    try { await fn(); onChanged(); }
    catch (e) { setActionError(e); } finally { setBusy(false); }
  };

  return (
    <div className="card" style={{ marginTop: 12 }}>
      <div className="row">
        <h2 style={{ margin: 0 }}>Lot n°{run.run_no}</h2>
        <StatusBadge status={run.status} />
        <span className="muted">clé d'idempotence : <code>{run.idempotency_key}</code></span>
        <div className="spacer" />
        {run.status === "BROUILLON" && (
          <button className="primary" disabled={busy}
            onClick={() => act(() => api.post(`/api/campaigns/${campaign.id}/journal/${run.id}/approve`))}>
            ✓ Approuver (Finance)
          </button>
        )}
        {["APPROUVE", "EXPORTE", "POSTE"].includes(run.status) && (
          <a className="btn" href={`/api/campaigns/${campaign.id}/journal/${run.id}/export`}>
            ⬇ Export CSV journal D365
          </a>
        )}
        {["APPROUVE", "EXPORTE"].includes(run.status) && (
          <button disabled={busy}
            onClick={() => {
              const n = window.prompt("Numéro de journal D365 (ex : NPEM-523609)");
              if (n) act(() => api.post(`/api/campaigns/${campaign.id}/journal/${run.id}/mark-posted`, { erp_journal_number: n }));
            }}>
            Marquer comptabilisé
          </button>
        )}
      </div>
      {run.stats && (
        <div className="row" style={{ marginTop: 8 }}>
          <span className="badge blue">{fmt.int(run.stats.lignes)} lignes</span>
          <span className={`badge ${run.stats.ecart_valorise_total < 0 ? "red" : "green"}`}>
            écart net {fmt.eurSigned(run.stats.ecart_valorise_total)}
          </span>
          <span className="badge">{fmt.int(run.stats.refs_comptees)} réfs comptées</span>
          <span className="badge orange">{fmt.int(run.stats.refs_non_comptees_avec_stock)} réfs à 0 avec stock livre</span>
          <div className="spacer" />
          <label style={{ fontSize: "0.85rem" }}>
            <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} /> Écarts uniquement
          </label>
        </div>
      )}
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} />}
      {lines && lines.length === 0 && <Empty title="Aucune ligne (essayez sans le filtre écarts)." />}
      {lines && lines.length > 0 && (
        <div className="tbl-wrap" style={{ marginTop: 8 }}>
          <table className="tbl">
            <thead>
              <tr><th>Référence</th><th>Désignation</th>
                <th className="num">Compté (normalisé)</th><th className="num">Stock livre</th>
                <th className="num">Écart qté</th><th className="num">Écart €</th><th>Décomposition</th></tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.id}>
                  <td className="mono">{l.ref}</td>
                  <td>{l.designation ?? "—"}</td>
                  <td className="num">{fmt.qty(l.counted_qty)} {l.unit}</td>
                  <td className="num">{fmt.qty(l.book_qty)}</td>
                  <td className={`num ${signClass(l.delta_qty)}`}>{fmt.qty(l.delta_qty)}</td>
                  <td className={`num ${signClass(l.delta_value)}`}>{fmt.eurSigned(l.delta_value)}</td>
                  <td className="muted">
                    {l.detail
                      ? Object.entries(l.detail).map(([k, v]) => `${k}: ${fmt.qty(v)}`).join(" · ")
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default function JournalPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: runs, error, loading, reload } = useAsync<JournalRun[]>(
    () => api.get(`/api/campaigns/${id}/journal`), [id],
  );
  const [busy, setBusy] = useState(false);
  const [genError, setGenError] = useState<unknown>(null);
  const [selected, setSelected] = useState<number | null>(null);

  const current = runs?.find((r) => r.id === (selected ?? runs[0]?.id));

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="row" style={{ marginBottom: 10 }}>
        <span className="muted">
          Périmètre : zones VRAC GENERIQUE (B06VRAC / GENERIQUE) · BDL + MOM OK + éclatement
          BOM des MOM Waiting − exclusions · quantités normalisées après arbitrage des passes.
        </span>
        <div className="spacer" />
        <button className="primary" disabled={busy}
          onClick={async () => {
            setBusy(true); setGenError(null);
            try { const r = await api.post<JournalRun>(`/api/campaigns/${id}/journal/generate`); reload(); setSelected(r.id); }
            catch (e) { setGenError(e); } finally { setBusy(false); }
          }}>
          ⚙ Générer le journal
        </button>
      </div>
      {genError != null && <ErrorBox error={genError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {runs && runs.length === 0 && (
        <div className="card">
          <Empty icon="🧾"
            title="Aucun lot généré. La génération est bloquée tant que des anomalies bloquantes subsistent (voir Contrôles)." />
        </div>
      )}
      {runs && runs.length > 1 && (
        <div className="row" style={{ marginBottom: 6 }}>
          {runs.map((r) => (
            <button key={r.id} className={`sm ${current?.id === r.id ? "primary" : ""}`} onClick={() => setSelected(r.id)}>
              Lot {r.run_no} — {r.status}
            </button>
          ))}
        </div>
      )}
      {current && <RunDetail campaign={campaign} run={current} onChanged={reload} />}
    </>
  );
}
