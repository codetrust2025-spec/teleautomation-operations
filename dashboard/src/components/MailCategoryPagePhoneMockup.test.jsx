// Selection Related on an iPhone follows its approved mockup (16 Nov 2026):
// "Search mail alerts..." and the phone rules scoped to Selection and to
// phones. Its five counters are the common Tabs (15 Dec 2026), with the
// mockup's short labels on phones.
import React from "react";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { MailCategoryPage } from "./MailCategoryPage.jsx";

const here = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(here, "MailCategoryPage.css"), "utf-8").replace(/\r\n/g, "\n");

function phone(matches) {
  vi.stubGlobal("matchMedia", (query) => ({
    matches: matches && query === "(max-width: 640px)", media: query,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {},
  }));
}
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ groups: [], emails: [], notifications: [], total: 0, companies: [], summary: {} }), { status: 200, headers: { "Content-Type": "application/json" } })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
// What a phone draws: the short label where a tab has one (Tabs.jsx shows
// it under 768px and keeps the full name for assistive technology).
const labels = async (name, onPhone) => within(await screen.findByRole("tablist", { name })).getAllByRole("tab")
  .map((t) => (onPhone && t.querySelector(".ui-tabs__label--short")) || t.querySelector(".ui-tabs__label")).map((l) => l.textContent);

describe("Selection Related on a phone", () => {
  it("labels the counters as the mockup does and says what the search searches", async () => {
    phone(true);
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    expect(await labels("Selection Related tabs", true)).toEqual(["Unread", "Opened", "AI Retry", "Booking", "All Alerts"]);
    expect(screen.getByLabelText("Search notifications")).toHaveAttribute("placeholder", "Search mail alerts...");
    // The full meaning stays in the tab's title.
    expect(screen.getByRole("tab", { name: /Booking/ })).toHaveAttribute("title", "Booking failed Selection alerts");
  });

  it("keeps the full wording on wider screens", async () => {
    phone(false);
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    expect((await labels("Selection Related tabs"))[3]).toBe("Booking failed");
    expect(screen.getByLabelText("Search notifications")).toHaveAttribute("placeholder", "Search");
  });

  it("gives Interview Related phones the same five short counters, keeping its own search wording", async () => {
    phone(true);
    render(<ConfirmProvider><MailCategoryPage category="interview" /></ConfirmProvider>);
    expect(await labels("Interview Related tabs", true)).toEqual(["Unread", "Opened", "AI Retry", "Booking", "All Alerts"]);
    expect(screen.getByLabelText("Search notifications")).toHaveAttribute("placeholder", "Search");
  });
});

describe("the phone stylesheet", () => {
  const block = CSS.slice(CSS.indexOf("/* Selection Related on an iPhone, matched"));
  const rules = block.replace(/\/\*[\s\S]*?\*\//g, "");
  it("scopes every rule in the phone block to Selection Related", () => {
    const selectors = [...rules.matchAll(/^\s*([^@/{}\n][^{}]*)\{/gm)].map((m) => m[1].trim());
    expect(selectors.length).toBeGreaterThan(25);
    for (const selector of selectors) for (const part of selector.replaceAll(":is(.mcp--selection, .mcp--interview)", ".mcp--selection").split(",")) expect(part).toMatch(/mcp--selection/);
  });
  it("keeps phone inputs at 16px so iOS never zooms into them", () => {
    for (const [, selector, body] of rules.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (/(^|\s)(input|select)(?=[\s,:[{]|$)/.test(selector.trim())) expect(body).not.toMatch(/font-size:\s*1[0-5](\.\d+)?px/);
    }
  });
});

describe("the counters are the common Tabs (15 Dec 2026)", () => {
  it("draws no tile layout of its own: no grid, container query or tile rules remain", () => {
    expect(CSS).not.toMatch(/\.mcp-tile\b/);
    expect(CSS).not.toMatch(/@container mcp-tiles/);
    expect(CSS).not.toMatch(/\.mcp-tiles \{[^}]*grid-template-columns/);
  });
  it("keeps every counter's count and its full name in the tab", async () => {
    phone(true);
    render(<ConfirmProvider><MailCategoryPage category="interview" /></ConfirmProvider>);
    const tabs = within(await screen.findByRole("tablist", { name: "Interview Related tabs" })).getAllByRole("tab");
    expect(tabs).toHaveLength(5);
    for (const tab of tabs) {
      expect(tab).toHaveClass("ui-tabs__tab");
      expect(tab.querySelector(".ui-tabs__count").textContent).toMatch(/^\d+$/);
    }
    expect(tabs[3]).toHaveAccessibleName(/^Booking failed/);
  });
});
