import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ShieldCheck } from "lucide-react";
import { api, ApiError, inr } from "../api/client";
import { Button } from "../components/ui";

/** Out-of-band human approval for external MCP clients when the server runs in strict approval mode. */
export default function Approve() {
  const { id = "" } = useParams();
  const [c, setC] = useState<Awaited<ReturnType<typeof api.confirmation>> | null>(null);
  const [hv, setHv] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => { api.confirmation(id).then(setC).catch((e) => setMsg(e instanceof ApiError ? e.message : "Not found")); }, [id]);
  async function approve() {
    try { const r = await api.approve(id, hv); setMsg(`Approved (${r.status}). Return to your assistant and ask it to place the order.`); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : "Approval failed"); }
  }
  return (
    <div className="mx-auto max-w-md p-4">
      <div className="rounded-3xl border border-line bg-paper p-6">
        <h1 className="mb-2 flex items-center gap-2 font-display text-xl font-bold"><ShieldCheck className="text-leaf" aria-hidden />Approve order</h1>
        {c && (
          <>
            <p className="text-sm text-ink-soft">An assistant connected to your Twiggy account wants to place an order.</p>
            <p className="mt-3 text-2xl font-bold">{inr(c.total)}</p>
            <p className="text-xs text-ink-soft">{c.snapshot.items.reduce((n, i) => n + i.quantity, 0)} item(s) · status {c.status} · expires {new Date(c.expires_at).toLocaleTimeString()}</p>
            {c.requires_high_value_ack && (
              <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={hv} onChange={(e) => setHv(e.target.checked)} />I confirm this amount above ₹2,000</label>
            )}
            <Button className="mt-4 w-full" onClick={approve} disabled={c.status !== "PENDING" || (c.requires_high_value_ack && !hv)}>Approve</Button>
          </>
        )}
        {msg && <p role="status" className="mt-3 text-sm">{msg}</p>}
        <Link to="/" className="mt-4 block text-sm text-saffron">Back to Genie</Link>
      </div>
    </div>
  );
}
