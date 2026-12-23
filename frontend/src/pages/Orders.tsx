import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Bike, Radio, Receipt } from "lucide-react";
import { api, ApiError, inr, restaurantTitle, orderEvents } from "../api/client";
import type { Order } from "../api/types";
import { StatusTimeline } from "../components/Cards";
import { Badge, Button } from "../components/ui";

const tone = (s: string) => (s === "DELIVERED" ? "leaf" : s === "CANCELLED" ? "chili" : "saffron") as "leaf" | "chili" | "saffron";

export function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api.orders().then((r) => setOrders(r.orders)).catch((e) => setError(e instanceof ApiError ? e.message : "Failed to load")); }, []);
  return (
    <div className="mx-auto max-w-3xl p-4">
      <h1 className="mb-4 font-display text-2xl font-bold">Your orders</h1>
      {error && <p role="alert" className="text-sm text-chili">{error}</p>}
      {!orders && !error && <p className="text-sm text-ink-soft">Loading orders…</p>}
      {orders && !orders.length && (
        <div className="rounded-3xl border border-line bg-paper p-8 text-center text-sm text-ink-soft">
          <Receipt size={28} className="mx-auto mb-2 text-line" aria-hidden />No orders yet. <Link to="/" className="font-semibold text-saffron">Ask Genie</Link> to get started.
        </div>
      )}
      <ul className="space-y-3">
        {orders?.map((o) => (
          <li key={o.order_id}>
            <Link to={`/orders/${o.order_id}`} className="block rounded-2xl border border-line bg-paper p-4 hover:border-saffron">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold">{restaurantTitle(o)}</span><Badge tone={tone(o.status)}>{o.status.replace(/_/g, " ")}</Badge>
              </div>
              <div className="mt-1 text-sm text-ink-soft">#{o.order_id.slice(0, 8)} · {o.items.length} item(s) · {inr(o.total)} · {new Date(o.placed_at).toLocaleString()}</div>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function OrderDetail() {
  const { id = "" } = useParams();
  const [o, setO] = useState<Order | null>(null);
  const [error, setError] = useState("");
  const [live, setLive] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const ctl = new AbortController();
    // never let the initial fetch overwrite a newer live update
    api.order(id).then((x) => setO((prev) => prev ?? x)).catch((e) => setError(e instanceof ApiError ? e.message : "Not found"));
    (async () => {
      // the server ends each stream after a few minutes (serverless limit); reconnect until the order is final
      let final = false;
      for (let attempt = 0; attempt < 30 && !final && !ctl.signal.aborted; attempt++) {
        try {
          setLive(true);
          for await (const ev of orderEvents(id, ctl.signal)) {
            setO(ev);
            final = ev.status === "DELIVERED" || ev.status === "CANCELLED";
          }
        } catch { /* network drop: retry below */ }
        if (!final && !ctl.signal.aborted) await new Promise((r) => setTimeout(r, 1500));
      }
      setLive(false);
    })();
    return () => ctl.abort();
  }, [id]);

  async function cancel() {
    setBusy(true);
    try { setO(await api.cancel(id)); } catch (e) { setError(e instanceof ApiError ? e.message : "Cancel failed"); } finally { setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-3xl p-4">
      <Link to="/orders" className="mb-3 inline-flex items-center gap-1 text-sm text-ink-soft hover:text-ink"><ArrowLeft size={14} aria-hidden />All orders</Link>
      {error && <p role="alert" className="mb-3 rounded-lg bg-chili-soft px-3 py-2 text-sm text-chili">{error}</p>}
      {!o ? !error && <p className="text-sm text-ink-soft">Loading…</p> : (
        <div className="space-y-4">
          <div className="rounded-3xl border border-line bg-paper p-5">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-display text-xl font-bold">{restaurantTitle(o)}</h1>
              <Badge tone={tone(o.status)}>{o.status.replace(/_/g, " ")}</Badge>
              {live && <span className="ml-auto inline-flex items-center gap-1 text-xs text-leaf"><Radio size={12} aria-hidden />Live</span>}
            </div>
            <div className="mt-1 text-sm text-ink-soft">Order #{o.order_id.slice(0, 8)} · placed {new Date(o.placed_at).toLocaleString()}</div>
            <div className="mt-5"><StatusTimeline order={o} /></div>
            {o.status !== "CANCELLED" && o.status !== "DELIVERED" && (
              <div className="mt-4 flex items-center gap-1 text-sm text-ink-soft"><Bike size={14} aria-hidden />Estimated delivery {new Date(o.estimated_delivery_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} (~{o.eta_minutes} min)</div>
            )}
          </div>
          <div className="rounded-3xl border border-line bg-paper p-5 text-sm">
            <ul className="space-y-1">{o.items.map((i) => <li key={i.dish_id} className="flex justify-between gap-2"><span>{i.name} × {i.quantity}</span><span>{inr(i.line_total)}</span></li>)}</ul>
            <div className="mt-3 space-y-0.5 border-t border-line pt-2 text-ink-soft">
              <div className="flex justify-between"><span>Subtotal</span><span>{inr(o.subtotal)}</span></div>
              <div className="flex justify-between"><span>Delivery</span><span>{o.delivery_fee ? inr(o.delivery_fee) : "Free"}</span></div>
              <div className="flex justify-between"><span>Platform fee</span><span>{inr(o.platform_fee)}</span></div>
            </div>
            <div className="mt-2 flex justify-between text-base font-bold"><span>Total</span><span>{inr(o.total)}</span></div>
          </div>
          <div className="rounded-3xl border border-line bg-paper p-5 text-sm">
            <h2 className="mb-2 font-semibold">Status history</h2>
            <ol className="space-y-1 text-ink-soft">{o.status_history.map((h, i) => <li key={i}>{new Date(h.at).toLocaleTimeString()} — {h.from ? `${h.from} → ` : ""}{h.to} <span className="text-xs">({h.reason})</span></li>)}</ol>
          </div>
          {o.cancellable && <Button variant="danger" onClick={cancel} disabled={busy}>{busy ? "Cancelling…" : "Cancel order"}</Button>}
        </div>
      )}
    </div>
  );
}
