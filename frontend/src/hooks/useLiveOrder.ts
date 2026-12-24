import { useEffect, useState } from "react";
import { orderEvents } from "../api/client";
import type { Order } from "../api/types";

export const FINAL = new Set(["DELIVERED", "CANCELLED"]);

/** Follows one order over Server-Sent Events until it is DELIVERED or CANCELLED.
 * The server ends each stream after a few minutes (serverless limit), so this reconnects until the order is final.
 * `onUpdate` fires for every status the server reports (including the first one). */
export function useLiveOrder(orderId: string | null | undefined, enabled = true,
                             onUpdate?: (o: Order) => void): { order: Order | null; live: boolean } {
  const [order, setOrder] = useState<Order | null>(null);
  const [live, setLive] = useState(false);

  useEffect(() => {
    if (!orderId || !enabled) return;
    const ctl = new AbortController();
    (async () => {
      let final = false;
      for (let attempt = 0; attempt < 30 && !final && !ctl.signal.aborted; attempt++) {
        try {
          setLive(true);
          for await (const ev of orderEvents(orderId, ctl.signal)) {
            setOrder(ev);
            onUpdate?.(ev);
            final = FINAL.has(ev.status);
          }
        } catch { /* network drop: retry below */ }
        if (!final && !ctl.signal.aborted) await new Promise((r) => setTimeout(r, 1500));
      }
      if (!ctl.signal.aborted) setLive(false);
    })();
    return () => { ctl.abort(); setLive(false); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId, enabled]);

  return { order, live };
}

/** How each status reads in the chat. */
export const STATUS_TEXT: Record<string, string> = {
  PLACED: "has been placed",
  ACCEPTED: "was accepted by the restaurant",
  PREPARING: "is being prepared",
  OUT_FOR_DELIVERY: "is out for delivery",
  DELIVERED: "has been delivered — enjoy your meal!",
  CANCELLED: "was cancelled",
};
