/** Référentiels de la campagne : articles, BOM, zones — CRUD + imports historiques. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, FilePick, Loading, Modal, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { Article, BomEdge, Campaign, Zone } from "../lib/types";

type Tab = "articles" | "bom" | "zones";

function frozen(campaign: Campaign) {
  return !["BROUILLON", "PREPAREE"].includes(campaign.status);
}

// ---------------------------------------------------------------- Articles
function ArticlesTab({ campaign }: { campaign: Campaign }) {
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Partial<Article> | null>(null);
  const limit = 50;
  const { data, error, loading, reload } = useAsync<{ total: number; items: Article[] }>(
    () => api.get(`/api/campaigns/${campaign.id}/articles?search=${encodeURIComponent(search)}&offset=${offset}&limit=${limit}`),
    [campaign.id, search, offset],
  );
  const locked = frozen(campaign);

  const doImport = async (file: File, kind: "articles" | "exclusions") => {
    setBusy(true);
    setActionError(null);
    try {
      const url = kind === "articles"
        ? `/api/campaigns/${campaign.id}/articles/import`
        : `/api/campaigns/${campaign.id}/articles/exclusions/import`;
      await api.upload(url, file);
      reload();
    } catch (e) {
      setActionError(e);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!editing) return;
    setBusy(true);
    setActionError(null);
    try {
      if (editing.id) {
        const { id, ref, ...rest } = editing;
        await api.patch(`/api/campaigns/${campaign.id}/articles/${id}`, rest);
      } else {
        await api.post(`/api/campaigns/${campaign.id}/articles`, editing);
      }
      setEditing(null);
      reload();
    } catch (e) {
      setActionError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="row" style={{ marginBottom: 10 }}>
        <input placeholder="Rechercher réf. ou désignation…" value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }} style={{ width: 260 }} />
        <div className="spacer" />
        {!locked && (
          <>
            <FilePick label="⬆ Import articles (xlsx/csv)" accept=".xlsx,.csv" busy={busy}
              onPick={(f) => doImport(f, "articles")} />
            <FilePick label="⬆ Import liste A EXCLURE" accept=".xlsx,.csv" busy={busy}
              onPick={(f) => doImport(f, "exclusions")} />
            <button className="primary" onClick={() => { setActionError(null); setEditing({ unit: "PCE", kind: "COMPOSANT", price_std: 0 }); }}>
              ＋ Article
            </button>
          </>
        )}
      </div>
      {locked && <div className="info-box">Référentiel gelé ({campaign.status}) : consultation seule. Les modifications passent par une campagne d'ajustement.</div>}
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {data && data.items.length === 0 && <Empty title="Aucun article — importer le référentiel ou dupliquer une campagne." />}
      {data && data.items.length > 0 && (
        <>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>Référence</th><th>Désignation</th><th>Type</th><th>Programme</th>
                  <th>Unité</th><th className="num">Prix std (€)</th><th>Indicateurs</th><th></th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((a) => (
                  <tr key={a.id}>
                    <td className="mono">{a.ref}</td>
                    <td>{a.designation}</td>
                    <td>{a.kind.replaceAll("_", " ")}</td>
                    <td>{a.program ?? "—"}</td>
                    <td>{a.unit}</td>
                    <td className="num">{fmt.qty(a.price_std)}</td>
                    <td>
                      {a.excluded && <span className="badge red" title={a.exclusion_reason ?? ""}>EXCLU</span>}{" "}
                      {a.critical && <span className="badge orange">CRITIQUE</span>}{" "}
                      {!a.is_active && <span className="badge">INACTIF</span>}
                    </td>
                    <td>
                      {!locked && (
                        <button className="sm" onClick={() => { setActionError(null); setEditing(a); }}>Modifier</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <span className="muted">{fmt.int(data.total)} articles</span>
            <div className="spacer" />
            <button className="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>← Précédent</button>
            <button className="sm" disabled={offset + limit >= data.total} onClick={() => setOffset(offset + limit)}>Suivant →</button>
          </div>
        </>
      )}
      {editing && (
        <Modal title={editing.id ? `Modifier ${editing.ref}` : "Nouvel article"} onClose={() => setEditing(null)}>
          {actionError != null && <ErrorBox error={actionError} />}
          <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <label className="fld">Référence
              <input value={editing.ref ?? ""} disabled={!!editing.id}
                onChange={(e) => setEditing({ ...editing, ref: e.target.value })} />
            </label>
            <label className="fld">Désignation
              <input value={editing.designation ?? ""} onChange={(e) => setEditing({ ...editing, designation: e.target.value })} />
            </label>
            <label className="fld">Type
              <select value={editing.kind ?? "COMPOSANT"} onChange={(e) => setEditing({ ...editing, kind: e.target.value })}>
                <option value="COMPOSANT">Composant</option>
                <option value="SEMI_FINI">Semi-fini</option>
                <option value="PRODUIT_FINI">Produit fini</option>
              </select>
            </label>
            <label className="fld">Unité
              <input value={editing.unit ?? "PCE"} onChange={(e) => setEditing({ ...editing, unit: e.target.value })} />
            </label>
            <label className="fld">Prix standard (€)
              <input type="number" step="0.01" value={editing.price_std ?? 0}
                onChange={(e) => setEditing({ ...editing, price_std: Number(e.target.value) })} />
            </label>
            <label className="fld">Programme
              <input value={editing.program ?? ""} onChange={(e) => setEditing({ ...editing, program: e.target.value })} />
            </label>
            <label className="fld">Produit
              <input value={editing.product ?? ""} onChange={(e) => setEditing({ ...editing, product: e.target.value })} />
            </label>
            <label className="fld">Type produit (BOP/WIP/PF…)
              <input value={editing.product_type ?? ""} onChange={(e) => setEditing({ ...editing, product_type: e.target.value })} />
            </label>
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <label><input type="checkbox" checked={!!editing.excluded}
              onChange={(e) => setEditing({ ...editing, excluded: e.target.checked })} /> Exclu du journal (A EXCLURE)</label>
            <label><input type="checkbox" checked={!!editing.critical}
              onChange={(e) => setEditing({ ...editing, critical: e.target.checked })} /> Référence critique (recomptage systématique)</label>
            <label><input type="checkbox" checked={editing.is_active !== false}
              onChange={(e) => setEditing({ ...editing, is_active: e.target.checked })} /> Actif</label>
          </div>
          <div className="actions">
            {editing.id && (
              <button className="danger" disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try { await api.delete(`/api/campaigns/${campaign.id}/articles/${editing.id}`); setEditing(null); reload(); }
                  catch (e) { setActionError(e); } finally { setBusy(false); }
                }}>
                Supprimer
              </button>
            )}
            <div className="spacer" />
            <button onClick={() => setEditing(null)}>Annuler</button>
            <button className="primary" disabled={busy || !editing.ref} onClick={save}>Enregistrer</button>
          </div>
        </Modal>
      )}
    </>
  );
}

// ---------------------------------------------------------------- BOM
function BomTab({ campaign }: { campaign: Campaign }) {
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Partial<BomEdge> | null>(null);
  const limit = 100;
  const { data, error, loading, reload } = useAsync<{ total: number; items: BomEdge[] }>(
    () => api.get(`/api/campaigns/${campaign.id}/bom?search=${encodeURIComponent(search)}&offset=${offset}&limit=${limit}`),
    [campaign.id, search, offset],
  );
  const locked = frozen(campaign);
  return (
    <>
      <div className="row" style={{ marginBottom: 10 }}>
        <input placeholder="Rechercher réf. mère ou fille…" value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }} style={{ width: 260 }} />
        <div className="spacer" />
        {!locked && (
          <>
            <FilePick label="⬆ Import BOM FINALE (xlsx/csv)" accept=".xlsx,.csv" busy={busy}
              onPick={async (f) => {
                setBusy(true); setActionError(null);
                try { await api.upload(`/api/campaigns/${campaign.id}/bom/import`, f); reload(); }
                catch (e) { setActionError(e); } finally { setBusy(false); }
              }} />
            <button className="primary" onClick={() => { setActionError(null); setEditing({ qty: 1, unit: "PCE" }); }}>＋ Lien BOM</button>
          </>
        )}
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {data && data.items.length === 0 && <Empty title="Nomenclature vide — importer la BOM FINALE (l'éclatement des encours MOM en dépend)." />}
      {data && data.items.length > 0 && (
        <>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr><th>Réf. mère</th><th>Désignation mère</th><th>Réf. fille</th>
                  <th className="num">Quantité / mère</th><th>Unité</th><th className="num">Rebut %</th><th></th></tr>
              </thead>
              <tbody>
                {data.items.map((b) => (
                  <tr key={b.id}>
                    <td className="mono">{b.parent_ref}</td>
                    <td>{b.parent_desc ?? "—"}</td>
                    <td className="mono">{b.child_ref}</td>
                    <td className="num">{fmt.qty(b.qty)}</td>
                    <td>{b.unit}</td>
                    <td className="num">{fmt.qty(b.scrap_pct)}</td>
                    <td>{!locked && <button className="sm" onClick={() => { setActionError(null); setEditing(b); }}>Modifier</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <span className="muted">{fmt.int(data.total)} liens</span>
            <div className="spacer" />
            <button className="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>← Précédent</button>
            <button className="sm" disabled={offset + limit >= data.total} onClick={() => setOffset(offset + limit)}>Suivant →</button>
          </div>
        </>
      )}
      {editing && (
        <Modal title={editing.id ? "Modifier le lien" : "Nouveau lien de nomenclature"} onClose={() => setEditing(null)}>
          {actionError != null && <ErrorBox error={actionError} />}
          <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <label className="fld">Réf. mère (semi-fini)
              <input value={editing.parent_ref ?? ""} disabled={!!editing.id}
                onChange={(e) => setEditing({ ...editing, parent_ref: e.target.value })} />
            </label>
            <label className="fld">Réf. fille (composant)
              <input value={editing.child_ref ?? ""} disabled={!!editing.id}
                onChange={(e) => setEditing({ ...editing, child_ref: e.target.value })} />
            </label>
            <label className="fld">Quantité par mère
              <input type="number" step="0.001" value={editing.qty ?? 1}
                onChange={(e) => setEditing({ ...editing, qty: Number(e.target.value) })} />
            </label>
            <label className="fld">Unité
              <input value={editing.unit ?? "PCE"} onChange={(e) => setEditing({ ...editing, unit: e.target.value })} />
            </label>
          </div>
          <div className="actions">
            {editing.id && (
              <button className="danger" disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try { await api.delete(`/api/campaigns/${campaign.id}/bom/${editing.id}`); setEditing(null); reload(); }
                  catch (e) { setActionError(e); } finally { setBusy(false); }
                }}>Supprimer</button>
            )}
            <div className="spacer" />
            <button onClick={() => setEditing(null)}>Annuler</button>
            <button className="primary" disabled={busy || !editing.parent_ref || !editing.child_ref}
              onClick={async () => {
                setBusy(true); setActionError(null);
                try {
                  if (editing.id) await api.patch(`/api/campaigns/${campaign.id}/bom/${editing.id}`, { qty: editing.qty, unit: editing.unit });
                  else await api.post(`/api/campaigns/${campaign.id}/bom`, editing);
                  setEditing(null); reload();
                } catch (e) { setActionError(e); } finally { setBusy(false); }
              }}>Enregistrer</button>
          </div>
        </Modal>
      )}
    </>
  );
}

// ---------------------------------------------------------------- Zones
function ZonesTab({ campaign }: { campaign: Campaign }) {
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Partial<Zone> | null>(null);
  const { data: zones, error, loading, reload } = useAsync<Zone[]>(
    () => api.get(`/api/campaigns/${campaign.id}/zones`), [campaign.id],
  );
  const locked = frozen(campaign);
  return (
    <>
      <div className="row" style={{ marginBottom: 10 }}>
        <span className="muted">
          Zones = ex-onglets du classeur VRAC + zones étiquettes + stocks externes.
        </span>
        <div className="spacer" />
        {!locked && (
          <>
            <FilePick label="⬆ Import zones (xlsx/csv)" accept=".xlsx,.csv" busy={busy}
              onPick={async (f) => {
                setBusy(true); setActionError(null);
                try { await api.upload(`/api/campaigns/${campaign.id}/zones/import`, f); reload(); }
                catch (e) { setActionError(e); } finally { setBusy(false); }
              }} />
            <button className="primary"
              onClick={() => { setActionError(null); setEditing({ count_type: "VRAC_GENERIQUE", warehouse: "B06VRAC", location: "GENERIQUE", double_count_required: true }); }}>
              ＋ Zone
            </button>
          </>
        )}
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {zones && zones.length === 0 && <Empty title="Aucune zone définie." />}
      {zones && zones.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr><th>Code</th><th>Type</th><th>Entrepôt / emplacement</th><th>Groupe</th>
                <th>Double comptage</th><th>Statut</th><th></th></tr>
            </thead>
            <tbody>
              {zones.map((z) => (
                <tr key={z.id}>
                  <td><b>{z.code}</b></td>
                  <td>{z.count_type.replaceAll("_", " ")}</td>
                  <td>{z.warehouse} / {z.location || "—"}</td>
                  <td>{z.zone_group ?? "—"}</td>
                  <td>{z.double_count_required ? "Oui" : "Non"}</td>
                  <td><span className="badge">{z.status.replaceAll("_", " ")}</span></td>
                  <td>{!locked && <button className="sm" onClick={() => { setActionError(null); setEditing(z); }}>Modifier</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <Modal title={editing.id ? `Modifier ${editing.code}` : "Nouvelle zone"} onClose={() => setEditing(null)}>
          {actionError != null && <ErrorBox error={actionError} />}
          <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <label className="fld">Code (ex : ROTOR 3.1)
              <input value={editing.code ?? ""} disabled={!!editing.id}
                onChange={(e) => setEditing({ ...editing, code: e.target.value })} />
            </label>
            <label className="fld">Type de comptage
              <select value={editing.count_type ?? "VRAC_GENERIQUE"}
                onChange={(e) => setEditing({ ...editing, count_type: e.target.value })}>
                <option value="VRAC_GENERIQUE">VRAC GENERIQUE (feuilles + journal)</option>
                <option value="VRAC">VRAC (hors générique)</option>
                <option value="ETIQUETTE">Étiquettes (scan)</option>
                <option value="EXTERNE">Externe (partenaire)</option>
              </select>
            </label>
            <label className="fld">Entrepôt
              <input value={editing.warehouse ?? ""} onChange={(e) => setEditing({ ...editing, warehouse: e.target.value })} />
            </label>
            <label className="fld">Emplacement
              <input value={editing.location ?? ""} onChange={(e) => setEditing({ ...editing, location: e.target.value })} />
            </label>
            <label className="fld">Groupe / secteur
              <input value={editing.zone_group ?? ""} onChange={(e) => setEditing({ ...editing, zone_group: e.target.value })} />
            </label>
            <label className="fld">Équipe responsable
              <input value={editing.owner_team ?? ""} onChange={(e) => setEditing({ ...editing, owner_team: e.target.value })} />
            </label>
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <label><input type="checkbox" checked={editing.double_count_required !== false}
              onChange={(e) => setEditing({ ...editing, double_count_required: e.target.checked })} /> Double comptage requis</label>
          </div>
          <div className="actions">
            {editing.id && (
              <button className="danger" disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try { await api.delete(`/api/campaigns/${campaign.id}/zones/${editing.id}`); setEditing(null); reload(); }
                  catch (e) { setActionError(e); } finally { setBusy(false); }
                }}>Supprimer</button>
            )}
            <div className="spacer" />
            <button onClick={() => setEditing(null)}>Annuler</button>
            <button className="primary" disabled={busy || !editing.code}
              onClick={async () => {
                setBusy(true); setActionError(null);
                try {
                  if (editing.id) {
                    const { id, code, ...rest } = editing;
                    await api.patch(`/api/campaigns/${campaign.id}/zones/${id}`, rest);
                  } else await api.post(`/api/campaigns/${campaign.id}/zones`, editing);
                  setEditing(null); reload();
                } catch (e) { setActionError(e); } finally { setBusy(false); }
              }}>Enregistrer</button>
          </div>
        </Modal>
      )}
    </>
  );
}

export default function ReferentialsPage({ campaign }: { campaign: Campaign }) {
  const [tab, setTab] = useState<Tab>("articles");
  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="tabs">
        {(["articles", "bom", "zones"] as Tab[]).map((t) => (
          <button key={t} className={`tab ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>
            {t === "articles" ? "Articles & exclusions" : t === "bom" ? "Nomenclatures (BOM)" : "Zones de comptage"}
          </button>
        ))}
      </div>
      {tab === "articles" && <ArticlesTab campaign={campaign} />}
      {tab === "bom" && <BomTab campaign={campaign} />}
      {tab === "zones" && <ZonesTab campaign={campaign} />}
    </>
  );
}
