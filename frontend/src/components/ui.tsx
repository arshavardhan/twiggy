import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from "react";
import { Fragment } from "react";
import { Leaf, Egg, Drumstick, Flame } from "lucide-react";

export function Button({ variant = "primary", className = "", ...p }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ghost" | "outline" | "danger" }) {
  const v = {
    primary: "bg-saffron text-white hover:bg-saffron-dark disabled:bg-saffron/50",
    ghost: "text-ink-soft hover:bg-line/60",
    outline: "border border-line bg-paper hover:border-ink-soft/40",
    danger: "border border-chili/30 text-chili hover:bg-chili-soft",
  }[variant];
  return <button {...p} className={`inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition-colors disabled:cursor-not-allowed ${v} ${className}`} />;
}

export function Field({ label, error, ...p }: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-ink-soft">{label}</span>
      <input {...p} className="w-full rounded-xl border border-line bg-paper px-3 py-2.5 text-sm outline-none focus:border-saffron" />
      {error && <span className="mt-1 block text-xs text-chili">{error}</span>}
    </label>
  );
}

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "leaf" | "chili" | "turmeric" | "saffron"; children: ReactNode }) {
  const t = {
    neutral: "bg-line/70 text-ink-soft", leaf: "bg-leaf-soft text-leaf", chili: "bg-chili-soft text-chili",
    turmeric: "bg-turmeric-soft text-turmeric", saffron: "bg-saffron-soft text-saffron-dark",
  }[tone];
  return <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${t}`}>{children}</span>;
}

export function DietBadge({ diet }: { diet: string }) {
  if (diet === "veg") return <Badge tone="leaf"><Leaf size={12} aria-hidden /> Veg</Badge>;
  if (diet === "egg") return <Badge tone="turmeric"><Egg size={12} aria-hidden /> Egg</Badge>;
  if (diet === "nonveg") return <Badge tone="chili"><Drumstick size={12} aria-hidden /> Non-veg</Badge>;
  return <Badge>Unverified</Badge>;
}

export function Spice({ level }: { level: number | null }) {
  if (level == null) return <span className="text-xs text-ink-soft">spice n/a</span>;
  // dataset scale 0..5
  const label = ["Not spicy", "Mild", "Medium", "Spicy", "Very spicy", "Extra hot"][Math.max(0, Math.min(5, level))];
  return (
    <span className="inline-flex items-center gap-0.5 text-xs text-ink-soft" title={`${label} (${level}/5)`} aria-label={label}>
      {[1, 2, 3, 4, 5].map((i) => <Flame key={i} size={11} className={i <= level ? "text-saffron" : "text-line"} aria-hidden />)}
    </span>
  );
}

export function Dots() {
  return <span className="inline-flex gap-1" aria-label="Loading"><span className="dot h-1.5 w-1.5 rounded-full bg-ink-soft" /><span className="dot h-1.5 w-1.5 rounded-full bg-ink-soft" /><span className="dot h-1.5 w-1.5 rounded-full bg-ink-soft" /></span>;
}

/** Minimal, safe markdown: **bold**, `code`, line breaks. Never uses innerHTML. */
export function Md({ text }: { text: string }) {
  return (
    <div className="md whitespace-pre-wrap leading-relaxed">
      {text.split("\n").map((line, i) => (
        <Fragment key={i}>
          {i > 0 && "\n"}
          {line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, j) =>
            part.startsWith("**") && part.endsWith("**") ? <strong key={j}>{part.slice(2, -2)}</strong>
              : part.startsWith("`") && part.endsWith("`") ? <code key={j}>{part.slice(1, -1)}</code>
                : <Fragment key={j}>{part}</Fragment>)}
        </Fragment>
      ))}
    </div>
  );
}
