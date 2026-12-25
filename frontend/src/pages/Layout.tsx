import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { LogOut, MessageCircle, Receipt, ShieldCheck, Sparkles, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import type { Profile } from "../api/types";

const DIET_LABEL: Record<string, string> = { veg: "Veg", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };

/** The rules Genie applies on every order, always in view. */
export function ProfileBadge({ profile }: { profile: Profile }) {
  const allergies = profile.allergens.map((a) => a.replace(/^other:/, "").replace(/_/g, " "));
  const budget = profile.default_budget ? ` · ₹${Number(profile.default_budget).toLocaleString("en-IN")}` : "";
  const diet = DIET_LABEL[profile.diet] ?? profile.diet;
  return (
    <NavLink to="/profile" data-testid="profile-badge" title="Your food rules — edit in Profile"
      aria-label={`Your food rules: ${diet}${allergies.length ? `, no ${allergies.join(", ")}` : ""}${budget ? `, budget ${budget.slice(3)}` : ""}. Edit in Profile`}
      className="inline-flex min-w-0 max-w-[22rem] items-center gap-1.5 rounded-full border border-leaf/25 bg-leaf-soft px-2.5 py-1 text-xs font-medium text-leaf hover:border-leaf/50 sm:px-3">
      <ShieldCheck size={13} className="shrink-0" aria-hidden />
      <span className="truncate">{diet}<span className="hidden sm:inline">{allergies.length ? ` · no ${allergies.join(", ")}` : ""}</span>{budget}</span>
    </NavLink>
  );
}

const tab = ({ isActive }: { isActive: boolean }) =>
  `flex flex-1 flex-col items-center gap-0.5 rounded-xl py-1.5 text-[11px] font-medium ${isActive ? "text-saffron" : "text-ink-soft"}`;
const link = ({ isActive }: { isActive: boolean }) =>
  `inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-sm font-medium ${isActive ? "bg-paper text-ink shadow-sm" : "text-ink-soft hover:text-ink"}`;

export default function Layout() {
  const { profile, logout } = useAuth();
  const nav = useNavigate();
  const [stale, setStale] = useState<string | null>(null);
  useEffect(() => {
    // Genie must serve only the official dataset; say so loudly if the database holds anything else
    fetch("/api/health").then((r) => r.json()).then((h) => {
      const c = h?.catalogue;
      if (c && c.official === false)
        setStale(`The database isn't the official dataset (${c.restaurants} restaurants, ${c.extra_restaurants} not in the dataset, ${c.dishes} dishes). ${c.fix ?? ""}`);
    }).catch(() => {});
  }, []);
  return (
    <div className="flex h-full flex-col">
      <header className="border-b border-line bg-paper/80 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center gap-2 px-3 py-2 sm:px-4 sm:py-2.5">
          <NavLink to="/" className="mr-1 flex shrink-0 items-center gap-2 sm:mr-3" aria-label="Twiggy Genie home">
            <span className="grid h-8 w-8 place-items-center rounded-xl bg-saffron text-white"><Sparkles size={16} aria-hidden /></span>
            <span className="hidden whitespace-nowrap font-display text-lg font-bold tracking-tight min-[400px]:inline">Twiggy <span className="text-saffron">Genie</span></span>
          </NavLink>
          {profile && <ProfileBadge profile={profile} />}
          <nav className="ml-auto hidden items-center gap-1 rounded-2xl border border-line bg-cream/70 p-1 md:flex" aria-label="Main">
            <NavLink to="/" end className={link}><MessageCircle size={16} aria-hidden />Genie</NavLink>
            <NavLink to="/orders" className={link}><Receipt size={16} aria-hidden />Orders</NavLink>
            <NavLink to="/profile" className={link}><UserRound size={16} aria-hidden />Profile</NavLink>
          </nav>
          <div className="ml-auto flex shrink-0 items-center gap-3 md:ml-2">
            {profile && <span className="hidden text-xs text-ink-soft lg:inline">{profile.city}</span>}
            <button onClick={async () => { await logout(); nav("/login"); }} className="rounded-xl p-2 text-ink-soft hover:bg-line/60" aria-label="Log out"><LogOut size={18} /></button>
          </div>
        </div>
      </header>
      {stale && (
        <div role="alert" data-testid="catalogue-banner" className="flex items-start gap-2 border-b border-turmeric/40 bg-turmeric-soft px-4 py-2 text-xs text-turmeric">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden /><span>{stale}</span>
        </div>
      )}
      <main className="min-h-0 flex-1 overflow-y-auto"><Outlet /></main>
      <nav className="flex border-t border-line bg-paper/95 px-2 pb-[max(0.25rem,env(safe-area-inset-bottom))] pt-1 backdrop-blur md:hidden" aria-label="Main" data-testid="tab-bar">
        <NavLink to="/" end className={tab}><MessageCircle size={20} aria-hidden />Genie</NavLink>
        <NavLink to="/orders" className={tab}><Receipt size={20} aria-hidden />Orders</NavLink>
        <NavLink to="/profile" className={tab}><UserRound size={20} aria-hidden />Profile</NavLink>
      </nav>
    </div>
  );
}
