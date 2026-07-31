/** Administration : utilisateurs & rôles, causes assignables. */
import { useState } from "react";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api } from "../lib/api";
import type { Cause, WhoAmI } from "../lib/types";

interface User {
  email: string;
  display_name: string | null;
  role: string;
  active: boolean;
}

const ROLES = ["ADMIN", "GESTIONNAIRE", "COMPTEUR", "FINANCE", "LECTURE"];

export default function AdminPage() {
  const { data: me } = useAsync<WhoAmI>(() => api.get("/api/whoami"), []);
  const { data: users, error, loading, reload } = useAsync<User[]>(() => api.get("/api/users"), []);
  const { data: causes, reload: reloadCauses } = useAsync<Cause[]>(() => api.get("/api/causes"), []);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [newUser, setNewUser] = useState({ email: "", role: "COMPTEUR" });

  const isAdmin = me?.role === "ADMIN";

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Administration</h1>
          <div className="sub">
            Rôles applicatifs (en plus des permissions plateforme Databricks Apps) et taxonomie des causes.
          </div>
        </div>
      </div>
      {actionError != null && <ErrorBox error={actionError} />}
      {!isAdmin && me && (
        <div className="warn-box">Rôle {me.role} : consultation seule (administration réservée au rôle ADMIN).</div>
      )}
      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <div className="card">
          <h2>Utilisateurs & rôles</h2>
          {isAdmin && (
            <div className="row" style={{ marginBottom: 10 }}>
              <input placeholder="email@entreprise.fr" value={newUser.email} style={{ width: 220 }}
                onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
              <select value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}>
                {ROLES.map((r) => <option key={r}>{r}</option>)}
              </select>
              <button className="primary" disabled={busy || !newUser.email.includes("@")}
                onClick={async () => {
                  setBusy(true); setActionError(null);
                  try { await api.post("/api/users", newUser); setNewUser({ email: "", role: "COMPTEUR" }); reload(); }
                  catch (e) { setActionError(e); } finally { setBusy(false); }
                }}>Ajouter / modifier</button>
            </div>
          )}
          {loading && <Loading />}
          {error != null && <ErrorBox error={error} onRetry={reload} />}
          {users && users.length === 0 && <Empty title="Aucun utilisateur." />}
          {users && users.length > 0 && (
            <table className="tbl">
              <thead><tr><th>Email</th><th>Rôle</th><th>Actif</th><th></th></tr></thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.email}>
                    <td>{u.email}</td>
                    <td>
                      {isAdmin ? (
                        <select value={u.role} disabled={busy}
                          onChange={async (e) => {
                            setBusy(true); setActionError(null);
                            try { await api.post("/api/users", { email: u.email, role: e.target.value }); reload(); }
                            catch (err) { setActionError(err); } finally { setBusy(false); }
                          }}>
                          {ROLES.map((r) => <option key={r}>{r}</option>)}
                        </select>
                      ) : (
                        <span className="badge blue">{u.role}</span>
                      )}
                    </td>
                    <td>{u.active ? "Oui" : "Non"}</td>
                    <td>
                      {isAdmin && u.active && u.email !== me?.email && (
                        <button className="sm danger" disabled={busy}
                          onClick={async () => {
                            setBusy(true);
                            try { await api.delete(`/api/users/${encodeURIComponent(u.email)}`); reload(); }
                            catch (e) { setActionError(e); } finally { setBusy(false); }
                          }}>Désactiver</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="muted" style={{ marginTop: 8 }}>
            Rôles : ADMIN (tout), GESTIONNAIRE (campagnes, référentiels, journal), COMPTEUR
            (saisie + scans), FINANCE (approbation journal, causes), LECTURE.
          </div>
        </div>

        <div className="card">
          <h2>Causes assignables ({causes?.length ?? 0})</h2>
          <table className="tbl">
            <thead><tr><th>Code</th><th>Libellé</th><th>Catégorie</th></tr></thead>
            <tbody>
              {(causes ?? []).map((c) => (
                <tr key={c.code}>
                  <td className="mono">{c.code}</td>
                  <td>{c.label}</td>
                  <td className="muted">{c.category ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {isAdmin && (
            <button className="sm" style={{ marginTop: 8 }} disabled={busy}
              onClick={async () => {
                const code = window.prompt("Code de la cause (ex : 15-NOUVELLE_CAUSE)");
                if (!code) return;
                const label = window.prompt("Libellé") ?? code;
                setBusy(true); setActionError(null);
                try { await api.post("/api/causes", { code, label }); reloadCauses(); }
                catch (e) { setActionError(e); } finally { setBusy(false); }
              }}>＋ Ajouter une cause</button>
          )}
        </div>
      </div>
    </>
  );
}
