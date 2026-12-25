import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { emptyCart, json, mockFetch, profile, renderApp } from "./helpers";

const me = () => json({ user: { id: "u1", email: "a@b.com" }, profile });
const common = {
  "GET /api/cart": () => json(emptyCart),
  "GET /api/genie/conversations": () => json({ conversations: [] }),
};

describe("redesigned screens", () => {
  it("signs in with one click on a demo account", async () => {
    const calls = mockFetch({
      ...common,
      "POST /api/auth/demo": () => json({ token: "tg_demo", user: { id: "d1", email: "demo.jain@twiggy.app" }, profile: { ...profile, diet: "jain" } }),
    });
    renderApp("/login");
    expect(screen.getByRole("heading", { name: /say what you're craving/i, hidden: true })).toBeInTheDocument();
    const demos = screen.getByTestId("demo-logins");
    await userEvent.click(within(demos).getByRole("button", { name: /jain/i }));
    await screen.findByRole("heading", { name: /what are you craving/i });
    expect(calls.find((c) => c.url === "/api/auth/demo")!.body).toEqual({ account: "jain" });
    expect(localStorage.getItem("twiggy.token")).toBe("tg_demo");
  });

  it("shows the food rules in the header and links to the profile", async () => {
    localStorage.setItem("twiggy.token", "tg_s");
    mockFetch({ ...common, "GET /api/auth/me": me });
    renderApp("/");
    const badge = await screen.findByTestId("profile-badge");
    expect(badge).toHaveTextContent("Veg · no peanut · ₹500");
    expect(badge).toHaveAttribute("href", "/profile");
  });

  it("picks the diet with buttons and saves it", async () => {
    localStorage.setItem("twiggy.token", "tg_s");
    const calls = mockFetch({
      ...common, "GET /api/auth/me": me,
      "GET /api/auth/assistant-tokens": () => json({ tokens: [] }),
      "PUT /api/profile": (_u, init) => json({ ...profile, ...JSON.parse(String(init.body)) }),
    });
    renderApp("/profile");
    const group = await screen.findByRole("radiogroup", { name: /diet/i });
    expect(within(group).getByRole("radio", { name: "Vegetarian" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(within(group).getByRole("radio", { name: "Jain" }));
    expect(within(group).getByRole("radio", { name: "Jain" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("button", { name: /save profile/i }));
    await waitFor(() => expect((calls.find((c) => c.method === "PUT")!.body as { diet: string }).diet).toBe("jain"));
  });

  it("lists connected tokens and disconnects one", async () => {
    localStorage.setItem("twiggy.token", "tg_s");
    let tokens = [{ id: "t1", created_at: "2026-12-24T10:00:00+05:30", expires_at: "2027-01-23T10:00:00+05:30" }];
    const calls = mockFetch({
      ...common, "GET /api/auth/me": me,
      "GET /api/auth/assistant-tokens": () => json({ tokens }),
      "DELETE /api/auth/assistant-tokens/t1": () => { tokens = []; return json({ ok: true }); },
    });
    renderApp("/profile");
    const list = await screen.findByTestId("active-tokens");
    await within(list).findByText(/Connected tokens \(1\)/);
    await userEvent.click(within(list).getByRole("button", { name: /disconnect this token/i }));
    await waitFor(() => expect(within(list).getByText(/None yet/)).toBeInTheDocument());
    expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/auth/assistant-tokens/t1")).toBe(true);
  });

  it("shows a skeleton, not a blank page, while the session loads", async () => {
    localStorage.setItem("twiggy.token", "tg_s");
    mockFetch({ ...common, "GET /api/auth/me": () => new Promise<Response>(() => {}) });   // never answers
    renderApp("/");
    expect(await screen.findByTestId("app-skeleton")).toBeInTheDocument();
  });
});

describe("small screens", () => {
  it("has a bottom tab bar and opens chats and the cart in slide-in panels", async () => {
    localStorage.setItem("twiggy.token", "tg_s");
    mockFetch({ ...common, "GET /api/auth/me": me,
      "GET /api/genie/conversations": () => json({ conversations: [{ id: "c1", title: "Biryani for two" }] }) });
    renderApp("/");
    expect(await screen.findByTestId("tab-bar")).toBeInTheDocument();
    await userEvent.click(within(screen.getByTestId("chat-toolbar")).getByRole("button", { name: /chats/i }));
    const chats = await screen.findByRole("dialog", { name: "Your chats" });
    expect(within(chats).getByText("Biryani for two")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await userEvent.click(screen.getByTestId("cart-button"));
    const cart = await screen.findByRole("dialog", { name: "Your cart" });
    expect(within(cart).getByText(/your cart is empty/i)).toBeInTheDocument();
  });
});
