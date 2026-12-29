/**
 * Candidates table: sticky header, an explained tick, readable notes, a payment
 * cell with a clear hierarchy, and Edit/Delete that say what they do.
 *
 * The proof states ("Proof file lost", "Recorded — proof missing") and every
 * existing control are asserted to survive the redesign.
 */
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const confirmMock = vi.hoisted(() => vi.fn());
vi.mock("../context/ConfirmContext.jsx", () => ({ useConfirm: () => ({ confirm: confirmMock }) }));
vi.mock("../context/AuthContext.jsx", () => ({
  useAuth: () => ({ role: "admin", reference: "", enabled: false }),
}));
vi.mock("../dailyOps/PendingWorksProvider.jsx", () => ({
  consumePendingWorkOpenIntent: () => null,
}));

import { CandidatesPanel, deleteRowMessage } from "./candidatesModule.jsx";

const HERE = dirname(fileURLToPath(import.meta.url));
// Normalised: the stylesheet is checked out with CRLF on Windows.
const CSS = readFileSync(join(HERE, "..", "index.css"), "utf8").replace(/\r\n/g, "\n");

const LONG_NOTE =
  "Candidate asked to move the second round to next week because of a clash with another interview; confirm by Friday evening.";
const LONG_FOLLOW_UP =
  "Will pay the remaining amount in 7-10 days as agreed with the client, call on Monday to confirm the transfer date.";

const base = {
  stage: "in_progress",
  service_type: "profile_service",
  technology: "Java",
  reference: "Test Owner",
  date: "2026-09-10",
  logged_date: "2026-09-10",
  expected_payment: 20000,
  resume_count: 1,
  slot_count: 1,
};
const verified = {
  id: "p1",
  attachment_type: "payment_proof",
  url: "/p1",
  verification_state: "VERIFIED_COMPANY_PAYMENT",
  verified_amount: 20000,
};

const ROWS = [
  {
    ...base, id: "row-complete", name: "Complete Person", phone: "9000000801",
    payment: 20000, payment_status: "paid", payment_proofs: [verified], proof_count: 1,
    details_complete: true, notes: LONG_NOTE, follow_up: LONG_FOLLOW_UP, slot_count: 3,
    designation_id: "devops_engineer", designation: "DevOps Engineer (cloud unverified)",
    designation_display: "DevOps Engineer (cloud unverified) (target role)", designation_basis: "target",
    technology_stack: "DevOps (tooling not recorded)",
    classification_status: "provisional", classification_status_label: "Provisional",
  },
  {
    ...base, id: "row-lost", name: "Lost Person", phone: "9000000802",
    payment: 20000, payment_status: "paid", payment_unevidenced: true, payment_proof_files_lost: true,
    payment_proofs: [{ id: "old", attachment_type: "payment_proof", url: "/old" }], proof_count: 1,
    details_complete: false, notes: "short note",
  },
  {
    ...base, id: "row-missing", name: "Missing Person", phone: "9000000803",
    payment: 20000, payment_status: "paid", payment_unevidenced: true, payment_proofs: [], proof_count: 0,
  },
  {
    ...base, id: "row-partial", name: "Partial Person", phone: "9000000804",
    payment: 10000, payment_status: "partial", payment_proofs: [{ ...verified, id: "p2", verified_amount: 10000 }], proof_count: 1,
    details_complete: true,
  },
];

let calls;

function mockFetch({ deleteOk = true } = {}) {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url, options = {}) => {
      calls.push({ url: String(url), method: options.method || "GET" });
      const body = options.method === "DELETE"
        ? { status: deleteOk ? "ok" : "error", message: "nope" }
        : { status: "ok", stats: { pending_count: 0, top_performers: [], references: [] }, candidates: ROWS };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );
}

async function renderTable() {
  render(<CandidatesPanel />);
  await screen.findByText("Complete Person");
}

const rowOf = (name) => screen.getByText(name, { selector: ".cand-name" }).closest("tr");

