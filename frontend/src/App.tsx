import { useEffect, useState, type FormEvent } from "react";
import { api } from "./api";
import Compare from "./Compare";
import Documents from "./Documents";
import DocumentPage from "./DocumentPage";
import InvoicePage from "./InvoicePage";
import Review from "./Review";
import Search from "./Search";
import { Link, Notice } from "./ui";

export interface User { email: string; role: "viewer" | "reviewer" | "admin" }

export default function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    api<User>("/me").then(setUser, () => setUser(null));
    const nav = () => setPath(location.pathname);
    const out = () => setUser(null);
    addEventListener("popstate", nav);
    addEventListener("signed-out", out);
    return () => { removeEventListener("popstate", nav); removeEventListener("signed-out", out); };
  }, []);

  if (user === undefined) return null;
  if (user === null) return <SignIn onDone={setUser} />;

  const [, section = "", id] = path.split("/");
  const tabs = [["", "Documents"], ["review", "Review"], ["search", "Search"], ["compare", "Compare"]];
  const active = section === "documents" ? "" : section === "invoices" ? "review" : section;
  return (
    <>
      <header>
        <strong>Document Intelligence</strong>
        <nav>{tabs.map(([p, name]) => <Link key={p} to={"/" + p} className={active === p ? "on" : ""}>{name}</Link>)}</nav>
        <span className="who">{user.email}
          <button className="plain" onClick={() => api("/logout", "POST", {}).finally(() => setUser(null))}>Sign out</button>
        </span>
      </header>
      <main>
        {section === "documents" && id ? <DocumentPage key={id} id={id} user={user} />
          : section === "invoices" && id ? <InvoicePage key={id} id={id} user={user} />
          : section === "review" ? <Review />
          : section === "search" ? <Search />
          : section === "compare" ? <Compare />
          : <Documents user={user} />}
      </main>
    </>
  );
}

function SignIn({ onDone }: { onDone: (u: User) => void }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    try {
      onDone(await api<User>("/login", "POST", { email: f.get("email"), password: f.get("password") }));
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }
  return (
    <form className="signin card" onSubmit={submit}>
      <h1>Document Intelligence</h1>
      <label>Email<input name="email" type="email" autoComplete="username" required autoFocus /></label>
      <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
      {error && <Notice>{error}</Notice>}
      <button disabled={busy}>Sign in</button>
    </form>
  );
}
