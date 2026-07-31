/** Recomptages : propositions du moteur + suivi de traitement. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, StatusBadge, useAsync } from "../components/ui";
import { api, fmt, signClass } from "../lib/api";
import type { Campaign, RecountTask, Zone } from "../lib/types";

const REASONS: Record<string, string> = {
  ECART_VALEUR: "Écart valorisé au-delà du seuil",
  ECART_PCT: "Écart relatif au-delà du seuil",
  DIVERGENCE_DOUBLE_COMPTAGE: "Divergence entre les deux équipes",
  REF_CRITIQUE: "Référence critique",
  NON_COMPTE_AVEC_STOCK: "Stock livre sans comptage",
  COMPTE_SANS_STOCK: "Compté sans stock livre",
};

export default function RecountsPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const [statusFilter, setStatusFilter] = useState("");
  const { data: tasks, error, loading, reload } = useAsync<RecountTask[]>(
    () => api.get(`/api/campaigns/${id}/recounts${statusFilter ? `?status=${statusFilter}` : ""}`),
    [id, statusFilter],
  );
  const { data: zones } = useAsync<Zone[]>(() => api.get(`/api/campaigns/${id}/zones`), [id]);
  const zoneName = new Map((zones ?? []).map((z) => [z.id, z.code]));
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  const update = async (taskId: number, patch: Record<string, unknown>) => {
    setBusy(true); setActionError(null);
    try { await api.patch(`/api/campaigns/${id}/recounts/${taskId}`, patch); reload(); }
    catch (e) { setActionError(e); } finally { setBusy(false); }
  };

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="row" style={{ marginBottom: 12 }}>
        <span className="muted">
          Propositions générées par le moteur selon les seuils de la campagne
          ({fmt.eur(campaign.seuil_valeur_abs)} / {fmt.pct(campaign.seuil_pct)} /
          divergence {fmt.pct(campaign.seuil_divergence_double)}). Le 3e comptage se saisit
          dans Comptages (passe « Arbitrage »).
        </span>
        <div className="spacer" />
        <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
          <option value="">Tous statuts</option>
          <option value="PROPOSE">Proposés</option>
          <option value="EN_COURS">En cours</option>
          <option value="FAIT">Faits</option>
          <option value="IGNORE">Ignorés</option>
        </select>
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {tasks && tasks.length === 0 && (
        <div className="card"><Empty icon="🎯" title="Aucun recomptage à proposer pour l'instant." /></div>
      )}
      {tasks && tasks.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr><th>Priorité</th><th>Référence / zone</th><th>Motif</th>
                <th className="num">Livre</th><th className="num">Compté</th><th className="num">Écart (€)</th>
                <th>Statut</th><th>Assigné à</th><th></th></tr>
            </thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id}>
                  <td>{t.priority === 1 ? <span className="badge red">P1</span> : <span className="badge orange">P2</span>}</td>
                  <td>
                    <span className="mono">{t.ref ?? "—"}</span>
                    {t.zone_id && <div className="muted">{zoneName.get(t.zone_id)}</div>}
                  </td>
                  <td>
                    <b>{REASONS[t.reason_code] ?? t.reason_code}</b>
                    <div className="muted">{t.reason_detail}</div>
                  </td>
                  <td className="num">{fmt.qty(t.qty_book)}</td>
                  <td className="num">{fmt.qty(t.qty_count)}</td>
                  <td className={`num ${signClass(t.value_gap)}`}>{fmt.eurSigned(t.value_gap)}</td>
                  <td><StatusBadge status={t.status} /></td>
                  <td>
                    <input defaultValue={t.assigned_to ?? ""} placeholder="équipe / personne" style={{ width: 120 }}
                      onBlur={(e) => e.target.value !== (t.assigned_to ?? "") && update(t.id, { assigned_to: e.target.value })} />
                  </td>
                  <td className="row" style={{ justifyContent: "flex-end" }}>
                    {t.status === "PROPOSE" && (
                      <button className="sm" disabled={busy} onClick={() => update(t.id, { status: "EN_COURS" })}>Lancer</button>
                    )}
                    {t.status !== "FAIT" && t.status !== "IGNORE" && (
                      <>
                        <button className="sm" disabled={busy} onClick={() => update(t.id, { status: "FAIT" })}>Fait</button>
                        <button className="sm" disabled={busy}
                          onClick={() => {
                            const note = window.prompt("Motif d'abandon (écart accepté, hors périmètre…)") ?? "";
                            update(t.id, { status: "IGNORE", resolution_note: note });
                          }}>Ignorer</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
