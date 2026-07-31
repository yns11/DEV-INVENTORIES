/** Analyses : écarts par cause / produit, matrice ABC, segments de causes racines. */
import CampaignHeader from "../components/CampaignHeader";
import {
  Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api, fmt, signClass } from "../lib/api";
import type { AbcResult, AxisAgg, Campaign, Segment } from "../lib/types";

const NEG = "#c0392b";
const POS = "#1e7e34";

function AxisChart({ title, data }: { title: string; data: AxisAgg[] | null }) {
  return (
    <div className="card">
      <h2>{title}</h2>
      {data && data.length > 0 ? (
        <ResponsiveContainer width="100%" height={Math.max(180, 30 * data.length)}>
          <BarChart data={data} layout="vertical" margin={{ left: 30, right: 30 }}>
            <CartesianGrid strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tickFormatter={(v: number) => fmt.eur(v)} fontSize={11} />
            <YAxis type="category" dataKey="key" width={150} fontSize={11} />
            <Tooltip formatter={(v) => fmt.eurSigned(Number(v))} />
            <ReferenceLine x={0} stroke="#555" />
            <Bar dataKey="delta_value" name="Écart (€)" radius={[0, 3, 3, 0]}>
              {data.map((r) => <Cell key={r.key} fill={r.delta_value < 0 ? NEG : POS} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      ) : (
        <Empty title="Pas encore de données." />
      )}
    </div>
  );
}

export default function AnalyticsPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: byCause, error, loading } = useAsync<AxisAgg[]>(
    () => api.get(`/api/campaigns/${id}/variances/by/cause`), [id]);
  const { data: byProduct } = useAsync<AxisAgg[]>(
    () => api.get(`/api/campaigns/${id}/variances/by/product`), [id]);
  const { data: abc } = useAsync<AbcResult>(() => api.get(`/api/campaigns/${id}/abc`), [id]);
  const { data: segments } = useAsync<Segment[]>(() => api.get(`/api/campaigns/${id}/segments`), [id]);

  return (
    <>
      <CampaignHeader campaign={campaign} />
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} />}
      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr", marginBottom: 12 }}>
        <AxisChart title="Écart par cause assignable — où se perd la valeur" data={byCause} />
        <AxisChart title="Écart par produit (stator, rotor, inverter…)" data={byProduct} />
      </div>

      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <div className="card">
          <h2>Matrice ABC — valeur de stock × contribution aux écarts</h2>
          {abc && abc.items.length > 0 ? (
            <>
              <table className="tbl" style={{ maxWidth: 340, marginBottom: 10 }}>
                <thead>
                  <tr><th></th><th className="num">Écart A</th><th className="num">Écart B</th><th className="num">Écart C</th></tr>
                </thead>
                <tbody>
                  {["A", "B", "C"].map((val) => (
                    <tr key={val}>
                      <td><b>Valeur {val}</b></td>
                      {["A", "B", "C"].map((gap) => {
                        const n = abc.matrix[`${val}${gap}`] ?? 0;
                        const hot = val === "A" && gap === "A";
                        return (
                          <td key={gap} className="num" style={hot && n ? { background: "#fdecea", fontWeight: 700 } : undefined}>
                            {n}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="muted">{abc.hint}</div>
              <div className="tbl-wrap" style={{ maxHeight: 260, marginTop: 8, border: "none" }}>
                <table className="tbl">
                  <thead>
                    <tr><th>Réf.</th><th>Classes</th><th className="num">Valeur stock</th><th className="num">|Écart|</th></tr>
                  </thead>
                  <tbody>
                    {abc.items.slice(0, 25).map((i) => (
                      <tr key={i.ref}>
                        <td className="mono">{i.ref}</td>
                        <td><span className="badge">{i.classe_valeur}/{i.classe_ecart}</span></td>
                        <td className="num">{fmt.eur(i.book_value)}</td>
                        <td className="num">{fmt.eur(i.abs_delta_value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <Empty title="Pas encore de données." />
          )}
        </div>

        <div className="card">
          <h2>Segments de causes racines — profils d'écarts détectés</h2>
          {segments && segments.length > 0 ? (
            <table className="tbl">
              <thead>
                <tr><th>Segment</th><th className="num">Réfs</th><th className="num">Écart net (€)</th><th>Exemples</th></tr>
              </thead>
              <tbody>
                {segments.map((s) => (
                  <tr key={s.code}>
                    <td><b>{s.label}</b><div className="muted">{s.code}</div></td>
                    <td className="num">{fmt.int(s.refs)}</td>
                    <td className={`num ${signClass(s.delta_value)}`}>{fmt.eurSigned(s.delta_value)}</td>
                    <td className="muted">{s.examples.map((e) => e.ref).join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty title="Pas encore de données." />
          )}
          <div className="muted" style={{ marginTop: 8 }}>
            Analyse statistique embarquée (temps réel). Le job Lakeflow « ml_root_causes » entraîne en
            complément un classifieur sur l'historique des campagnes (voir dossier jobs/).
          </div>
        </div>
      </div>
    </>
  );
}
