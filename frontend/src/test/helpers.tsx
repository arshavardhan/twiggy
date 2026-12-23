import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import App from "../App";
import { AuthProvider } from "../auth/AuthContext";

export const profile = { name: "Asha", address: "", city: "Hyderabad", latitude: null, longitude: null, diet: "veg",
  allergens: ["peanut"], default_budget: 500, preferences: "", version: 1 };

export const emptyCart = { cart_version: 1, restaurant: null, items: [], item_count: 0, subtotal: 0, delivery_fee: 0,
  platform_fee: 0, total: 0, estimated_delivery_minutes: null, budget_limit: null, requires_high_value_ack: false,
  warnings: [], is_empty: true };

export const fullCart = { ...emptyCart, cart_version: 3, is_empty: false, restaurant: { restaurant_id: "R1", name: "Spice Route" },
  items: [{ dish_id: "D1", name: "Paneer Tikka", unit_price: 200, quantity: 2, line_total: 400, diet: "veg",
    jain_friendly: false, spice_level: 2, allergens: ["dairy"] }],
  item_count: 2, subtotal: 400, delivery_fee: 25, platform_fee: 5, total: 430, estimated_delivery_minutes: 28,
  applied_allergens: ["peanut"] };

export const order = { order_id: "9de2fd11-aaaa-bbbb-cccc-000000000000", status: "PREPARING",
  restaurant: { restaurant_id: "R1", name: "Spice Route" },
  items: [{ dish_id: "D1", name: "Paneer Tikka", unit_price: 200, quantity: 2, line_total: 400 }],
  subtotal: 400, delivery_fee: 25, platform_fee: 5, total: 430, placed_at: "2026-12-21T13:00:00+05:30", eta_minutes: 28,
  estimated_delivery_at: "2026-12-21T13:28:00+05:30", cancellable: false,
  status_history: [{ from: null, to: "PLACED", at: "2026-12-21T13:00:00+05:30", reason: "order placed" },
    { from: "PLACED", to: "ACCEPTED", at: "2026-12-21T13:01:00+05:30", reason: "simulator" },
    { from: "ACCEPTED", to: "PREPARING", at: "2026-12-21T13:03:00+05:30", reason: "simulator" }] };

export function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function sse(events: unknown[], eventName?: string) {
  const enc = new TextEncoder();
  const stream = new ReadableStream({
    start(c) {
      for (const e of events) c.enqueue(enc.encode(`${eventName ? `event: ${eventName}\n` : ""}data: ${JSON.stringify(e)}\n\n`));
      c.close();
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

type Handler = (url: string, init: RequestInit) => Response | Promise<Response>;

/** Route fetch() calls by "METHOD path" prefix. Records calls for assertions. */
export function mockFetch(routes: Record<string, Handler>) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init.method || "GET").toUpperCase();
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    const key = Object.keys(routes).filter((k) => {
      const [m, p] = k.split(" ");
      return m === method && url.startsWith(p);
    }).sort((a, b) => b.length - a.length)[0];
    if (!key) return json({ error: { code: "NO_MOCK", message: `${method} ${url}` } }, 500);
    return routes[key](url, init);
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

export function renderApp(path = "/") {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}
