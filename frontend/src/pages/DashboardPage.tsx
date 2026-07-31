/** Tableau de bord campagne : avancement, fiabilité, écarts — et actions de cycle de vie. */
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from "recharts";
import CampaignHeader from "../components/CampaignHeader";
import { ErrorBox, Kpi, Loading, StatusBadge, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { AxisAgg, Campaign, Kpis, ZoneProgress } from "../lib/types";

const NEG = "#c0392b";
const POS = "#1e7e34";

export default function DashboardPage({
  campaign,
  reloadCampaign,
}: {
  campaign: Campaign;
  reloadCampaign: () => void;
}) {
  const id = campaign.id;
  const { data: kpis, error, loading, reload } = useAsync<Kpis>(() => api.get(`/api/campaigns/${id}/kpis`), [id]);
  const { data: zones } = useAsync<ZoneProgress[]>(() => api.get(`/api/campaigns/${id}/zones-progress`), [id]);
  const { data: byProgram } = useAsync<AxisAgg[]>(() => api.get(`/api/campaigns/${id}/variances/by/program`), [id]);
  const [transError, setTransError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const transition = async (status: string) => {
    setBusy(true);
    setTransError(null);
    try {
      await api.post(`/api/campaigns/${id}/transition`, { status });
      reloadCampaign();
      reload();
    } catch (e) {
      setTransError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <CampaignHeader campaign={campaign} />
      {transError != null && <ErrorBox error={transError} />}
      <div className="row" style={{ marginBottom: 14 }}>
        <span className="muted">Étape suivante :</span>
        {campaign.allowed_transitions.length === 0 && <span className="badge green">Campagne clôturée</span>}
        {campaign.allowed_transitions.map((t) => (
          <button key={t} className="sm" disabled={busy} onClick={() => transition(t)}>
            → {t.replaceAll("_", " ")}
          </button>
        ))}
        <div className="spacer" />
        <span className="muted">
          Recalculé : {kpis?.computed_at ? fmt.dateTime(kpis.computed_at) : "—"} · source : moteur de réconciliation
        </span>
      </div>

      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {kpis && (
        <>
          <div className="kpis" style={{ marginBottom: 12 }}>
            <Kpi
              label="Avancement zones"
              value={`${kpis.zones_done}/${kpis.zones_total}`}
              hint={`${fmt.pct(kpis.zones_progress_pct)} comptées`}
            />
            <Kpi label="Lignes de comptage" value={fmt.int(kpis.count_lines)} hint={`${kpis.sheets} feuilles`} />
            <Kpi
              label="Anomalies de saisie"
              value={fmt.int(kpis.anomalies)}
              hint={`${fmt.pct(kpis.anomaly_rate_pct)} des lignes`}
              tone={kpis.anomalies > 0 ? "warn" : undefined}
            />
            <Kpi
              label="Recomptages ouverts"
              value={fmt.int(kpis.recounts_open)}
              tone={kpis.recounts_open > 0 ? "warn" : undefined}
            />
            <Kpi
              label="Écart net valorisé"
              value={fmt.eurSigned(kpis.gap_value_net)}
              tone={kpis.gap_value_net < 0 ? "neg" : kpis.gap_value_net > 0 ? "pos" : undefined}
              hint={`${fmt.eurSigned(kpis.gap_value_neg)} / ${fmt.eurSigned(kpis.gap_value_pos)}`}
            />
            <Kpi
              label="Fiabilité stock"
              value={kpis.accuracy_pct != null ? fmt.pct(kpis.accuracy_pct) : "—"}
              hint={`base ${fmt.eur(kpis.book_value)} de stock livre`}
            />
          </div>

          <div className="grid" style={{ gridTemplateColumns: "3fr 2fr" }}>
            <div className="card">
              <h2>Écart valorisé par programme — négatif = manquant physique</h2>
              {byProgram && byProgram.length > 0 ? (
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={byProgram} layout="vertical" margin={{ left: 24, right: 24 }}>
                    <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                    <XAxis type="number" tickFormatter={(v: number) => fmt.eur(v)} fontSize={11} />
                    <YAxis type="category" dataKey="key" width={110} fontSize={12} />
                    <Tooltip formatter={(v) => fmt.eurSigned(Number(v))} />
                    <ReferenceLine x={0} stroke="#555" />
                    <Bar dataKey="delta_value" name="Écart (€)" radius={[0, 3, 3, 0]}>
                      {byProgram.map((r) => (
                        <Cell key={r.key} fill={r.delta_value < 0 ? NEG : POS} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <div className="empty">Aucun écart calculé — importer le stock avant et des comptages.</div>
              )}
              <div className="muted">
                Valorisation au prix standard gelé de la campagne · <Link to={`/c/${id}/ecarts`}>détail des écarts →</Link>
              </div>
            </div>

            <div className="card">
              <h2>Zones : reste à faire</h2>
              <div className="tbl-wrap" style={{ maxHeight: 260, border: "none" }}>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>Zone</th>
                      <th>Statut</th>
                      <th className="num">Lignes</th>
                      <th className="num">Anomalies</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(zones ?? []).map((z) => (
                      <tr key={z.id}>
                        <td>
                          {z.code} <span className="muted">{z.count_type.replaceAll("_", " ")}</span>
                          {z.double_count_required && !z.passes.includes(2) && z.passes.length > 0 && (
                            <span className="badge orange" style={{ marginLeft: 6 }}>2e passe attendue</span>
                          )}
                        </td>
                        <td>
                          <StatusBadge status={z.status} />
                        </td>
                        <td className="num">{fmt.int(z.lines)}</td>
                        <td className={`num ${z.anomalies ? "neg" : ""}`}>{fmt.int(z.anomalies)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="muted" style={{ marginTop: 6 }}>
                <Link to={`/c/${id}/comptages`}>Saisir / importer des comptages →</Link>
              </div>
            </div>
          </div>

          {kpis.scans_pending > 0 && (
            <div className="warn-box" style={{ marginTop: 12 }}>
              📄 {kpis.scans_pending} scan(s) de feuilles VRAC en attente d'extraction ou de validation —{" "}
              <Link to={`/c/${id}/scans`}>traiter les scans</Link>
            </div>
          )}
        </>
      )}
    </>
  );
}
