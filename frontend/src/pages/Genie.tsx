import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Cloud, CloudRain, Headphones, History, MessageSquarePlus, ShoppingBag, Mic, MicOff, SendHorizonal, Snowflake, Sparkles, Sun,
  Volume2, VolumeX } from "lucide-react";
import { api, ApiError, chatStream, inr, restaurantTitle } from "../api/client";
import type { Cart, ChatMessage, Order, Suggestions, TraceStep } from "../api/types";
import { CartPanel } from "../components/CartPanel";
import { Sheet } from "../components/Sheet";
import { OptionsCard, OrderCard, PreviewCard } from "../components/Cards";
import { AnswerPopup } from "../components/AnswerPopup";
import { GroupCard } from "../components/GroupCard";
import { useToast } from "../components/Toast";
import { isBlocked, ToolTrace } from "../components/ToolTrace";
import { useVoice } from "../hooks/useVoice";
import { STATUS_TEXT } from "../hooks/useLiveOrder";
import { Dots, Md } from "../components/ui";

const CART_TOOLS = new Set(["add_to_cart", "remove_from_cart", "view_cart", "preview_order", "place_order"]);
const SUGGESTIONS = [
  "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.",
  "300 ke andar kuch teekha chahiye, moongphali nahi",
  "Find biryani, then start a group order",
  "Where is my order?",
];
const WEATHER_ICON: Record<string, typeof Sun> = { rainy: CloudRain, hot: Sun, cold: Snowflake, pleasant: Cloud };
let seq = 0;

/** When structured cards are shown, drop the duplicated plain-text version of the same content. */
function displayText(m: ChatMessage): string {
  let t = m.content;
  if (m.cards.some((c) => c.type === "preview")) t = t.replace(/(^|\n\n)\*\*Order preview[\s\S]*$/, "");
  if (m.cards.some((c) => c.type === "options")) t = t.replace(/^\d\. \*\*.*$\n?/gm, "").replace(/\n{3,}/g, "\n\n");
  return t.trim();
}
const nid = () => `m${++seq}`;

