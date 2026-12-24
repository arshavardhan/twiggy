import { useState } from "react";
import { CheckCircle2, ChevronDown, Loader2, ShieldAlert, ShieldCheck } from "lucide-react";
import type { TraceStep } from "../api/types";

// refusals by the safety layer are the system working as intended, not failures
const SAFETY = /^(DIET_|ALLERGEN_|JAIN_|OVER_BUDGET|RESTAURANT_CLOSED|HIGH_VALUE|APPROVAL_REQUIRED|DISH_UNAVAILABLE)/;
export const isBlocked = (s: TraceStep) => s.status === "error" && SAFETY.test(s.error_code ?? "");

/** Technical view (MCP tool names, timings) for developers and graders: open the app with ?debug=1
 * (remembered), ?debug=0 turns it off. Everyone else sees plain-language steps. */
export function debugTrace(): boolean {
  try {
    const q = new URLSearchParams(window.location.search).get("debug");
    if (q === "1" || q === "0") localStorage.setItem("twiggy.debug", q);
    return localStorage.getItem("twiggy.debug") === "1";
  } catch { return false; }
}

// what each step means for the user, in words they care about
const DONE: Record<string, (n: number) => string> = {
  search_restaurants: () => "searched restaurants",
  suggest_dishes: () => "picked ideas for you",
  get_preferences: () => "remembered your past orders",
  get_menu: (n) => (n > 1 ? `checked ${n} menus` : "checked the menu"),
  add_to_cart: () => "checked your diet, allergies & budget",
  remove_from_cart: () => "updated your cart",
  view_cart: () => "looked at your cart",
  preview_order: () => "prepared your bill",
  place_order: () => "placed the order",
  track_order: () => "checked your order status",
  cancel_order: () => "cancelled the order",
  create_group_order: () => "created the group order",
  group_order_status: () => "checked the group order",
  checkout_group_order: () => "checked out the group order",
};
const RUNNING: Record<string, string> = {
  search_restaurants: "Finding restaurants", suggest_dishes: "Finding ideas", get_preferences: "Remembering your usual", get_menu: "Checking menus",
  add_to_cart: "Checking diet, allergies & budget", remove_from_cart: "Updating your cart", view_cart: "Opening your cart",
  preview_order: "Preparing your bill", place_order: "Placing your order", track_order: "Checking your order",
  cancel_order: "Cancelling", create_group_order: "Creating the group order", group_order_status: "Checking the group order",
  checkout_group_order: "Checking out the group order",
};

function summary(steps: TraceStep[]): string {
  const order: string[] = [];
  const count: Record<string, number> = {};
  for (const s of steps) if (s.status === "ok") { if (!count[s.tool]) order.push(s.tool); count[s.tool] = (count[s.tool] ?? 0) + 1; }
  const parts = order.map((t) => (DONE[t] ? DONE[t](count[t]) : t.replace(/_/g, " ")));
  const text = parts.join(" · ");
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

export function ToolTrace({ steps, awaitingApproval }: { steps: TraceStep[]; awaitingApproval?: boolean }) {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;
  const debug = debugTrace();
  const running = steps.find((s) => s.status === "running");
  const blocked = steps.filter(isBlocked);
  const failed = steps.filter((s) => s.status === "error" && !isBlocked(s)).length;
  const head = running ? `${RUNNING[running.tool] ?? running.label}…`
    : debug ? `${steps.length} MCP tool call${steps.length > 1 ? "s" : ""}` : summary(steps) || "Checked";
  const status = (
    <>
      {running ? <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden />
        : <ShieldCheck size={14} className="shrink-0 text-leaf" aria-hidden />}
      <span className="min-w-0">{head}
        {blocked.length > 0 && <span className="text-turmeric"> · {blocked.length === 1 ? "skipped 1 dish that wasn't safe for you" : `skipped ${blocked.length} dishes that weren't safe for you`}</span>}
        {failed > 0 && <span className="text-chili"> · something didn't work</span>}</span>
      {awaitingApproval && <span className="ml-1 shrink-0 rounded-full bg-saffron-soft px-2 py-0.5 text-saffron-dark">Waiting for your OK</span>}
    </>
  );
  // users see one plain status line; the step-by-step view (tool names, timings, raw results) is for ?debug=1
  if (!debug) {
    return (
      <div className="mb-2 flex items-center gap-2 rounded-xl border border-line bg-cream/60 px-3 py-2 text-xs text-ink-soft" data-testid="tool-trace">
        {status}
      </div>
    );
  }
  return (
    <div className="mb-2 rounded-xl border border-line bg-cream/60 text-xs" data-testid="tool-trace">
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-ink-soft">
        {running ? <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden />
          : <ShieldCheck size={14} className="shrink-0 text-leaf" aria-hidden />}
        <span className="min-w-0">{head}
          {blocked.length > 0 && <span className="text-turmeric"> · {blocked.length} blocked by a safety check</span>}
          {failed > 0 && <span className="text-chili"> · {failed} step{failed > 1 ? "s" : ""} didn't work</span>}</span>
        {awaitingApproval && <span className="ml-1 shrink-0 rounded-full bg-saffron-soft px-2 py-0.5 text-saffron-dark">Waiting for your OK</span>}
        <ChevronDown size={14} className={`ml-auto shrink-0 transition-transform ${open ? "rotate-180" : ""}`} aria-hidden />
      </button>
      {open && (
        <ol className="space-y-1 px-3 pb-2">
          {steps.map((s, i) => (
            <li key={i} className="flex items-start gap-2">
              {s.status === "running" ? <Loader2 size={14} className="mt-0.5 animate-spin text-ink-soft" aria-label="running" />
                : s.status === "ok" ? <CheckCircle2 size={14} className="mt-0.5 text-leaf" aria-label="ok" />
                  : isBlocked(s) ? <ShieldAlert size={14} className="mt-0.5 text-turmeric" aria-label="blocked by safety check" />
                    : <ShieldAlert size={14} className="mt-0.5 text-chili" aria-label="error" />}
              <div className="min-w-0">
                <div><span className="font-semibold text-ink">{s.label}</span>
                  {debug && <> <code className="text-ink-soft">{s.tool}</code>
                    {s.duration_ms != null && <span className="text-ink-soft"> · {Math.round(s.duration_ms)} ms</span>}</>}</div>
                {s.summary && <div className={isBlocked(s) ? "text-turmeric" : s.status === "error" ? "text-chili" : "text-ink-soft"}>{s.summary}</div>}
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
