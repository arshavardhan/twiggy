import { useState } from "react";
import { CheckCircle2, ChevronDown, Loader2, ShieldAlert, Wrench } from "lucide-react";
import type { TraceStep } from "../api/types";

// refusals by the safety layer are the system working as intended, not failures
const SAFETY = /^(DIET_|ALLERGEN_|JAIN_|OVER_BUDGET|RESTAURANT_CLOSED|HIGH_VALUE|APPROVAL_REQUIRED|DISH_UNAVAILABLE)/;
export const isBlocked = (s: TraceStep) => s.status === "error" && SAFETY.test(s.error_code ?? "");

export function ToolTrace({ steps, awaitingApproval }: { steps: TraceStep[]; awaitingApproval?: boolean }) {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;
  const blocked = steps.filter(isBlocked).length;
  const errors = steps.filter((s) => s.status === "error").length - blocked;
  return (
    <div className="mb-2 rounded-xl border border-line bg-cream/60 text-xs" data-testid="tool-trace">
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left font-medium text-ink-soft">
        <Wrench size={14} aria-hidden />
        <span>{steps.length} MCP tool call{steps.length > 1 ? "s" : ""}{blocked ? ` · ${blocked} blocked by safety checks` : ""}{errors ? ` · ${errors} failed` : ""}</span>
        {awaitingApproval && <span className="ml-1 rounded-full bg-saffron-soft px-2 py-0.5 text-saffron-dark">Waiting for approval</span>}
        <ChevronDown size={14} className={`ml-auto transition-transform ${open ? "rotate-180" : ""}`} aria-hidden />
      </button>
      <ol className={`space-y-1 px-3 pb-2 ${open ? "" : "hidden"}`}>
        {steps.map((s, i) => (
          <li key={i} className="flex items-start gap-2">
            {s.status === "running" ? <Loader2 size={14} className="mt-0.5 animate-spin text-ink-soft" aria-label="running" />
              : s.status === "ok" ? <CheckCircle2 size={14} className="mt-0.5 text-leaf" aria-label="ok" />
                : isBlocked(s) ? <ShieldAlert size={14} className="mt-0.5 text-turmeric" aria-label="blocked by safety check" />
                  : <ShieldAlert size={14} className="mt-0.5 text-chili" aria-label="error" />}
            <div className="min-w-0">
              <div><span className="font-semibold text-ink">{s.label}</span> <code className="text-ink-soft">{s.tool}</code>
                {s.duration_ms != null && <span className="text-ink-soft"> · {Math.round(s.duration_ms)} ms</span>}</div>
              {s.summary && <div className={isBlocked(s) ? "text-turmeric" : s.status === "error" ? "text-chili" : "text-ink-soft"}>{s.summary}</div>}
            </div>
          </li>
        ))}
      </ol>
      {!open && (
        <div className="flex flex-wrap gap-1 px-3 pb-2">
          {steps.map((s, i) => (
            <span key={i} className={`rounded-md px-1.5 py-0.5 ${isBlocked(s) ? "bg-turmeric-soft text-turmeric" : s.status === "error" ? "bg-chili-soft text-chili" : s.status === "running" ? "bg-line" : "bg-leaf-soft text-leaf"}`}>
              {s.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
