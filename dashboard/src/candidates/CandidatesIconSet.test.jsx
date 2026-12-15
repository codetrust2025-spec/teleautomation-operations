/**
 * One icon style: the Candidates toolbar, row actions, payment-proof, resume
 * and phone chips, and the Earnings proof button draw from the shared line
 * icon set (components/ui/Icon) that the sidebar uses, not from emoji whose
 * size and colour depend on the font.
 */
import React from "react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ICON_NAMES } from "../components/ui/Icon.jsx";

vi.mock("../context/ConfirmContext.jsx", () => ({ useConfirm: () => ({ confirm: vi.fn() }) }));
vi.mock("../context/AuthContext.jsx", () => ({ useAuth: () => ({ role: "admin", reference: "", enabled: false }) }));
vi.mock("../dailyOps/PendingWorksProvider.jsx", () => ({ consumePendingWorkOpenIntent: () => null }));

import { CandidatesPanel } from "./candidatesModule.jsx";

const HERE = dirname(fileURLToPath(import.meta.url));
const MODULE = readFileSync(join(HERE, "candidatesModule.jsx"), "utf8");
const EARNINGS = readFileSync(join(HERE, "EarningsBreakdown.jsx"), "utf8");

const ROW = {
  id: "r1", name: "Asha Rao", phone: "9000000001", stage: "in_progress", service_type: "profile_service",
  technology: "Java", reference: "Karthik", date: "2026-09-10", logged_date: "2026-09-10",
  expected_payment: 20000, payment: 20000, payment_status: "paid", resume_count: 1, proof_count: 1,
  active_resume: { id: "cv1", original_name: "Asha_Rao.pdf", uploaded_at: "2026-09-10T10:00:00+00:00" },
  payment_proofs: [{ id: "p1", attachment_type: "payment_proof", url: "/p1", verification_state: "VERIFIED_COMPANY_PAYMENT", verified_amount: 20000 }],
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
    ok: true, json: () => Promise.resolve({ status: "ok", stats: { pending_count: 0, top_performers: [], references: [] }, candidates: [ROW] }),
  })));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the Candidates page", () => {
  it("draws its toolbar and row controls from the shared icon set", async () => {
    render(<CandidatesPanel />);
    await screen.findByText("Asha Rao");
    const toolbar = document.querySelector(".cand-bar");
    expect(within(toolbar).getByRole("button", { name: "Active list" }).querySelector("svg.ta-icon--list")).not.toBeNull();
    // CSV and Expenses are in the ••• More menu (25 Nov).
    fireEvent.click(within(toolbar).getByRole("button", { name: "More actions" }));
    for (const [label, icon] of [["Download active CSV", "download"], ["Total expenditure", "chart"]]) {
      const item = screen.getByRole("menuitem", { name: label });
      expect(item.querySelector(`svg.ta-icon--${icon}`)).not.toBeNull();
    }
    fireEvent.keyDown(document, { key: "Escape" });
    const row = document.querySelector('tr[data-cid="r1"]');
    // The row itself opens Edit (Daily Ops design): no pencil / trash buttons.
    expect(row.querySelector("svg.ta-icon--pencil, svg.ta-icon--trash")).toBeNull();
    expect(row.querySelector(".cand-pay-proofs svg.ta-icon--paperclip")).not.toBeNull();
    expect(row.querySelector(".cand-resume-status svg.ta-icon--file")).not.toBeNull();
    expect(row.querySelector(".contact-actions__btn--call svg.ta-icon--phone")).not.toBeNull();
    expect(row.querySelector(".contact-actions__btn--whatsapp svg.ta-icon--whatsapp")).not.toBeNull();
  });

  it("no longer uses emoji for those controls", () => {
    for (const glyph of ["☷ Active list", "⇩ Download active CSV", "📊 Total expenditure", "<span aria-hidden={true}>📎</span>"]) {
      expect(MODULE).not.toContain(glyph);
    }
    expect(EARNINGS).not.toContain("📷");
    for (const name of ["pencil", "trash", "list", "download", "chart", "paperclip", "file", "camera", "phone", "copy", "check", "plus"]) {
      expect(ICON_NAMES).toContain(name);
    }
  });
});
