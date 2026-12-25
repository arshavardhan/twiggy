import type { Cart, GenieEvent, Group, MenuDish, Order, Profile, Suggestions } from "./types";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";
const TOKEN_KEY = "twiggy.token";

export function getToken(): string | null {
  try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
}
export function setToken(t: string | null) {
  try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY); } catch { /* storage unavailable */ }
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown) {
    super(message);
  }
}

export function fallbackMessage(status: number): string {
  if (status === 401) return "Email or password is incorrect.";
  if (status === 429) return "Too many attempts. Please wait a minute and try again.";
  if (status >= 500) return `The server hit an error (${status}). Please try again in a moment.`;
  return `Request failed (${status}).`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json", ...(init.headers as Record<string, string>) };
  const tok = getToken();
  if (tok) headers.Authorization = `Bearer ${tok}`;
  let res: Response;
  try {
    res = await fetch(BASE + path, { ...init, headers });
  } catch {
    throw new ApiError(0, "NETWORK", "Can't reach the server. Is the backend running?");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error ?? {};
    throw new ApiError(res.status, e.code ?? "HTTP_" + res.status, e.message || res.statusText || fallbackMessage(res.status), e.details);
  }
  return body as T;
}

export interface AuthResult { token: string; user: { id: string; email: string }; profile: Profile }

export const api = {
  signup: (b: Record<string, unknown>) => request<AuthResult>("/api/auth/signup", { method: "POST", body: JSON.stringify(b) }),
  login: (email: string, password: string) =>
    request<AuthResult>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: () => request<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
  me: () => request<{ user: { id: string; email: string }; profile: Profile }>("/api/auth/me"),
  updateProfile: (p: Partial<Profile>) => request<Profile>("/api/profile", { method: "PUT", body: JSON.stringify(p) }),
  demoLogin: (account: "veg" | "jain" | "nonveg") => request<{ token: string; user: { id: string; email: string }; profile: Profile }>("/api/auth/demo", { method: "POST", body: JSON.stringify({ account }) }),
  assistantTokens: () => request<{ tokens: { id: string; created_at: string; expires_at: string }[] }>("/api/auth/assistant-tokens"),
  revokeAssistantToken: (id: string) => request<{ ok: boolean }>(`/api/auth/assistant-tokens/${id}`, { method: "DELETE" }),
  assistantToken: () => request<{ token: string; expires_at: string; mcp_url: string }>("/api/auth/assistant-token", { method: "POST" }),
  cart: () => request<Cart>("/api/cart"),
  setQty: (dish_id: string, quantity: number) =>
    request<Cart>("/api/cart/items", { method: "POST", body: JSON.stringify({ dish_id, quantity, mode: "set" }) }),
  removeItem: (dish_id: string) => request<Cart>(`/api/cart/items/${encodeURIComponent(dish_id)}`, { method: "DELETE" }),
  orders: () => request<{ orders: Order[] }>("/api/orders"),
  order: (id: string) => request<Order>(`/api/orders/${id}`),
  cancel: (id: string) => request<Order>(`/api/orders/${id}/cancel`, { method: "POST", body: JSON.stringify({}) }),
  confirmation: (id: string) => request<{ confirmation_id: string; status: string; total: number;
    requires_high_value_ack: boolean; snapshot: { items: { dish_id: string; quantity: number; unit_price: number }[] };
    approved_at: string | null; expires_at: string }>(`/api/confirmations/${id}`),
  approve: (id: string, high_value_ack: boolean) =>
    request<{ status: string }>(`/api/confirmations/${id}/approve`, { method: "POST", body: JSON.stringify({ high_value_ack }) }),
  suggestions: () => request<Suggestions>("/api/suggestions?limit=3"),
  group: (code: string, tokens: string[]) =>
    request<Group>(`/api/groups/${encodeURIComponent(code)}`, { headers: { "X-Group-Tokens": tokens.join(",") } }),
  groupMenu: (code: string, diet: string, allergens: string[]) =>
    request<{ name: string; dishes: MenuDish[] }>(
      `/api/groups/${encodeURIComponent(code)}/menu?diet=${diet}&allergens=${encodeURIComponent(allergens.join(","))}`),
  groupAdd: (code: string, b: { name: string; diet: string; allergens: string[]; dish_id: string; quantity: number }) =>
    request<{ item_id: number; edit_token: string; group: Group }>(`/api/groups/${encodeURIComponent(code)}/items`,
      { method: "POST", body: JSON.stringify(b) }),
  groupRemove: (code: string, itemId: number, token: string | undefined) =>
    request<Group>(`/api/groups/${encodeURIComponent(code)}/items/${itemId}`,
      { method: "DELETE", headers: token ? { "X-Group-Token": token } : {} }),
  conversations: () => request<{ conversations: { id: string; title: string; updated_at: string }[] }>("/api/genie/conversations"),
  conversation: (id: string) => request<{ id: string; title: string; awaiting: string | null;
    messages: { role: "user" | "assistant"; content: string; trace: never[] }[] }>(`/api/genie/conversations/${id}`),
};

