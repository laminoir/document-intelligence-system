export type Status = "pending" | "passed" | "needs_review" | "approved" | "failed";
export interface FieldValue {
  value: string | null; raw: string | null; status: string; page?: number; box?: number[]; cell?: string;
  checks: string[]; problems: { code: string; message: string }[];
}
export interface Item {
  description: string | null; quantity: string | null; unit_price: string | null; amount: string | null;
  page?: number; box?: number[]; cell?: string;
}
export interface InvoiceRow {
  id: string; document_id: string; filename: string | null; pages: [number, number]; status: Status;
  invoice_number: string | null; invoice_date: string | null; supplier_name: string | null; customer_name: string | null;
  currency: string | null; subtotal: string | null; tax: string | null; total: string | null;
  issue_count?: number; categories?: string[]; first_issue?: string; items_preview?: string;
}
export interface Issue { code: string; category: "reading" | "invoice" | "duplicate"; severity: "review" | "note"; field: string | null; message: string }
export interface Invoice extends InvoiceRow {
  kind: string; version: number; extractor: string | null; fields: Record<string, FieldValue>; line_items: Item[]; issues: Issue[];
  corrections: { field: string; old: string | null; new: string | null; by: string | null; at: string }[];
}
export interface Doc {
  id: string; filename: string; kind: string; size: number; status: string; progress: number; page_count: number;
  pages: Record<string, number>; invoices: Record<string, number>; error_code: string | null; error_message: string | null;
  created_at: string; finished_at: string | null;
}
export interface DocDetail extends Doc {
  page_list: { number: number; label: string | null; method: string | null; status: string; error: string | null; confidence: number | null }[];
  history: { stage: string; message: string; ms: number | null; at: string }[];
  invoice_list: InvoiceRow[];
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  let r: Response;
  try {
    r = await fetch("/api" + path, {
      method,
      headers: { "X-Requested-With": "docintel", ...(body && !form ? { "Content-Type": "application/json" } : {}) },
      body: form ? (body as FormData) : body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "The server cannot be reached.");
  }
  if (!r.ok) {
    const detail = (await r.json().catch(() => null))?.detail;
    if (r.status === 401 && path !== "/login" && path !== "/me") window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(r.status, typeof detail === "string" ? detail : `Request failed (${r.status}).`);
  }
  return r.json();
}