beforeEach(() => {
  confirmMock.mockReset();
  mockFetch();
  vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("2. the green tick says what it means", () => {
  it("is a focusable, labelled indicator whose tooltip lists what is complete", async () => {
    await renderTable();
    const tick = rowOf("Complete Person").querySelector(".cand-row-complete");
    expect(tick).toBeTruthy();
    expect(tick).toHaveAttribute("role", "img");
    expect(tick).toHaveAttribute("tabindex", "0");
    expect(tick).toHaveAttribute("aria-label", "All required details entered");
    const tip = tick.getAttribute("data-tip");
    for (const part of ["name", "technology", "date", "phone", "reference", "resume", "payment proof"]) {
      expect(tip).toContain(part);
    }
    expect(tip).toContain("not a payment or interview status");
  });

  it("appears only on rows whose details are complete, once each", async () => {
    await renderTable();
    await new Promise((resolve) => setTimeout(resolve, 60)); // let the post-render effects run
    expect(rowOf("Lost Person").querySelector(".cand-row-complete")).toBeNull();
    expect(rowOf("Missing Person").querySelector(".cand-row-complete")).toBeNull();
    expect(rowOf("Complete Person").querySelectorAll(".cand-row-complete")).toHaveLength(1);
    expect(rowOf("Partial Person").querySelectorAll(".cand-row-complete")).toHaveLength(1);
  });

  it("carries no explanatory icon in the column header (29 Nov)", async () => {
    await renderTable();
    expect(document.querySelector("thead .cand-th-hint")).toBeNull();
    expect(document.querySelector("thead .cand-th--name").textContent.trim()).toBe("Name");
  });
});

describe("3. notes and follow-up remarks are preserved without distorting main table rows", () => {
  it("does not render follow-up remarks or notes in the main table list, keeping rows normalized", async () => {
    await renderTable();
    const row = rowOf("Complete Person");
    expect(row.querySelector(".cand-cell-note")).toBeNull();
    expect(row.querySelector(".cand-cell-followup")).toBeNull();
    expect(row.textContent).not.toContain(LONG_FOLLOW_UP);
    expect(row.textContent).not.toContain(LONG_NOTE);
  });

  it("preserves candidate details and meta without row-distorting remarks", async () => {
    await renderTable();
    const lostRow = rowOf("Lost Person");
    expect(lostRow.querySelector(".cand-cell-note")).toBeNull();
    expect(lostRow.querySelector(".cand-cell-followup")).toBeNull();
    expect(lostRow.textContent).not.toContain("short note");
  });
});

describe("4. the payment cell", () => {
  const pay = (name) => rowOf(name).querySelector(".cand-pay");

  it("reads amount, then status, then evidence, each in its own tier", async () => {
    await renderTable();
    const cell = pay("Partial Person");
    const [amount, pills] = cell.children;
    expect(amount.className).toContain("cand-pay-amount");
    expect(pills.className).toContain("cand-pay-pillrow");
    expect(cell.querySelector(".cand-pay-pill").textContent).toMatch(/10k due/i);
    const proofs = cell.querySelector(".cand-pay-proofs");
    expect(proofs.querySelector(".cand-pay-proofs-count").textContent).toBe("1 proof");
    // A summary only: no View on the row.
    expect(proofs.querySelector(".cand-pay-proofs-cta")).toBeNull();
    expect(within(cell).queryByRole("button")).toBeNull();
  });

  it("keeps the PROOF FILE LOST state", async () => {
    await renderTable();
    expect(pay("Lost Person").textContent).toContain("Proof file lost");
    expect(pay("Lost Person").querySelector(".cand-pay-pill--unevidenced")).toBeTruthy();
  });

  it("keeps the RECORDED — PROOF MISSING state", async () => {
    await renderTable();
    expect(pay("Missing Person").textContent).toContain("Recorded — proof missing");
    expect(pay("Missing Person").querySelector(".cand-pay-proofs")).toBeNull();
  });

  it("a click on the payment summary opens the row's Edit, where the proofs are", async () => {
    await renderTable();
    const row = rowOf("Complete Person");
    expect(within(row).queryByRole("button", { name: /payment screenshot/ })).toBeNull();
    fireEvent.click(row.querySelector(".cand-pay-proofs"));
    await waitFor(() => expect(calls.some((c) => /\/candidates\/row-complete$/.test(c.url) && c.method === "GET")).toBe(true));
    expect(await screen.findByRole("button", { name: "Delete row" })).toBeInTheDocument();
  });

  it("a click on the Resume cell opens Edit too", async () => {
    await renderTable();
    const before = calls.filter((c) => /\/candidates\/row-partial$/.test(c.url)).length;
    fireEvent.click(rowOf("Partial Person").querySelector(".cand-cell-resume"));
    await waitFor(() => expect(calls.filter((c) => /\/candidates\/row-partial$/.test(c.url)).length).toBe(before + 1));
  });
});

describe("5. The row opens Edit (Daily Ops design); Delete is in the dialog and asks first", () => {
  const openDialog = async (name) => {
    fireEvent.click(rowOf(name));
    return screen.findByRole("button", { name: "Delete row" });
  };

  it("the row is the Edit control: focusable, named, and carries no Edit / Delete buttons", async () => {
    await renderTable();
    const row = rowOf("Complete Person");
    expect(row).toHaveAttribute("tabindex", "0");
    expect(row).toHaveAttribute("aria-haspopup", "dialog");
    expect(row.getAttribute("aria-label")).toBe("Complete Person — press Enter to edit");
    expect(row.className).toContain("row-edit");
    expect(within(row).queryByRole("button", { name: /^(Edit|Delete) / })).toBeNull();
    expect(document.querySelector(".cand-table thead th.cand-th--actions")).toBeNull();
  });

  it("asks, naming exactly what is removed, and deletes nothing if declined", async () => {
    confirmMock.mockResolvedValue(false);
    await renderTable();
    fireEvent.click(await openDialog("Complete Person"));
    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    const ask = confirmMock.mock.calls[0][0];
    expect(ask.title).toBe("Delete Complete Person?");
    expect(ask.variant).toBe("danger");
    expect(ask.confirmLabel).toBe("Delete row");
    expect(ask.message).toContain("profile row dated 2026-09-10");
    expect(ask.message).toContain("₹20,000 recorded");
    expect(ask.message).toContain("1 payment proof");
    expect(ask.message).toContain("2 other rows of this candidate are not affected");
    expect(ask.message).toContain("cannot be undone");
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    // Declining leaves the dialog open on the same candidate.
    expect(screen.getByRole("button", { name: "Delete row" })).toBeInTheDocument();
  });

  it("deletes that one row when confirmed, and closes the dialog", async () => {
    confirmMock.mockResolvedValue(true);
    await renderTable();
    fireEvent.click(await openDialog("Lost Person"));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(calls.find((c) => c.method === "DELETE").url).toMatch(/\/candidates\/row-lost$/);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Delete row" })).toBeNull());
  });

  it("a click on the row, or Enter on it, opens the candidate", async () => {
    await renderTable();
    fireEvent.click(rowOf("Partial Person"));
    await waitFor(() => expect(calls.some((c) => /\/candidates\/row-partial$/.test(c.url))).toBe(true));
    const before = calls.filter((c) => /\/candidates\/row-lost$/.test(c.url)).length;
    fireEvent.keyDown(rowOf("Lost Person"), { key: "Enter" });
    await waitFor(() => expect(calls.filter((c) => /\/candidates\/row-lost$/.test(c.url)).length).toBe(before + 1));
  });

  it("the confirmation message for a bare row stays short and accurate", () => {
    expect(deleteRowMessage({ service_type: "round_wise", date: "2026-09-03", payment: 0, slot_count: 1 })).toBe(
      "This permanently removes this round-wise row dated 2026-09-03. It cannot be undone.",
    );
  });
});

describe("1. the header stays visible without a second scrollbar; mobile keeps its cards", () => {
  const sticky = () => {
    const start = CSS.lastIndexOf("@media (min-width: 1200px) {\n  .cand-page > .cand-table-wrap {");
    expect(start).toBeGreaterThan(-1);
    return CSS.slice(start, start + 1700);
  };

  it("from 1200px up the page scrolls and the header sticks to it: no inner scroller", () => {
    const rules = sticky();
    expect(rules).toMatch(/\.cand-page > \.cand-table-wrap\s*{\s*overflow:\s*visible/);
    expect(rules).toMatch(/\.cand-table thead th\s*{[^}]*position:\s*sticky/);
    expect(rules).toMatch(/top:\s*-20px/); // flush with the padded page body
  });

  it("no rule bounds the table's height, which is what made the nested scrollbar", () => {
    expect(CSS).not.toMatch(/\.cand-page > \.cand-table-wrap\s*{[^}]*max-height/);
    expect(sticky()).not.toMatch(/max-height/);
  });

  it("the header is opaque, sits above the rows, and keeps its bottom edge when it sticks", () => {
    const rules = sticky();
    expect(rules).toMatch(/z-index:\s*3/);
    expect(rules).toMatch(/background:\s*#[0-9a-f]{6}/i);
    expect(rules).toMatch(/border-collapse:\s*separate/);
    expect(rules).toMatch(/box-shadow:\s*0 1px 0/);
  });

  it("a row scrolled into view or focused lands below the sticky header, not behind it", () => {
    expect(sticky()).toMatch(/scroll-margin-top:\s*56px/);
  });

  it("below 600px the table is still cards with no header, as before", () => {
    expect(CSS).toMatch(/\.cand-table thead \{ display: none; \}/);
    expect(CSS).toMatch(/\.cand-table tbody tr \{\s*display: grid;/);
  });

  it("each mobile card label names its own cell", () => {
    const label = (selector) => {
      const m = CSS.match(new RegExp(selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "::before \\{ content: '([^']+)'"));
      return m && m[1];
    };
    const cell = (n) => label(`.cand-page .cand-table tbody td:nth-child(${n})`);
    expect([2, 3, 4, 5, 6].map(cell)).toEqual(["Service", "Designation", "Stage", "Payment", "Date"]);
    expect(label(".cand-page .cand-table tbody td.cand-cell-phone")).toBe("Phone");
    expect(label(".cand-page .cand-table tbody td.cand-cell-ref")).toBe("Reference");
    expect(label(".cand-page .cand-table tbody td.cand-cell-resume")).toBe("Resume");
  });

  it("tooltips show on hover and on focus, and stay inside the table", () => {
    expect(CSS).toMatch(/\.cand-tip:hover\[data-tip\]::after,\s*\.cand-tip:focus\[data-tip\]::after/);
    expect(CSS).toMatch(/\.cand-tip--below\[data-tip\]::after/);
    expect(CSS).toMatch(/\.cand-tip--left\[data-tip\]::after/);
  });

  it("long notes fade out instead of ending in an ellipsis", () => {
    expect(CSS).toMatch(/\.cand-note--long:not\(\.cand-note--open\) \.cand-note__text\s*{[^}]*mask-image/);
    expect(CSS).not.toMatch(/\.cand-note\s*{[^}]*-webkit-line-clamp/);
    expect(CSS).not.toMatch(/\.cand-cell-followup\.cand-note\s*{[^}]*text-overflow:\s*ellipsis/);
  });
});

describe("the Technical Designation column shows one clean name", () => {
  it("no status badge, dot, qualifier, target marker, stack or as-entered text", async () => {
    await renderTable();
    const cell = rowOf("Complete Person").querySelector("td.cand-cell-tech .cand-tech-designation");
    expect(cell.textContent).toBe("DevOps Engineer");
    const tech = rowOf("Complete Person").querySelector("td.cand-cell-tech");
    expect(tech.querySelector(".desig-badge, .desig-badge__dot, .desig-badge__status")).toBeNull();
    expect(tech.textContent).not.toMatch(/Provisional|Verified|Verification required|As entered|Target role|unverified/);
    // A row with no classification reads "Unclassified", plainly.
    expect(rowOf("Lost Person").querySelector(".cand-tech-designation").textContent).toBe("Unclassified");
  });
});
