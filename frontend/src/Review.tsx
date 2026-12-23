import { useState } from "react";
import { api, type InvoiceRow } from "./api";
import InvoiceTable from "./InvoiceTable";
import { CATEGORY, Notice, useData } from "./ui";

export default function Review() {
  const [cat, setCat] = useState("");
  const { data, error } = useData(() => api<{ total: number; items: InvoiceRow[] }>(`/review?limit=100${cat && `&category=${cat}`}`), [cat], () => 10000);
  return (
    <>
      <div className="bar"><h1>To review{data ? ` (${data.total})` : ""}</h1>
        <div className="seg" role="group" aria-label="Filter">
          <button className={!cat ? "on" : ""} onClick={() => setCat("")}>All</button>
          {Object.entries(CATEGORY).map(([k, c]) => <button key={k} className={cat === k ? "on" : ""} onClick={() => setCat(k)}>{c.label}</button>)}
        </div>
      </div>
      <p className="sub">Doubtful totals first, then the largest amounts in each currency. Anything older than two days moves to the top.</p>
      {error && <Notice>{error}</Notice>}
      {data && (data.items.length ? <InvoiceTable rows={data.items} issues file /> : <p className="empty">Nothing to review.</p>)}
    </>
  );
}
