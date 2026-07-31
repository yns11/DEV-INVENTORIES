/** Piste d'audit : chaque action significative de la campagne, horodatée et signée. */
import CampaignHeader from "../components/CampaignHeader";
import { Empty, ErrorBox, Loading, useAsync } from "../components/ui";
import { api, fmt } from "../lib/api";
import type { AuditEvent, Campaign } from "../lib/types";

export default function AuditPage({ campaign }: { campaign: Campaign }) {
  const { data: events, error, loading, reload } = useAsync<AuditEvent[]>(
    () => api.get(`/api/campaigns/${campaign.id}/audit?limit=500`),
    [campaign.id],
  );
  return (
    <>
      <CampaignHeader campaign={campaign} />
      {loading && <Loading />}
      {error != null && <ErrorBox error={error} onRetry={reload} />}
      {events && events.length === 0 && <div className="card"><Empty title="Aucun événement." /></div>}
      {events && events.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr><th>Horodatage</th><th>Acteur</th><th>Objet</th><th>Action</th><th>Détails</th></tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id}>
                  <td>{fmt.dateTime(e.at)}</td>
                  <td>{e.actor}</td>
                  <td>{e.entity}{e.entity_id ? ` #${e.entity_id}` : ""}</td>
                  <td><span className="badge blue">{e.action}</span></td>
                  <td className="muted mono" style={{ maxWidth: 420, overflow: "hidden", textOverflow: "ellipsis" }}>
                    {e.details ? JSON.stringify(e.details) : "—"}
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
