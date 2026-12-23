import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, ShieldAlert, X } from "lucide-react";

export type ToastKind = "success" | "info" | "warning" | "error";
export interface Toast { id: number; kind: ToastKind; title: string; detail?: string }

const Ctx = createContext<{ toast: (kind: ToastKind, title: string, detail?: string) => void }>({ toast: () => {} });

const STYLE: Record<ToastKind, { cls: string; Icon: typeof Info }> = {
  success: { cls: "border-leaf/40 bg-leaf-soft text-leaf", Icon: CheckCircle2 },
  info: { cls: "border-line bg-paper text-ink", Icon: Info },
  warning: { cls: "border-turmeric/40 bg-turmeric-soft text-turmeric", Icon: ShieldAlert },
  error: { cls: "border-chili/40 bg-chili-soft text-chili", Icon: AlertTriangle },
};

/** Small notification pop-ups (bottom right). Errors stay until closed or 8 s; others fade after 4 s. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const seq = useRef(0);
  const close = useCallback((id: number) => setItems((xs) => xs.filter((t) => t.id !== id)), []);
  const toast = useCallback((kind: ToastKind, title: string, detail?: string) => {
    const id = ++seq.current;
    setItems((xs) => [...xs.filter((t) => t.title !== title || t.detail !== detail).slice(-3), { id, kind, title, detail }]);
    setTimeout(() => close(id), kind === "error" ? 8000 : 4000);
  }, [close]);
  const value = useMemo(() => ({ toast }), [toast]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[min(92vw,360px)] flex-col gap-2" aria-live="polite">
        {items.map((t) => {
          const { cls, Icon } = STYLE[t.kind];
          return (
            <div key={t.id} role="status" data-testid="toast" data-kind={t.kind}
              className={`pointer-events-auto flex items-start gap-2 rounded-xl border px-3 py-2.5 text-sm shadow-lg ${cls}`}>
              <Icon size={16} className="mt-0.5 shrink-0" aria-hidden />
              <div className="min-w-0 flex-1"><div className="font-semibold">{t.title}</div>
                {t.detail && <div className="mt-0.5 text-xs opacity-90">{t.detail}</div>}</div>
              <button onClick={() => close(t.id)} aria-label="Dismiss notification" className="opacity-70 hover:opacity-100"><X size={14} /></button>
            </div>
          );
        })}
      </div>
    </Ctx.Provider>
  );
}

export const useToast = () => useContext(Ctx).toast;
