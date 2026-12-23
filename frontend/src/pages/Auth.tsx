import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Button, Field } from "../components/ui";
import { DIETS, ALLERGENS, CITIES } from "./Profile";

function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center gap-2">
          <span className="grid h-10 w-10 place-items-center rounded-2xl bg-saffron text-white"><Sparkles size={20} aria-hidden /></span>
          <span className="font-display text-2xl font-bold">Twiggy <span className="text-saffron">Genie</span></span>
        </div>
        <div className="rounded-3xl border border-line bg-paper p-6 shadow-sm">
          <h1 className="mb-4 font-display text-xl font-bold">{title}</h1>
          {children}
        </div>
      </div>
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
    <Shell title="Welcome back">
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
    <Shell title="Create your account">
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
