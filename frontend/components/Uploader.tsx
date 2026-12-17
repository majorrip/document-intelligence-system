"use client";
import { useRef, useState } from "react";
import { api } from "@/lib/api";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";

export default function Uploader({ onUploaded }: { onUploaded: () => void }) {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function send(list: FileList | null) {
    if (!list || !list.length) return;
    setBusy(true); setMsg(null);
    try {
      const files = Array.from(list);
      // batches of 20 keep each request small and let progress show early
      let ok = 0; const rejected: string[] = [];
      for (let i = 0; i < files.length; i += 20) {
        const r = await api.upload(files.slice(i, i + 20)).catch((e: Error) => ({ accepted: [], rejected: [{ filename: "batch", reason: e.message }] }));
        ok += r.accepted.length;
        rejected.push(...r.rejected.map((x) => `${x.filename}: ${x.reason}`));
        onUploaded();
      }
      setMsg(`${ok} file(s) queued for processing.` + (rejected.length ? ` Rejected: ${rejected.join("; ")}` : ""));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  return (
    <div className="panel">
      <div
        className={`drop ${over ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); send(e.dataTransfer.files); }}
      >
        <div style={{ marginBottom: 10 }}>Drop invoices, receipts, scans or spreadsheets here</div>
        <button className="primary" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Uploading…" : "Choose files"}</button>
        <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => send(e.target.files)} />
        <div className="small" style={{ marginTop: 8 }}>PDF, JPG, PNG, TIFF, XLSX, XLS, CSV · up to 50 MB each</div>
      </div>
      {msg && <div className="small" style={{ marginTop: 10 }}>{msg}</div>}
    </div>
  );
}
