import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Plug, Radio, ShieldCheck, Sparkles } from "lucide-react";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Button, Field } from "../components/ui";
import { DIETS, ALLERGENS, CITIES } from "./Profile";

const DEMOS: { account: "veg" | "jain" | "nonveg"; label: string; detail: string }[] = [
  { account: "veg", label: "Veg", detail: "Bengaluru · no peanut" },
  { account: "jain", label: "Jain", detail: "Delhi · no gluten" },
  { account: "nonveg", label: "Non-veg", detail: "Hyderabad · no shellfish" },
];

/** The left half of the sign-in screens: what Genie is, shown rather than told. */
function Pitch() {
  return (
    <aside className="relative hidden overflow-hidden bg-gradient-to-br from-saffron-soft via-cream to-leaf-soft p-10 lg:flex lg:flex-col lg:justify-between">
      <div className="flex items-center gap-2">
        <span className="grid h-10 w-10 place-items-center rounded-2xl bg-saffron text-white shadow-sm"><Sparkles size={20} aria-hidden /></span>
        <span className="font-display text-2xl font-bold">Twiggy <span className="text-saffron">Genie</span></span>
      </div>
      <div className="max-w-lg">
        <h2 className="font-display text-4xl font-bold leading-tight tracking-tight">
          Say what you're craving.<br /><span className="text-saffron">Genie</span> keeps it safe.
        </h2>
        <p className="mt-3 text-ink-soft">Your diet, allergies and budget are checked by the backend on every step — in this app, or from Claude, Cursor and any MCP assistant.</p>
        <div className="mt-6 space-y-2 rounded-3xl border border-line bg-paper/80 p-4 shadow-sm backdrop-blur" aria-hidden>
          <div className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-ink px-3 py-2 text-sm text-cream">300 ke andar kuch teekha, no peanuts</div>
          <div className="w-fit max-w-[90%] rounded-2xl rounded-bl-md bg-cream px-3 py-2 text-sm">
            <div className="mb-1 flex items-center gap-1 text-xs text-leaf"><ShieldCheck size={12} />Checked your diet, allergies &amp; budget</div>
            Here are 3 veg options without peanut, under ₹300. I've added <b>Paneer Tikka</b> — ₹268 total, ~28 min. Place it?
          </div>
        </div>
        <ul className="mt-6 grid gap-3 text-sm sm:grid-cols-3">
          <li className="flex items-start gap-2"><ShieldCheck size={16} className="mt-0.5 shrink-0 text-leaf" aria-hidden /><span><b>Safety in code</b><br /><span className="text-ink-soft">Never orders without your yes</span></span></li>
          <li className="flex items-start gap-2"><Plug size={16} className="mt-0.5 shrink-0 text-saffron" aria-hidden /><span><b>Any AI assistant</b><br /><span className="text-ink-soft">One MCP server, 14 tools</span></span></li>
          <li className="flex items-start gap-2"><Radio size={16} className="mt-0.5 shrink-0 text-turmeric" aria-hidden /><span><b>Live tracking</b><br /><span className="text-ink-soft">Voice and Hinglish too</span></span></li>
        </ul>
      </div>
      <p className="text-xs text-ink-soft">120 restaurants · 3,000 dishes · 6 cities, from the official dataset</p>
    </aside>
  );
}

function DemoButtons() {
  const { demoLogin } = useAuth();
  const nav = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  async function go(account: "veg" | "jain" | "nonveg") {
    setBusy(account); setError("");
    try { await demoLogin(account); nav("/"); }
    catch (err) { setError(err instanceof ApiError && err.message ? err.message : "Couldn't open the demo. Please try again."); }
    finally { setBusy(null); }
  }
  return (
    <div className="mt-6 border-t border-line pt-5" data-testid="demo-logins">
      <p className="mb-2 text-sm font-semibold">Just looking? Try a demo account</p>
      <div className="grid gap-2 sm:grid-cols-3">
        {DEMOS.map((d) => (
          <button key={d.account} type="button" onClick={() => go(d.account)} disabled={busy !== null}
            className="rounded-2xl border border-line bg-cream/60 px-3 py-2 text-left transition hover:border-saffron hover:bg-saffron-soft/50 disabled:opacity-60">
            <span className="block text-sm font-semibold">{busy === d.account ? "Opening…" : d.label}</span>
            <span className="block text-xs text-ink-soft">{d.detail}</span>
          </button>
        ))}
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-chili">{error}</p>}
    </div>
  );
}

