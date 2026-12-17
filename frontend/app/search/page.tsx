"use client";
import { FormEvent, useState } from "react";
import Link from "next/link";
import StatusBadge from "@/components/StatusBadge";
import { api, money, SearchHit } from "@/lib/api";

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [f, setF] = useState({ supplier: "", currency: "", status: "", date_from: "", date_to: "", min_total: "", max_total: "" });
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(e?: FormEvent) {
    e?.preventDefault();
    if (!q.trim()) return;
    setBusy(true); setErr(null);
    const p = new URLSearchParams({ q, mode, limit: "50" });
    Object.entries(f).forEach(([k, v]) => v && p.set(k, v));
    try { setHits((await api.search(p)).results); } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  return (
    <>
      <h1>Search documents</h1>
      <form className="panel" onSubmit={run}>
        <div className="row" style={{ marginBottom: 10 }}>
          <input className="grow" autoFocus placeholder='e.g. "INV-01091", "nitrile gloves", "cleaning services in March"' value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search query" />
          <select value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Search mode">
            <option value="hybrid">Hybrid</option>
            <option value="keyword">Keyword</option>
            <option value="semantic">Semantic</option>
          </select>
          <button className="primary" disabled={busy}>{busy ? "Searching…" : "Search"}</button>
        </div>
        <div className="row small">
          <input placeholder="Supplier" value={f.supplier} onChange={set("supplier")} aria-label="Supplier" />
          <input placeholder="Currency" value={f.currency} onChange={set("currency")} style={{ width: 90 }} aria-label="Currency" />
          <select value={f.status} onChange={set("status")} aria-label="Status">
            <option value="">Any status</option><option value="completed">Completed</option><option value="needs_review">Needs review</option><option value="failed">Failed</option>
          </select>
          <label className="muted">From <input type="date" value={f.date_from} onChange={set("date_from")} /></label>
          <label className="muted">To <input type="date" value={f.date_to} onChange={set("date_to")} /></label>
          <input placeholder="Min total" value={f.min_total} onChange={set("min_total")} style={{ width: 100 }} aria-label="Minimum total" />
          <input placeholder="Max total" value={f.max_total} onChange={set("max_total")} style={{ width: 100 }} aria-label="Maximum total" />
        </div>
      </form>
      {err && <p className="err">{err}</p>}
      {hits && (
        <div className="panel">
          <div className="small muted" style={{ marginBottom: 8 }}>{hits.length} result(s)</div>
          <table>
            <thead><tr><th>Document</th><th>Status</th><th>Supplier</th><th>Date</th><th className="num">Total</th><th className="num">Score</th></tr></thead>
            <tbody>
              {hits.map((h) => (
                <tr key={h.document.id}>
                  <td>
                    <Link href={`/documents/${h.document.id}`}>{h.document.invoice_number ?? h.document.filename}</Link>
                    <div className="small muted">{h.document.filename}</div>
                    {h.snippet && <div className="snippet">{h.snippet.replace(/<<|>>/g, "")}</div>}
                  </td>
                  <td><StatusBadge status={h.document.status} /></td>
                  <td>{h.document.supplier_name ?? "—"}</td>
                  <td>{h.document.invoice_date ?? "—"}</td>
                  <td className="num">{money(h.document.total, h.document.currency)}</td>
                  <td className="num small">{h.score.toFixed(3)}</td>
                </tr>
              ))}
              {!hits.length && <tr><td colSpan={6} className="muted">No matches.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
