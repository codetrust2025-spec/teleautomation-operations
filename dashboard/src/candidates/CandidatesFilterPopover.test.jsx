/**
 * Candidates: the Filters popup opens under the Filters button (7 Dec 2026).
 *
 * The bug: the popup was position: absolute inside the toolbar's controls
 * box, but on this page that box is display: contents, so the popup hung off
 * a far ancestor -- it opened at the bottom right, made the page taller (a
 * large blank space), and focusing its first field scrolled the page there.
 * Now it is the shared AnchoredPopover: fixed, under the button, clamped to
 * the viewport, and it never adds to the page.
 *
 * Driven through the page (CandidatesPanel). jsdom has no layout, so the
 * button's rect and the popup's natural size are given; the document height
 * a real browser computes is measured by the layout harness and on the live
 * site, and here by what decides it: the popup is out of the page's flow.
 */
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../context/ConfirmContext.jsx", () => ({
  useConfirm: () => ({ confirm: vi.fn(async () => true) }),
}));
vi.mock("../context/AuthContext.jsx", () => ({
  useAuth: () => ({ role: "admin", reference: "", enabled: false }),
}));
vi.mock("../dailyOps/PendingWorksProvider.jsx", () => ({
  consumePendingWorkOpenIntent: () => null,
}));

import { CandidatesPanel } from "./candidatesModule.jsx";
import { captureLayout } from "../test/captureLayout.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "..", "index.css"), "utf8").replace(/\r\n/g, "\n");

let calls;
let original;
let viewport;
let button;
let popup;

const rect = ({ left, top, width, height }) => ({
  left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON() {},
});

beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn((url) => {
    calls.push(String(url));
    return Promise.resolve({
      ok: true,
      json: () => Promise.resolve({ status: "ok", stats: { pending_count: 0, top_performers: [], references: [] }, candidates: [] }),
    });
  }));
  viewport = { width: window.innerWidth, height: window.innerHeight };
  // What a browser would measure: the Filters button, the popup's own size.
  button = { left: 700, top: 120, width: 100, height: 44 };
  popup = { width: 360, height: 330 };
  original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getRect() {
    if (this.classList?.contains("cand-bar__filters")) return rect(button);
    if (this.classList?.contains("cand-filter-pop")) return rect({ left: 0, top: 0, ...popup });
    return rect({ left: 0, top: 0, width: 0, height: 0 });
  };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  HTMLElement.prototype.getBoundingClientRect = original;
  window.innerWidth = viewport.width;
  window.innerHeight = viewport.height;
});

function setViewport(width, height) {
  window.innerWidth = width;
  window.innerHeight = height;
}

async function renderPanel() {
  render(<CandidatesPanel />);
  await waitFor(() => expect(calls.length).toBeGreaterThan(0));
}

const filtersButton = () => screen.getByRole("button", { name: /^Filters/ });
function openFilters() {
  fireEvent.click(filtersButton());
  return screen.getByRole("dialog", { name: "Filters" });
}
const listQueries = () => calls
  .filter((u) => /\/candidates(\?|$)/.test(u))
  .map((u) => new URL(u, "http://localhost").searchParams);

describe("Candidates Filters popup: anchored", () => {
  it("opens directly under the Filters button on a desktop", async () => {
    setViewport(1440, 900);
    await renderPanel();
    const pop = openFilters();
    expect(pop.style.position).toBe("fixed");
    // 8px under the button (the shared panel), left edges together.
    expect(pop.style.top).toBe("172px");
    expect(pop.style.left).toBe("700px");
    expect(pop.dataset.placement).toBe("bottom");
    captureLayout("candidates-filters-popover");
  });

  it("opens under the button at tablet width, where Filters starts the second row", async () => {
    setViewport(768, 1024);
    button = { left: 24, top: 236, width: 104, height: 44 };
    await renderPanel();
    const pop = openFilters();
    expect(pop.style.top).toBe("288px");
    expect(pop.style.left).toBe("24px");
  });

  it("stays inside a phone's screen: shifted in from the right edge", async () => {
    setViewport(375, 812);
    button = { left: 16, top: 176, width: 124, height: 44 };
    popup = { width: 359, height: 360 };
    await renderPanel();
    const pop = openFilters();
    expect(pop.style.top).toBe("228px");
    expect(pop.style.left).toBe("8px");
    expect(8 + popup.width).toBeLessThanOrEqual(375 - 8);
  });

  it("opens to the left when there is no room to the right", async () => {
    setViewport(1024, 768);
    button = { left: 900, top: 120, width: 100, height: 44 };
    await renderPanel();
    expect(openFilters().style.left).toBe(`${1000 - 360}px`);
  });

  it("flips above the button when there is no room below", async () => {
    setViewport(1440, 900);
    button = { left: 700, top: 780, width: 100, height: 44 };
    await renderPanel();
    const pop = openFilters();
    expect(pop.dataset.placement).toBe("top");
    expect(pop.style.top).toBe(`${780 - 8 - 330}px`);
  });

  it("caps its height to the room it has, so Apply is never under the fold", async () => {
    setViewport(1440, 500);
    button = { left: 700, top: 120, width: 100, height: 44 };
    popup = { width: 360, height: 420 };
    await renderPanel();
    const pop = openFilters();
    // Below: 500 - 8 - 172 = 320, more than the 106 above.
    expect(pop.style.top).toBe("172px");
    expect(pop.style.maxHeight).toBe("320px");
  });

  it("follows the button when the page scrolls", async () => {
    setViewport(1440, 900);
    await renderPanel();
    const pop = openFilters();
    button = { ...button, top: 40 };
    act(() => { fireEvent.scroll(window); });
    expect(pop.style.top).toBe("92px");
  });
});

