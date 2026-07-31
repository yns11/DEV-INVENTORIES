/** Comptages : le jour J — saisie rapide par zone, imports de journaux, snapshot stock avant. */
import { useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, FilePick, Loading, Modal, StatusBadge, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { Campaign, CountLine, Sheet, Zone } from "../lib/types";

const OPEN_STATUSES = ["GELEE", "COMPTAGE_OUVERT", "RECOMPTAGE", "RECONCILIATION"];

function LineEditor({
  campaign,
  sheet,
  onClose,
}: {
  campaign: Campaign;
  sheet: Sheet;
  onClose: () => void;
}) {
  const { data: lines, error, loading, reload } = useAsync<CountLine[]>(
    () => api.get(`/api/campaigns/${campaign.id}/sheets/${sheet.id}/lines`),
    [campaign.id, sheet.id],
  );
  const [draft, setDraft] = useState({ ref_raw: "", qty: "", unit: "", count_source: "BDL", section_label: "" });
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const canEdit = OPEN_STATUSES.includes(campaign.status);

  const addLine = async (zeroExplicit = false) => {
    setBusy(true);
    setActionError(null);
    try {
      await api.post(`/api/campaigns/${campaign.id}/sheets/${sheet.id}/lines`, [
        {
          ref_raw: draft.ref_raw.trim(),
          qty: zeroExplicit ? 0 : draft.qty === "" ? null : Number(draft.qty.replace(",", ".")),
          unit: draft.unit || null,
          count_source: draft.count_source,
          section_label: draft.section_label || null,
          is_zero_explicit: zeroExplicit,
        },
      ]);
      setDraft({ ...draft, ref_raw: "", qty: "" });
      reload();
    } catch (e) {
      setActionError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={`Feuille #${sheet.id} — passe ${sheet.pass_no} (${sheet.counter_name ?? "?"})`} onClose={onClose} wide>
      {actionError != null && <ErrorBox error={actionError} />}
      {canEdit && (
        <div className="row" style={{ marginBottom: 10 }}>
          <input placeholder="Référence (mass-… / P-…)" value={draft.ref_raw} style={{ width: 190 }}
            onChange={(e) => setDraft({ ...draft, ref_raw: e.target.value })}
            onKeyDown={(e) => e.key === "Enter" && draft.ref_raw && addLine()} />
          <input placeholder="Quantité" value={draft.qty} style={{ width: 90 }}
            onChange={(e) => setDraft({ ...draft, qty: e.target.value })}
            onKeyDown={(e) => e.key === "Enter" && draft.ref_raw && addLine()} />
          <input placeholder="Unité" value={draft.unit} style={{ width: 70 }}
            onChange={(e) => setDraft({ ...draft, unit: e.target.value })} />
          <select value={draft.count_source} onChange={(e) => setDraft({ ...draft, count_source: e.target.value })}>
            <option value="BDL">BDL (bord de ligne)</option>
            <option value="MOM_WAITING">MOM Waiting (à éclater)</option>
            <option value="MOM_OK">MOM OK (semi-fini)</option>
            <option value="ETIQUETTE">Étiquette</option>
            <option value="EXTERNE">Externe</option>
          </select>
          <input placeholder="Section (optionnel)" value={draft.section_label} style={{ width: 150 }}
            onChange={(e) => setDraft({ ...draft, section_label: e.target.value })} />
          <button className="primary" disabled={busy || !draft.ref_raw} onClick={() => addLine()}>Ajouter</button>
          <button disabled={busy || !draft.ref_raw} title="Zéro explicite : l'emplacement a été vérifié vide"
            onClick={() => addLine(true)}>Zéro explicite</button>
        </div>
      )}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {lines && lines.length === 0 && <Empty title="Aucune ligne sur cette feuille." />}
      {lines && lines.length > 0 && (
        <div className="tbl-wrap" style={{ maxHeight: "50vh" }}>
          <table className="tbl">
            <thead>
              <tr><th>#</th><th>Référence</th><th>Désignation</th><th className="num">Quantité</th>
                <th>Source</th><th>Contrôle</th><th></th></tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.id}>
                  <td className="muted">{l.line_no}</td>
                  <td className="mono">{l.ref ?? l.ref_raw}
                    {l.llm_confidence != null && l.llm_confidence < 0.7 && (
                      <span className="badge orange" style={{ marginLeft: 4 }}>conf. {Math.round(l.llm_confidence * 100)}%</span>
                    )}
                  </td>
                  <td>{l.designation ?? "—"}</td>
                  <td className="num">{l.is_zero_explicit ? "0 (explicite)" : fmt.qty(l.qty)} {l.unit ?? ""}</td>
                  <td><span className="badge blue">{l.count_source}</span></td>
                  <td>
                    {l.status === "OK" && <span className="badge green">OK</span>}
                    {l.status === "EXCLUE" && <span className="badge">EXCLUE</span>}
                    {l.status === "ANOMALIE" &&
                      (l.anomalies ?? []).map((a) => <span key={a} className="badge red" style={{ marginRight: 3 }}>{a}</span>)}
                  </td>
                  <td>
                    {canEdit && (
                      <button className="sm danger" disabled={busy}
                        onClick={async () => {
                          setBusy(true);
                          try { await api.delete(`/api/campaigns/${campaign.id}/lines/${l.id}`); reload(); }
                          catch (e) { setActionError(e); } finally { setBusy(false); }
                        }}>✕</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="actions">
        <button onClick={onClose}>Fermer</button>
      </div>
    </Modal>
  );
}

export default function CountsPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: zones, reload: reloadZones } = useAsync<Zone[]>(() => api.get(`/api/campaigns/${id}/zones`), [id]);
  const { data: sheets, error, loading, reload } = useAsync<Sheet[]>(() => api.get(`/api/campaigns/${id}/sheets`), [id]);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [openSheet, setOpenSheet] = useState<Sheet | null>(null);
  const [importInfo, setImportInfo] = useState<string | null>(null);
  const canEdit = OPEN_STATUSES.includes(campaign.status);

  const reloadAll = () => { reload(); reloadZones(); };

  const createSheet = async (zoneId: number, passNo: number) => {
    setBusy(true); setActionError(null);
    try {
      const s = await api.post<Sheet>(`/api/campaigns/${id}/sheets`, { zone_id: zoneId, pass_no: passNo });
      reloadAll();
      setOpenSheet(s);
    } catch (e) { setActionError(e); } finally { setBusy(false); }
  };

  const upload = async (url: string, file: File, extra?: Record<string, string>) => {
    setBusy(true); setActionError(null); setImportInfo(null);
    try {
      const res = await api.upload<Record<string, unknown>>(url, file, extra);
      setImportInfo(`Import réussi : ${JSON.stringify(res)}`);
      reloadAll();
    } catch (e) { setActionError(e); } finally { setBusy(false); }
  };

  const zonesById = new Map((zones ?? []).map((z) => [z.id, z]));

  return (
    <>
      <CampaignHeader campaign={campaign} />
      {!canEdit && (
        <div className="info-box">
          Statut {campaign.status} : les comptages ne sont pas modifiables (gel requis avant comptage, clôture après).
        </div>
      )}
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="spacer" />
        {canEdit && (
          <>
            <FilePick label="⬆ Journal de comptage à plat (étiquettes / VRAC / externe)" accept=".xlsx,.csv" busy={busy}
              onPick={(f) => upload(`/api/campaigns/${id}/counts/import-flat`, f)} />
            <FilePick label="⬆ Classeur VRAC historique (onglets par zone)" accept=".xlsx" busy={busy}
              onPick={(f) => upload(`/api/campaigns/${id}/counts/import-vrac-workbook`, f)} />
            <FilePick label="⬆ Snapshot stock avant (export D365)" accept=".xlsx,.csv" busy={busy}
              onPick={(f) => upload(`/api/campaigns/${id}/snapshot/AVANT/import`, f)} />
          </>
        )}
      </div>
      {importInfo && <div className="info-box">{importInfo}</div>}
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}

      {zones && zones.length === 0 && (
        <div className="card"><Empty title="Définissez d'abord les zones de comptage dans Référentiels → Zones." /></div>
      )}

      {(zones ?? []).map((z) => {
        const zSheets = (sheets ?? []).filter((s) => s.zone_id === z.id);
        return (
          <div className="card" key={z.id} style={{ marginBottom: 10 }}>
            <div className="row">
              <b>{z.code}</b>
              <span className="badge">{z.count_type.replaceAll("_", " ")}</span>
              <StatusBadge status={z.status} />
              {z.double_count_required && <span className="muted">double comptage requis</span>}
              <div className="spacer" />
              {canEdit && (
                <>
                  <button className="sm" disabled={busy} onClick={() => createSheet(z.id, 1)}>＋ Passe 1</button>
                  <button className="sm" disabled={busy} onClick={() => createSheet(z.id, 2)}>＋ Passe 2</button>
                  <button className="sm" disabled={busy} onClick={() => createSheet(z.id, 3)}>＋ Arbitrage</button>
                </>
              )}
            </div>
            {zSheets.length > 0 && (
              <table className="tbl" style={{ marginTop: 8 }}>
                <thead>
                  <tr><th>Feuille</th><th>Passe</th><th>Origine</th><th>Compteur</th>
                    <th className="num">Lignes</th><th className="num">Anomalies</th><th>Statut</th><th></th></tr>
                </thead>
                <tbody>
                  {zSheets.map((s) => (
                    <tr key={s.id}>
                      <td>#{s.id}</td>
                      <td>{s.pass_no === 3 ? "Arbitrage" : `Passe ${s.pass_no}`}</td>
                      <td><span className="badge">{s.source_kind.replaceAll("_", " ")}</span></td>
                      <td>{s.counter_name ?? "—"}</td>
                      <td className="num">{fmt.int(s.lines)}</td>
                      <td className={`num ${s.anomalies ? "neg" : ""}`}>{fmt.int(s.anomalies)}</td>
                      <td><StatusBadge status={s.status} /></td>
                      <td className="row" style={{ justifyContent: "flex-end" }}>
                        <button className="sm" onClick={() => setOpenSheet(s)}>Ouvrir</button>
                        {canEdit && s.status === "BROUILLON" && (
                          <button className="sm" disabled={busy}
                            onClick={async () => {
                              setBusy(true);
                              try { await api.patch(`/api/campaigns/${id}/sheets/${s.id}`, { status: "SOUMISE" }); reloadAll(); }
                              catch (e) { setActionError(e); } finally { setBusy(false); }
                            }}>Soumettre</button>
                        )}
                        {canEdit && (
                          <button className="sm danger" disabled={busy}
                            onClick={async () => {
                              if (!window.confirm(`Supprimer la feuille #${s.id} et ses lignes ?`)) return;
                              setBusy(true);
                              try { await api.delete(`/api/campaigns/${id}/sheets/${s.id}`); reloadAll(); }
                              catch (e) { setActionError(e); } finally { setBusy(false); }
                            }}>✕</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        );
      })}

      {openSheet && zonesById.has(openSheet.zone_id) && (
        <LineEditor campaign={campaign} sheet={openSheet} onClose={() => { setOpenSheet(null); reloadAll(); }} />
      )}
    </>
  );
}
