import { Bike, CheckCircle2, Circle, Clock, Radio, ShieldCheck, XCircle } from "lucide-react";
import { byRestaurant, inr, restaurantTitle } from "../api/client";
import type { Option, Order, Preview } from "../api/types";
import { Button, DietBadge, Spice } from "./ui";
import { FINAL, useLiveOrder } from "../hooks/useLiveOrder";

export function OptionsCard({ options, onPick, disabled }: { options: Option[]; onPick: (i: number) => void; disabled?: boolean }) {
  return (
    <div className="-mx-3 mt-2 flex snap-x snap-mandatory gap-2 overflow-x-auto px-3 pb-1 sm:mx-0 sm:grid sm:grid-cols-3 sm:overflow-visible sm:px-0 sm:pb-0" data-testid="options-row">
      {options.map((o, i) => (
        <button key={o.dish_id} disabled={disabled} onClick={() => onPick(i + 1)}
          className="w-[72%] shrink-0 snap-start rounded-xl border border-line bg-paper p-3 text-left transition hover:border-saffron disabled:opacity-60 sm:w-auto">
          <div className="text-xs font-medium text-ink-soft">Option {i + 1}</div>
          <div className="mt-0.5 line-clamp-2 font-semibold leading-snug">{o.name}</div>
          <div className="mt-1 truncate text-xs text-ink-soft">{o.restaurant_name}</div>
          <div className="mt-2 flex items-center justify-between">
            <span className="font-semibold">{inr(o.price)}</span>
            <span className="flex items-center gap-1 text-xs text-ink-soft"><Clock size={12} aria-hidden />{o.eta_minutes} min</span>
          </div>
          <div className="mt-2 flex items-center gap-2"><DietBadge diet={o.diet} /><Spice level={o.spice_level} /></div>
        </button>
      ))}
    </div>
  );
}

export function PreviewCard({ p, onConfirm, onHighValue, disabled, awaiting }:
  { p: Preview; onConfirm: () => void; onHighValue: () => void; disabled?: boolean; awaiting: string | null }) {
  return (
    <div className="mt-2 rounded-2xl border border-saffron/30 bg-paper p-4" data-testid="preview-card">
      <div className="flex items-center gap-2 text-sm font-semibold"><ShieldCheck size={16} className="text-leaf" aria-hidden />Order preview · {p.multi_restaurant ? `${p.restaurants?.length} restaurants` : p.restaurant.name}</div>
      {byRestaurant(p.items, p.restaurants).map((g) => (
        <div key={g.part?.restaurant_id ?? "one"} className="mt-3">
          {g.part && <div className="mb-1 flex justify-between text-xs font-semibold text-ink-soft"><span>{g.part.name}</span><span>~{g.part.eta_minutes} min · delivery {g.part.delivery_fee ? inr(g.part.delivery_fee) : "free"}</span></div>}
          <ul className="space-y-1 text-sm">
            {g.items.map((i) => (
              <li key={i.dish_id} className="flex justify-between gap-3"><span className="min-w-0 truncate">{i.name} × {i.quantity}</span><span>{inr(i.line_total)}</span></li>
            ))}
          </ul>
        </div>
      ))}
      <div className="mt-3 space-y-0.5 border-t border-line pt-2 text-xs text-ink-soft">
        <div className="flex justify-between"><span>Subtotal</span><span>{inr(p.subtotal)}</span></div>
        <div className="flex justify-between"><span>Delivery</span><span>{p.delivery_fee ? inr(p.delivery_fee) : "Free"}</span></div>
        <div className="flex justify-between"><span>Platform fee</span><span>{inr(p.platform_fee)}</span></div>
      </div>
      <div className="mt-2 flex items-center justify-between font-semibold"><span>Total</span><span className="text-lg">{inr(p.total)}</span></div>
      <div className="mt-1 flex items-center gap-1 text-xs text-ink-soft"><Bike size={12} aria-hidden /> ~{p.estimated_delivery_minutes} min</div>
      {awaiting === "approval" && (
        <Button className="mt-3 w-full" onClick={onConfirm} disabled={disabled}>Yes, place the order</Button>
      )}
      {awaiting === "hv_ack" && (
        <Button className="mt-3 w-full" onClick={onHighValue} disabled={disabled}>Confirm {inr(p.total)} (above {inr(p.high_value_threshold)})</Button>
      )}
    </div>
  );
}

const FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const LABEL: Record<string, string> = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered", CANCELLED: "Cancelled" };

export function StatusTimeline({ order }: { order: Order }) {
  const at = Object.fromEntries(order.status_history.map((h) => [h.to, h.at]));
  if (order.status === "CANCELLED") {
    return <div className="flex items-center gap-2 text-sm text-chili"><XCircle size={16} aria-hidden />Cancelled {at.CANCELLED && `at ${new Date(at.CANCELLED).toLocaleTimeString()}`}</div>;
  }
  const cur = FLOW.indexOf(order.status);
  return (
    <ol className="flex flex-col gap-2 sm:flex-row sm:gap-0" aria-label="Order status">
      {FLOW.map((s, i) => (
        <li key={s} className="flex flex-1 items-center gap-2 sm:flex-col sm:text-center">
          {i <= cur ? <CheckCircle2 size={18} className="text-leaf" aria-hidden /> : <Circle size={18} className="text-line" aria-hidden />}
          <div>
            <div className={`text-xs font-semibold ${i <= cur ? "text-ink" : "text-ink-soft"}`}>{LABEL[s]}</div>
            {at[s] && <div className="text-[11px] text-ink-soft">{new Date(at[s]).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** Order status in the chat. With `live`, it follows the order over SSE until it is delivered or cancelled. */
export function OrderCard({ o, live = false, onUpdate }: { o: Order; live?: boolean; onUpdate?: (o: Order) => void }) {
  const { order, live: streaming } = useLiveOrder(o.order_id, live && !FINAL.has(o.status), onUpdate);
  const cur = order ?? o;
  return (
    <div className="mt-2 rounded-2xl border border-line bg-paper p-4" data-testid="order-card">
      <div className="mb-3 flex items-center justify-between gap-2 text-sm">
        <span className="font-semibold">{restaurantTitle(cur)}</span>
        <span className="flex items-center gap-2 text-ink-soft">
          {streaming && !FINAL.has(cur.status) && <span className="inline-flex items-center gap-1 text-xs text-leaf" data-testid="live-badge"><Radio size={12} aria-hidden />Live</span>}
          #{cur.order_id.slice(0, 8)} · {inr(cur.total)}
        </span>
      </div>
      <StatusTimeline order={cur} />
      {!FINAL.has(cur.status) && cur.estimated_delivery_at && (
        <div className="mt-3 flex items-center gap-1 text-xs text-ink-soft"><Bike size={12} aria-hidden />
          Arriving around {new Date(cur.estimated_delivery_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
      )}
    </div>
  );
}
