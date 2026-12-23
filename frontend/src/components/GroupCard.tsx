import { useState } from "react";
import { Check, Copy, ExternalLink, Users } from "lucide-react";
import { inr } from "../api/client";
import type { Group } from "../api/types";
import { Button } from "./ui";

export function GroupCard({ g, onCheckout, onRefresh, disabled }:
  { g: Group; onCheckout: () => void; onRefresh: () => void; disabled?: boolean }) {
  const [copied, setCopied] = useState(false);
  const path = `/group/${g.code}`;
  async function copy() {
    try { await navigator.clipboard.writeText(g.share_url); setCopied(true); setTimeout(() => setCopied(false), 1500); }
    catch { /* clipboard unavailable: the link is still selectable */ }
  }
  return (
    <div className="mt-2 rounded-2xl border border-line bg-paper p-4" data-testid="group-card">
      <div className="flex items-center gap-2 text-sm font-semibold"><Users size={16} className="text-saffron" aria-hidden />
        {g.title} <span className="ml-auto text-xs font-medium text-ink-soft">{g.status === "OPEN" ? "Open" : g.status.replace("_", " ").toLowerCase()}</span></div>
      <div className="mt-3 flex items-center gap-2 rounded-xl bg-cream px-3 py-2 text-xs">
        <span className="min-w-0 flex-1 truncate font-mono" title={g.share_url}>{g.share_url}</span>
        <button onClick={copy} className="inline-flex items-center gap-1 font-semibold text-saffron-dark" aria-label="Copy group link">
          {copied ? <><Check size={14} aria-hidden />Copied</> : <><Copy size={14} aria-hidden />Copy</>}
        </button>
        <a href={path} target="_blank" rel="noreferrer" className="text-ink-soft hover:text-ink" aria-label="Open group page"><ExternalLink size={14} /></a>
      </div>
      <div className="mt-3 text-xs text-ink-soft">
        {g.item_count ? `${g.item_count} item(s) · ${inr(g.subtotal)} · ${g.participants.map((p) => `${p.name} (${p.item_count})`).join(", ")}`
          : "Nobody has added anything yet. Share the link: each friend's diet and allergies are checked for their own items."}
      </div>
      {g.status === "OPEN" && (
        <div className="mt-3 flex gap-2">
          <Button variant="outline" onClick={onRefresh} disabled={disabled} className="flex-1">Who added what?</Button>
          <Button onClick={onCheckout} disabled={disabled || !g.item_count} className="flex-1">Check out</Button>
        </div>
      )}
    </div>
  );
}
