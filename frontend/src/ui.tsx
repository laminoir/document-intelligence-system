import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

export const FIELD_LABELS: Record<string, string> = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier", customer_name: "Customer",
  currency: "Currency", subtotal: "Subtotal", discount: "Discount", shipping: "Shipping", tax: "Tax", total: "Total",
};
export const STATUS_LABELS: Record<string, string> = {
  pending: "Processing", passed: "Checks passed", needs_review: "Needs review", approved: "Approved", failed: "Failed",
  queued: "Waiting", reading: "Reading pages", extracting: "Extracting", done: "Done", partial: "Partly done",
  checked: "Checks passed", doubtful: "Doubtful", conflicting: "Conflicting", missing: "Missing", corrected: "Corrected",
};
export const CATEGORY: Record<string, { label: string; hint: string }> = {
  reading: { label: "May be misread", hint: "Compare with the document" },
  invoice: { label: "Invoice looks wrong", hint: "The document itself does not add up" },
  duplicate: { label: "May be a duplicate", hint: "Check the earlier invoice" },
};

export function money(v: string | null, currency?: string | null) {
  if (v === null || v === undefined) return "–";
  const [whole, cents = "00"] = v.split(".");
  // Formatted as text so that large amounts keep every digit.
  return `${currency ? currency + " " : ""}${whole.replace(/\B(?=(\d{3})+$)/g, ",")}.${cents.padEnd(2, "0")}`;
}

export function Badge({ s }: { s: string }) {
  return <span className={`badge ${s}`}>{STATUS_LABELS[s] ?? s}</span>;
}

export function go(path: string) {
  window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function Link({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  return (
    <a href={to} className={className} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      go(to);
    }}>{children}</a>
  );
}

/** Load data, and again every `every` ms while it is set. A slow old reply never replaces a newer one. */
export function useData<T>(load: () => Promise<T>, deps: unknown[], every?: (d: T | null) => number | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++run.current;
    try {
      const d = await load();
      if (mine === run.current) { setData(d); setError(null); }
    } catch (e) {
      if (mine === run.current) setError((e as Error).message);
    }
  }, deps); // eslint-disable-line
  useEffect(() => { reload(); return () => { run.current++; }; }, [reload]);
  const wait = every?.(data) ?? null;
  useEffect(() => {
    if (!wait) return;
    const t = setTimeout(() => { if (!document.hidden) reload(); else setData((d) => (d ? { ...d } : d)); }, wait);
    return () => clearTimeout(t);
  }, [data, error, wait, reload]);
  return { data, error, reload, setData };
}

export function Notice({ kind = "error", children }: { kind?: "error" | "info"; children: ReactNode }) {
  return <div className={`notice ${kind}`} role={kind === "error" ? "alert" : "status"}>{children}</div>;
}
