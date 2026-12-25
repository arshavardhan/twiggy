import { useState, type FormEvent } from "react";
import { Check, CheckCircle2, ShieldCheck } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { Diet } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Button, Field } from "../components/ui";
import { ConnectAssistant } from "../components/ConnectAssistant";

export const DIETS: [Diet, string][] = [["veg", "Vegetarian"], ["eggetarian", "Eggetarian"], ["jain", "Jain"], ["nonveg", "Non-vegetarian"]];
// the allergens the menu data records (dishes.json), plus fish which is known from dish names ("Fish Fry")
export const ALLERGENS: [string, string][] = [["peanut", "Peanut"], ["tree_nut", "Tree nuts"], ["dairy", "Dairy"],
  ["gluten", "Gluten"], ["egg", "Egg"], ["soy", "Soy"], ["shellfish", "Shellfish"], ["fish", "Fish"]];
export const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];

export default function Profile() {
  const { profile, setProfile } = useAuth();
  const [f, setF] = useState(() => ({ name: profile?.name ?? "", address: profile?.address ?? "", city: profile?.city ?? "Hyderabad",
    diet: profile?.diet ?? "veg", default_budget: profile?.default_budget ?? 500, preferences: profile?.preferences ?? "" }));
  const [allergens, setAllergens] = useState<string[]>(profile?.allergens ?? []);
  const [state, setState] = useState<"idle" | "saving" | "saved" | string>("idle");
  if (!profile) return null;
  async function submit(e: FormEvent) {
    e.preventDefault(); setState("saving");
    try { setProfile(await api.updateProfile({ ...f, default_budget: Number(f.default_budget), allergens } as never)); setState("saved"); }
    catch (err) { setState(err instanceof ApiError ? err.message : "Could not save"); }
  }
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => { setF({ ...f, [k]: e.target.value }); setState("idle"); };
  return (
    <div className="mx-auto max-w-6xl p-4 sm:p-6">
      <div className="mb-5">
        <h1 className="font-display text-2xl font-bold">Your food profile</h1>
        <p className="text-sm text-ink-soft">Genie and every connected assistant apply these rules in the backend. Changing diet or allergies cancels any pending order preview.</p>
      </div>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
      <form onSubmit={submit} className="space-y-5 rounded-3xl border border-line bg-paper p-5 shadow-sm sm:p-6">
        <div className="flex items-center gap-3 border-b border-line pb-4">
          <span className="grid h-10 w-10 place-items-center rounded-2xl bg-leaf-soft text-leaf"><ShieldCheck size={20} aria-hidden /></span>
          <div><h2 className="font-display text-lg font-bold">Food rules</h2>
            <p className="text-xs text-ink-soft">Checked on every cart change, preview and order.</p></div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name" value={f.name} onChange={set("name")} />
          <label className="block"><span className="mb-1 block text-sm font-medium text-ink-soft">City</span>
            <select value={f.city} onChange={set("city")} className="w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-sm">
              {(CITIES.includes(f.city) ? CITIES : [f.city, ...CITIES]).map((c) => <option key={c}>{c}</option>)}</select></label>
        </div>
        <Field label="Address" value={f.address} onChange={set("address")} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Default budget per order (₹50 – ₹1,00,000)" type="number" min={50} max={100000} value={f.default_budget} onChange={set("default_budget")} />
        </div>
        <fieldset>
          <legend className="mb-1.5 text-sm font-medium text-ink-soft">Diet</legend>
          <div role="radiogroup" aria-label="Diet" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {DIETS.map(([v, l]) => (
              <button key={v} type="button" role="radio" aria-checked={f.diet === v} onClick={() => { setF({ ...f, diet: v }); setState("idle"); }}
                className={`rounded-xl border px-3 py-2.5 text-sm font-medium transition ${f.diet === v ? "border-ink bg-ink text-cream" : "border-line bg-paper hover:border-ink-soft/40"}`}>{l}</button>
            ))}
          </div>
        </fieldset>
        <fieldset><legend className="mb-1.5 text-sm font-medium text-ink-soft">Allergies <span className="font-normal">· never in your orders</span></legend>
          <div className="flex flex-wrap gap-2">{ALLERGENS.map(([v, l]) => (
            <label key={v} className={`inline-flex cursor-pointer items-center gap-1 rounded-full border px-3.5 py-1.5 text-sm transition ${allergens.includes(v) ? "border-chili/40 bg-chili-soft font-medium text-chili" : "border-line bg-paper hover:border-ink-soft/40"}`}>
              <input type="checkbox" className="sr-only" checked={allergens.includes(v)} onChange={() => { setAllergens(allergens.includes(v) ? allergens.filter((a) => a !== v) : [...allergens, v]); setState("idle"); }} />
              {allergens.includes(v) && <Check size={14} aria-hidden />}{l}
            </label>))}
            {allergens.filter((a) => a.startsWith("other:")).map((a) => (
              <button key={a} type="button" onClick={() => { setAllergens(allergens.filter((x) => x !== a)); setState("idle"); }}
                className="rounded-full border border-turmeric bg-turmeric-soft px-3 py-1 text-xs text-turmeric" title="Remove"
                aria-label={`Remove ${a.slice(6)}`}>{a.slice(6)} ✕</button>))}
          </div>
          {allergens.some((a) => a.startsWith("other:")) && (
            <p className="mt-2 text-xs text-turmeric" data-testid="untracked-note">
              The menu data doesn't record {allergens.filter((a) => a.startsWith("other:")).map((a) => a.slice(6)).join(", ")},
              so Genie can't confirm any dish is free of it and won't suggest dishes for you. Remove it if it isn't a strict allergy.
            </p>)}
        </fieldset>
        <label className="block"><span className="mb-1 block text-sm font-medium text-ink-soft">Other preferences</span>
          <textarea value={f.preferences} onChange={set("preferences")} rows={2} className="w-full rounded-xl border border-line px-3 py-2 text-sm" /></label>
        <div className="flex items-center gap-3">
          <Button type="submit" className="px-6" disabled={state === "saving"}>{state === "saving" ? "Saving…" : "Save profile"}</Button>
          {state === "saved" && <span className="flex items-center gap-1 text-sm text-leaf"><CheckCircle2 size={16} aria-hidden />Saved</span>}
          {!["idle", "saving", "saved"].includes(state) && <span role="alert" className="text-sm text-chili">{state}</span>}
        </div>
      </form>
      <div className="lg:sticky lg:top-4"><ConnectAssistant /></div>
      </div>
    </div>
  );
}
