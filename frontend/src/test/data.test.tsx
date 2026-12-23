import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { Spice } from "../components/ui";
import { emptyCart, fullCart, json, mockFetch, profile, renderApp, sse } from "./helpers";

const loggedIn = () => localStorage.setItem("twiggy.token", "tg_test");

describe("official dataset in the UI", () => {
  it("shows spice on the dataset's 0-5 scale", () => {
    render(<Spice level={4} />);
    expect(screen.getByLabelText("Very spicy")).toBeInTheDocument();
  });

  it("profile explains allergens the menu data cannot verify", async () => {
    loggedIn();
    const p = { ...profile, allergens: ["peanut", "other:sesame"] };
    mockFetch({ "GET /api/auth/me": () => json({ user: { id: "u1", email: "a@b.com" }, profile: p }),
      "GET /api/profile": () => json(p) });
    renderApp("/profile");
    expect(await screen.findByTestId("untracked-note")).toHaveTextContent(/doesn't record sesame/);
    expect(screen.getByRole("option", { name: "Bengaluru" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Kolkata" })).not.toBeInTheDocument();
  });

  it("cart panel takes the authoritative cart from the chat stream and ignores a stale response", async () => {
    loggedIn();
    let release: (r: Response) => void = () => {};
    let first = true;
    mockFetch({
      "GET /api/auth/me": () => json({ user: { id: "u1", email: "a@b.com" }, profile }),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/suggestions": () => json({ error: { code: "X", message: "x" } }, 500),
      // the page-load cart request is slow and answers "empty" AFTER Genie has added an item
      "GET /api/cart": () => (first ? (first = false, new Promise<Response>((r) => { release = r; })) : json(fullCart)),
      "POST /api/genie/chat": () => sse([
        { type: "tool_start", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "running" },
        { type: "tool_end", tool: "add_to_cart", label: "Adding to cart", args: {}, status: "ok", summary: "ok" },
        { type: "cart", data: fullCart },
        { type: "token", text: "Added." },
        { type: "done", conversation_id: "c1", awaiting: "approval", reply: "Added.", pending_confirmation: null }]),
    });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText(/message genie/i), "paneer{enter}");
    await screen.findByText("Added.");
    await waitFor(() => expect(screen.getByTestId("cart-total")).toHaveTextContent("₹430"));
    release(json(emptyCart));                    // stale page-load answer arrives last
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByTestId("cart-total")).toHaveTextContent("₹430");
  });
});

describe("multi-restaurant cart and pop-ups", () => {
  const two = {
    ...fullCart, multi_restaurant: true,
    items: [{ ...fullCart.items[0], restaurant_id: "R001", restaurant_name: "Chaat Hub 1" },
      { ...fullCart.items[0], dish_id: "D0030", name: "Masala Dosa", restaurant_id: "R025", restaurant_name: "Dosa Co 25" }],
    restaurants: [{ restaurant_id: "R001", name: "Chaat Hub 1", subtotal: 200, delivery_fee: 25, eta_minutes: 28, is_open: true },
      { restaurant_id: "R025", name: "Dosa Co 25", subtotal: 200, delivery_fee: 31, eta_minutes: 35, is_open: true }],
  };

  it("groups the cart by restaurant with each delivery fee", async () => {
    loggedIn();
    mockFetch({ "GET /api/auth/me": () => json({ user: { id: "u1", email: "a@b.com" }, profile }),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/suggestions": () => json({ error: { code: "X", message: "x" } }, 500),
      "GET /api/cart": () => json(two) });
    renderApp("/");
    const panel = await screen.findByTestId("cart-panel");
    await waitFor(() => expect(panel).toHaveTextContent("Chaat Hub 1"));
    expect(panel).toHaveTextContent("Dosa Co 25");
    expect(panel).toHaveTextContent("~35 min · delivery ₹31");
    expect(panel).toHaveTextContent("Delivery (2 restaurants)");
    expect(screen.getByRole("region", { name: "Dosa Co 25" })).toHaveTextContent("Masala Dosa");
  });

  it("asks over-budget questions in a pop-up and answers with one tap", async () => {
    loggedIn();
    const calls = mockFetch({ "GET /api/auth/me": () => json({ user: { id: "u1", email: "a@b.com" }, profile }),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/suggestions": () => json({ error: { code: "X", message: "x" } }, 500),
      "GET /api/cart": () => json(emptyCart),
      "POST /api/genie/chat": () => sse([{ type: "token", text: "That's over your budget. Go ahead?" },
        { type: "done", conversation_id: "c1", awaiting: "over_budget", reply: "That's over your budget. Go ahead?", pending_confirmation: null }]) });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText(/message genie/i), "add 10{enter}");
    const pop = await screen.findByTestId("answer-popup");
    expect(pop).toHaveTextContent("Go over your budget?");
    await userEvent.click(within(pop).getByRole("button", { name: "Go over budget" }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/genie/chat").at(-1)?.body)
      .toMatchObject({ message: "yes, go over budget" }));
  });

  it("shows a banner when the database is not the official dataset", async () => {
    loggedIn();
    mockFetch({ "GET /api/auth/me": () => json({ user: { id: "u1", email: "a@b.com" }, profile }),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/suggestions": () => json({ error: { code: "X", message: "x" } }, 500),
      "GET /api/cart": () => json(emptyCart),
      "GET /api/health": () => json({ ok: true, catalogue: { official: false, restaurants: 242, extra_restaurants: 122, dishes: 6005,
        fix: "Run: python -m app.ingest --reset" } }) });
    renderApp("/");
    expect(await screen.findByTestId("catalogue-banner")).toHaveTextContent("python -m app.ingest --reset");
  });
});
