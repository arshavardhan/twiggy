import { useState } from "react";
import { Check, Copy, KeyRound, Plug } from "lucide-react";
import { api, ApiError } from "../api/client";
import { Button } from "./ui";

type Tab = "claude" | "cursor" | "vscode" | "claudecode" | "python";
const TABS: [Tab, string][] = [["claude", "Claude Desktop"], ["cursor", "Cursor"], ["vscode", "VS Code"],
  ["claudecode", "Claude Code"], ["python", "Python"]];

/** Ready-to-paste MCP client configs for this user's own connection token. */
export function configFor(tab: Tab, url: string, token: string): { where: string; text: string } {
  const auth = `Bearer ${token}`;
  switch (tab) {
    case "claude": return { where: "Claude Desktop → Settings → Developer → Edit Config (needs Node.js), then restart Claude",
      text: JSON.stringify({ mcpServers: { twiggy: { command: "npx", args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH}"], env: { AUTH: auth } } } }, null, 2) };
    case "cursor": return { where: "~/.cursor/mcp.json (or Cursor → Settings → MCP → Add)",
      text: JSON.stringify({ mcpServers: { twiggy: { url, headers: { Authorization: auth } } } }, null, 2) };
    case "vscode": return { where: ".vscode/mcp.json in your workspace (GitHub Copilot agent mode)",
      text: JSON.stringify({ servers: { twiggy: { type: "http", url, headers: { Authorization: auth } } } }, null, 2) };
    case "claudecode": return { where: "Run in a terminal",
      text: `claude mcp add --transport http twiggy ${url} --header "Authorization: ${auth}"` };
    case "python": return { where: "pip install \"mcp==2.3.0\", then run the example from the repo",
      text: `python examples/mcp_client.py --url ${url.replace(/\/mcp$/, "")} --token ${token}` };
  }
}

export function ConnectAssistant() {
  const url = `${window.location.origin}/mcp`;
  const [token, setToken] = useState<string | null>(null);
  const [expires, setExpires] = useState("");
  const [tab, setTab] = useState<Tab>("claude");
  const [copied, setCopied] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function create() {
    setBusy(true); setError("");
    try { const r = await api.assistantToken(); setToken(r.token); setExpires(r.expires_at); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not create a token"); }
    finally { setBusy(false); }
  }
  async function copy(text: string, what: string) {
    try { await navigator.clipboard.writeText(text); setCopied(what); setTimeout(() => setCopied(""), 1500); } catch { /* clipboard blocked */ }
  }
  const cfg = token ? configFor(tab, url, token) : null;

  return (
    <section className="mt-6 rounded-3xl border border-line bg-paper p-5" data-testid="connect-assistant">
      <h2 className="flex items-center gap-2 font-display text-lg font-bold"><Plug size={18} aria-hidden />Connect an AI assistant</h2>
      <p className="mt-1 text-sm text-ink-soft">Order from Claude Desktop, Cursor, VS Code, Claude Code or your own code. They use the same
        MCP server as Genie, with the same diet, allergy and budget checks, and always ask before placing an order.</p>
      <div className="mt-3 flex items-center gap-2 text-sm">
        <span className="text-ink-soft">MCP server</span>
        <code className="rounded-lg bg-cream px-2 py-1">{url}</code>
        <button type="button" onClick={() => copy(url, "url")} aria-label="Copy MCP address" className="text-ink-soft hover:text-ink">
          {copied === "url" ? <Check size={14} /> : <Copy size={14} />}</button>
      </div>
      {!token ? (
        <div className="mt-4">
          <Button onClick={create} disabled={busy}><KeyRound size={14} aria-hidden />Create connection token</Button>
          <p className="mt-2 text-xs text-ink-soft">The token acts as your account for 30 days and keeps working after you log out here. Keep it private.</p>
        </div>
      ) : (
        <div className="mt-4">
          <p className="text-xs text-ink-soft">Shown once. Valid until {new Date(expires).toLocaleDateString()}. Create a new one any time.</p>
          <div role="tablist" className="mt-3 flex flex-wrap gap-1">
            {TABS.map(([k, label]) => (
              <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
                className={`rounded-full px-3 py-1 text-xs ${tab === k ? "bg-ink text-cream" : "border border-line hover:border-saffron"}`}>{label}</button>
            ))}
          </div>
          {cfg && (
            <div className="mt-3">
              <div className="mb-1 text-xs text-ink-soft">{cfg.where}</div>
              <div className="relative">
                <pre className="overflow-x-auto rounded-xl bg-ink p-3 text-xs text-cream" data-testid="connect-config">{cfg.text}</pre>
                <button type="button" onClick={() => copy(cfg.text, tab)} className="absolute right-2 top-2 rounded-md bg-cream/10 px-2 py-1 text-xs text-cream hover:bg-cream/20">
                  {copied === tab ? "Copied" : "Copy"}</button>
              </div>
              <p className="mt-2 text-xs text-ink-soft">Then ask: "Order a veg dish under ₹300 from Twiggy." The assistant shows the preview and waits for your yes.</p>
            </div>
          )}
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-chili">{error}</p>}
    </section>
  );
}
