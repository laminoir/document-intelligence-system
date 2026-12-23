import { useState } from "react";
import { api, type Doc } from "./api";
import { FIELD_LABELS, Link, money, Notice, useData } from "./ui";

interface Brief { id: string; invoice_number: string | null; supplier_name: string | null; currency: string | null; total: string | null }
interface Diff { field: string; row?: string; part?: string; a: string | null; b: string | null; kind: "missing" | "different" }
interface Pair { a: Brief; b: Brief; paired_by: string; differences: Diff[]; rows_compared: boolean }
interface Result { matched: Pair[]; different: Pair[]; only_a: Brief[]; only_b: Brief[]; unclear: { invoice_number: string; a: Brief[]; b: Brief[] }[]; summary: Record<string, number> }

const PARTS: Record<string, string> = { row: "whole row", description: "description", quantity: "quantity", unit_price: "unit price", amount: "amount" };
const name = (d: Diff) => (d.field === "line_items" ? `Item “${d.row}”: ${PARTS[d.part!]}` : FIELD_LABELS[d.field]);
/** A match must not hide what one side does not state. */
function notCompared(p: Pair) {
  const missing = p.differences.filter((d) => d.kind === "missing").map((d) => `${FIELD_LABELS[d.field].toLowerCase()} (not in ${d.a === null ? "A" : "B"})`);
  return [...missing, ...(p.rows_compared ? [] : ["item rows"])].join(", ") || "–";
}

export default function Compare() {
  const { data } = useData(() => api<{ items: Doc[] }>("/documents?limit=200"), []);
  const [a, setA] = useState<string[]>([]);
  const [b, setB] = useState<string[]>([]);
  const [tolerance, setTolerance] = useState("0.01");
  const [r, setR] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const docs = data?.items.filter((d) => ["done", "partial"].includes(d.status)) ?? [];
  async function run() {
    setError(null);
    try { setR(await api<Result>("/compare", "POST", { a, b, tolerance })); } catch (e) { setR(null); setError((e as Error).message); }
  }
  const pick = (label: string, value: string[], set: (v: string[]) => void, other: string[]) => (
    <label>{label}
      <select multiple size={8} value={value} onChange={(e) => { set([...e.target.selectedOptions].map((o) => o.value)); setR(null); }}>
        {docs.map((d) => <option key={d.id} value={d.id} disabled={other.includes(d.id)}>{d.filename}</option>)}
      </select>
    </label>
  );
  const row = (x: Brief) => <tr key={x.id}><td><Link to={`/invoices/${x.id}`}>{x.invoice_number ?? "No number"}</Link></td><td>{x.supplier_name}</td><td className="n">{money(x.total, x.currency)}</td></tr>;
  return (
    <>
      <h1>Compare</h1>
      <p className="sub">Check one source against another, for example supplier PDFs against the ledger spreadsheet. Hold ⌘ or Ctrl to choose several files.</p>
      <div className="two">{pick("Source A", a, setA, b)}{pick("Source B", b, setB, a)}</div>
      <div className="bar"><label className="inline">Allowed difference in amounts <input type="number" min="0" step="0.01" value={tolerance} onChange={(e) => setTolerance(e.target.value)} /></label>
        <button disabled={!a.length || !b.length} onClick={run}>Compare</button></div>
      {error && <Notice>{error}</Notice>}
      {r && <>
        <div className="tiles">
          {[["different", "Different"], ["only_a", "Only in A"], ["only_b", "Only in B"], ["unclear", "Unclear"], ["matched", "Match"]].map(([k, l]) =>
            <div key={k} className="tile"><b>{r.summary[k]}</b>{l}</div>)}
        </div>
        {r.different.length > 0 && <><h2>Different</h2><table>
          <thead><tr><th>Invoice</th><th>Field</th><th>Source A</th><th>Source B</th></tr></thead>
          <tbody>{r.different.flatMap((p) => p.differences.filter((d) => d.kind === "different").map((d, i) => (
            <tr key={p.a.id + i}><td>{i === 0 && (p.a.invoice_number ?? "No number")}</td><td>{name(d)}</td>
              <td><Link to={`/invoices/${p.a.id}`}>{d.a ?? "Not listed"}</Link></td><td><Link to={`/invoices/${p.b.id}`}>{d.b ?? "Not listed"}</Link></td></tr>)))}</tbody></table></>}
        {r.only_a.length > 0 && <><h2>Only in A</h2><table><tbody>{r.only_a.map(row)}</tbody></table></>}
        {r.only_b.length > 0 && <><h2>Only in B</h2><table><tbody>{r.only_b.map(row)}</tbody></table></>}
        {r.unclear.length > 0 && <><h2>Unclear: the same number appears more than once</h2><table><tbody>{r.unclear.flatMap((u) => [...u.a, ...u.b].map(row))}</tbody></table></>}
        {r.matched.length > 0 && <><h2>Match</h2><table>
          <thead><tr><th>Invoice</th><th>Supplier</th><th className="n">Total</th><th>Not compared</th></tr></thead>
          <tbody>{r.matched.map((p) => <tr key={p.a.id}><td><Link to={`/invoices/${p.a.id}`}>{p.a.invoice_number ?? "No number"}</Link></td>
            <td>{p.a.supplier_name}</td><td className="n">{money(p.a.total, p.a.currency)}</td><td>{notCompared(p)}</td></tr>)}</tbody></table></>}
      </>}
    </>
  );
}