export default function Genie() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [awaiting, setAwaiting] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [cartLoading, setCartLoading] = useState(true);
  const [cartError, setCartError] = useState("");
  const [history, setHistory] = useState<{ id: string; title: string }[]>([]);
  const [ideas, setIdeas] = useState<Suggestions | null>(null);
  const voice = useVoice((t) => send(t));
  const toast = useToast();
  const [popupClosed, setPopupClosed] = useState("");
  const [sheet, setSheet] = useState<"history" | "cart" | null>(null);
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.innerWidth < 640);
  useEffect(() => {
    const onResize = () => setNarrow(window.innerWidth < 640);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const endRef = useRef<HTMLDivElement>(null);

  // Each cart update gets a sequence number; a response older than the newest applied one is dropped, so a slow
  // request can never overwrite a newer cart (e.g. the empty cart from page load after Genie added an item).
  const cartSeq = useRef(0);
  const cartApplied = useRef(0);
  const applyCart = useCallback((c: Cart, seq: number) => {
    if (seq < cartApplied.current) return;
    cartApplied.current = seq;
    setCart(c); setCartError("");
  }, []);
  const refreshCart = useCallback(async () => {
    const seq = ++cartSeq.current;
    try { applyCart(await api.cart(), seq); }
    catch (e) { if (seq >= cartApplied.current) setCartError(e instanceof ApiError ? e.message : "Cart unavailable"); }
    finally { setCartLoading(false); }
  }, [applyCart]);

  useEffect(() => {
    refreshCart();
    api.conversations().then((r) => setHistory(r.conversations)).catch(() => {});
    api.suggestions().then(setIdeas).catch(() => setIdeas(null));   // optional: time-of-day / weather ideas
  }, [refreshCart]);
  useEffect(() => { endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" }); }, [messages]);

  async function send(text: string) {
    const t = text.trim();
    if (!t || busy) return;
    setInput(""); setBusy(true);
    // patch this turn's reply by id: other messages (e.g. live order updates) may be appended while it streams
    const replyId = nid();
    const patchLast = (fn: (m: ChatMessage) => ChatMessage) =>
      setMessages((ms) => ms.map((m) => (m.id === replyId ? fn(m) : m)));
    setMessages((ms) => [...ms, { id: nid(), role: "user", content: t, trace: [], cards: [] },
      { id: replyId, role: "assistant", content: "", trace: [], cards: [], streaming: true }]);
    try {
    for await (const ev of chatStream(t, conversationId)) {
      if (ev.type === "conversation") setConversationId(ev.conversation_id);
      else if (ev.type === "tool_start") {
        const step: TraceStep = { tool: ev.tool, label: ev.label, args: ev.args, status: "running" };
        patchLast((m) => ({ ...m, trace: [...m.trace, step] }));
      } else if (ev.type === "tool_end") {
        patchLast((m) => {
          const trace = [...m.trace];
          // several calls of one tool can run at once (menus): finish the oldest one still running
          const idx = trace.findIndex((s) => s.tool === ev.tool && s.status === "running");
          const done: TraceStep = { tool: ev.tool, label: ev.label, args: ev.args, status: ev.status,
            summary: ev.summary, error_code: ev.error_code, duration_ms: ev.duration_ms };
          if (idx >= 0) trace[idx] = done; else trace.push(done);
          return { ...m, trace };
        });
        if (ev.status === "error") {
          const step = { status: ev.status, error_code: ev.error_code } as TraceStep;
          // plain words for users: drop the machine code ("ALLERGEN_PRESENT: contains peanut" -> "contains peanut")
          const plain = (ev.summary ?? "").replace(/^[A-Z_]+:\s*/, "");
          if (isBlocked(step)) toast("warning", "Skipped a dish that wasn't safe for you", plain);
          else if (ev.error_code !== "OVER_BUDGET") toast("error", "Something didn't work", plain);
        }
        if (CART_TOOLS.has(ev.tool)) refreshCart();
      } else if (ev.type === "card") {
        const card = { type: ev.card, data: ev.data } as ChatMessage["cards"][number];
        patchLast((m) => ({ ...m, cards: [...m.cards, card] }));
        if (card.type === "order" && card.data.status === "PLACED")
          toast("success", "Order placed", `${restaurantTitle(card.data)} · ${inr(card.data.total)} · ~${card.data.eta_minutes} min`);
        if (card.type === "group") toast("info", "Group order link ready", "Share it with friends — each person's diet and allergies are checked.");
      } else if (ev.type === "cart") {
        applyCart(ev.data, ++cartSeq.current);
      } else if (ev.type === "token") patchLast((m) => ({ ...m, content: m.content + ev.text }));
      else if (ev.type === "done") {
        setAwaiting(ev.awaiting); setConversationId(ev.conversation_id);
        voice.speak(ev.reply, ev.lang ?? "en");
        // reconcile: if a card or cart event was lost on the way, the final event carries them again
        const finalCards = (ev.cards ?? []) as ChatMessage["cards"];
        patchLast((m) => ({ ...m, content: ev.reply, streaming: false, cards: m.cards.length ? m.cards : finalCards }));
        if (ev.cart) applyCart(ev.cart, ++cartSeq.current);
        api.conversations().then((r) => setHistory(r.conversations)).catch(() => {});
      } else if (ev.type === "error") {
        patchLast((m) => ({ ...m, streaming: false, error: ev.message }));
        toast("error", "Genie hit a problem", ev.message);
      }
    }
    } catch {
      patchLast((m) => ({ ...m, error: m.error ?? "Something went wrong. Please try again." }));
    } finally {
      patchLast((m) => ({ ...m, streaming: false }));
      setBusy(false);    // never leave the chat locked
      refreshCart();     // final reconciliation after the turn
    }
  }

  async function loadConversation(id: string) {
    const c = await api.conversation(id);
    setConversationId(c.id); setAwaiting(c.awaiting);
    setMessages(c.messages.map((m) => ({ id: nid(), role: m.role, content: m.content, trace: m.trace ?? [], cards: [] })));
  }

  async function mutateCart(fn: () => Promise<Cart>) {
    setBusy(true);
    try { applyCart(await fn(), ++cartSeq.current); setAwaiting((a) => (a === "approval" || a === "hv_ack" ? null : a)); }
    catch (e) {
      const msg = e instanceof ApiError ? e.message : "Update failed";
      setCartError(msg);
      toast(e instanceof ApiError && /DIET|ALLERGEN|BUDGET|CLOSED/.test(e.code ?? "") ? "warning" : "error", "Cart not updated", msg);
    }
    finally { setBusy(false); }
  }

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  // G3: the newest order card in the chat follows the order live; each status change is posted into the chat
  const liveOrderId = [...messages].reverse().flatMap((m) => [...m.cards].reverse())
    .find((c) => c.type === "order")?.data?.order_id as string | undefined;
  const announced = useRef<Record<string, string>>({});
  const onOrderUpdate = useCallback((o: Order) => {
    const prev = announced.current[o.order_id];
    announced.current[o.order_id] = o.status;
    if (!prev || prev === o.status) return;          // first report = the status already shown on the card
    const text = `Update: your order from **${restaurantTitle(o)}** ${STATUS_TEXT[o.status] ?? `is ${o.status}`}`;
    setMessages((ms) => [...ms, { id: nid(), role: "assistant", content: text, trace: [], cards: [] }]);
    toast(o.status === "CANCELLED" ? "warning" : "success", "Order update", `${restaurantTitle(o)} · ${o.status.replace(/_/g, " ").toLowerCase()}`);
  }, [toast]);
  const lastPreview = [...messages].reverse().flatMap((m) => [...m.cards].reverse())
    .find((c) => c.type === "preview")?.data ?? null;
  const popupKey = `${awaiting}:${lastPreview?.confirmation_id ?? ""}:${messages.length}`;

  function onSubmit(e: FormEvent) { e.preventDefault(); send(input); }
  function newChat() { setMessages([]); setConversationId(null); setAwaiting(null); }
  const closeSheet = useCallback(() => setSheet(null), []);
  const itemCount = cart && !cart.is_empty ? cart.items.reduce((n, i) => n + i.quantity, 0) : 0;
  const cartPanel = (bare = false) => (
    <CartPanel cart={cart} loading={cartLoading} busy={busy} bare={bare}
      onQty={(id, q) => mutateCart(() => api.setQty(id, q))} onRemove={(id) => mutateCart(() => api.removeItem(id))} />
  );

  const historyList = (
    <>
      <div className="mt-2 text-xs font-semibold uppercase tracking-wide text-ink-soft">History</div>
      <ul className="space-y-1 overflow-y-auto text-sm">
        {history.map((h) => (
          <li key={h.id}><button onClick={() => { loadConversation(h.id); setSheet(null); }}
            className={`w-full truncate rounded-lg px-2 py-2 text-left hover:bg-line/60 ${h.id === conversationId ? "bg-line/80 font-medium" : "text-ink-soft"}`}>{h.title}</button></li>
        ))}
        {!history.length && <li className="text-xs text-ink-soft">No conversations yet.</li>}
      </ul>
    </>
  );

  return (
    <div className="mx-auto grid h-full max-w-7xl gap-3 p-2 sm:p-3 lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-4 lg:p-4 xl:grid-cols-[220px_minmax(0,1fr)_340px]">
      <aside className="hidden min-h-0 flex-col gap-2 xl:flex" aria-label="Conversations">
        <button onClick={newChat}
          className="flex items-center gap-2 rounded-xl border border-line bg-paper px-3 py-2 text-sm font-semibold hover:border-saffron">
          <MessageSquarePlus size={16} aria-hidden />New chat</button>
        {historyList}
      </aside>

      <Sheet open={sheet === "history"} onClose={closeSheet} side="left" title="Your chats">
        <button onClick={() => { newChat(); closeSheet(); }}
          className="mb-2 flex items-center gap-2 rounded-xl border border-line bg-paper px-3 py-2.5 text-sm font-semibold hover:border-saffron">
          <MessageSquarePlus size={16} aria-hidden />New chat</button>
        {historyList}
      </Sheet>
      <Sheet open={sheet === "cart"} onClose={closeSheet} side="bottom" title="Your cart">
        {cartError && <p role="alert" className="mb-2 rounded-lg bg-chili-soft px-3 py-2 text-xs text-chili">{cartError}</p>}
        <div className="min-h-[40dvh] flex-1">{cartPanel(true)}</div>
      </Sheet>

      <section className="flex min-h-0 min-w-0 flex-col rounded-2xl border border-line bg-paper" aria-label="Genie chat">
        <div className="flex items-center gap-1.5 border-b border-line px-2 py-1.5 xl:hidden" data-testid="chat-toolbar">
          <button onClick={() => setSheet("history")} className="inline-flex items-center gap-1.5 rounded-xl px-2.5 py-2 text-sm font-medium text-ink-soft hover:bg-line/60 hover:text-ink">
            <History size={16} aria-hidden />Chats</button>
          <button onClick={newChat} className="inline-flex items-center gap-1.5 rounded-xl px-2.5 py-2 text-sm font-medium text-ink-soft hover:bg-line/60 hover:text-ink">
            <MessageSquarePlus size={16} aria-hidden />New</button>
          <button onClick={() => setSheet("cart")} data-testid="cart-button" aria-label={`Open cart, ${itemCount} item${itemCount === 1 ? "" : "s"}`}
            className={`ml-auto inline-flex items-center gap-2 rounded-xl px-3 py-2 text-sm font-semibold lg:hidden ${itemCount ? "bg-ink text-cream" : "border border-line text-ink-soft"}`}>
            <ShoppingBag size={16} aria-hidden />
            {itemCount ? <><span>{itemCount}</span><span className="opacity-60">·</span><span>{inr(cart!.total)}</span></> : <span>Cart</span>}
          </button>
        </div>
        <div className="min-w-0 flex-1 space-y-4 overflow-y-auto p-3 sm:p-4" aria-live="polite">
          {!messages.length && (
            <div className="mx-auto mt-6 max-w-lg text-center">
              <span className="mx-auto mb-3 grid h-12 w-12 place-items-center rounded-2xl bg-saffron-soft text-saffron"><Sparkles size={22} aria-hidden /></span>
              <h1 className="font-display text-2xl font-bold">What are you craving?</h1>
              <p className="mt-1 text-sm text-ink-soft">Genie checks your diet, allergies, budget and delivery time on every step, and never orders without your go-ahead. Type or tap the mic — English or Hinglish.</p>
              {ideas && ideas.suggestions.length > 0 && (
                <div className="mt-5 rounded-2xl border border-line bg-cream/50 p-3 text-left" data-testid="ideas">
                  <div className="mb-2 flex items-center gap-2 text-sm font-semibold">
                    {(() => { const I = WEATHER_ICON[ideas.weather?.condition ?? ""] ?? Sparkles; return <I size={16} className="text-saffron" aria-hidden />; })()}
                    {ideas.headline}{ideas.weather?.temperature_c != null && ` · ${Math.round(ideas.weather.temperature_c)}°C`}
                  </div>
                  <ul className="space-y-1 text-sm">
                    {ideas.suggestions.map((d) => (
                      <li key={d.dish_id} className="flex justify-between gap-2"><span className="min-w-0 truncate">{d.name} <span className="text-xs text-ink-soft">· {d.restaurant_name} · {d.reason}</span></span><span className="shrink-0">{inr(d.price)}</span></li>
                    ))}
                  </ul>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button onClick={() => send("What should I eat?")} className="rounded-full bg-saffron px-3 py-1 text-xs font-semibold text-white">Show me these</button>
                    {ideas.prompts.map((p) => <button key={p} onClick={() => send(p)} className="rounded-full border border-line bg-paper px-3 py-1 text-xs hover:border-saffron">{p}</button>)}
                  </div>
                </div>
              )}
              <div className="mt-5 grid gap-2 text-left">
                {SUGGESTIONS.map((s) => <button key={s} onClick={() => send(s)} className="rounded-xl border border-line px-3 py-2 text-sm hover:border-saffron hover:bg-saffron-soft/40">{s}</button>)}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <div key={m.id} className={m.role === "user" ? "flex justify-end" : ""}>
              {m.role === "user" ? (
                <div className="max-w-[85%] rounded-2xl rounded-br-md bg-ink px-4 py-2 text-sm text-cream">{m.content}</div>
              ) : (
                <div className="max-w-full text-sm">
                  <ToolTrace steps={m.trace} awaitingApproval={m === lastAssistant && (awaiting === "approval" || awaiting === "hv_ack")} />
                  {m.content ? <Md text={displayText(m)} /> : m.streaming && <Dots />}
                  {m.error && <p role="alert" className="mt-1 rounded-lg bg-chili-soft px-3 py-2 text-chili">{m.error}</p>}
                  {m.cards.map((c, i) => c.type === "options" ? <OptionsCard key={i} options={c.data} disabled={busy} onPick={(n) => send(`add option ${n}`)} />
                    : c.type === "preview" ? <PreviewCard key={i} p={c.data} disabled={busy} awaiting={m === lastAssistant ? awaiting : null}
                      onConfirm={() => send("Yes, place the order")} onHighValue={() => send(`confirm ₹${c.data.total}`)} />
                      : c.type === "group" ? <GroupCard key={i} g={c.data} disabled={busy}
                        onCheckout={() => send("check out the group order")} onRefresh={() => send("who added what?")} />
                      : <OrderCard key={i} o={c.data} live={c.data.order_id === liveOrderId} onUpdate={onOrderUpdate} />)}
                </div>
              )}
            </div>
          ))}
          <div ref={endRef} />
        </div>
        {!busy && popupClosed !== popupKey && (
          <AnswerPopup awaiting={awaiting} preview={lastPreview as never} busy={busy}
            onSend={(t) => send(t)} onDismiss={() => setPopupClosed(popupKey)} />
        )}
        <div className="flex flex-wrap items-center gap-3 border-t border-line px-3 pt-2 text-xs text-ink-soft">
          {voice.canSpeak && (
            <button type="button" onClick={() => voice.setSpeakReplies(!voice.speakReplies)} aria-pressed={voice.speakReplies}
              className={`inline-flex items-center gap-1 rounded-full px-2 py-1 ${voice.speakReplies ? "bg-saffron-soft text-saffron-dark" : "hover:bg-line/60"}`}>
              {voice.speakReplies ? <Volume2 size={14} aria-hidden /> : <VolumeX size={14} aria-hidden />}Speak replies</button>
          )}
          {voice.canListen && voice.canSpeak && (
            <button type="button" onClick={() => { const on = !voice.handsFree; voice.setHandsFree(on); if (on) { voice.setSpeakReplies(true); voice.start(); } }}
              aria-pressed={voice.handsFree}
              className={`inline-flex items-center gap-1 rounded-full px-2 py-1 ${voice.handsFree ? "bg-saffron-soft text-saffron-dark" : "hover:bg-line/60"}`}>
              <Headphones size={14} aria-hidden />Hands-free</button>
          )}
          {voice.listening && <span className="inline-flex items-center gap-1 text-chili" role="status"><span className="h-2 w-2 animate-pulse rounded-full bg-chili" />Listening… {voice.interim && <em className="not-italic text-ink">“{voice.interim}”</em>}</span>}
          {voice.error && <span role="alert" className="text-chili">{voice.error}</span>}
        </div>
        <form onSubmit={onSubmit} className="flex items-end gap-2 p-3 pt-2">
          <button type="button" onClick={() => (voice.listening ? voice.stop() : voice.start())} disabled={busy || !voice.canListen}
            aria-label={voice.listening ? "Stop listening" : "Speak your order"} aria-pressed={voice.listening}
            title={voice.canListen ? "Speak your order (English or Hinglish)" : "Voice input isn't supported in this browser"}
            className={`grid h-11 w-11 shrink-0 place-items-center rounded-xl border ${voice.listening ? "border-chili bg-chili-soft text-chili" : "border-line text-ink-soft hover:border-saffron hover:text-saffron"} disabled:opacity-40`}>
            {voice.listening ? <MicOff size={18} /> : <Mic size={18} />}
          </button>
          <label htmlFor="msg" className="sr-only">Message Genie</label>
          <textarea id="msg" rows={1} value={voice.listening ? voice.interim : input} onChange={(e) => setInput(e.target.value)} placeholder={voice.listening ? "Listening…" : narrow ? "Ask Genie…" : "Ask Genie… e.g. biryani under ₹400 in 40 min"}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }}
            className="max-h-32 min-h-[44px] min-w-0 flex-1 resize-none rounded-xl border border-line px-3 py-2.5 text-base outline-none focus:border-saffron sm:text-sm" />
          <button type="submit" disabled={busy || !input.trim()} aria-label="Send"
            className="grid h-11 w-11 place-items-center rounded-xl bg-saffron text-white disabled:bg-saffron/40"><SendHorizonal size={18} /></button>
        </form>
      </section>

      <div className="hidden min-h-0 flex-col lg:flex">
        {cartError && <p role="alert" className="mb-2 rounded-lg bg-chili-soft px-3 py-2 text-xs text-chili">{cartError}</p>}
        {cartPanel()}
      </div>
    </div>
  );
}
