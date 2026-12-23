import { useRef, useState, type DragEvent } from "react";
import type { User } from "./App";
import { api, type Doc } from "./api";
import { Badge, Link, Notice, useData } from "./ui";

interface UploadResult { filename: string; accepted: boolean; message?: string; document_id?: string }
export const WORKING = ["queued", "reading", "extracting"];

export default function Documents({ user }: { user: User }) {
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const { data, error, reload } = useData(
    () => api<{ total: number; items: Doc[] }>(`/documents?limit=25&offset=${page * 25}&q=${encodeURIComponent(q)}`), [q, page],
    (d) => (d?.items.some((x) => WORKING.includes(x.status)) ? 1200 : 10000));
  const [results, setResults] = useState<UploadResult[]>([]);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function send(files: FileList | null) {
    if (!files?.length) return;
    const form = new FormData();
    for (const f of files) form.append("files", f);
    setBusy(true); setProblem(null); setResults([]);
    try {
      setResults((await api<{ files: UploadResult[] }>("/documents", "POST", form)).files);
      setPage(0);
      reload();
    } catch (e) { setProblem((e as Error).message); }
    setBusy(false);
    if (input.current) input.current.value = "";
  }
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); send(e.dataTransfer.files); };
  const refused = results.filter((r) => !r.accepted);

  return (
    <>
      {user.role !== "viewer" && (
        <section className={`drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={() => setOver(false)} onDrop={drop}>
          <input ref={input} id="files" type="file" multiple accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv"
            onChange={(e) => send(e.target.files)} disabled={busy} />
          <label htmlFor="files" className="button">{busy ? "Uploading…" : "Choose files"}</label>
          <span>or drop them here. PDF, JPG, PNG, TIFF, XLSX, XLS and CSV.</span>
        </section>
      )}
      {problem && <Notice>{problem}</Notice>}
      {results.length > 0 && (
        <Notice kind={refused.length ? "error" : "info"}>
          {results.length - refused.length} of {results.length} file{results.length > 1 ? "s" : ""} accepted.
          {refused.map((r, i) => <div key={i}><b>{r.filename}</b>: {r.message} {r.document_id && <Link to={`/documents/${r.document_id}`}>Open it</Link>}</div>)}
        </Notice>
      )}
      <div className="bar">
        <h1>Documents</h1>
        <input type="search" placeholder="Filter by file name" aria-label="Filter by file name" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
      </div>
      {error && <Notice>{error}</Notice>}
      {data && (data.items.length === 0 ? <p className="empty">{q ? "No file has this name." : "No documents yet. Upload some to begin."}</p> : (
        <table>
          <thead><tr><th>File</th><th>Status</th><th className="wide">Progress</th><th className="n">Pages</th><th className="n">Invoices</th><th className="n">To review</th></tr></thead>
          <tbody>
            {data.items.map((d) => (
              <tr key={d.id}>
                <td><Link to={`/documents/${d.id}`}>{d.filename}</Link>{d.error_message && <div className="sub">{d.error_message}</div>}</td>
                <td><Badge s={d.status} /></td>
                <td>{WORKING.includes(d.status) ? <progress max={100} value={d.progress} aria-label={`${d.progress}%`} /> : ""}</td>
                <td className="n">{d.page_count || "–"}</td>
                <td className="n">{Object.values(d.invoices).reduce((a, b) => a + b, 0) || "–"}</td>
                <td className="n">{d.invoices.needs_review || "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ))}
      {data && data.total > 25 && (
        <div className="pager">
          <button className="plain" disabled={!page} onClick={() => setPage(page - 1)}>Newer</button>
          <span>{page * 25 + 1}–{Math.min(data.total, page * 25 + 25)} of {data.total}</span>
          <button className="plain" disabled={(page + 1) * 25 >= data.total} onClick={() => setPage(page + 1)}>Older</button>
        </div>
      )}
    </>
  );
}
