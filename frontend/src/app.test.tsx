// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import Compare from "./Compare";
import Documents from "./Documents";
import InvoicePage from "./InvoicePage";
import InvoiceTable from "./InvoiceTable";
import { money } from "./ui";

const field = (value: string | null, status = "checked") => ({ value, raw: value, status, checks: [], problems: [], page: 1, box: [0.1, 0.1, 0.2, 0.2] });
const invoice = {
  id: "i1", document_id: "d1", filename: "a.pdf", kind: "pdf", status: "needs_review", version: 3, pages: [1, 1], extractor: "local",
  invoice_number: "INV-1", corrections: [], line_items: [{ description: "Paper", quantity: "1", unit_price: "100.00", amount: "100.00" }],
  fields: { invoice_number: field("INV-1"), subtotal: field("100.00"), tax: field("15.00"), total: field("120.00", "conflicting"), supplier_name: field(null, "missing") },
  issues: [{ code: "total_mismatch", category: "invoice", severity: "review", field: "total", message: "Subtotal 100.00 + tax 15.00 = 115.00, but the total is 120.00." }],
};
const user = (role: string) => ({ email: "a@example.com", role }) as never;
let calls: { url: string; method: string; body: any }[];
let reply: (url: string, method: string) => { status?: number; body: unknown };

beforeEach(() => {
  calls = [];
  reply = () => ({ body: invoice });
  vi.stubGlobal("fetch", async (url: string, o: RequestInit) => {
    calls.push({ url, method: o.method!, body: typeof o.body === "string" ? JSON.parse(o.body) : o.body });
    const { status = 200, body } = reply(url, o.method!);
    return new Response(JSON.stringify(body), { status });
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

test("money keeps every digit and shows a missing amount as a dash", () => {
  expect(money("12345678901234567.80", "BDT")).toBe("BDT 12,345,678,901,234,567.80");
  expect(money("5.1")).toBe("5.10");
  expect(money(null)).toBe("–");
});

test("the review page states the reason and leaves an unread value empty", async () => {
  render(<InvoicePage id="i1" user={user("reviewer")} />);
  await screen.findByText(/115.00, but the total is 120.00/);
  expect(screen.getByText("Invoice looks wrong")).toBeTruthy();
  expect((screen.getByLabelText("Supplier") as HTMLInputElement).value).toBe("");
});

test("a correction sends only the changed value and the version, and blocks approval until saved", async () => {
  render(<InvoicePage id="i1" user={user("reviewer")} />);
  const total = await screen.findByLabelText("Total");
  expect(button("Save and check again").disabled).toBe(true);
  fireEvent.change(total, { target: { value: "115.00" } });
  expect(button("Approve and open next").disabled).toBe(true);
  fireEvent.click(button("Save and check again"));
  await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
  expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ version: 3, fields: { total: "115.00" }, line_items: null });
});

test("a refused correction shows the server's message and keeps what was typed", async () => {
  reply = (_, m) => (m === "PATCH" ? { status: 409, body: { detail: "Someone changed this invoice." } } : { body: invoice });
  render(<InvoicePage id="i1" user={user("reviewer")} />);
  fireEvent.change(await screen.findByLabelText("Total"), { target: { value: "115.00" } });
  fireEvent.click(button("Save and check again"));
  await screen.findByText(/Someone changed this invoice/);
  expect((screen.getByLabelText("Total") as HTMLInputElement).value).toBe("115.00");
});

test("a viewer can read but not change or approve", async () => {
  render(<InvoicePage id="i1" user={user("viewer")} />);
  expect((await screen.findByLabelText("Total") as HTMLInputElement).readOnly).toBe(true);
  expect(screen.queryByRole("button", { name: "Approve and open next" })).toBeNull();
});

test("the review list shows why an invoice waits and names a missing number", () => {
  render(<InvoiceTable issues rows={[{ id: "i1", invoice_number: null, supplier_name: null, invoice_date: null, total: "1200.50", currency: "EUR", status: "needs_review", pages: [1, 2], categories: ["reading"], first_issue: "No invoice number was found.", issue_count: 3 } as never]} />);
  expect(screen.getByText("No number")).toBeTruthy();
  expect(screen.getByText("May be misread")).toBeTruthy();
  expect(screen.getByText(/\(\+2 more\)/)).toBeTruthy();
  expect(screen.getByText("EUR 1,200.50")).toBeTruthy();
});

test("several files go up in one request, and a refused file is named with the reason", async () => {
  reply = (_, m) => ({ body: m === "POST" ? { files: [{ filename: "a.pdf", accepted: true }, { filename: "notes.txt", accepted: false, message: "This file type is not supported." }] } : { total: 0, items: [] } });
  render(<Documents user={user("reviewer")} />);
  await screen.findByText(/No documents yet/);
  fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [new File(["x"], "a.pdf"), new File(["x"], "notes.txt")] } });
  await screen.findByText("notes.txt");
  expect(screen.getByText(/1 of 2 files accepted/)).toBeTruthy();
  expect(screen.getByText(/This file type is not supported/)).toBeTruthy();
  expect(calls.find((c) => c.method === "POST")!.body.getAll("files").map((f: File) => f.name)).toEqual(["a.pdf", "notes.txt"]);
});

test("the comparison names the item row that differs and says what a match did not cover", async () => {
  const side = (id: string) => ({ id, invoice_number: id, supplier_name: "North", currency: "EUR", total: "60.00" });
  const row = { field: "line_items", row: "Oak desk", part: "quantity", a: "2", b: "3", kind: "different" };
  const tax = { field: "tax", a: "10.00", b: null, kind: "missing" };
  reply = (url) => url.includes("/compare")
    ? { body: { matched: [{ a: side("M-1"), b: side("M-1b"), paired_by: "number", differences: [tax], rows_compared: false }],
        different: [{ a: side("D-1"), b: side("D-1b"), paired_by: "number", differences: [row], rows_compared: true }],
        only_a: [], only_b: [], unclear: [], summary: { matched: 1, different: 1, only_a: 0, only_b: 0, unclear: 0 } } }
    : { body: { items: [{ id: "a", filename: "a.pdf", status: "done" }, { id: "b", filename: "b.xlsx", status: "done" }] } };
  render(<Compare />);
  for (const [label, value] of [["Source A", "a"], ["Source B", "b"]]) {
    const list = (await screen.findByLabelText(label)) as HTMLSelectElement;
    await waitFor(() => expect(list.options.length).toBe(2));
    [...list.options].forEach((o) => { o.selected = o.value === value; });
    fireEvent.change(list);
  }
  fireEvent.click(button("Compare"));
  await screen.findByText("Item “Oak desk”: quantity");
  expect(screen.getByText("tax (not in B), item rows")).toBeTruthy();
});
