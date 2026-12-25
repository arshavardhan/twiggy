import { AlertTriangle, Bike, Minus, Plus, ShoppingBag, Trash2 } from "lucide-react";
import { byRestaurant, inr } from "../api/client";
import type { Cart } from "../api/types";
import { DietBadge, Spice } from "./ui";

export function CartPanel({ cart, loading, onQty, onRemove, busy, bare }:
  { cart: Cart | null; loading: boolean; onQty: (id: string, q: number) => void; onRemove: (id: string) => void; busy?: boolean; bare?: boolean }) {
  return (
    <aside aria-label="Cart" className="flex h-full flex-col rounded-2xl border border-line bg-paper" data-testid="cart-panel">
      <div className={`items-center gap-2 border-b border-line px-4 py-3 ${bare ? "hidden" : "flex"}`}>
        <ShoppingBag size={18} aria-hidden /><h2 className="font-display text-base font-bold">Your cart</h2>
        {cart && !cart.is_empty && <span className="ml-auto text-xs text-ink-soft">v{cart.cart_version}</span>}
      </div>
      {loading && !cart ? <div className="p-4 text-sm text-ink-soft">Loading cart…</div>
        : !cart || cart.is_empty ? (
          <div className="flex flex-1 flex-col items-center justify-center p-6 text-center text-sm text-ink-soft">
            <ShoppingBag size={28} className="mb-2 text-line" aria-hidden />Your cart is empty. Ask Genie for something tasty.
          </div>
        ) : (
          <div className="flex flex-1 flex-col overflow-hidden">
            {!cart.multi_restaurant && <div className="px-4 pt-3 text-sm font-semibold">{cart.restaurant?.name}</div>}
            <div className="flex-1 overflow-y-auto px-4 py-3">
              {byRestaurant(cart.items, cart.restaurants).map((g) => (
                <section key={g.part?.restaurant_id ?? "one"} className="mb-3" aria-label={g.part?.name ?? cart.restaurant?.name ?? "Cart"}>
                  {g.part && (
                    <div className="mb-2 flex items-baseline justify-between gap-2 border-b border-line pb-1 text-sm">
                      <span className="font-semibold">{g.part.name}</span>
                      <span className="shrink-0 text-[11px] text-ink-soft">~{g.part.eta_minutes} min · delivery {g.part.delivery_fee ? inr(g.part.delivery_fee) : "free"}</span>
                    </div>
                  )}
                  <ul className="space-y-3">
                  {g.items.map((i) => (
                    <li key={i.dish_id} className="text-sm">
                      <div className="flex justify-between gap-2"><span className="font-medium leading-snug">{i.name}</span><span>{inr(i.line_total)}</span></div>
                      <div className="mt-1 flex flex-wrap items-center gap-2">
                        <DietBadge diet={i.diet} /><Spice level={i.spice_level} />
                        {i.allergens && i.allergens.length > 0 && <span className="text-[11px] text-ink-soft">contains {i.allergens.join(", ").replace(/_/g, " ")}</span>}
                      </div>
                      <div className="mt-1.5 flex items-center gap-1">
                        <button aria-label={`Decrease ${i.name}`} disabled={busy} onClick={() => i.quantity > 1 ? onQty(i.dish_id, i.quantity - 1) : onRemove(i.dish_id)} className="rounded-lg border border-line p-1.5 hover:bg-cream lg:p-1"><Minus size={12} /></button>
                        <span className="w-6 text-center text-sm" aria-label="quantity">{i.quantity}</span>
                        <button aria-label={`Increase ${i.name}`} disabled={busy} onClick={() => onQty(i.dish_id, i.quantity + 1)} className="rounded-lg border border-line p-1.5 hover:bg-cream lg:p-1"><Plus size={12} /></button>
                        <button aria-label={`Remove ${i.name}`} disabled={busy} onClick={() => onRemove(i.dish_id)} className="ml-auto rounded-lg p-1 text-ink-soft hover:text-chili"><Trash2 size={14} /></button>
                      </div>
                    </li>
                  ))}
                  </ul>
                </section>
              ))}
            </div>
            {cart.warnings.length > 0 && (
              <div className="mx-4 mb-2 rounded-xl bg-chili-soft p-2 text-xs text-chili" role="alert">
                {cart.warnings.map((w, k) => <div key={k} className="flex gap-1"><AlertTriangle size={12} className="mt-0.5 shrink-0" aria-hidden />{w.message}</div>)}
              </div>
            )}
            <div className="space-y-1 border-t border-line px-4 py-3 text-sm">
              <div className="flex justify-between text-ink-soft"><span>Subtotal</span><span>{inr(cart.subtotal)}</span></div>
              <div className="flex justify-between text-ink-soft"><span>Delivery{cart.multi_restaurant ? ` (${cart.restaurants?.length} restaurants)` : ""}</span><span>{cart.delivery_fee ? inr(cart.delivery_fee) : "Free"}</span></div>
              <div className="flex justify-between text-ink-soft"><span>Platform fee</span><span>{inr(cart.platform_fee)}</span></div>
              <div className="flex justify-between pt-1 text-base font-bold"><span>Total</span><span data-testid="cart-total">{inr(cart.total)}</span></div>
              {cart.estimated_delivery_minutes != null && <div className="flex items-center gap-1 text-xs text-ink-soft"><Bike size={12} aria-hidden />{cart.multi_restaurant ? "Everything arrives" : "Delivery"} in ~{cart.estimated_delivery_minutes} min</div>}
              {cart.applied_allergens && cart.applied_allergens.length > 0 && <div className="text-xs text-ink-soft">Avoiding: {cart.applied_allergens.join(", ").replace(/other:/g, "").replace(/_/g, " ")}</div>}
              {cart.requires_high_value_ack && <div className="text-xs font-medium text-turmeric">Above ₹2,000: needs an extra confirmation.</div>}
            </div>
          </div>
        )}
    </aside>
  );
}