function Shell({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <Pitch />
      <main className="grid place-items-center px-4 py-6 sm:p-8">
        <div className="w-full max-w-md">
          <div className="mb-6 lg:hidden">
            <div className="flex items-center gap-2">
              <span className="grid h-10 w-10 place-items-center rounded-2xl bg-saffron text-white"><Sparkles size={20} aria-hidden /></span>
              <span className="font-display text-2xl font-bold">Twiggy <span className="text-saffron">Genie</span></span>
            </div>
            <p className="mt-3 text-sm text-ink-soft">Say what you're craving, in English or Hinglish. Genie checks your diet, allergies and budget on every step and never orders without your yes.</p>
          </div>
          <div className="rounded-3xl border border-line bg-paper p-6 shadow-sm sm:p-8">
            <h1 className="font-display text-2xl font-bold">{title}</h1>
            {subtitle && <p className="mb-5 mt-1 text-sm text-ink-soft">{subtitle}</p>}
            {children}
            <DemoButtons />
          </div>
        </div>
      </main>
    </div>
  );
}

export function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try { await login(email, password); nav("/"); }
    catch (err) { setError(err instanceof ApiError && err.message ? err.message : "Sign-in failed. Please try again."); }
    finally { setBusy(false); }
  }
  return (
    <Shell title="Welcome back" subtitle="Sign in to order with Genie.">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Field label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        {error && <p role="alert" className="text-sm text-chili">{error}</p>}
        <Button type="submit" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
      </form>
      <p className="mt-4 text-sm text-ink-soft">New here? <Link className="font-semibold text-saffron" to="/signup">Create an account</Link></p>
    </Shell>
  );
}

export function Signup() {
  const { signup } = useAuth();
  const nav = useNavigate();
  const [f, setF] = useState({ name: "", email: "", password: "", city: "Hyderabad", address: "", diet: "veg", default_budget: 500 });
  const [allergens, setAllergens] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try { await signup({ ...f, default_budget: Number(f.default_budget), allergens }); nav("/"); }
    catch (err) { setError(err instanceof ApiError && err.message ? err.message : "Sign-up failed. Please try again."); }
    finally { setBusy(false); }
  }
  return (
    <Shell title="Create your account" subtitle="Genie uses this profile on every order.">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Name" value={f.name} onChange={set("name")} />
        <Field label="Email" type="email" required value={f.email} onChange={set("email")} />
        <Field label="Password (min 8 characters)" type="password" minLength={8} required value={f.password} onChange={set("password")} />
        <div className="grid grid-cols-2 gap-3">
          <label className="block"><span className="mb-1 block text-sm font-medium text-ink-soft">City</span>
            <select value={f.city} onChange={set("city")} className="w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-sm">
              {CITIES.map((c) => <option key={c}>{c}</option>)}
            </select></label>
          <label className="block"><span className="mb-1 block text-sm font-medium text-ink-soft">Diet</span>
            <select value={f.diet} onChange={set("diet")} className="w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-sm">
              {DIETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
        </div>
        <Field label="Address" value={f.address} onChange={set("address")} />
        <Field label="Default budget per order (₹50 – ₹1,00,000)" type="number" min={50} max={100000} value={f.default_budget} onChange={set("default_budget")} />
        <fieldset><legend className="mb-1 text-sm font-medium text-ink-soft">Allergies</legend>
          <div className="flex flex-wrap gap-2">{ALLERGENS.map(([v, l]) => (
            <label key={v} className={`cursor-pointer rounded-full border px-3 py-1 text-xs ${allergens.includes(v) ? "border-saffron bg-saffron-soft text-saffron-dark" : "border-line"}`}>
              <input type="checkbox" className="sr-only" checked={allergens.includes(v)} onChange={() => setAllergens(allergens.includes(v) ? allergens.filter((a) => a !== v) : [...allergens, v])} />{l}
            </label>))}</div>
        </fieldset>
        {error && <p role="alert" className="text-sm text-chili">{error}</p>}
        <Button type="submit" className="w-full" disabled={busy}>{busy ? "Creating…" : "Create account"}</Button>
      </form>
      <p className="mt-4 text-sm text-ink-soft">Have an account? <Link className="font-semibold text-saffron" to="/login">Sign in</Link></p>
    </Shell>
  );
}
