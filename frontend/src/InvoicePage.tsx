import { useEffect, useRef, useState } from "react";
import type { User } from "./App";
import { api, type Invoice, type InvoiceRow, type Item } from "./api";
import { Badge, CATEGORY, FIELD_LABELS, go, Link, Notice, STATUS_LABELS, useData } from "./ui";

type Spot = { page: number; box?: number[]; cell?: string } | null;
const COLUMNS = ["description", "quantity", "unit_price", "amount"] as const;

export default function InvoicePage({ id, user }: { id: string; user: User }) {
  const { data: inv, error, reload, setData } = useData(() => api<Invoice>(`/invoices/${id}`), [id], (d) => (d?.status === "pending" ? 1500 : null));
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [items, setItems] = useState<Item[] | null>(null);
  const [spot, setSpot] = useState<Spot>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (error) return <Notice>{error}</Notice>;
  if (!inv) return null;
  const canEdit = user.role !== "viewer" && inv.status !== "pending";
  const changed = Object.keys(draft).length > 0 || items !== null;
  const rows = items ?? inv.line_items;

  async function run(f: () => Promise<void>) {
    setBusy(true); setProblem(null);
    try { await f(); } catch (e) { setProblem((e as Error).message); }
    setBusy(false);
  }
  const save = () => run(async () => {
    setData(await api<Invoice>(`/invoices/${id}`, "PATCH", {
      version: inv.version, fields: draft,
      line_items: items?.map(({ description, quantity, unit_price, amount }) => ({ description, quantity, unit_price, amount })) ?? null,
    }));
    setDraft({}); setItems(null);
  });
  const approve = () => run(async () => {
    await api(`/invoices/${id}/approve`, "POST", { version: inv.version });
    const next = (await api<{ items: InvoiceRow[] }>("/review?limit=1")).items[0];
    if (next) go(`/invoices/${next.id}`); else reload();
  });
  const edit = (n: number, k: (typeof COLUMNS)[number], v: string) => setItems(rows.map((r, i) => (i === n ? { ...r, [k]: v } : r)));
  const show = (x: { page?: number; box?: number[]; cell?: string }) => x.page && setSpot({ page: x.page, box: x.box, cell: x.cell });

  return (
    <>
      <div className="bar">
        <h1>{inv.invoice_number ?? "Invoice without number"}</h1><Badge s={inv.status} />
        <span className="grow" />
        <Link to={`/documents/${inv.document_id}`}>{inv.filename}</Link>
      </div>
      {problem && <Notice>{problem} {problem.startsWith("Someone") && <button className="plain" onClick={() => { setDraft({}); setItems(null); setProblem(null); reload(); }}>Reload</button>}</Notice>}
      <div className="split">
        <Source inv={inv} spot={spot} />
        <section>
          {inv.issues.length > 0 && <ul className="issues">{inv.issues.map((i, n) => (
            <li key={n} className={i.severity === "note" ? "note" : `cat-${i.category}`}>
              {i.severity === "review" && <b title={CATEGORY[i.category].hint}>{CATEGORY[i.category].label}</b>} {i.message}
              {i.field && inv.fields[i.field]?.page && <button className="plain" onClick={() => show(inv.fields[i.field!])}>Show</button>}
            </li>))}</ul>}
          <div className="fields">
            {Object.entries(FIELD_LABELS).map(([f, label]) => {
              const v = inv.fields[f];
              if (!v || (["discount", "shipping"].includes(f) && v.value === null && v.status === "missing" && !(f in draft) && !canEdit)) return null;
              return (
                <div key={f} className={`field ${v.status}`}>
                  <label htmlFor={f}>{label}</label>
                  <input id={f} value={draft[f] ?? v.value ?? ""} readOnly={!canEdit} onFocus={() => show(v)}
                    placeholder={v.raw && !v.value ? `Read as ${v.raw}` : ""}
                    onChange={(e) => setDraft({ ...draft, [f]: e.target.value })} />
                  <span className="state" title={v.checks.join("\n")}>{v.status === "missing" && ["discount", "shipping"].includes(f) ? "Not printed" : STATUS_LABELS[v.status]}{v.checks.length > 0 && v.status !== "corrected" && ` · ${v.checks.length}`}</span>
                  {v.checks.length > 0 && <div className="sub checks">{v.checks.join(" · ")}</div>}
                </div>
              );
            })}
          </div>
          <h2>Line items</h2>
          <table className="items">
            <thead><tr><th>Description</th><th className="n">Quantity</th><th className="n">Unit price</th><th className="n">Amount</th>{canEdit && <th />}</tr></thead>
            <tbody>{rows.map((r, n) => (
              <tr key={n} onFocus={() => show(r)}>
                {COLUMNS.map((k) => <td key={k}>{k === "description"
                  ? <textarea rows={1} aria-label={`Line ${n + 1} description`} readOnly={!canEdit} value={r[k] ?? ""} onChange={(e) => edit(n, k, e.target.value)} />
                  : <input aria-label={`Line ${n + 1} ${k.replace("_", " ")}`} className="n" readOnly={!canEdit} value={r[k] ?? ""} onChange={(e) => edit(n, k, e.target.value)} />}</td>)}
                {canEdit && <td><button className="plain" aria-label={`Remove line ${n + 1}`} onClick={() => setItems(rows.filter((_, i) => i !== n))}>×</button></td>}
              </tr>))}</tbody>
          </table>
          {canEdit && <button className="plain" onClick={() => setItems([...rows, { description: "", quantity: "", unit_price: "", amount: "" }])}>Add a line</button>}
          {canEdit && <div className="actions">
            <button onClick={save} disabled={!changed || busy}>Save and check again</button>
            {["needs_review", "passed"].includes(inv.status) && <button className="ok" onClick={approve} disabled={changed || busy}>Approve and open next</button>}
          </div>}
          {inv.corrections.length > 0 && <><h2>Corrections</h2><ul className="log">{inv.corrections.map((c, i) => (
            <li key={i}><b>{FIELD_LABELS[c.field] ?? "Line items"}</b>: {c.old ?? "empty"} → {c.new ?? "empty"} <span className="sub">{c.by}, {new Date(c.at).toLocaleString()}</span></li>))}</ul></>}
          <details><summary>Structured result (JSON)</summary><pre>{JSON.stringify({ ...Object.fromEntries(Object.keys(FIELD_LABELS).map((f) => [f, inv.fields[f]?.value ?? null])), line_items: inv.line_items.map((r) => Object.fromEntries(COLUMNS.map((k) => [k, r[k]]))) }, null, 2)}</pre></details>
        </section>
      </div>
    </>
  );
}

