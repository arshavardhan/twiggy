import { useEffect } from "react";
import { BellRing, X } from "lucide-react";
import { inr } from "../api/client";
import type { Preview } from "../api/types";
import { Button } from "./ui";

/** Pops up above the message box whenever Genie is waiting for a yes/no answer, with one-tap replies.
 *  Each button sends the same words the user could type, so the backend's approval gate is unchanged. */
export function AnswerPopup({ awaiting, preview, busy, onSend, onDismiss }: {
  awaiting: string | null; preview: Preview | null; busy: boolean;
  onSend: (text: string) => void; onDismiss: () => void;
}) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onDismiss(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onDismiss]);

  let title = "", body = "";
  let actions: { label: string; text: string; primary?: boolean }[] = [];
  if (awaiting === "approval" && preview) {
    const n = preview.restaurants?.length ?? 1;
    title = "Place this order?";
    body = `${preview.items.reduce((a, i) => a + i.quantity, 0)} item(s) from ${n > 1 ? `${n} restaurants` : preview.restaurant.name} · ${inr(preview.total)} · ~${preview.estimated_delivery_minutes} min`;
    actions = [{ label: "Place order", text: "yes, place the order", primary: true }];
  } else if (awaiting === "hv_ack" && preview) {
    title = `Confirm ${inr(preview.total)}?`;
    body = `This order is above ${inr(preview.high_value_threshold)}, so it needs a second confirmation of the amount.`;
    actions = [{ label: `Confirm ${inr(preview.total)}`, text: `confirm ₹${preview.total}`, primary: true },
      { label: "Cancel", text: "no" }];
  } else if (awaiting === "over_budget") {
    title = "Go over your budget?";
    body = "This would take the cart above your budget.";
    actions = [{ label: "Go over budget", text: "yes, go over budget", primary: true }, { label: "Keep my budget", text: "no" }];
  } else if (awaiting === "replace_cart") {
    title = "Replace your cart?";
    body = "Genie is asking before it changes what's already in your cart.";
    actions = [{ label: "Replace", text: "yes", primary: true }, { label: "Keep my cart", text: "no" }];
  } else {
    return null;
  }
  return (
    <div role="dialog" aria-modal="false" aria-labelledby="answer-title" data-testid="answer-popup"
      className="mx-3 mb-2 rounded-2xl border border-saffron/40 bg-paper p-3 shadow-lg">
      <div className="flex items-start gap-2">
        <BellRing size={16} className="mt-0.5 shrink-0 text-saffron" aria-hidden />
        <div className="min-w-0 flex-1">
          <div id="answer-title" className="text-sm font-semibold">{title}</div>
          <div className="mt-0.5 text-xs text-ink-soft">{body}</div>
        </div>
        <button onClick={onDismiss} aria-label="Close" className="text-ink-soft hover:text-ink"><X size={14} /></button>
      </div>
      <div className="mt-2 flex flex-wrap justify-end gap-2">
        {awaiting === "approval" && <Button variant="outline" onClick={onDismiss} disabled={busy}>Change something</Button>}
        {actions.map((a) => (
          <Button key={a.label} variant={a.primary ? undefined : "outline"} disabled={busy} onClick={() => onSend(a.text)}>{a.label}</Button>
        ))}
      </div>
    </div>
  );
}
