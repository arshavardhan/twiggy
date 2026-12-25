import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { readSSE } from "../api/client";
import { emptyCart, fullCart, json, mockFetch, order, profile, renderApp, sse } from "./helpers";

const me = () => json({ user: { id: "u1", email: "a@b.com" }, profile });
const loggedIn = () => localStorage.setItem("twiggy.token", "tg_test");

describe("authentication", () => {
  it("redirects to login and signs in", async () => {
    const calls = mockFetch({
      "POST /api/auth/login": () => json({ token: "tg_new", user: { id: "u1", email: "a@b.com" }, profile }),
      "GET /api/cart": () => json(emptyCart),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
    });
    renderApp("/");
    expect(await screen.findByRole("heading", { name: /welcome back/i })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "secret-pass");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("heading", { name: /what are you craving/i })).toBeInTheDocument();
    expect(localStorage.getItem("twiggy.token")).toBe("tg_new");
    expect(calls.find((c) => c.url === "/api/auth/login")?.body).toEqual({ email: "a@b.com", password: "secret-pass" });
  });

  it("shows server error on bad credentials", async () => {
    mockFetch({ "POST /api/auth/login": () => json({ error: { code: "INVALID_CREDENTIALS", message: "Email or password is incorrect." } }, 401) });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "nope");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/incorrect/i);
  });

  it("signup sends profile with selected allergens", async () => {
    const calls = mockFetch({
      "POST /api/auth/signup": () => json({ token: "tg_s", user: { id: "u2", email: "n@b.com" }, profile }, 201),
      "GET /api/cart": () => json(emptyCart),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
    });
    renderApp("/signup");
    await userEvent.type(screen.getByLabelText(/^email/i), "n@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "longenough");
    await userEvent.click(screen.getByText("Peanut"));
    await userEvent.click(screen.getByRole("button", { name: /create account/i }));
    await screen.findByRole("heading", { name: /what are you craving/i });
    const body = calls.find((c) => c.url === "/api/auth/signup")!.body as Record<string, unknown>;
    expect(body.allergens).toEqual(["peanut"]);
    expect(body.diet).toBe("veg");
  });
});

