# Connect an AI assistant to Twiggy

Twiggy's catalogue, cart and orders are an **MCP server**, so any MCP-capable assistant can order food through it,
under the same diet, allergy, budget and confirmation rules as Genie. Assistants always show you the preview and wait
for your "yes": `place_order` refuses anything without the confirmation id from that exact preview.

| | |
|---|---|
| MCP server | `https://twiggy-two-tau.vercel.app/mcp` |
| Transport | Streamable HTTP |
| Auth | `Authorization: Bearer tg_...` |

## 1. Get a token

**Your own account (recommended).** Sign in at https://twiggy-two-tau.vercel.app → **Profile** →
**Connect an AI assistant** → **Create connection token**. The page shows ready-to-paste configs for every client below,
already filled in with your token.

- It acts as your account (your diet, allergies, address and orders) for 30 days.
- It keeps working after you log out of the web app. Create a new one at any time; keep it private.

**A throwaway test user** (for trying things out):

```bash
curl -X POST https://twiggy-two-tau.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Delhi","budget":500}'
```

## 2. Add Twiggy to your assistant

Replace `tg_...` with your token.

### Claude Desktop

Settings → Developer → **Edit Config**, add this, then restart Claude Desktop (needs Node.js for `npx`):

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://twiggy-two-tau.vercel.app/mcp", "--header", "Authorization:${AUTH}"],
      "env": { "AUTH": "Bearer tg_..." }
    }
  }
}
```

### Cursor

`~/.cursor/mcp.json` (or Cursor → Settings → MCP → Add):

```json
{ "mcpServers": { "twiggy": { "url": "https://twiggy-two-tau.vercel.app/mcp", "headers": { "Authorization": "Bearer tg_..." } } } }
```

### VS Code (GitHub Copilot agent mode)

`.vscode/mcp.json` in your workspace. Don't commit this file: it contains your token.

```json
{ "servers": { "twiggy": { "type": "http", "url": "https://twiggy-two-tau.vercel.app/mcp", "headers": { "Authorization": "Bearer tg_..." } } } }
```

### Claude Code

```bash
claude mcp add --transport http twiggy https://twiggy-two-tau.vercel.app/mcp --header "Authorization: Bearer tg_..."
```

If your version doesn't send the header, use the JSON form instead:

```bash
claude mcp add-json twiggy '{"type":"http","url":"https://twiggy-two-tau.vercel.app/mcp","headers":{"Authorization":"Bearer tg_..."}}'
```

### MCP Inspector (for testing)

`npx @modelcontextprotocol/inspector` → transport **Streamable HTTP**, URL `https://twiggy-two-tau.vercel.app/mcp`,
header `Authorization: Bearer tg_...`.

### Your own code (Python)

[`examples/mcp_client.py`](../examples/mcp_client.py) searches, adds a safe dish, shows the preview and asks you before
ordering:

```bash
pip install "mcp==2.3.0"
python examples/mcp_client.py                         # live site, a fresh test user
python examples/mcp_client.py --token tg_...          # your own account
python examples/mcp_client.py --dish pani --budget 300 --yes   # no prompt (for scripts)
```

The core of it:

```python
async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http, \
        Client(streamable_http_client(f"{base}/mcp/", http_client=http), mode="legacy") as mcp:
    found = (await mcp.call_tool("search_restaurants", {"max_budget": 300})).structured_content
```

## 3. Try it

Ask your assistant: **"Order a veg dish under ₹300 from Twiggy."** It searches, adds a dish, shows the bill and asks
before ordering. Then: "where is my order?", "order my usual", "cancel it".

## Tools

The 8 required tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`,
`track_order`, `cancel_order`. Extras: `remove_from_cart`, `suggest_dishes`, `get_preferences`, `create_group_order`,
`group_order_status`, `checkout_group_order`. Every tool returns `{ok, result}` or `{ok: false, error: {code, message}}`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| 401 / "Missing or invalid token" | The token expired (30 days for connection tokens, 24 h for test users) or was mistyped: create a new one |
| No restaurants found | Restaurants follow real opening hours; late at night most are closed |
| `INVALID_CONFIRMATION` | The cart changed after the preview: ask for a new preview, then confirm |
| Claude Desktop doesn't show Twiggy | Install Node.js, check the JSON is valid, restart Claude Desktop fully |
