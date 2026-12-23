import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { LogOut, MessageCircle, Receipt, Sparkles, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useAuth } from "../auth/AuthContext";

const link = ({ isActive }: { isActive: boolean }) =>
  `inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-sm font-medium ${isActive ? "bg-ink text-cream" : "text-ink-soft hover:bg-line/60"}`;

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
        <div className="mx-auto flex max-w-7xl items-center gap-2 px-4 py-2.5">
          <NavLink to="/" className="mr-3 flex items-center gap-2">
            <span className="grid h-8 w-8 place-items-center rounded-xl bg-saffron text-white"><Sparkles size={16} aria-hidden /></span>
            <span className="font-display text-lg font-bold tracking-tight">Twiggy <span className="text-saffron">Genie</span></span>
          </NavLink>
          <nav className="flex items-center gap-1" aria-label="Main">
            <NavLink to="/" end className={link}><MessageCircle size={16} aria-hidden /><span className="hidden sm:inline">Genie</span></NavLink>
            <NavLink to="/orders" className={link}><Receipt size={16} aria-hidden /><span className="hidden sm:inline">Orders</span></NavLink>
            <NavLink to="/profile" className={link}><UserRound size={16} aria-hidden /><span className="hidden sm:inline">Profile</span></NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            {profile && <span className="hidden text-xs text-ink-soft md:inline">{profile.city} · {profile.diet}{profile.allergens.length ? ` · no ${profile.allergens.join(", ").replace(/_/g, " ")}` : ""}</span>}
            <button onClick={async () => { await logout(); nav("/login"); }} className="rounded-xl p-2 text-ink-soft hover:bg-line/60" aria-label="Log out"><LogOut size={18} /></button>
          </div>
        </div>
      </header>
      {stale && (
        <div role="alert" data-testid="catalogue-banner" className="flex items-start gap-2 border-b border-turmeric/40 bg-turmeric-soft px-4 py-2 text-xs text-turmeric">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden /><span>{stale}</span>
        </div>
      )}
      <main className="min-h-0 flex-1"><Outlet /></main>
    </div>
  );
}
