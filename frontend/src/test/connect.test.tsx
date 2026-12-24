import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { configFor } from "../components/ConnectAssistant";
import { emptyCart, json, mockFetch, profile, renderApp } from "./helpers";

const me = () => json({ user: { id: "u1", email: "a@b.com" }, profile });

describe("Connect an AI assistant", () => {
  it("creates a connection token and shows ready-to-paste configs", async () => {
    localStorage.setItem("twiggy.token", "tg_session");
    const calls = mockFetch({
      "GET /api/auth/me": me,
      "GET /api/cart": () => json(emptyCart),
      "GET /api/genie/conversations": () => json({ conversations: [] }),
      "POST /api/auth/assistant-token": () => json({ token: "tg_conn123", expires_at: "2027-01-20T13:00:00+05:30", mcp_url: "/mcp" }),
    });
    renderApp("/profile");
    const card = await screen.findByTestId("connect-assistant");
    expect(card).toHaveTextContent(`${window.location.origin}/mcp`);
    expect(within(card).queryByTestId("connect-config")).not.toBeInTheDocument();   // no token shown until asked
    await userEvent.click(within(card).getByRole("button", { name: /create connection token/i }));
    const cfg = await within(card).findByTestId("connect-config");
    expect(calls.some((c) => c.url === "/api/auth/assistant-token" && c.method === "POST")).toBe(true);
    expect(cfg).toHaveTextContent("mcp-remote");
    expect(cfg).toHaveTextContent("Bearer tg_conn123");
    expect(cfg).not.toHaveTextContent("tg_session");                               // never the web session token
    await userEvent.click(within(card).getByRole("tab", { name: "Cursor" }));
    expect(within(card).getByTestId("connect-config")).toHaveTextContent('"url"');
    await userEvent.click(within(card).getByRole("tab", { name: "Claude Code" }));
    expect(within(card).getByTestId("connect-config")).toHaveTextContent("claude mcp add --transport http twiggy");
  });

  it("builds valid configs for every client", () => {
    const url = "https://twiggy.example/mcp";
    const claude = JSON.parse(configFor("claude", url, "tg_x").text);
    expect(claude.mcpServers.twiggy.args).toContain(url);
    expect(claude.mcpServers.twiggy.env.AUTH).toBe("Bearer tg_x");
    expect(JSON.parse(configFor("cursor", url, "tg_x").text).mcpServers.twiggy).toEqual({ url, headers: { Authorization: "Bearer tg_x" } });
    expect(JSON.parse(configFor("vscode", url, "tg_x").text).servers.twiggy).toEqual({ type: "http", url, headers: { Authorization: "Bearer tg_x" } });
    expect(configFor("python", url, "tg_x").text).toBe("python examples/mcp_client.py --url https://twiggy.example --token tg_x");
  });
});
