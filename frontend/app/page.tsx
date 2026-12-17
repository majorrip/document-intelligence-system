"use client";
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Uploader from "@/components/Uploader";
import StatusBadge from "@/components/StatusBadge";
import { ACTIVE, api, DocumentSummary, money, Stats } from "@/lib/api";

export default function Home() {
  const router = useRouter();
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<Stats | null>(null);
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const LIMIT = 25;

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams({ limit: String(LIMIT), offset: String(page * LIMIT) });
      if (status === "review") q.set("needs_review", "true");
      else if (status) q.set("status", status);
      const [list, s] = await Promise.all([api.list(q), api.stats()]);
      setDocs(list.items); setTotal(list.total); setStats(s); setError(null);
    } catch (e) { setError((e as Error).message); }
  }, [status, page]);

  useEffect(() => { load(); }, [load]);
  // Poll while anything is still in the queue.
  const active = docs.some((d) => ACTIVE.includes(d.status)) || ((stats?.by_status.queued ?? 0) + (stats?.by_status.processing ?? 0)) > 0;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [active, load]);

  const n = (k: string) => stats?.by_status[k] ?? 0;
  return (
    <>
      <h1>Documents</h1>
      <div className="stats">
        <div className="stat"><div className="n">{stats?.documents ?? "–"}</div><div className="l">Total documents</div></div>
        <div className="stat"><div className="n">{n("queued") + n("processing")}</div><div className="l">In progress</div></div>
        <div className="stat"><div className="n">{n("completed")}</div><div className="l">Completed</div></div>
        <div className="stat"><div className="n">{stats?.needs_review ?? "–"}</div><div className="l">Need review</div></div>
        <div className="stat"><div className="n">{n("failed")}</div><div className="l">Failed</div></div>
        <div className="stat"><div className="n">{stats?.avg_processing_ms ? `${(stats.avg_processing_ms / 1000).toFixed(2)}s` : "–"}</div><div className="l">Avg. processing time</div></div>
      </div>
      <Uploader onUploaded={load} />
      <div className="panel">
        <div className="row" style={{ marginBottom: 12 }}>
          <select value={status} onChange={(e) => { setPage(0); setStatus(e.target.value); }} aria-label="Filter by status">
            <option value="">All statuses</option>
            <option value="review">Needs review</option>
            <option value="queued">Queued</option>
            <option value="processing">Processing</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
          </select>
          <span className="muted small">{total} document(s){active ? " · refreshing…" : ""}</span>
          <span className="grow" />
          {n("failed") > 0 && <button onClick={async () => { await api.reprocessFailed(); load(); }}>Retry all failed ({n("failed")})</button>}
        </div>
        {error && <p className="err">{error}</p>}
        <table>
          <thead>
            <tr><th>File</th><th>Status</th><th>Invoice #</th><th>Supplier</th><th>Date</th><th className="num">Total</th><th>Type</th><th className="num">Time</th></tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id} className="clickable" onClick={() => router.push(`/documents/${d.id}`)}>
                <td>{d.filename}{d.error && <div className="small err">{d.error}</div>}</td>
                <td><StatusBadge status={d.status} /></td>
                <td>{d.invoice_number ?? <span className="muted">—</span>}</td>
                <td>{d.supplier_name ?? <span className="muted">—</span>}</td>
                <td>{d.invoice_date ?? "—"}</td>
                <td className="num">{money(d.total, d.currency)}</td>
                <td className="small muted">{d.file_type}{d.ocr_pages ? ` · OCR ${d.ocr_pages}p` : ""}</td>
                <td className="num small">{d.processing_ms != null ? `${(d.processing_ms / 1000).toFixed(2)}s` : ""}</td>
              </tr>
            ))}
            {!docs.length && <tr><td colSpan={8} className="muted">No documents yet. Upload some above.</td></tr>}
          </tbody>
        </table>
        {total > LIMIT && (
          <div className="row" style={{ marginTop: 12 }}>
            <button disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <span className="small muted">Page {page + 1} of {Math.ceil(total / LIMIT)}</span>
            <button disabled={(page + 1) * LIMIT >= total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
      </div>
    </>
  );
}