function Source({ inv, spot }: { inv: Invoice; spot: Spot }) {
  const [page, setPage] = useState(inv.pages[0]);
  useEffect(() => { if (spot) setPage(spot.page); }, [spot]);
  const sheet = ["xlsx", "xls", "csv"].includes(inv.kind);
  return (
    <aside className="source">
      {inv.pages[1] > inv.pages[0] && <div className="pager">
        <button className="plain" disabled={page <= inv.pages[0]} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {inv.pages.join("–")}</span>
        <button className="plain" disabled={page >= inv.pages[1]} onClick={() => setPage(page + 1)}>Next</button></div>}
      {sheet ? <Cells inv={inv} page={page} spot={spot} /> : (
        <div className="paper">
          <img src={`/api/documents/${inv.document_id}/pages/${page}/image`} alt={`Page ${page} of ${inv.filename}`} />
          {spot?.box && spot.page === page && <Mark box={spot.box} />}
        </div>
      )}
    </aside>
  );
}

function Mark({ box: [x0, y0, x1, y1] }: { box: number[] }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [x0, y0]);
  return <div ref={ref} className="mark" style={{ left: `calc(${x0 * 100}% - 4px)`, top: `calc(${y0 * 100}% - 3px)`, width: `calc(${(x1 - x0) * 100}% + 8px)`, height: `calc(${(y1 - y0) * 100}% + 6px)` }} />;
}

function Cells({ inv, page, spot }: { inv: Invoice; page: number; spot: Spot }) {
  const { data } = useData(() => api<{ lines: { s: { t: string; cell: string }[] }[] }>(`/documents/${inv.document_id}/pages/${page}`), [inv.document_id, page]);
  const own = new Set(Object.values(inv.fields).map((f) => f.cell?.replace(/\D/g, "")).filter(Boolean));
  const rowOf = (l: { s: { cell: string }[] }) => l.s[0].cell.replace(/\D/g, "");
  const lines = data?.lines.filter((l, i) => inv.extractor !== "columns" || i === 0 || own.has(rowOf(l))) ?? [];
  return <table className="cells"><tbody>{lines.slice(0, 200).map((l) => <tr key={rowOf(l)}><th>{rowOf(l)}</th>
    {l.s.map((c) => <td key={c.cell} title={c.cell} className={spot?.cell === c.cell ? "hit" : ""}>{c.t}</td>)}</tr>)}</tbody></table>;
}
