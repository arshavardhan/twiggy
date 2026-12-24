import { afterEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ToolTrace } from "../components/ToolTrace";
import type { TraceStep } from "../api/types";

const steps: TraceStep[] = [
  { tool: "search_restaurants", label: "Searching restaurants", args: {}, status: "ok", summary: "12 restaurant(s) matched", duration_ms: 812 },
  { tool: "get_menu", label: "Retrieving menu", args: {}, status: "ok", summary: "Tiffin Express 76: 9 eligible dish(es)", duration_ms: 40 },
  { tool: "get_menu", label: "Retrieving menu", args: {}, status: "ok", summary: "Dosa Darbar 58: 11 eligible dish(es)", duration_ms: 41 },
];

afterEach(() => { localStorage.clear(); window.history.replaceState(null, "", "/"); });

describe("ToolTrace", () => {
  it("speaks plain language to users", async () => {
    render(<ToolTrace steps={steps} />);
    const t = screen.getByTestId("tool-trace");
    expect(t).toHaveTextContent("Searched restaurants · checked 2 menus");
    // one plain line: nothing to expand, no internals (tool names, timings, raw results)
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(t).not.toHaveTextContent(/MCP|get_menu|812 ms|eligible dish|matched/);
  });

  it("shows the running step while Genie works", () => {
    render(<ToolTrace steps={[{ tool: "get_menu", label: "Retrieving menu", args: {}, status: "running" }]} />);
    expect(screen.getByTestId("tool-trace")).toHaveTextContent("Checking menus…");
  });

  it("shows MCP tool names and timings with ?debug=1", async () => {
    window.history.replaceState(null, "", "/?debug=1");
    render(<ToolTrace steps={steps} />);
    const t = screen.getByTestId("tool-trace");
    expect(t).toHaveTextContent("3 MCP tool calls");
    await userEvent.click(screen.getByRole("button"));
    expect(t).toHaveTextContent("search_restaurants · 812 ms");
  });
});
