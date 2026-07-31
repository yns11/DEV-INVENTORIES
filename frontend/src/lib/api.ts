/** Client API minimal avec gestion d'erreurs uniforme. */

export class ApiError extends Error {
  status: number;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (res.ok) {
    const ct = res.headers.get("content-type") ?? "";
    if (ct.includes("application/json")) return (await res.json()) as T;
    return (await res.text()) as unknown as T;
  }
  let detail = `Erreur ${res.status}`;
  try {
    const body = await res.json();
    if (typeof body.detail === "string") detail = body.detail;
    else if (body.detail) detail = JSON.stringify(body.detail);
  } catch {
    /* réponse non JSON */
  }
  throw new ApiError(res.status, detail);
}

export const api = {
  get: <T>(url: string) => fetch(url).then((r) => handle<T>(r)),
  post: <T>(url: string, body?: unknown) =>
    fetch(url, {
      method: "POST",
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    }).then((r) => handle<T>(r)),
  patch: <T>(url: string, body: unknown) =>
    fetch(url, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then((r) => handle<T>(r)),
  delete: <T>(url: string) => fetch(url, { method: "DELETE" }).then((r) => handle<T>(r)),
  upload: <T>(url: string, file: File, extra?: Record<string, string>) => {
    const fd = new FormData();
    fd.append("file", file);
    for (const [k, v] of Object.entries(extra ?? {})) fd.append(k, v);
    return fetch(url, { method: "POST", body: fd }).then((r) => handle<T>(r));
  },
};

/** Formatage fr-FR. */
export const fmt = {
  int: (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 }).format(v),
  qty: (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 }).format(v),
  eur: (v: number | null | undefined) =>
    v === null || v === undefined
      ? "—"
      : new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(v),
  eurSigned: (v: number | null | undefined) =>
    v === null || v === undefined
      ? "—"
      : new Intl.NumberFormat("fr-FR", {
          style: "currency",
          currency: "EUR",
          maximumFractionDigits: 0,
          signDisplay: "exceptZero",
        }).format(v),
  pct: (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : `${new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 }).format(v)} %`,
  date: (iso: string | null | undefined) =>
    iso ? new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium" }).format(new Date(iso)) : "—",
  dateTime: (iso: string | null | undefined) =>
    iso
      ? new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" }).format(new Date(iso))
      : "—",
};

export function signClass(v: number | null | undefined): string {
  if (v === null || v === undefined || v === 0) return "";
  return v < 0 ? "neg" : "pos";
}
