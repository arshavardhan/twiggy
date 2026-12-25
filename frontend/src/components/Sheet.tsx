import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

/** A slide-in panel for small screens: from the left (history), the right or the bottom (cart). Esc or the backdrop closes it. */
export function Sheet({ open, onClose, side = "right", title, children }:
  { open: boolean; onClose: () => void; side?: "left" | "right" | "bottom"; title: string; children: ReactNode }) {
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const back = document.activeElement as HTMLElement | null;
    panel.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); back?.focus?.(); };
  }, [open, onClose]);
  if (!open) return null;
  const pos = side === "left" ? "inset-y-0 left-0 w-[min(20rem,88vw)] rounded-r-3xl sheet-left"
    : side === "right" ? "inset-y-0 right-0 w-[min(24rem,92vw)] rounded-l-3xl sheet-right"
    : "inset-x-0 bottom-0 max-h-[85dvh] rounded-t-3xl sheet-bottom";
  return (
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-ink/40 backdrop-blur-[2px] sheet-fade" onClick={onClose} aria-hidden />
      <div ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title}
        className={`absolute flex flex-col bg-cream shadow-2xl outline-none ${pos}`}>
        <div className="flex items-center justify-between px-4 pb-2 pt-3">
          {side === "bottom" && <span className="absolute left-1/2 top-1.5 h-1 w-10 -translate-x-1/2 rounded-full bg-line" aria-hidden />}
          <h2 className="font-display text-base font-bold">{title}</h2>
          <button onClick={onClose} className="rounded-xl p-2 text-ink-soft hover:bg-line/60" aria-label={`Close ${title.toLowerCase()}`}><X size={18} /></button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">{children}</div>
      </div>
    </div>
  );
}
