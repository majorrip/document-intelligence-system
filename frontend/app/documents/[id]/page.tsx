"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import StatusBadge from "@/components/StatusBadge";
import { ACTIVE, api, DocumentDetail, Extraction, fileUrl, HistoryEvent, InvoiceData, LineItem, money, PageText } from "@/lib/api";

const FIELDS: { key: keyof InvoiceData; label: string; type: "text" | "number" | "date" }[] = [
  { key: "invoice_number", label: "Invoice number", type: "text" },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "supplier_name", label: "Supplier", type: "text" },
  { key: "customer_name", label: "Customer", type: "text" },
  { key: "subtotal", label: "Subtotal", type: "number" },
  { key: "tax", label: "Tax", type: "number" },
  { key: "total", label: "Total", type: "number" },
  { key: "currency", label: "Currency", type: "text" },
];
const LOW = 0.6;

type Form = Record<string, string>;
const toForm = (d: InvoiceData): Form => Object.fromEntries(FIELDS.map((f) => [f.key, d[f.key] == null ? "" : String(d[f.key])]));
const num = (s: string) => (s.trim() === "" ? null : Number(s.replace(/,/g, "")));

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [pages, setPages] = useState<PageText[]>([]);
  const [hist, setHist] = useState<{ events: HistoryEvent[]; extractions: Extraction[] } | null>(null);
  const [form, setForm] = useState<Form>({});
  const [items, setItems] = useState<LineItem[]>([]);
  const [tab, setTab] = useState<"text" | "history" | "json">("text");
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    const d = await api.get(id);
    setDoc(d);
    if (d.extraction) { setForm(toForm(d.extraction.data)); setItems(d.extraction.data.line_items.map((x) => ({ ...x }))); }
    if (!ACTIVE.includes(d.status)) {
      const [p, h] = await Promise.all([api.pages(id), api.history(id)]);
      setPages(p); setHist(h);
    }
  }, [id]);
  useEffect(() => { load().catch((e) => setMsg(e.message)); }, [load]);
  useEffect(() => {
    if (!doc || !ACTIVE.includes(doc.status)) return;
    const t = setInterval(() => load().catch(() => {}), 1500);
    return () => clearInterval(t);
  }, [doc, load]);

  const orig = doc?.extraction?.data;
  const changes = useMemo(() => {
    if (!orig) return {};
    const out: Record<string, unknown> = {};
    for (const f of FIELDS) {
      const before = orig[f.key] == null ? "" : String(orig[f.key]);
      if ((form[f.key] ?? "") !== before) out[f.key] = f.type === "number" ? num(form[f.key]) : form[f.key].trim() || null;
    }
    if (JSON.stringify(items) !== JSON.stringify(orig.line_items)) out.line_items = items;
    return out;
  }, [form, items, orig]);
  const dirty = Object.keys(changes).length > 0;
  const issuesFor = (field: string) => doc?.issues.filter((i) => i.field === field || i.field?.startsWith(field + "[")) ?? [];
  const lineSum = items.reduce((s, i) => s + (i.amount ?? 0), 0);

  async function save() {
    setSaving(true); setMsg(null);
    try {
      const d = await api.correct(id, { ...changes, corrected_by: "reviewer" } as Partial<InvoiceData>);
      setDoc(d);
      if (d.extraction) { setForm(toForm(d.extraction.data)); setItems(d.extraction.data.line_items); }
      setHist(await api.history(id));
      setMsg(`Saved as version ${d.extraction?.version}. ${d.issues.filter((i) => i.severity === "error").length} error(s) remaining.`);
    } catch (e) { setMsg((e as Error).message); } finally { setSaving(false); }
  }
  async function reprocess(extractor?: string) {
    await api.reprocess(id, extractor);
    setMsg("Re-queued for processing.");
    load();
  }
  const setItem = (i: number, k: keyof LineItem, v: string) =>
    setItems(items.map((it, j) => (j === i ? { ...it, [k]: k === "description" ? v || null : num(v) } : it)));

  if (!doc) return <p className="muted">{msg ?? "Loading…"}</p>;
  const conf = doc.extraction?.confidence ?? {};
  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <Link href="/">← Documents</Link>
        <h1 style={{ margin: 0 }} className="grow">{doc.filename}</h1>
        <StatusBadge status={doc.status} />
        <a className="btn" href={fileUrl(doc.id)} target="_blank" rel="noopener noreferrer">Original file</a>
        <button onClick={() => reprocess()} disabled={ACTIVE.includes(doc.status)}>Reprocess</button>
      </div>
      <p className="small muted" style={{ marginTop: -8 }}>
        {doc.file_type.toUpperCase()} · {(doc.size_bytes / 1024).toFixed(0)} KB · {doc.page_count ?? "?"} page(s)
        {doc.ocr_pages ? ` · OCR on ${doc.ocr_pages} page(s), confidence ${doc.ocr_confidence}%` : ""}
        {doc.extraction ? ` · extracted by ${doc.extraction.source}${doc.extraction.model ? ` (${doc.extraction.model})` : ""}, version ${doc.extraction.version}` : ""}
        {doc.processing_ms != null ? ` · ${(doc.processing_ms / 1000).toFixed(2)}s` : ""} · attempts {doc.attempts}
      </p>
      {doc.error && <div className="panel err">Processing failed: {doc.error}</div>}
      {ACTIVE.includes(doc.status) && <div className="panel muted">Processing… this page updates automatically.</div>}
      {msg && <div className="panel small">{msg}</div>}

      <div className="grid2">
        <div>
          <div className="panel">
            <h2>Validation</h2>
            {doc.issues.length === 0 && doc.extraction && <p className="small" style={{ color: "var(--ok)" }}>All checks passed.</p>}
            {doc.issues.map((i, k) => (
              <div className="issue" key={k}>
                <span className={`badge b-${i.severity}`}>{i.severity}</span>
                <div><div>{i.message}</div><div className="small muted">{i.code}{i.field ? ` · ${i.field}` : ""}</div></div>
              </div>
            ))}
          </div>
          {doc.extraction && (
            <div className="panel">
              <div className="row" style={{ marginBottom: 12 }}>
                <h2 style={{ margin: 0 }} className="grow">Extracted data</h2>
                {dirty && <button onClick={() => { setForm(toForm(orig!)); setItems(orig!.line_items); }}>Discard</button>}
                <button className="primary" disabled={!dirty || saving} onClick={save}>{saving ? "Saving…" : "Save corrections"}</button>
              </div>
              <div className="fields">
                {FIELDS.map((f) => {
                  const c = conf[f.key] ?? 0; const flagged = issuesFor(f.key).some((i) => i.severity === "error");
                  return [
                    <label key={f.key + "l"} htmlFor={f.key}>{f.label}</label>,
                    <input key={f.key + "i"} id={f.key} type={f.type === "date" ? "date" : "text"} inputMode={f.type === "number" ? "decimal" : undefined}
                      className={`${f.key in changes ? "changed" : ""} ${flagged ? "flagged" : ""}`}
                      value={form[f.key] ?? ""} placeholder="not found" onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />,
                    <span key={f.key + "c"} className={`conf ${c < LOW ? "low" : ""}`} title="extraction confidence">{form[f.key] ? `${Math.round(c * 100)}%` : ""}</span>,
                  ];
                })}
              </div>
              <h2 style={{ marginTop: 20 }}>Line items</h2>
              <table className="items">
                <thead><tr><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th><th /></tr></thead>
                <tbody>
                  {items.map((it, i) => (
                    <tr key={i}>
                      <td><input value={it.description ?? ""} onChange={(e) => setItem(i, "description", e.target.value)} /></td>
                      <td style={{ width: 70 }}><input value={it.quantity ?? ""} onChange={(e) => setItem(i, "quantity", e.target.value)} /></td>
                      <td style={{ width: 110 }}><input value={it.unit_price ?? ""} onChange={(e) => setItem(i, "unit_price", e.target.value)} /></td>
                      <td style={{ width: 110 }}><input className={issuesFor(`line_items[${i}]`).length ? "flagged" : ""} value={it.amount ?? ""} onChange={(e) => setItem(i, "amount", e.target.value)} /></td>
                      <td style={{ width: 30 }}><button aria-label="Remove line" onClick={() => setItems(items.filter((_, j) => j !== i))}>×</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="row" style={{ marginTop: 8 }}>
                <button onClick={() => setItems([...items, { description: "", quantity: null, unit_price: null, amount: null }])}>Add line</button>
                <span className="grow" />
                <span className="small muted">Lines add up to {money(lineSum, form.currency)}</span>
              </div>
            </div>
          )}
        </div>

        <div className="panel">
          <div className="tabs">
            <button className={tab === "text" ? "on" : ""} onClick={() => setTab("text")}>Extracted text</button>
            <button className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>History</button>
            <button className={tab === "json" ? "on" : ""} onClick={() => setTab("json")}>JSON</button>
          </div>
          {tab === "text" && (pages.length ? pages.map((p) => (
            <div key={p.page_no} style={{ marginBottom: 12 }}>
              <div className="small muted" style={{ marginBottom: 4 }}>
                {p.label ? `Sheet "${p.label}"` : `Page ${p.page_no}`} · {p.method === "ocr" ? `OCR, confidence ${p.ocr_confidence}%` : p.method === "table" ? "spreadsheet" : "text layer"}
              </div>
              <pre className="text">{p.text || "(no text)"}</pre>
            </div>
          )) : <p className="muted">No text extracted.</p>)}
          {tab === "history" && hist && (
            <>
              <ul className="timeline small">
                {hist.events.map((e, i) => (
                  <li key={i}><b>{e.event}</b> <span className="muted">{new Date(e.created_at).toLocaleString()}{e.duration_ms != null ? ` · ${e.duration_ms} ms` : ""}</span>
                    {e.detail && Object.keys(e.detail).length > 0 && <div className="muted">{JSON.stringify(e.detail)}</div>}</li>
                ))}
              </ul>
              <h2>Extraction versions</h2>
              <ul className="small">
                {hist.extractions.map((x) => (
                  <li key={x.id}>v{x.version} · {x.source}{x.corrected_by ? ` by ${x.corrected_by}` : ""} · {new Date(x.created_at).toLocaleString()}
                    {x.changes && <div className="muted">{Object.entries(x.changes).map(([k, v]) => `${k}: ${JSON.stringify(v.old)} → ${JSON.stringify(v.new)}`).join("; ")}</div>}</li>
                ))}
              </ul>
            </>
          )}
          {tab === "json" && <pre className="text">{JSON.stringify(doc.extraction?.data ?? null, null, 2)}</pre>}
        </div>
      </div>
    </>
  );
}
