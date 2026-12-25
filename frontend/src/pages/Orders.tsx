import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Bike, Radio, Receipt } from "lucide-react";
import { api, ApiError, inr, restaurantTitle } from "../api/client";
import type { Order } from "../api/types";
import { StatusTimeline } from "../components/Cards";
import { Badge, Button } from "../components/ui";
import { useLiveOrder } from "../hooks/useLiveOrder";

const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const clock = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
const LABEL: Record<string, string> = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing", OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered", CANCELLED: "Cancelled" };
const label = (s: string) => LABEL[s] ?? s.replace(/_/g, " ").toLowerCase();
const tone = (s: string) => (s === "DELIVERED" ? "leaf" : s === "CANCELLED" ? "chili" : "saffron") as "leaf" | "chili" | "saffron";

export function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api.orders().then((r) => setOrders(r.orders)).catch((e) => setError(e instanceof ApiError ? e.message : "Failed to load")); }, []);
  return (
    <div className="mx-auto max-w-5xl p-3 sm:p-6">
      <div className="mb-4 flex items-baseline justify-between gap-2">
        <h1 className="font-display text-2xl font-bold">Your orders</h1>
        {orders && orders.length > 0 && <span className="text-sm text-ink-soft">{orders.length} order{orders.length === 1 ? "" : "s"}</span>}
      </div>
      {error && <p role="alert" className="text-sm text-chili">{error}</p>}
      {!orders && !error && <p className="text-sm text-ink-soft">Loading orders…</p>}
      {orders && !orders.length && (
        <div className="rounded-3xl border border-line bg-paper p-8 text-center text-sm text-ink-soft">
          <Receipt size={28} className="mx-auto mb-2 text-line" aria-hidden />No orders yet. <Link to="/" className="font-semibold text-saffron">Ask Genie</Link> to get started.
        </div>
      )}
      <ul className="grid gap-3 md:grid-cols-2">
        {orders?.map((o) => (
          <li key={o.order_id}>
            <Link to={`/orders/${o.order_id}`} className="flex h-full gap-3 rounded-2xl border border-line bg-paper p-4 transition hover:border-saffron hover:shadow-sm">
              <span className={`grid h-11 w-11 shrink-0 place-items-center rounded-2xl ${o.status === "DELIVERED" ? "bg-leaf-soft text-leaf" : o.status === "CANCELLED" ? "bg-chili-soft text-chili" : "bg-saffron-soft text-saffron"}`}>
                {o.status === "OUT_FOR_DELIVERY" ? <Bike size={20} aria-hidden /> : <Receipt size={20} aria-hidden />}</span>
              <span className="min-w-0 flex-1">
                <span className="flex items-start justify-between gap-2">
                  <span className="min-w-0 truncate font-semibold">{restaurantTitle(o)}</span><Badge tone={tone(o.status)}>{label(o.status)}</Badge>
                </span>
                <span className="mt-0.5 block truncate text-sm text-ink-soft">{o.items.map((i) => `${i.name} × ${i.quantity}`).join(", ")}</span>
                <span className="mt-1 flex justify-between gap-2 text-xs text-ink-soft"><span>{when(o.placed_at)} · #{o.order_id.slice(0, 8)}</span><span className="font-semibold text-ink">{inr(o.total)}</span></span>
              </span>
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
  const [busy, setBusy] = useState(false);
  const { order: liveOrder, live } = useLiveOrder(id);

  useEffect(() => {
    // never let the initial fetch overwrite a newer live update
    api.order(id).then((x) => setO((prev) => prev ?? x)).catch((e) => setError(e instanceof ApiError ? e.message : "Not found"));
  }, [id]);
  useEffect(() => { if (liveOrder) setO(liveOrder); }, [liveOrder]);

  async function cancel() {
    setBusy(true);
    try { setO(await api.cancel(id)); } catch (e) { setError(e instanceof ApiError ? e.message : "Cancel failed"); } finally { setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-5xl p-3 sm:p-6">
      <Link to="/orders" className="mb-3 inline-flex items-center gap-1 text-sm text-ink-soft hover:text-ink"><ArrowLeft size={14} aria-hidden />All orders</Link>
      {error && <p role="alert" className="mb-3 rounded-lg bg-chili-soft px-3 py-2 text-sm text-chili">{error}</p>}
      {!o ? !error && <p className="text-sm text-ink-soft">Loading…</p> : (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
          <div className="space-y-4">
          <div className="rounded-3xl border border-line bg-paper p-4 sm:p-5">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-display text-xl font-bold">{restaurantTitle(o)}</h1>
              <Badge tone={tone(o.status)}>{label(o.status)}</Badge>
              {live && <span className="ml-auto inline-flex items-center gap-1 text-xs text-leaf"><Radio size={12} aria-hidden />Live</span>}
            </div>
            <div className="mt-1 text-sm text-ink-soft">Order #{o.order_id.slice(0, 8)} · placed {when(o.placed_at)}</div>
            <div className="mt-5"><StatusTimeline order={o} /></div>
            {o.status !== "CANCELLED" && o.status !== "DELIVERED" && (
              <div className="mt-4 flex items-center gap-1 text-sm text-ink-soft"><Bike size={14} aria-hidden />Estimated delivery {clock(o.estimated_delivery_at)} (~{o.eta_minutes} min)</div>
            )}
          </div>
          <div className="rounded-3xl border border-line bg-paper p-4 text-sm sm:p-5">
            <h2 className="mb-2 font-semibold">Updates</h2>
            <ol className="relative space-y-2 border-l border-line pl-4 text-ink-soft">{o.status_history.map((h, i) => (
              <li key={i} className="relative"><span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-saffron" aria-hidden />
                <span className="font-medium text-ink">{label(h.to)}</span> · {clock(h.at)}</li>))}</ol>
          </div>
          </div>
          <div className="space-y-4 lg:sticky lg:top-4">
          <div className="rounded-3xl border border-line bg-paper p-4 text-sm sm:p-5">
            <h2 className="mb-2 font-semibold">Bill</h2>
            <ul className="space-y-1">{o.items.map((i) => <li key={i.dish_id} className="flex justify-between gap-2"><span>{i.name} × {i.quantity}</span><span>{inr(i.line_total)}</span></li>)}</ul>
            <div className="mt-3 space-y-0.5 border-t border-line pt-2 text-ink-soft">
              <div className="flex justify-between"><span>Subtotal</span><span>{inr(o.subtotal)}</span></div>
              <div className="flex justify-between"><span>Delivery</span><span>{o.delivery_fee ? inr(o.delivery_fee) : "Free"}</span></div>
              <div className="flex justify-between"><span>Platform fee</span><span>{inr(o.platform_fee)}</span></div>
            </div>
            <div className="mt-2 flex justify-between text-base font-bold"><span>Total</span><span>{inr(o.total)}</span></div>
          </div>
          {o.cancellable && <Button variant="danger" className="w-full" onClick={cancel} disabled={busy}>{busy ? "Cancelling…" : "Cancel order"}</Button>}
          </div>
        </div>
      )}
    </div>
  );
}
