import { useState, type FormEvent } from "react";
import { api, type InvoiceRow } from "./api";
import InvoiceTable from "./InvoiceTable";
import { Notice, useData } from "./ui";

export default function Search() {
  const [query, setQuery] = useState(location.search.slice(1));
  const { data, error } = useData(() => api<{ items: InvoiceRow[] }>(`/search?limit=50&${query}`), [query]);
  const now = new URLSearchParams(query);
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const p = new URLSearchParams();
    new FormData(e.currentTarget).forEach((v, k) => { if (v) p.set(k, String(v)); });
    history.replaceState(null, "", "/search?" + p);
    setQuery(p.toString());
  }
  const text = (name: string, label: string, type = "text") => <label>{label}<input name={name} type={type} step="any" defaultValue={now.get(name) ?? ""} /></label>;
  return (
    <>
      <h1>Search</h1>
      <form onSubmit={submit} className="search">
        <div className="bar">
          <input name="q" type="search" className="grow" placeholder="A name, a number, or what was bought, such as “office furniture”" aria-label="Search" defaultValue={now.get("q") ?? ""} />
          <select name="mode" aria-label="Search type" defaultValue={now.get("mode") ?? "both"}>
            <option value="both">Words and meaning</option><option value="keyword">Exact words</option><option value="meaning">Meaning only</option>
          </select>
          <button>Search</button>
        </div>
        <div className="grid">
          {text("supplier", "Supplier")}{text("customer", "Customer")}{text("number", "Invoice number")}{text("currency", "Currency")}
          {text("date_from", "From", "date")}{text("date_to", "To", "date")}{text("min_total", "Minimum total", "number")}{text("max_total", "Maximum total", "number")}
        </div>
      </form>
      <p><a href="/api/export.csv">Export passed and approved invoices (CSV)</a></p>
      {error && <Notice>{error}</Notice>}
      {data && (data.items.length ? <InvoiceTable rows={data.items} file /> : <p className="empty">No invoice matches.</p>)}
    </>
  );
}