describe("Genie chat", () => {
  const turn1 = [
    { type: "conversation", conversation_id: "c1" },
    { type: "tool_start", tool: "search_restaurants", label: "Searching restaurants", args: {}, status: "running" },
    { type: "tool_end", tool: "search_restaurants", label: "Searching restaurants", args: {}, status: "ok", summary: "3 restaurant(s) matched", duration_ms: 12 },
    { type: "tool_start", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "running" },
    { type: "tool_end", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "error", summary: "ALLERGEN_PRESENT: contains peanut", error_code: "ALLERGEN_PRESENT", duration_ms: 9 },
    { type: "tool_start", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "running" },
    { type: "tool_end", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "ok", summary: "2 item(s), total ₹430", duration_ms: 9 },
    { type: "tool_start", tool: "preview_order", label: "Generating order preview", args: {}, status: "running" },
    { type: "tool_end", tool: "preview_order", label: "Generating order preview", args: {}, status: "ok", summary: "Preview total ₹430", duration_ms: 7 },
  ];
  const preview = { confirmation_id: "cnf_x", restaurant: { restaurant_id: "R1", name: "Spice Route" }, items: fullCart.items,
    subtotal: 400, delivery_fee: 25, platform_fee: 5, total: 430, estimated_delivery_minutes: 28, expires_at: "",
    requires_high_value_ack: false, high_value_threshold: 2000 };

  it("streams a reply with a real tool trace, updates the cart and confirms via button", async () => {
    loggedIn();
    let cartCalls = 0;
    const calls = mockFetch({
      "GET /api/auth/me": me,
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(++cartCalls > 1 ? fullCart : emptyCart),
      "POST /api/genie/chat": (_u, init) => {
        const msg = JSON.parse(String(init.body)).message as string;
        if (msg.startsWith("Yes")) {
          return sse([{ type: "tool_start", tool: "place_order", label: "Placing order", args: {}, status: "running" },
            { type: "tool_end", tool: "place_order", label: "Placing order", args: {}, status: "ok", summary: "Order 9de2fd11 · PLACED" },
            { type: "card", card: "order", data: { ...order, status: "PLACED" } },
            { type: "token", text: "✅ Order placed" },
            { type: "done", conversation_id: "c1", awaiting: null, reply: "✅ Order placed", pending_confirmation: null }]);
        }
        return sse([...turn1, { type: "card", card: "preview", data: preview },
          { type: "token", text: "I've added Paneer Tikka." },
          { type: "done", conversation_id: "c1", awaiting: "approval", reply: "I've added Paneer Tikka.\n\n**Order preview — Spice Route**\nTotal ₹430", pending_confirmation: { id: "cnf_x", total: 430, requires_hv: false } }]);
      },
    });
    renderApp("/");
    const box = await screen.findByLabelText(/message genie/i);
    await userEvent.type(box, "spicy paneer under 500{enter}");
    expect(await screen.findByText("I've added Paneer Tikka.")).toBeInTheDocument();
    const trace = screen.getByTestId("tool-trace");
    // users get plain language, not MCP internals
    expect(trace).toHaveTextContent("Searched restaurants · checked your diet, allergies & budget · prepared your bill · skipped 1 dish that wasn't safe for you");
    expect(trace).not.toHaveTextContent(/MCP|add_to_cart| ms|ALLERGEN_PRESENT/);
    expect(within(trace).queryByRole("button")).not.toBeInTheDocument();       // nothing technical to expand
    // pop-ups: the safety refusal in plain words, and a "Place this order?" prompt waiting for an answer
    const safety = screen.getAllByTestId("toast").find((t) => /wasn't safe for you/.test(t.textContent ?? ""));
    expect(safety).toHaveTextContent("contains peanut");
    expect(safety).not.toHaveTextContent("ALLERGEN_PRESENT");
    expect(screen.getByTestId("answer-popup")).toHaveTextContent("Place this order?");
    expect(trace).toHaveTextContent("Waiting for your OK");
    await waitFor(() => expect(screen.getByTestId("cart-total")).toHaveTextContent("₹430"));
    const card = screen.getByTestId("preview-card");
    expect(card).toHaveTextContent("Spice Route");
    expect(screen.queryByText(/Total ₹430$/)).not.toBeInTheDocument(); // preview text not duplicated
    await userEvent.click(within(card).getByRole("button", { name: /yes, place the order/i }));
    expect(await screen.findByTestId("order-card")).toHaveTextContent("Spice Route");
    expect(screen.getAllByTestId("toast").some((t) => /Order placed/.test(t.textContent ?? ""))).toBe(true);
    expect(screen.queryByTestId("answer-popup")).not.toBeInTheDocument();   // nothing left to answer
    const chatBodies = calls.filter((c) => c.url === "/api/genie/chat").map((c) => (c.body as { message: string; conversation_id: string | null }));
    expect(chatBodies[1]).toEqual({ message: "Yes, place the order", conversation_id: "c1", stream: true });
  });

  it("shows an error state when the stream fails", async () => {
    loggedIn();
    mockFetch({
      "GET /api/auth/me": me, "GET /api/cart": () => json(emptyCart),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "POST /api/genie/chat": () => json({ error: { code: "INVALID_TOKEN", message: "Token is invalid" } }, 401),
    });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText(/message genie/i), "hi{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Token is invalid");
  });

  it("cart panel quantity buttons call the backend", async () => {
    loggedIn();
    const calls = mockFetch({
      "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(fullCart),
      "POST /api/cart/items": () => json({ ...fullCart, items: [{ ...fullCart.items[0], quantity: 3, line_total: 600 }], total: 605 }),
    });
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /increase paneer tikka/i }));
    await waitFor(() => expect(screen.getByTestId("cart-total")).toHaveTextContent("₹605"));
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/cart/items")?.body).toEqual({ dish_id: "D1", quantity: 3, mode: "set" });
    expect(screen.getByTestId("cart-panel")).toHaveTextContent("Avoiding: peanut");
  });
});

describe("orders", () => {
  it("renders order detail and applies live SSE updates", async () => {
    loggedIn();
    mockFetch({
      "GET /api/auth/me": me,
      "GET /api/orders/9de2fd11-aaaa-bbbb-cccc-000000000000/events": () => sse([{ ...order, status: "OUT_FOR_DELIVERY",
        status_history: [...order.status_history, { from: "PREPARING", to: "OUT_FOR_DELIVERY", at: "2026-12-21T13:15:00+05:30", reason: "simulator" }] }], "order"),
      "GET /api/orders/9de2fd11-aaaa-bbbb-cccc-000000000000": () => json(order),
    });
    renderApp(`/orders/${order.order_id}`);
    expect(await screen.findByRole("heading", { name: "Spice Route" })).toBeInTheDocument();
    // the live update reaches the status badge and the plain-language updates list (no raw status codes)
    await waitFor(() => expect(screen.getAllByText("Out for delivery").length).toBeGreaterThan(1));
    expect(screen.queryByText(/OUT_FOR_DELIVERY/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /cancel order/i })).not.toBeInTheDocument();
  });

  it("lists orders and shows the empty state", async () => {
    loggedIn();
    mockFetch({ "GET /api/auth/me": me, "GET /api/orders": () => json({ orders: [] }) });
    renderApp("/orders");
    expect(await screen.findByText(/no orders yet/i)).toBeInTheDocument();
  });
});

describe("SSE parser", () => {
  it("handles chunk boundaries and event names", async () => {
    const enc = new TextEncoder();
    const parts = ["event: order\nda", "ta: {\"a\":1}\n\ndata: {\"b\"", ":2}\n\n"];
    const res = new Response(new ReadableStream({ start(c) { parts.forEach((p) => c.enqueue(enc.encode(p))); c.close(); } }));
    const out = [];
    for await (const e of readSSE(res)) out.push(e);
    expect(out).toEqual([{ event: "order", data: '{"a":1}' }, { event: "message", data: '{"b":2}' }]);
  });
});
