/** Écarts : le nouveau « TOP ECARTS » — filtres multi-axes, causes assignables,
 *  décomposition compté direct / éclaté, score d'aberration. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api, fmt, signClass } from "../lib/api";
import type { Campaign, Cause, Variance } from "../lib/types";

export default function VariancesPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const [filters, setFilters] = useState({ search: "", program: "", cause: "", flagged: false, order: "abs_value" });
  const qs = new URLSearchParams({
    limit: "200",
    order: filters.order,
    ...(filters.search ? { search: filters.search } : {}),
    ...(filters.program ? { program: filters.program } : {}),
    ...(filters.cause ? { cause: filters.cause } : {}),
    ...(filters.flagged ? { flagged_only: "true" } : {}),
  });
  const { data: rows, error, loading, reload } = useAsync<Variance[]>(
    () => api.get(`/api/campaigns/${id}/variances?${qs.toString()}`),
    [id, JSON.stringify(filters)],
  );
  const { data: causes } = useAsync<Cause[]>(() => api.get("/api/causes"), []);
  const { data: byProgram } = useAsync<{ key: string }[]>(
    () => api.get(`/api/campaigns/${id}/variances/by/program`), [id],
  );
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  const assignCause = async (varianceId: number, cause_code: string) => {
    setBusy(true); setActionError(null);
    try { await api.patch(`/api/campaigns/${id}/variances/${varianceId}/cause`, { cause_code }); reload(); }
    catch (e) { setActionError(e); } finally { setBusy(false); }
  };

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="row" style={{ marginBottom: 10 }}>
        <input placeholder="Rechercher réf. / désignation…" style={{ width: 220 }}
          value={filters.search} onChange={(e) => setFilters({ ...filters, search: e.target.value })} />
        <select value={filters.program} onChange={(e) => setFilters({ ...filters, program: e.target.value })}>
          <option value="">Tous programmes</option>
          {(byProgram ?? []).map((p) => <option key={p.key} value={p.key}>{p.key}</option>)}
        </select>
        <select value={filters.cause} onChange={(e) => setFilters({ ...filters, cause: e.target.value })}>
          <option value="">Toutes causes</option>
          {(causes ?? []).map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
        </select>
        <label style={{ fontSize: "0.85rem" }}>
          <input type="checkbox" checked={filters.flagged}
            onChange={(e) => setFilters({ ...filters, flagged: e.target.checked })} /> Au-delà du seuil uniquement
        </label>
        <div className="spacer" />
        <select value={filters.order} onChange={(e) => setFilters({ ...filters, order: e.target.value })}>
          <option value="abs_value">Tri : |écart €|</option>
          <option value="delta_value">Tri : écart € (pertes d'abord)</option>
          <option value="anomaly_score">Tri : score d'aberration</option>
        </select>
        <button disabled={busy}
          title="Applique la cause suggérée par le moteur à tous les écarts sans cause validée"
          onClick={async () => {
            setBusy(true); setActionError(null);
            try { await api.post(`/api/campaigns/${id}/variances/apply-suggested-causes`); reload(); }
            catch (e) { setActionError(e); } finally { setBusy(false); }
          }}>
          Appliquer les causes suggérées
        </button>
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {rows && rows.length === 0 && <div className="card"><Empty title="Aucun écart pour ces filtres." /></div>}
      {rows && rows.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>Référence</th><th>Désignation</th><th>Programme</th>
                <th className="num">Livre + mouv.</th><th className="num">Compté</th>
                <th className="num" title="dont quantités issues de l'éclatement BOM">dont éclaté</th>
                <th className="num">Écart qté</th><th className="num">Écart €</th><th className="num">Écart %</th>
                <th className="num" title="score robuste : > 3,5 = probable erreur de saisie">Score</th>
                <th>Cause</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((v) => (
                <tr key={v.id} style={v.analysis_flag ? { background: "#fffaf3" } : undefined}>
                  <td className="mono">{v.ref}</td>
                  <td>{v.designation ?? "—"}</td>
                  <td>{v.program ?? "—"}</td>
                  <td className="num">{fmt.qty(v.book_qty + v.cutoff_moves_qty)}</td>
                  <td className="num">{fmt.qty(v.counted_qty)}</td>
                  <td className="num muted">{v.counted_exploded_qty ? fmt.qty(v.counted_exploded_qty) : "—"}</td>
                  <td className={`num ${signClass(v.delta_qty)}`}>{fmt.qty(v.delta_qty)}</td>
                  <td className={`num ${signClass(v.delta_value)}`}><b>{fmt.eurSigned(v.delta_value)}</b></td>
                  <td className="num">{fmt.pct(v.delta_pct)}</td>
                  <td className="num">{v.anomaly_score != null ? v.anomaly_score.toFixed(1) : "—"}</td>
                  <td>
                    <select value={v.cause_code ?? ""} disabled={busy}
                      onChange={(e) => e.target.value && assignCause(v.id, e.target.value)}
                      style={{ maxWidth: 190 }}>
                      <option value="">
                        {v.suggested_cause ? `(suggérée : ${v.suggested_cause})` : "— à qualifier —"}
                      </option>
                      {(causes ?? []).map((c) => (
                        <option key={c.code} value={c.code}>{c.code} — {c.label}</option>
                      ))}
                    </select>
                    {v.cause_source && <div className="muted">validée : {v.cause_source}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="muted" style={{ marginTop: 8 }}>
        Écart expliqué = compté normalisé − (stock livre B06VRAC/GENERIQUE + mouvements de cut-off admissibles) ·
        valorisation au prix standard gelé · fond orangé = au-delà du seuil campagne.
      </div>
    </>
  );
}
