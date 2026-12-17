export type Status = "queued" | "processing" | "completed" | "needs_review" | "failed";

export interface LineItem { description: string | null; quantity: number | null; unit_price: number | null; amount: number | null }
export interface DocumentSummary {
  id: string; filename: string; file_type: string; size_bytes: number; status: Status; needs_review: boolean;
  error: string | null; attempts: number; page_count: number | null; ocr_pages: number | null; ocr_confidence: number | null;
  extraction_method: string | null; processing_ms: number | null; invoice_number: string | null; invoice_date: string | null;
  supplier_name: string | null; customer_name: string | null; total: number | null; currency: string | null;
  created_at: string; updated_at: string;
}
export interface Issue { code: string; severity: "error" | "warning"; field: string | null; message: string; details: Record<string, unknown> | null }
export interface Extraction {
  id: number; version: number; source: string; model: string | null; is_current: boolean; corrected_by: string | null;
  data: InvoiceData; confidence: Record<string, number>; changes: Record<string, { old: unknown; new: unknown }> | null; created_at: string;
}
export interface InvoiceData {
  invoice_number: string | null; invoice_date: string | null; supplier_name: string | null; customer_name: string | null;
  subtotal: number | null; tax: number | null; total: number | null; currency: string | null; line_items: LineItem[];
}
export interface DocumentDetail extends DocumentSummary { extraction: Extraction | null; issues: Issue[] }
export interface PageText { page_no: number; label: string | null; method: string; ocr_confidence: number | null; text: string }
export interface HistoryEvent { event: string; detail: Record<string, unknown> | null; duration_ms: number | null; created_at: string }
export interface SearchHit { document: DocumentSummary; score: number; snippet: string }
export interface Stats { documents: number; by_status: Record<string, number>; needs_review: number; avg_processing_ms: number | null; queue: Record<string, unknown> }

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { cache: "no-store", ...init });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = (body as { detail?: unknown }).detail;
    throw new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map((x: any) => x.reason ?? x.msg ?? JSON.stringify(x)).join("; ") : `HTTP ${res.status}`);
  }
  return body as T;
}

export const api = {
  list: (q: URLSearchParams) => req<{ total: number; items: DocumentSummary[] }>(`/documents?${q}`),
  get: (id: string) => req<DocumentDetail>(`/documents/${id}`),
  pages: (id: string) => req<PageText[]>(`/documents/${id}/pages?limit=500`),
  history: (id: string) => req<{ events: HistoryEvent[]; extractions: Extraction[] }>(`/documents/${id}/history`),
  stats: () => req<Stats>(`/stats`),
  upload: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return req<{ accepted: { id: string; filename: string }[]; rejected: { filename: string; reason: string }[] }>(`/documents`, { method: "POST", body: fd });
  },
  correct: (id: string, changes: Partial<InvoiceData> & { corrected_by?: string }) =>
    req<DocumentDetail>(`/documents/${id}/extraction`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes) }),
  reprocess: (id: string, extractor?: string) => req(`/documents/${id}/reprocess${extractor ? `?extractor=${extractor}` : ""}`, { method: "POST" }),
  reprocessFailed: () => req<{ requeued: string[] }>(`/jobs/reprocess-failed`, { method: "POST" }),
  search: (q: URLSearchParams) => req<{ count: number; results: SearchHit[] }>(`/search?${q}`),
};

export const fileUrl = (id: string) => `/api/documents/${id}/file`;

export function money(v: number | null | undefined, cur?: string | null) {
  if (v === null || v === undefined) return "—";
  return `${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${cur ? " " + cur : ""}`;
}
export const ACTIVE: Status[] = ["queued", "processing"];
