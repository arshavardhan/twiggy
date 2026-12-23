import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { speakable } from "../hooks/useVoice";
import { emptyCart, json, mockFetch, profile, renderApp, sse } from "./helpers";

const me = () => json({ user: { id: "u1", email: "a@b.com" }, profile });
const loggedIn = () => localStorage.setItem("twiggy.token", "tg_test");

/* ---------- fake Web Speech API ---------- */
class FakeRec {
  static last: FakeRec | null = null;
  lang = ""; interimResults = false; continuous = false; maxAlternatives = 1;
  onresult: ((e: unknown) => void) | null = null;
  onerror: ((e: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  started = false;
  constructor() { FakeRec.last = this; }
  start() { this.started = true; }
  stop() { this.onend?.(); }
  abort() { /* noop */ }
  say(text: string, isFinal: boolean) {
    this.onresult?.({ resultIndex: 0, results: [Object.assign([{ transcript: text }], { isFinal })] });
  }
}
const spoken: { text: string; lang: string }[] = [];
function installSpeech() {
  vi.stubGlobal("SpeechRecognition", FakeRec);
  vi.stubGlobal("SpeechSynthesisUtterance", class { text: string; lang = ""; voice: unknown = null; rate = 1; onend: (() => void) | null = null; constructor(t: string) { this.text = t; } });
  vi.stubGlobal("speechSynthesis", {
    cancel: vi.fn(), getVoices: () => [{ lang: "en-IN", name: "Indian English" }, { lang: "hi-IN", name: "Hindi" }],
    speak: (u: { text: string; lang: string }) => spoken.push({ text: u.text, lang: u.lang }),
  });
}
afterEach(() => { vi.unstubAllGlobals(); spoken.length = 0; FakeRec.last = null; });

const ideas = {
  time_slot: "dinner", time_label: "Dinner", local_time: "20:10", city: "Hyderabad", headline: "Rainy evening — something hot?",
  weather: { condition: "rainy", temperature_c: 23.6, source: "open-meteo" },
  suggestions: [{ dish_id: "D9", name: "Masala Chai", price: 60, restaurant_id: "R1", restaurant_name: "Spice Route", diet: "veg",
    spice_level: 1, allergens: ["dairy"], eta_minutes: 25, reason: "hot drink for the rain", course: "Beverage", jain_friendly: false }],
  prompts: ["Something hot and soupy"],
};

describe("speakable()", () => {
  it("turns a markdown preview into a short spoken sentence", () => {
    const t = speakable("Added it.\n\n**Order preview — Spice Route**\n1. Paneer × 2\n**Total ₹430** · ETA 28 min\n\nSay **yes, place the order**.");
    expect(t).toContain("The total is rupees 430.");
    expect(t).not.toMatch(/[*#]/);
    expect(t).not.toContain("Paneer × 2");
  });
});

describe("Genie bonus features", () => {
  it("shows time/weather suggestions and sends a suggestion prompt", async () => {
    loggedIn();
    const calls = mockFetch({
      "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart), "GET /api/suggestions": () => json(ideas),
      "POST /api/genie/chat": () => sse([{ type: "token", text: "Here are some ideas" },
        { type: "done", conversation_id: "c1", awaiting: null, reply: "Here are some ideas", pending_confirmation: null }]),
    });
    renderApp("/");
    const box = await screen.findByTestId("ideas");
    expect(box).toHaveTextContent("Rainy evening");
    expect(box).toHaveTextContent("24°C");
    expect(box).toHaveTextContent("Masala Chai");
    await userEvent.click(within(box).getByRole("button", { name: "Something hot and soupy" }));
    await screen.findByText("Here are some ideas");
    expect(calls.find((c) => c.url === "/api/genie/chat")?.body).toMatchObject({ message: "Something hot and soupy" });
  });

  it("voice: interim transcript, final text is sent, Hinglish reply spoken with a Hindi voice", async () => {
    loggedIn(); installSpeech(); localStorage.setItem("twiggy.speak", "1");
    const calls = mockFetch({
      "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart), "GET /api/suggestions": () => json(ideas),
      "POST /api/genie/chat": () => sse([{ type: "token", text: "Theek hai! **Paneer** add kar diya." },
        { type: "done", conversation_id: "c1", awaiting: null, reply: "Theek hai! **Paneer** add kar diya.", lang: "hinglish", pending_confirmation: null }]),
    });
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /speak your order/i }));
    const rec = FakeRec.last!;
    expect(rec.started).toBe(true);
    expect(rec.lang).toBe("en-IN");
    act(() => rec.say("paneer tikka do", false));
    expect(await screen.findByText(/“paneer tikka do”/)).toBeInTheDocument();
    act(() => { rec.say("paneer tikka do plate", true); rec.stop(); });
    await screen.findByText(/add kar diya/);
    expect(calls.find((c) => c.url === "/api/genie/chat")?.body).toMatchObject({ message: "paneer tikka do plate" });
    await waitFor(() => expect(spoken).toEqual([{ text: "Theek hai! Paneer add kar diya.", lang: "hi-IN" }]));
  });

  it("voice: shows a clear message when the microphone is blocked; mic disabled when unsupported", async () => {
    loggedIn(); installSpeech();
    mockFetch({ "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart), "GET /api/suggestions": () => json(ideas) });
    const { unmount } = renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /speak your order/i }));
    act(() => { FakeRec.last!.onerror?.({ error: "not-allowed" }); FakeRec.last!.onend?.(); });
    expect(await screen.findByRole("alert")).toHaveTextContent(/microphone access was blocked/i);
    unmount();
    vi.unstubAllGlobals();
    mockFetch({ "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart), "GET /api/suggestions": () => json(ideas) });
    renderApp("/");
    expect(await screen.findByRole("button", { name: /speak your order/i })).toBeDisabled();
  });

  it("renders a group card from chat with share link and checkout", async () => {
    loggedIn();
    const group = { code: "GRP7", title: "Asha's group order", status: "OPEN", is_open: true, expires_at: "2026-12-22T21:00:00+05:30",
      host_name: "Asha", is_host: true, share_url: "http://localhost/group/GRP7",
      restaurant: { restaurant_id: "R1", name: "Spice Route", city: "Hyderabad", cuisines: ["North Indian"], is_open: true },
      items: [], participants: [{ name: "Ravi", item_count: 1 }], item_count: 1, subtotal: 220 };
    const calls = mockFetch({
      "GET /api/auth/me": me, "GET /api/genie/conversations": () => json({ conversations: [] }),
      "GET /api/cart": () => json(emptyCart), "GET /api/suggestions": () => json(ideas),
      "POST /api/genie/chat": () => sse([{ type: "card", card: "group", data: group }, { type: "token", text: "Group started" },
        { type: "done", conversation_id: "c1", awaiting: null, reply: "Group started", pending_confirmation: null }]),
    });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText(/message genie/i), "start a group order{enter}");
    const card = await screen.findByTestId("group-card");
    expect(card).toHaveTextContent("http://localhost/group/GRP7");
    expect(card).toHaveTextContent("Ravi (1)");
    await userEvent.click(within(card).getByRole("button", { name: /check out/i }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/genie/chat").at(-1)?.body)
      .toMatchObject({ message: "check out the group order" }));
  });
});

describe("public group page", () => {
  const base = { code: "GRP7", title: "Asha's group order", status: "OPEN", is_open: true, expires_at: "2026-12-22T21:00:00+05:30",
    host_name: "Asha", is_host: false, share_url: "http://localhost/group/GRP7",
    restaurant: { restaurant_id: "R1", name: "Spice Route", city: "Hyderabad", cuisines: [], is_open: true },
    items: [], participants: [], item_count: 0, subtotal: 0 };
  const menu = { name: "Spice Route", dishes: [
    { dish_id: "D1", name: "Paneer Tikka", price: 220, diet: "veg", jain_friendly: false, spice_level: 2, allergens: ["dairy"], course: "Starter", eligible: true, ineligible_reasons: [] },
    { dish_id: "D2", name: "Chicken 65", price: 260, diet: "non_veg", jain_friendly: false, spice_level: 3, allergens: [], course: "Starter", eligible: false, ineligible_reasons: [{ code: "DIET_MISMATCH", message: "not vegetarian" }] },
  ] };

  it("works without login: friend adds an eligible item with their own diet, then removes it", async () => {
    const mine = { item_id: 5, dish_id: "D1", name: "Paneer Tikka", quantity: 2, unit_price: 220, line_total: 440, participant_name: "Ravi", diet: "veg", allergens: [], mine: true };
    let current = base as typeof base & { items: unknown[] };
    const calls = mockFetch({
      "GET /api/groups/GRP7/menu": () => json(menu),
      "GET /api/groups/GRP7": () => json(current),
      "POST /api/groups/GRP7/items": () => { current = { ...base, items: [mine], item_count: 2, subtotal: 440, participants: [{ name: "Ravi", item_count: 2 }] } as never; return json({ item_id: 5, edit_token: "gt_secret", group: current }); },
      "DELETE /api/groups/GRP7/items/5": () => { current = base as never; return json(base); },
    });
    renderApp("/group/GRP7");
    expect(await screen.findByRole("heading", { name: "Asha's group order" })).toBeInTheDocument();
    expect(await screen.findByText("Paneer Tikka")).toBeInTheDocument();
    expect(screen.queryByText("Chicken 65")).not.toBeInTheDocument();   // ineligible hidden by default
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText(/enter your name first/i)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Your name"), "Ravi");
    await userEvent.click(screen.getByRole("button", { name: "More Paneer Tikka" }));
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    const cart = await screen.findByTestId("group-cart");
    await waitFor(() => expect(cart).toHaveTextContent("Paneer Tikka × 2"));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Ravi", diet: "veg", allergens: [], dish_id: "D1", quantity: 2 });
    expect(JSON.parse(localStorage.getItem("twiggy.group.tokens.GRP7")!)).toEqual({ "5": "gt_secret" });
    await userEvent.click(within(cart).getByRole("button", { name: "Remove Paneer Tikka" }));
    await waitFor(() => expect(cart).toHaveTextContent("Nothing yet"));
    const del = calls.find((c) => c.method === "DELETE");
    expect(del).toBeTruthy();
  });

  it("shows a locked banner after the host checks out", async () => {
    mockFetch({ "GET /api/groups/GRP7/menu": () => json(menu),
      "GET /api/groups/GRP7": () => json({ ...base, status: "CHECKED_OUT", is_open: false }) });
    renderApp("/group/GRP7");
    expect(await screen.findByRole("status")).toHaveTextContent(/with the host for checkout/i);
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  });
});
