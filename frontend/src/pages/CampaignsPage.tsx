/** Liste des campagnes : création, duplication de référentiels, simulation. */
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, fmt } from "../lib/api";
import type { Campaign } from "../lib/types";
import { Empty, ErrorBox, Loading, Modal, StatusBadge, useAsync } from "../components/ui";

function CampaignForm({
  title,
  submitLabel,
  onSubmit,
  onClose,
  error,
  showDuplicateOptions,
}: {
  title: string;
  submitLabel: string;
  onSubmit: (body: Record<string, unknown>) => void;
  onClose: () => void;
  error: unknown;
  showDuplicateOptions?: boolean;
}) {
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [cutoff, setCutoff] = useState("");
  const [seuil, setSeuil] = useState("5000");
  const [seuilPct, setSeuilPct] = useState("10");
  const [include, setInclude] = useState<string[]>(["articles", "bom", "zones"]);
  return (
    <Modal title={title} onClose={onClose}>
      {error != null && <ErrorBox error={error} />}
      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <label className="fld">
          Code (ex : INV-2026-Q4)
          <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="INV-2026-Q4" />
        </label>
        <label className="fld">
          Date de cut-off
          <input type="date" value={cutoff} onChange={(e) => setCutoff(e.target.value)} />
        </label>
        <label className="fld" style={{ gridColumn: "1 / -1" }}>
          Libellé
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Inventaire trimestriel T4 2026" />
        </label>
        <label className="fld">
          Seuil écart valorisé (€)
          <input type="number" value={seuil} onChange={(e) => setSeuil(e.target.value)} />
        </label>
        <label className="fld">
          Seuil écart relatif (%)
          <input type="number" value={seuilPct} onChange={(e) => setSeuilPct(e.target.value)} />
        </label>
      </div>
      {showDuplicateOptions && (
        <div className="row" style={{ marginTop: 10 }}>
          <span className="muted">Référentiels à dupliquer :</span>
          {["articles", "bom", "zones"].map((k) => (
            <label key={k} style={{ fontSize: "0.85rem" }}>
              <input
                type="checkbox"
                checked={include.includes(k)}
                onChange={(e) =>
                  setInclude((prev) => (e.target.checked ? [...prev, k] : prev.filter((x) => x !== k)))
                }
              />{" "}
              {k}
            </label>
          ))}
        </div>
      )}
      <div className="actions">
        <button onClick={onClose}>Annuler</button>
        <button
          className="primary"
          disabled={!code || !label || !cutoff}
          onClick={() =>
            onSubmit({
              code,
              label,
              cutoff_date: cutoff,
              seuil_valeur_abs: Number(seuil),
              seuil_pct: Number(seuilPct),
              ...(showDuplicateOptions ? { include } : {}),
            })
          }
        >
          {submitLabel}
        </button>
      </div>
    </Modal>
  );
}

export default function CampaignsPage() {
  const navigate = useNavigate();
  const { data: campaigns, error, loading, reload } = useAsync<Campaign[]>(() => api.get("/api/campaigns"), []);
  const [modal, setModal] = useState<"create" | "simulate" | number | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (fn: () => Promise<{ id?: number; campaign_id?: number }>) => {
    setBusy(true);
    setActionError(null);
    try {
      const res = await fn();
      setModal(null);
      reload();
      const id = res.id ?? res.campaign_id;
      if (id) navigate(`/c/${id}`);
    } catch (e) {
      setActionError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Campagnes d'inventaire</h1>
          <div className="sub">Un inventaire = un dossier versionné : référentiels, comptages, journal, analyses.</div>
        </div>
        <div className="row">
          <button disabled={busy} onClick={() => { setActionError(null); setModal("simulate"); }}>
            🧪 Générer une campagne simulée
          </button>
          <button className="primary" onClick={() => { setActionError(null); setModal("create"); }}>
            ＋ Nouvelle campagne
          </button>
        </div>
      </div>

      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {campaigns && campaigns.length === 0 && (
        <div className="card">
          <Empty
            icon="📦"
            title="Aucune campagne. Créez la première ou générez une campagne simulée pour découvrir l'application."
            action={<button className="primary" onClick={() => setModal("simulate")}>Générer une démo</button>}
          />
        </div>
      )}
      {campaigns && campaigns.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>Code</th>
                <th>Libellé</th>
                <th>Cut-off</th>
                <th>Statut</th>
                <th className="num">Lignes de comptage</th>
                <th>Journal D365</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {campaigns.map((c) => (
                <tr key={c.id}>
                  <td>
                    <Link to={`/c/${c.id}`}>
                      <b>{c.code}</b>
                    </Link>
                  </td>
                  <td>{c.label}</td>
                  <td>{fmt.date(c.cutoff_date)}</td>
                  <td>
                    <StatusBadge status={c.status} />
                  </td>
                  <td className="num">{fmt.int(c.count_lines)}</td>
                  <td>{c.erp_journal_number ?? "—"}</td>
                  <td>
                    <button className="sm" onClick={() => { setActionError(null); setModal(c.id); }}>
                      Dupliquer les référentiels →
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {modal === "create" && (
        <CampaignForm
          title="Nouvelle campagne"
          submitLabel="Créer"
          error={actionError}
          onClose={() => setModal(null)}
          onSubmit={(body) => submit(() => api.post("/api/campaigns", body))}
        />
      )}
      {typeof modal === "number" && (
        <CampaignForm
          title={`Dupliquer les référentiels de ${campaigns?.find((c) => c.id === modal)?.code ?? ""}`}
          submitLabel="Créer la campagne cible"
          error={actionError}
          showDuplicateOptions
          onClose={() => setModal(null)}
          onSubmit={(body) => submit(() => api.post(`/api/campaigns/${modal}/duplicate`, body))}
        />
      )}
      {modal === "simulate" && (
        <Modal title="Générer une campagne simulée" onClose={() => setModal(null)}>
          {actionError != null && <ErrorBox error={actionError} />}
          <p className="muted">
            Crée une campagne complète (articles, BOM, zones, stock avant, comptages avec erreurs
            injectées) pour la démonstration, la formation et les tests de non-régression.
          </p>
          <div className="actions">
            <button onClick={() => setModal(null)}>Annuler</button>
            <button
              className="primary"
              disabled={busy}
              onClick={() => submit(() => api.post("/api/simulate", { n_articles: 120, n_semi_finished: 14, error_rate: 0.08 }))}
            >
              {busy ? "Génération…" : "Générer"}
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