describe("Candidates Filters popup: no page shift", () => {
  it("is out of the page's flow, so opening it cannot change the document height", async () => {
    setViewport(1440, 900);
    await renderPanel();
    const pop = openFilters();
    // A fixed box adds nothing to the page's height or scroll range; the old
    // absolute one, placed off a far ancestor, made the page taller.
    expect(pop.style.position).toBe("fixed");
    expect(pop).toHaveClass("ui-popover");
  });

  it("focuses its first field without scrolling the page", async () => {
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    try {
      setViewport(1440, 900);
      await renderPanel();
      openFilters();
      const first = screen.getByLabelText("Filter by service type");
      expect(document.activeElement).toBe(first);
      const call = focus.mock.contexts.indexOf(first);
      expect(call).toBeGreaterThan(-1);
      expect(focus.mock.calls[call][0]).toEqual({ preventScroll: true });
    } finally {
      focus.mockRestore();
    }
  });

  it("is placed by no stylesheet rule of its own: no absolute, no bottom sheet", () => {
    const at = CSS.indexOf("/* ── Candidates page: Search · Filters · Sort, compact cards (owner, 24 Nov)");
    const block = CSS.slice(at, CSS.indexOf("/* ── Edit Candidate modal: proof cards, footer and scroll", at));
    // The panel is the shared one (components/ui/filters.css): fixed, and
    // placed by AnchoredPopover alone. The page adds no placement of its own.
    expect(block).not.toMatch(/\.cand-filter-pop \{/);
    const shared = readFileSync(join(HERE, "..", "components", "ui", "filters.css"), "utf8").replace(/\r\n/g, "\n");
    const panel = shared.match(/\n\.ui-filter-panel \{([^}]*)\}/)[1];
    expect(panel).toMatch(/position: fixed;/);
    expect(panel).not.toMatch(/position:\s*absolute/);
    expect(panel).not.toMatch(/\b(top|bottom|right|left):/);
  });
});

describe("Candidates Filters popup: Apply and Reset Filters unchanged", () => {
  it("applies the chosen filters and closes", async () => {
    await renderPanel();
    fireEvent.change(within(openFilters()).getByLabelText("Filter by service type"), { target: { value: "round_wise" } });
    fireEvent.click(screen.getByRole("button", { name: /^Apply/ }));
    expect(screen.queryByRole("dialog", { name: "Filters" })).toBeNull();
    await waitFor(() => expect(listQueries().some((p) => p.get("service_type") === "round_wise")).toBe(true));
    expect(filtersButton()).toHaveAccessibleName(/Filters, \d in use/);
  });

  it("Reset Filters in the popup puts every filter back and the list follows", async () => {
    await renderPanel();
    fireEvent.change(within(openFilters()).getByLabelText("Filter by service type"), { target: { value: "round_wise" } });
    fireEvent.click(screen.getByRole("button", { name: /^Apply/ }));
    await waitFor(() => expect(listQueries().some((p) => p.get("service_type") === "round_wise")).toBe(true));

    const pop = openFilters();
    expect(within(pop).getByLabelText("Filter by service type")).toHaveValue("round_wise");
    const before = calls.length;
    fireEvent.click(within(pop).getByRole("button", { name: /^Reset/ }));
    expect(within(pop).getByLabelText("Filter by service type")).toHaveValue("all");
    await waitFor(() => expect(calls.length).toBeGreaterThan(before));
    expect(listQueries().at(-1).has("service_type")).toBe(false);
    expect(filtersButton()).toHaveAccessibleName("Filters");
  });
});
