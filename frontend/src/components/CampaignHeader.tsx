/** En-tête commun des pages campagne : identité, statut, navigation par onglets. */
import { NavLink } from "react-router-dom";
import { fmt } from "../lib/api";
import type { Campaign } from "../lib/types";
import { StatusBadge } from "./ui";

const TABS: [string, string][] = [
  ["", "Tableau de bord"],
  ["comptages", "Comptages"],
  ["scans", "Scans VRAC"],
  ["controles", "Contrôles"],
  ["recomptages", "Recomptages"],
  ["journal", "Journal"],
  ["ecarts", "Écarts"],
  ["analyses", "Analyses"],
  ["referentiels", "Référentiels"],
  ["ia", "Synthèses IA"],
  ["audit", "Audit"],
];

export default function CampaignHeader({ campaign }: { campaign: Campaign }) {
  return (
    <>
      <div className="page-head">
        <div>
          <h1>
            {campaign.code} — {campaign.label}
          </h1>
          <div className="sub">
            Cut-off : {fmt.date(campaign.cutoff_date)} · Site {campaign.site} · Seuil écart{" "}
            {fmt.eur(campaign.seuil_valeur_abs)} / {fmt.pct(campaign.seuil_pct)}
            {campaign.erp_journal_number && <> · Journal D365 : {campaign.erp_journal_number}</>}
          </div>
        </div>
        <StatusBadge status={campaign.status} />
      </div>
      <nav className="tabs">
        {TABS.map(([path, label]) => (
          <NavLink key={path} to={`/c/${campaign.id}/${path}`} end={path === ""}
            className={({ isActive }) => (isActive ? "active" : "")}>
            {label}
          </NavLink>
        ))}
      </nav>
    </>
  );
}
