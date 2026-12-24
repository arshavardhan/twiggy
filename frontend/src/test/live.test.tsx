import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { OrderCard } from "../components/Cards";
import type { Order } from "../api/types";
import { emptyCart, json, mockFetch, order, profile, renderApp, sse } from "./helpers";

const me = () => json({ user: { id: "u1", email: "a@b.com" }, profile });
const step = (to: string, at: string) => ({ from: null, to, at, reason: "simulator" });
const placed = { ...order, status: "PLACED", status_history: [step("PLACED", "2026-12-21T13:00:00+05:30")] } as unknown as Order;
const outForDelivery = { ...placed, status: "OUT_FOR_DELIVERY",
  status_history: [...placed.status_history, step("ACCEPTED", "2026-12-21T13:01:00+05:30"),
    step("PREPARING", "2026-12-21T13:03:00+05:30"), step("OUT_FOR_DELIVERY", "2026-12-21T13:15:00+05:30")] };
const delivered = { ...outForDelivery, status: "DELIVERED",
  status_history: [...outForDelivery.status_history, step("DELIVERED", "2026-12-21T13:28:00+05:30")] };

describe("G3: live order tracking in the chat", () => {
  it("the order card follows the order over SSE", async () => {
    mockFetch({ [`GET /api/orders/${placed.order_id}/events`]: () => sse([placed, outForDelivery], "order") });
    const seen: string[] = [];
    render(<OrderCard o={placed} live onUpdate={(o) => seen.push(o.status)} />);
    await waitFor(() => expect(seen).toEqual(["PLACED", "OUT_FOR_DELIVERY"]));
    expect(screen.getByTestId("order-card")).toHaveTextContent(/out for delivery/i);
  });

  it("a card that isn't live opens no stream", () => {
    const calls = mockFetch({});
    render(<OrderCard o={placed} />);
    expect(calls).toEqual([]);
  });

  it("status changes after placing an order are posted into the chat", async () => {
    localStorage.setItem("twiggy.token", "tg_test");
    const events = vi.fn(() => sse([placed, outForDelivery, delivered], "order"));
    mockFetch({
      "GET /api/auth/me": me,
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart),
      [`GET /api/orders/${placed.order_id}/events`]: events,
      "POST /api/genie/chat": () => sse([
        { type: "conversation", conversation_id: "c1" },
        { type: "card", card: "order", data: placed },
        { type: "token", text: "✅ Order placed" },
        { type: "done", conversation_id: "c1", awaiting: null, reply: "✅ Order placed", pending_confirmation: null }]),
    });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText(/message genie/i), "yes, place the order{enter}");
    expect(await screen.findByText(/is out for delivery/)).toBeInTheDocument();
    expect(await screen.findByText(/has been delivered/)).toBeInTheDocument();
    expect(screen.queryByText(/has been placed/)).not.toBeInTheDocument();   // the first status is already on the card
    expect(screen.getAllByText("✅ Order placed")).toHaveLength(1);           // the reply isn't overwritten by updates
    expect(screen.getAllByTestId("toast").some((t) => /Order update/.test(t.textContent ?? ""))).toBe(true);
    expect(events).toHaveBeenCalledTimes(1);                                   // final status: no reconnect
  });
});
