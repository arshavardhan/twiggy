import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Clock, Lock, Minus, Plus, ShieldCheck, Sparkles, Trash2, Users } from "lucide-react";
import { api, ApiError, inr } from "../api/client";
import type { Group, MenuDish } from "../api/types";
import { Button, DietBadge, Field, Spice } from "../components/ui";
import { ALLERGENS, DIETS } from "./Profile";

/** Public page for a shared group order. No account needed: each friend enters a name and THEIR OWN diet and
 *  allergies; the backend checks every item against the rules of the person who adds it. */

type Me = { name: string; diet: string; allergens: string[] };
const meKey = "twiggy.group.me";
const tokKey = (code: string) => `twiggy.group.tokens.${code}`;

function load<T>(k: string, fallback: T): T {
  try { const v = localStorage.getItem(k); return v ? (JSON.parse(v) as T) : fallback; } catch { return fallback; }
}
function save(k: string, v: unknown) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } }

export default function GroupPage() {
  const { code = "" } = useParams();
  const [g, setG] = useState<Group | null>(null);
  const [error, setError] = useState("");
  const [me, setMe] = useState<Me>(() => load(meKey, { name: "", diet: "veg", allergens: [] }));
  const [menu, setMenu] = useState<MenuDish[] | null>(null);
  const [tokens, setTokens] = useState<Record<string, string>>(() => load(tokKey(code), {}));
  const [qty, setQty] = useState<Record<string, number>>({});
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [showAll, setShowAll] = useState(false);

  const refresh = useCallback(async () => {
    try { setG(await api.group(code, Object.values(tokens))); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load this group order."); }
  }, [code, tokens]);

  useEffect(() => { refresh(); const t = setInterval(refresh, 5000); return () => clearInterval(t); }, [refresh]);
  useEffect(() => { save(meKey, me); }, [me]);
  useEffect(() => {
    let live = true;
    api.groupMenu(code, me.diet, me.allergens).then((m) => live && setMenu(m.dishes)).catch(() => live && setMenu([]));
    return () => { live = false; };
  }, [code, me.diet, me.allergens]);

  const visible = useMemo(() => (menu ?? []).filter((d) => showAll || d.eligible), [menu, showAll]);

  async function add(d: MenuDish) {
    if (!me.name.trim()) { setNotice("Enter your name first so the group knows whose item it is."); return; }
    setBusy(d.dish_id); setNotice("");
    try {
      const r = await api.groupAdd(code, { name: me.name.trim(), diet: me.diet, allergens: me.allergens, dish_id: d.dish_id,
        quantity: qty[d.dish_id] ?? 1 });
      const next = { ...tokens, [String(r.item_id)]: r.edit_token };
      setTokens(next); save(tokKey(code), next); setG(r.group);
      setNotice(`Added ${d.name}.`);
    } catch (e) { setNotice(e instanceof ApiError ? e.message : "Couldn't add that item."); }
    finally { setBusy(""); }
  }

  async function remove(itemId: number) {
    setBusy(String(itemId));
    try { setG(await api.groupRemove(code, itemId, tokens[String(itemId)])); }
    catch (e) { setNotice(e instanceof ApiError ? e.message : "Couldn't remove that item."); }
    finally { setBusy(""); }
  }

  if (error && !g) {
    return (
      <div className="grid min-h-full place-items-center p-4 text-center">
        <div><p role="alert" className="text-chili">{error}</p><Link to="/" className="mt-3 inline-block text-sm text-saffron">Go to Twiggy Genie</Link></div>
      </div>
    );
  }
  if (!g) return <div className="grid min-h-full place-items-center text-sm text-ink-soft">Loading group order…</div>;

  const locked = !g.is_open;
  return (
    <div className="mx-auto max-w-5xl p-4">
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <span className="grid h-10 w-10 place-items-center rounded-2xl bg-saffron text-white"><Users size={20} aria-hidden /></span>
        <div className="min-w-0">
          <h1 className="font-display text-xl font-bold">{g.title}</h1>
          <p className="text-sm text-ink-soft">{g.host_name} invited you · {g.restaurant.name}, {g.restaurant.city}</p>
        </div>
        <span className="ml-auto inline-flex items-center gap-1 text-xs text-ink-soft">
          {locked ? <><Lock size={14} aria-hidden />{g.status === "CHECKED_OUT" ? "Host checked out" : "Closed"}</>
            : <><Clock size={14} aria-hidden />Open until {new Date(g.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</>}
        </span>
      </header>

      {locked && <p className="mb-4 rounded-xl bg-turmeric-soft px-4 py-3 text-sm text-turmeric" role="status">
        This group order is {g.status === "CHECKED_OUT" ? "with the host for checkout" : "closed"}; items can't be changed.</p>}

      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <section className="space-y-4">
          {!locked && (
            <div className="rounded-2xl border border-line bg-paper p-4">
              <h2 className="mb-2 flex items-center gap-2 font-semibold"><ShieldCheck size={16} className="text-leaf" aria-hidden />About you</h2>
              <p className="mb-3 text-xs text-ink-soft">Your items are checked against <strong>your</strong> diet and allergies, not the host's.</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Your name" value={me.name} maxLength={40} onChange={(e) => setMe({ ...me, name: e.target.value })} />
                <label className="block"><span className="mb-1 block text-sm font-medium text-ink-soft">Your diet</span>
                  <select value={me.diet} onChange={(e) => setMe({ ...me, diet: e.target.value })} className="w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-sm">
                    {DIETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
              </div>
              <fieldset className="mt-3"><legend className="mb-1 text-sm font-medium text-ink-soft">Your allergies</legend>
                <div className="flex flex-wrap gap-2">{ALLERGENS.map(([v, l]) => (
                  <label key={v} className={`cursor-pointer rounded-full border px-3 py-1 text-xs ${me.allergens.includes(v) ? "border-saffron bg-saffron-soft text-saffron-dark" : "border-line"}`}>
                    <input type="checkbox" className="sr-only" checked={me.allergens.includes(v)}
                      onChange={() => setMe({ ...me, allergens: me.allergens.includes(v) ? me.allergens.filter((a) => a !== v) : [...me.allergens, v] })} />{l}
                  </label>))}</div>
              </fieldset>
            </div>
          )}

          {!locked && (
            <div className="rounded-2xl border border-line bg-paper p-4">
              <div className="mb-3 flex items-center gap-2">
                <h2 className="font-semibold">Menu</h2>
                <span className="text-xs text-ink-soft">{visible.length} {showAll ? "dishes" : "dishes you can have"}</span>
                <label className="ml-auto flex items-center gap-1 text-xs text-ink-soft"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />Show all</label>
              </div>
              {notice && <p className="mb-2 rounded-lg bg-cream px-3 py-2 text-sm" role="status">{notice}</p>}
              {!menu ? <p className="text-sm text-ink-soft">Loading menu…</p> : !visible.length ? <p className="text-sm text-ink-soft">Nothing on this menu fits your diet and allergies.</p> : (
                <ul className="divide-y divide-line">
                  {visible.map((d) => (
                    <li key={d.dish_id} className="flex flex-wrap items-center gap-3 py-2.5">
                      <div className="min-w-0 flex-1">
                        <div className="text-sm font-medium">{d.name}</div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-ink-soft">
                          <DietBadge diet={d.diet} /><Spice level={d.spice_level} /><span>{d.course}</span>
                          {!d.eligible && <span className="text-chili">{d.ineligible_reasons[0]?.message}</span>}
                        </div>
                      </div>
                      <span className="text-sm font-semibold">{inr(d.price)}</span>
                      {d.eligible && (
                        <div className="flex items-center gap-1">
                          <button aria-label={`Fewer ${d.name}`} onClick={() => setQty({ ...qty, [d.dish_id]: Math.max(1, (qty[d.dish_id] ?? 1) - 1) })} className="rounded-lg border border-line p-1"><Minus size={12} /></button>
                          <span className="w-5 text-center text-sm">{qty[d.dish_id] ?? 1}</span>
                          <button aria-label={`More ${d.name}`} onClick={() => setQty({ ...qty, [d.dish_id]: Math.min(10, (qty[d.dish_id] ?? 1) + 1) })} className="rounded-lg border border-line p-1"><Plus size={12} /></button>
                          <Button className="ml-1 px-3 py-1.5" onClick={() => add(d)} disabled={busy === d.dish_id}>Add</Button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>

        <aside className="h-fit rounded-2xl border border-line bg-paper p-4" aria-label="Group cart" data-testid="group-cart">
          <h2 className="mb-2 font-semibold">Group cart</h2>
          {!g.items.length ? <p className="text-sm text-ink-soft">Nothing yet. Be the first to add something!</p> : (
            <ul className="space-y-2 text-sm">
              {g.items.map((i) => (
                <li key={i.item_id} className="flex items-start gap-2">
                  <div className="min-w-0 flex-1"><div className="font-medium">{i.name} × {i.quantity}</div>
                    <div className="text-xs text-ink-soft">for {i.participant_name}</div></div>
                  <span>{inr(i.line_total)}</span>
                  {i.mine && !locked && <button aria-label={`Remove ${i.name}`} onClick={() => remove(i.item_id)} disabled={busy === String(i.item_id)} className="text-ink-soft hover:text-chili"><Trash2 size={14} /></button>}
                </li>
              ))}
            </ul>
          )}
          <div className="mt-3 flex justify-between border-t border-line pt-2 text-sm font-semibold"><span>Subtotal</span><span>{inr(g.subtotal)}</span></div>
          <p className="mt-2 text-xs text-ink-soft">{g.participants.length} {g.participants.length === 1 ? "person" : "people"} · the host reviews the total and confirms the order.</p>
          <Link to="/" className="mt-3 inline-flex items-center gap-1 text-xs text-saffron"><Sparkles size={12} aria-hidden />Twiggy Genie</Link>
        </aside>
      </div>
    </div>
  );
}
