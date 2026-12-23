import type { InvoiceRow } from "./api";
import { Badge, CATEGORY, Link, money } from "./ui";

export default function InvoiceTable({ rows, file, issues, pages = true }: { rows: InvoiceRow[]; file?: boolean; issues?: boolean; pages?: boolean }) {
  return (
    <table>
      <thead><tr><th>Invoice</th><th>Supplier</th><th>Date</th><th className="n">Total</th>{issues ? <th>Why</th> : <th>Status</th>}{file ? <th>File</th> : pages && <th>Pages</th>}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id}>
            <td><Link to={`/invoices/${r.id}`}>{r.invoice_number ?? "No number"}</Link></td>
            <td>{r.supplier_name ?? "–"}{r.items_preview && <div className="sub">{r.items_preview}</div>}</td>
            <td className="nowrap">{r.invoice_date ?? "–"}</td>
            <td className="n nowrap">{money(r.total, r.currency)}</td>
            {issues ? <td>{r.categories?.map((c) => <span key={c} className={`badge cat-${c}`}>{CATEGORY[c].label}</span>)}
              <div className="sub">{r.first_issue}{(r.issue_count ?? 0) > 1 && ` (+${r.issue_count! - 1} more)`}</div></td> : <td><Badge s={r.status} /></td>}
            {file ? <td className="sub">{r.filename}</td> : pages && <td>{r.pages[0]}{r.pages[1] !== r.pages[0] && `–${r.pages[1]}`}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
