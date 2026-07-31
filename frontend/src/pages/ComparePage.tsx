/** Comparaison de deux inventaires : variation de stock rapprochée des mouvements ERP. */
import { useState } from "react";
import { Empty, ErrorBox, Kpi, Loading, useAsync } from "../components/ui";
import { api, fmt, signClass } from "../lib/api";
import type { AiReport, Campaign, CompareResult } from "../lib/types";

export default function ComparePage() {
  const { data: campaigns } = useAsync<Campaign[]>(() => api.get("/api/campaigns"), []);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [minVal, setMinVal] = useState("1000");
  const [result, setResult] = useState<CompareResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [aiReport, setAiReport] = useState<AiReport | null>(null);

  const run = async () => {
    setBusy(true); setError(null); setAiReport(null);
    try {
      setResult(await api.get<CompareResult>(
        `/api/compare?campaign_a=${a}&campaign_b=${b}&min_abs_value=${Number(minVal) || 0}`,
      ));
    } catch (e) { setError(e); setResult(null); } finally { setBusy(false); }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Comparer deux inventaires</h1>
          <div className="sub">
            Variation de stock entre deux cut-offs, rapprochée des mouvements ERP de la période
            (tables Dynamics 365 du catalogue Databricks).
          </div>
        </div>
      </div>
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="row">
          <label className="fld">Inventaire A (ancien)
            <select value={a} onChange={(e) => setA(e.target.value)}>
              <option value="">—</option>
              {(campaigns ?? []).map((c) => <option key={c.id} value={c.id}>{c.code} ({fmt.date(c.cutoff_date)})</option>)}
            </select>
          </label>
          <label className="fld">Inventaire B (récent)
            <select value={b} onChange={(e) => setB(e.target.value)}>
              <option value="">—</option>
              {(campaigns ?? []).map((c) => <option key={c.id} value={c.id}>{c.code} ({fmt.date(c.cutoff_date)})</option>)}
            </select>
          </label>
          <label className="fld">Seuil |valeur| (€)
            <input type="number" value={minVal} onChange={(e) => setMinVal(e.target.value)} style={{ width: 110 }} />
          </label>
          <button className="primary" disabled={!a || !b || a === b || busy} onClick={run}>
            {busy ? "Calcul…" : "Comparer"}
          </button>
          {result && (
            <button disabled={busy}
              onClick={async () => {
                setBusy(true); setError(null);
                try {
                  setAiReport(await api.post<AiReport>("/api/ai-reports/compare", {
                    campaign_a: Number(a), campaign_b: Number(b), min_abs_value: Number(minVal) || 0,
                  }));
                } catch (e) { setError(e); } finally { setBusy(false); }
              }}>
              🤖 Analyse IA de la variation
            </button>
          )}
        </div>
      </div>
      {error != null && <ErrorBox error={error} />}
      {busy && !result && <Loading label="Rapprochement en cours…" />}
      {!result && !busy && (
        <div className="card"><Empty icon="🔀" title="Choisissez deux campagnes à des dates différentes." /></div>
      )}
      {result && (
        <>
          <div className="kpis" style={{ marginBottom: 12 }}>
            <Kpi label="Variation de stock (valorisée)" value={fmt.eurSigned(result.totals.variation_value)}
              hint={`${result.campaign_a.code} → ${result.campaign_b.code}`} />
            <Kpi label="Expliquée par les mouvements" value={fmt.eurSigned(result.totals.moves_value)}
              hint={result.movements_source} />
            <Kpi label="Inexpliquée (à instruire)" value={fmt.eurSigned(result.totals.unexplained_value)}
              tone={Math.abs(result.totals.unexplained_value) > 0 ? "warn" : undefined}
              hint={`${fmt.int(result.line_count)} références au-delà du seuil`} />
          </div>
          {aiReport && (
            <div className="card" style={{ marginBottom: 12 }}>
              <div className="row"><h2 style={{ margin: 0 }}>{aiReport.title}</h2>
                <span className="ai-note">⚠ générée par IA — à vérifier</span></div>
              <div className="md" style={{ whiteSpace: "pre-wrap" }}>{aiReport.content_md}</div>
            </div>
          )}
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr><th>Référence</th><th>Désignation</th>
                  <th className="num">Stock A</th><th className="num">Stock B</th>
                  <th className="num">Variation</th><th className="num">Mouvements nets</th>
                  <th className="num">Inexpliqué qté</th><th className="num">Inexpliqué €</th><th>Détail mouvements</th></tr>
              </thead>
              <tbody>
                {result.lines.map((l) => (
                  <tr key={l.ref}>
                    <td className="mono">{l.ref}</td>
                    <td>{l.designation ?? "—"}</td>
                    <td className="num">{fmt.qty(l.stock_a)}</td>
                    <td className="num">{fmt.qty(l.stock_b)}</td>
                    <td className={`num ${signClass(l.variation_qty)}`}>{fmt.qty(l.variation_qty)}</td>
                    <td className="num">{fmt.qty(l.moves_qty)}</td>
                    <td className={`num ${signClass(l.unexplained_qty)}`}>{fmt.qty(l.unexplained_qty)}</td>
                    <td className={`num ${signClass(l.unexplained_value)}`}><b>{fmt.eurSigned(l.unexplained_value)}</b></td>
                    <td className="muted">
                      {Object.entries(l.moves_detail).map(([k, v]) => `${k}: ${fmt.qty(v)}`).join(" · ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}
