/** Scans des feuilles de comptage papier (VRAC GENERIQUE) :
 *  upload → extraction LLM → revue humaine ligne à ligne → intégration. */
import { useEffect, useState } from "react";
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, FilePick, Loading, Modal, StatusBadge, useAsync } from "../components/ui";
import { api } from "../lib/api";
import type { Campaign, Scan, ScanLine, Zone } from "../lib/types";

function ReviewModal({
  campaign,
  scanId,
  onClose,
}: {
  campaign: Campaign;
  scanId: number;
  onClose: () => void;
}) {
  const { data: scan, error, loading } = useAsync<Scan>(
    () => api.get(`/api/campaigns/${campaign.id}/scans/${scanId}`),
    [campaign.id, scanId],
  );
  const [lines, setLines] = useState<ScanLine[]>([]);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [passNo, setPassNo] = useState(1);

  useEffect(() => {
    if (scan?.lines) setLines(scan.lines.map((l) => ({ ...l })));
  }, [scan]);

  const setLine = (i: number, patch: Partial<ScanLine>) =>
    setLines((prev) => prev.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  return (
    <Modal title={`Revue du scan — ${scan?.filename ?? ""}`} onClose={onClose} wide>
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} />}
      {actionError != null && <ErrorBox error={actionError} />}
      {scan && (
        <>
          <div className="row" style={{ marginBottom: 8 }}>
            <span className="ai-note">
              ⚠ Lignes proposées par IA ({scan.llm_model ?? "endpoint vision"}) — vérifier avant intégration.
            </span>
            <div className="spacer" />
            <label className="fld" style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
              Passe
              <select value={passNo} onChange={(e) => setPassNo(Number(e.target.value))}>
                <option value={1}>1</option><option value={2}>2</option><option value={3}>Arbitrage</option>
              </select>
            </label>
          </div>
          {scan.header && (
            <div className="muted" style={{ marginBottom: 8 }}>
              En-tête lu : compteur « {scan.header.counter_name ?? "?"} », zone « {scan.header.zone ?? "?"} »
            </div>
          )}
          <div className="tbl-wrap" style={{ maxHeight: "45vh" }}>
            <table className="tbl">
              <thead>
                <tr><th>Référence</th><th>Désignation</th><th className="num">Quantité</th>
                  <th>Unité</th><th>Source</th><th>Confiance</th><th></th></tr>
              </thead>
              <tbody>
                {lines.map((l, i) => (
                  <tr key={i} style={(l.confidence ?? 1) < 0.7 ? { background: "#fff7ed" } : undefined}>
                    <td><input className="mono" value={l.ref} style={{ width: 160 }}
                      onChange={(e) => setLine(i, { ref: e.target.value })} /></td>
                    <td><input value={l.designation ?? ""} style={{ width: 200 }}
                      onChange={(e) => setLine(i, { designation: e.target.value })} /></td>
                    <td className="num"><input value={l.qty ?? ""} style={{ width: 80, textAlign: "right" }}
                      onChange={(e) => setLine(i, { qty: e.target.value === "" ? null : Number(e.target.value.replace(",", ".")) })} /></td>
                    <td><input value={l.unit ?? ""} style={{ width: 60 }}
                      onChange={(e) => setLine(i, { unit: e.target.value })} /></td>
                    <td>
                      <select value={l.source ?? "BDL"} onChange={(e) => setLine(i, { source: e.target.value })}>
                        <option value="BDL">BDL</option>
                        <option value="MOM_WAITING">MOM Waiting</option>
                        <option value="MOM_OK">MOM OK</option>
                      </select>
                    </td>
                    <td>{l.confidence != null ? `${Math.round(l.confidence * 100)} %` : "—"}</td>
                    <td><button className="sm danger" onClick={() => setLines(lines.filter((_, j) => j !== i))}>✕</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="sm" onClick={() => setLines([...lines, { ref: "", qty: null, source: "BDL", confidence: 1 }])}>
              ＋ Ajouter une ligne oubliée
            </button>
          </div>
          <div className="actions">
            <button onClick={onClose}>Annuler</button>
            <button className="primary" disabled={busy || lines.length === 0 || scan.status !== "A_VALIDER"}
              onClick={async () => {
                setBusy(true); setActionError(null);
                try {
                  await api.post(`/api/campaigns/${campaign.id}/scans/${scanId}/integrate`, {
                    pass_no: passNo,
                    lines: lines.filter((l) => l.ref.trim() !== ""),
                  });
                  onClose();
                } catch (e) { setActionError(e); } finally { setBusy(false); }
              }}>
              Valider et intégrer en feuille de comptage
            </button>
          </div>
        </>
      )}
    </Modal>
  );
}

export default function ScansPage({ campaign }: { campaign: Campaign }) {
  const id = campaign.id;
  const { data: scans, error, loading, reload } = useAsync<Scan[]>(() => api.get(`/api/campaigns/${id}/scans`), [id]);
  const { data: zones } = useAsync<Zone[]>(() => api.get(`/api/campaigns/${id}/zones?count_type=VRAC_GENERIQUE`), [id]);
  const [zoneId, setZoneId] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [reviewing, setReviewing] = useState<number | null>(null);

  return (
    <>
      <CampaignHeader campaign={campaign} />
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="row">
          <b>Charger un scan de feuille papier</b>
          <select value={zoneId} onChange={(e) => setZoneId(e.target.value)}>
            <option value="">— Zone VRAC GENERIQUE —</option>
            {(zones ?? []).map((z) => (
              <option key={z.id} value={z.id}>{z.code}</option>
            ))}
          </select>
          <FilePick label="⬆ PDF / photo de la feuille" accept=".pdf,.jpg,.jpeg,.png" busy={busy}
            onPick={async (f) => {
              setBusy(true); setActionError(null);
              try {
                await api.upload(`/api/campaigns/${id}/scans`, f, zoneId ? { zone_id: zoneId } : {});
                reload();
              } catch (e) { setActionError(e); } finally { setBusy(false); }
            }} />
          <span className="muted">
            L'endpoint vision lit l'en-tête, les sections (BDL / MOM Waiting / MOM OK) et les
            comptages manuscrits ; chaque ligne est ensuite validée par un humain.
          </span>
        </div>
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {scans && scans.length === 0 && (
        <div className="card"><Empty icon="📄" title="Aucun scan chargé pour cette campagne." /></div>
      )}
      {scans && scans.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr><th>Fichier</th><th>Zone</th><th>Statut</th><th className="num">Lignes extraites</th>
                <th>Chargé par</th><th></th></tr>
            </thead>
            <tbody>
              {scans.map((s) => (
                <tr key={s.id}>
                  <td>{s.filename} {s.pages ? <span className="muted">({s.pages} p.)</span> : null}</td>
                  <td>{s.zone ?? <span className="badge orange">zone à associer</span>}</td>
                  <td>
                    <StatusBadge status={s.status} />
                    {s.error && <div className="muted" title={s.error}>{s.error.slice(0, 80)}…</div>}
                  </td>
                  <td className="num">{s.extracted_lines ?? "—"}</td>
                  <td>{s.uploaded_by}</td>
                  <td className="row" style={{ justifyContent: "flex-end" }}>
                    {!s.zone && (
                      <select defaultValue="" onChange={async (e) => {
                        if (!e.target.value) return;
                        try { await api.patch(`/api/campaigns/${id}/scans/${s.id}`, { zone_id: Number(e.target.value) }); reload(); }
                        catch (err) { setActionError(err); }
                      }}>
                        <option value="">Associer une zone…</option>
                        {(zones ?? []).map((z) => <option key={z.id} value={z.id}>{z.code}</option>)}
                      </select>
                    )}
                    {(s.status === "CHARGE" || s.status === "ERREUR") && (
                      <button className="sm" disabled={busy}
                        onClick={async () => {
                          setBusy(true); setActionError(null);
                          try { await api.post(`/api/campaigns/${id}/scans/${s.id}/extract`); reload(); }
                          catch (e) { setActionError(e); } finally { setBusy(false); }
                        }}>Relancer l'extraction</button>
                    )}
                    {s.status === "A_VALIDER" && (
                      <button className="sm primary" onClick={() => setReviewing(s.id)}>Réviser & intégrer</button>
                    )}
                    {s.status !== "INTEGRE" && (
                      <button className="sm danger" disabled={busy}
                        onClick={async () => {
                          if (!window.confirm("Supprimer ce scan ?")) return;
                          setBusy(true);
                          try { await api.delete(`/api/campaigns/${id}/scans/${s.id}`); reload(); }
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
      {reviewing !== null && (
        <ReviewModal campaign={campaign} scanId={reviewing} onClose={() => { setReviewing(null); reload(); }} />
      )}
    </>
  );
}
