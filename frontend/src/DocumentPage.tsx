import { useState } from "react";
import type { User } from "./App";
import { api, type DocDetail } from "./api";
import { WORKING } from "./Documents";
import InvoiceTable from "./InvoiceTable";
import { Badge, go, Notice, useData } from "./ui";

export default function DocumentPage({ id, user }: { id: string; user: User }) {
  const { data: d, error, reload } = useData(() => api<DocDetail>(`/documents/${id}`), [id],
    (x) => (x && WORKING.includes(x.status) ? 1200 : null));
  const [problem, setProblem] = useState<string | null>(null);
  if (error) return <Notice>{error}</Notice>;
  if (!d) return null;
  const working = WORKING.includes(d.status), sheet = ["xlsx", "xls", "csv"].includes(d.kind);

  async function act(run: () => Promise<unknown>, then = reload) {
    setProblem(null);
    try { await run(); then(); } catch (e) { setProblem((e as Error).message); }
  }
  return (
    <>
      <div className="bar">
        <h1>{d.filename}</h1><Badge s={d.status} />
        <span className="grow" />
        <a href={`/api/documents/${id}/file`}>Download original</a>
        {user.role !== "viewer" && !working && <>
          {["partial", "failed"].includes(d.status) && <button onClick={() => act(() => api(`/documents/${id}/reprocess`, "POST", { scope: "failed" }))}>Retry failed parts</button>}
          <button className="plain" onClick={() => confirm("Process the whole file again? Manual corrections will be lost.")
            && act(() => api(`/documents/${id}/reprocess`, "POST", { scope: "all" }))}>Start over</button>
        </>}
        {user.role === "admin" && <button className="plain danger" onClick={() => confirm(`Delete ${d.filename} and its invoices? This cannot be undone.`)
          && act(() => api(`/documents/${id}`, "DELETE"), async () => go("/"))}>Delete</button>}
      </div>
      {problem && <Notice>{problem}</Notice>}
      {d.error_message && <Notice kind={d.status === "failed" ? "error" : "info"}>{d.error_message}</Notice>}
      {working && <div className="progress"><progress max={100} value={d.progress} /><span>{d.pages.done ?? 0} of {d.page_count || "?"} pages read</span></div>}
      <h2>Invoices</h2>
      {d.invoice_list.length ? <InvoiceTable rows={d.invoice_list} pages={!sheet} /> : <p className="empty">{working ? "They appear here as pages are read." : "None found."}</p>}
      {!working && !sheet && d.page_count > 1 && user.role !== "viewer" && <Boundaries d={d} save={(groups) => act(() => api(`/documents/${id}/page-groups`, "PUT", { groups }))} />}
      {!working && sheet && user.role !== "viewer" && <Columns id={id} save={(mapping) => act(() => api(`/documents/${id}/columns`, "PUT", { mapping }))} />}
      {d.page_list.some((p) => p.status === "failed") && <>
        <h2>Pages that could not be read</h2>
        <ul>{d.page_list.filter((p) => p.status === "failed").map((p) => <li key={p.number}>Page {p.number}: {p.error}</li>)}</ul>
      </>}
      <h2>History</h2>
      <table className="small"><tbody>
        {d.history.map((h, i) => <tr key={i}><td>{new Date(h.at).toLocaleString()}</td><td>{h.stage}</td><td>{h.message}</td>
          <td className="n">{h.ms !== null ? `${(h.ms / 1000).toFixed(1)} s` : ""}</td></tr>)}
      </tbody></table>
    </>
  );
}

function Boundaries({ d, save }: { d: DocDetail; save: (g: [number, number][]) => void }) {
  const [text, setText] = useState(d.invoice_list.map((i) => (i.pages[0] === i.pages[1] ? i.pages[0] : i.pages.join("-"))).join(", "));
  const groups = text.split(",").map((s) => s.trim().split("-").map(Number)).map(([a, b]) => [a, b ?? a] as [number, number]);
  const valid = groups.every(([a, b]) => a >= 1 && b >= a && b <= d.page_count);
  return (
    <details>
      <summary>Correct where invoices begin and end</summary>
      <label>Pages of each invoice, separated by commas
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="1-2, 3, 4-6" /></label>
      <button disabled={!valid} onClick={() => save(groups)}>Extract again with these pages</button>
      <p className="sub">Manual corrections in this file will be lost.</p>
    </details>
  );
}

function Columns({ id, save }: { id: string; save: (m: Record<string, string>) => void }) {
  const { data } = useData(() => api<{ fields: string[]; sheets: { sheet: string; headers: string[]; mapping: Record<string, string> }[] }>(`/documents/${id}/columns`), [id]);
  const [change, setChange] = useState<Record<string, string>>({});
  const s = data?.sheets[0];
  if (!data || !s) return null;
  const mapping = { ...s.mapping, ...change };
  return (
    <details>
      <summary>Check how columns were understood</summary>
      <div className="grid">
        {data.fields.map((f) => (
          <label key={f}>{f.replaceAll("_", " ")}
            <select value={mapping[f] ?? ""} onChange={(e) => setChange({ ...change, [f]: e.target.value })}>
              <option value="">not in this file</option>
              {s.headers.map((h) => <option key={h}>{h}</option>)}
            </select>
          </label>
        ))}
      </div>
      <button disabled={!Object.keys(change).length} onClick={() => save(mapping)}>Read again with these columns</button>
      <p className="sub">Manual corrections in this file will be lost.</p>
    </details>
  );
}
