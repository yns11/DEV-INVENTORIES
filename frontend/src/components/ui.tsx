/** Composants UI réutilisables : états requis (chargement / vide / erreur),
 *  KPI avec provenance, badge, modale, upload. */
import { useEffect, useRef, useState, type ReactNode } from "react";

export function Loading({ label = "Chargement…" }: { label?: string }) {
  return <div className="loading">⏳ {label}</div>;
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div className="error-box">
      {msg}
      {onRetry && (
        <div style={{ marginTop: 6 }}>
          <button className="sm" onClick={onRetry}>Réessayer</button>
        </div>
      )}
    </div>
  );
}

export function Empty({ icon = "📭", title, action }: { icon?: string; title: string; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="icon">{icon}</div>
      <div>{title}</div>
      {action && <div style={{ marginTop: 10 }}>{action}</div>}
    </div>
  );
}

export function Kpi({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "neg" | "pos" | "warn";
}) {
  return (
    <div className="kpi">
      <div className="label">{label}</div>
      <div className={`value ${tone ?? ""}`}>{value}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

const STATUS_TONES: Record<string, string> = {
  BROUILLON: "",
  PREPAREE: "blue",
  GELEE: "violet",
  COMPTAGE_OUVERT: "orange",
  RECOMPTAGE: "orange",
  RECONCILIATION: "blue",
  APPROBATION_FINANCE: "blue",
  POSTEE_D365: "green",
  CLOTUREE: "green",
  // feuilles / scans / lots
  SOUMISE: "blue",
  VALIDEE: "green",
  REJETEE: "red",
  OK: "green",
  ANOMALIE: "red",
  EXCLUE: "",
  CHARGE: "",
  EXTRACTION_EN_COURS: "orange",
  A_VALIDER: "orange",
  INTEGRE: "green",
  ERREUR: "red",
  PROPOSE: "orange",
  EN_COURS: "blue",
  FAIT: "green",
  IGNORE: "",
  APPROUVE: "blue",
  EXPORTE: "violet",
  POSTE: "green",
  A_COMPTER: "",
  COMPTEE: "green",
  EN_RECOMPTAGE: "orange",
};

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge ${STATUS_TONES[status] ?? ""}`}>{status.replaceAll("_", " ")}</span>;
}

export function Modal({
  title,
  onClose,
  children,
  wide,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`}>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  );
}

export function FilePick({
  label,
  accept,
  onPick,
  busy,
}: {
  label: string;
  accept?: string;
  onPick: (f: File) => void;
  busy?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={ref}
        type="file"
        accept={accept}
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onPick(f);
          e.target.value = "";
        }}
      />
      <button disabled={busy} onClick={() => ref.current?.click()}>
        {busy ? "Import en cours…" : label}
      </button>
    </>
  );
}

/** Petit hook de chargement de données avec états. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): {
  data: T | null;
  error: unknown;
  loading: boolean;
  reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    fn().then(
      (d) => {
        if (alive) {
          setData(d);
          setLoading(false);
        }
      },
      (e) => {
        if (alive) {
          setError(e);
          setLoading(false);
        }
      },
    );
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}