/** Parse an SSE byte stream from fetch() (works with Authorization headers, unlike EventSource). */
export async function* readSSE(res: Response): AsyncGenerator<{ event: string; data: string }> {
  const reader = res.body!.getReader();
  const dec = new TextDecoder();
  let buf = "";
  const parseFrame = (raw: string) => {
    let event = "message";
    const data: string[] = [];
    for (const line of raw.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    return data.length ? { event, data: data.join("\n") } : null;
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf = (buf + dec.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const raw = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const parsed = parseFrame(raw);
      if (parsed) yield parsed;
    }
  }
  const tail = buf.trim();
  if (tail) {
    const parsed = parseFrame(tail);
    if (parsed) yield parsed;
  }
}

/** One Genie turn. The turn ends at the server's "done"/"error" event, not when the connection closes:
 * some hosts (Vercel) keep the stream open after the last event, which used to leave the chat locked.
 * A watchdog also ends the turn if the server goes silent. */
export async function* chatStream(message: string, conversationId: string | null, signal?: AbortSignal,
                                  idleMs = 90_000): AsyncGenerator<GenieEvent> {
  const tok = getToken();
  const ctrl = new AbortController();
  signal?.addEventListener("abort", () => ctrl.abort());
  let timer: ReturnType<typeof setTimeout> | undefined;
  let timedOut = false;
  const arm = () => { clearTimeout(timer); timer = setTimeout(() => { timedOut = true; ctrl.abort(); }, idleMs); };
  arm();
  try {
    yield* runChat(message, conversationId, tok, ctrl.signal, arm, () => timedOut);
  } finally {
    clearTimeout(timer);
    ctrl.abort();          // close the connection even if the server left it open
  }
}

async function* runChat(message: string, conversationId: string | null, tok: string | null, signal: AbortSignal,
                        arm: () => void, timedOut: () => boolean): AsyncGenerator<GenieEvent> {
  let res: Response;
  try {
    res = await fetch(BASE + "/api/genie/chat", {
      method: "POST", signal,
      headers: { "Content-Type": "application/json", ...(tok ? { Authorization: `Bearer ${tok}` } : {}) },
      body: JSON.stringify({ message, conversation_id: conversationId, stream: true }),
    });
  } catch {
    yield { type: "error", message: timedOut() ? "Genie took too long to answer. Please try again." : "Can't reach the server." };
    return;
  }
  if (!res.ok || !res.body) {
    const b = await res.json().catch(() => ({}));
    yield { type: "error", message: b?.error?.message || fallbackMessage(res.status) };
    return;
  }
  try {
    for await (const ev of readSSE(res)) {
      arm();
      let parsed: GenieEvent;
      try { parsed = JSON.parse(ev.data) as GenieEvent; } catch { continue; /* ignore malformed */ }
      yield parsed;
      if (parsed.type === "done" || parsed.type === "error") return;   // the turn is over
    }
  } catch {
    if (timedOut()) yield { type: "error", message: "Genie took too long to answer. Please try again." };
    else if (!signal.aborted) yield { type: "error", message: "The connection dropped. Please try again." };
  }
}

export async function* orderEvents(orderId: string, signal?: AbortSignal): AsyncGenerator<Order> {
  const tok = getToken();
  const res = await fetch(`${BASE}/api/orders/${orderId}/events`, { signal, headers: tok ? { Authorization: `Bearer ${tok}` } : {} });
  if (!res.ok || !res.body) return;
  for await (const ev of readSSE(res)) if (ev.event === "order") yield JSON.parse(ev.data) as Order;
}

export const inr = (v: number | null | undefined) =>
  v == null ? "₹—" : "₹" + Math.round(v).toLocaleString("en-IN");

/** "Spice Route" or "Spice Route + 1 more" for carts/orders that combine restaurants. */
export function restaurantTitle(x: { restaurant: { name: string | null } | null; restaurants?: { name: string | null }[] }): string {
  const rs = x.restaurants ?? [];
  if (rs.length > 1) return `${rs[0].name} + ${rs.length - 1} more`;
  return x.restaurant?.name ?? rs[0]?.name ?? "";
}

/** Items grouped by restaurant, in cart order. */
export function byRestaurant<T extends { restaurant_id?: string }>(items: T[], parts?: { restaurant_id: string; name: string | null;
  delivery_fee: number; eta_minutes?: number | null; subtotal: number }[]) {
  if (!parts || parts.length < 2) return [{ part: null, items }];
  return parts.map((p) => ({ part: p, items: items.filter((i) => i.restaurant_id === p.restaurant_id) }));
}
