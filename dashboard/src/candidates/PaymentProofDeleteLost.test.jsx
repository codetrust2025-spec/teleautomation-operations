/**
 * Deleting a payment proof whose screenshot is gone (owner, 7 Dec 2026).
 *
 * ₹10,000 of ₹20,000 paid: a verified proof with its screenshot, and an older
 * upload that was never reviewed and whose image was lost. Its delete (×)
 * answered "Proof not found". Now the server deletes the record without
 * touching any payment figure; the editor says so before asking, drops the
 * card, shows the server's counts at once, and tells the table behind it to
 * refresh, so its counts follow without a page reload.
 */
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CandidateEditModal } from "./candidatesModule.jsx";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";

const PAID = {
  id: "paid10k",
  candidate_id: "row1",
  attachment_type: "payment_proof",
  url: "/candidates/row1/attachments/payment_proof/paid10k",
  original_name: "gpay.png",
  uploaded_at: "2026-10-02T20:21:06+00:00",
  verification_state: "VERIFIED_COMPANY_PAYMENT",
  verified_amount: 10000,
  utr_number: "529812345678",
};
const LOST = {
  id: "lost0526",
  candidate_id: "row1",
  attachment_type: "payment_proof",
  legacy_storage: true,
  url: "/candidates/row1/proofs/lost0526",
  original_name: "WhatsApp Image.jpg",
  uploaded_at: "2026-05-26T11:53:06+00:00",
};
const CANDIDATE = {
  id: "row1", name: "Ravi Testcandidate", phone: "9000000917", technology: "Java",
  reference: "Karthik", stage: "in_progress", service_type: "profile_service",
  expected_payment: 20000, expected_minimum: 20000, payment: 10000, verified_received: 10000,
  verified_proof_total: 10000, verified_proof_count: 1, proof_count: 2, balance_due: 10000,
  payment_is_proof_derived: true, payment_proofs: [PAID, LOST],
};
const AFTER = {
  status: "ok",
  candidate: { ...CANDIDATE, payment_proofs: [PAID], proof_count: 1 },
  payment_summary: {
    received_total: 10000, verified_proof_total: 10000, expected_amount: 20000,
    outstanding_amount: 10000, above_minimum_amount: 0, verified_proof_count: 1,
    proof_count: 1, proof_derived: true, payment_status: "PARTIAL",
  },
  deleted: { proof_id: "lost0526", screenshot_available: false, financially_unchanged: true },
};

const dialogButton = (label) =>
  Array.from(document.querySelectorAll(".cm-btn")).find((b) => b.textContent.trim() === label);
const shownIds = () =>
  [...document.querySelectorAll("[data-proof-id]")].map((el) => el.getAttribute("data-proof-id"));
const card = (id) => document.querySelector(`[data-proof-id="${id}"]`);
const line = (label) =>
  [...document.querySelectorAll(".cand-receipt-line")].find((el) => el.textContent.startsWith(label));

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderModal(onServerChange = vi.fn()) {
  render(
    <ConfirmProvider>
      <CandidateEditModal
        initial={CANDIDATE}
        onClose={vi.fn()}
        onSave={vi.fn()}
        onServerChange={onServerChange}
        isAdmin={true}
      />
    </ConfirmProvider>,
  );
  // The lost record's image fails to load, as it does in the browser.
  fireEvent.error(card("lost0526").querySelector("img"));
  return onServerChange;
}

async function askToDelete(id) {
  fireEvent.click(card(id).querySelector(".cand-proof-delete"));
  return screen.findByText("Delete this payment proof?");
}

describe("deleting a proof whose screenshot is unavailable", () => {
  it("says the record alone goes and the payments stay", async () => {
    renderModal();
    expect(await screen.findByText("Screenshot unavailable")).toBeInTheDocument();
    await askToDelete("lost0526");
    const text = document.body.textContent;
    expect(text).toContain("Its screenshot is unavailable");
    expect(text).toContain("verified payments and the received total stay as they are");
    expect(text).not.toContain("recalculates the received total");
  });

  it("removes the card, shows the server's counts at once and refreshes the table", async () => {
    fetch.mockResolvedValue({ ok: true, status: 200, json: async () => AFTER });
    const onServerChange = renderModal();
    expect(document.querySelector(".cand-proofs-count").textContent).toBe("2");

    await askToDelete("lost0526");
    fireEvent.click(dialogButton("Delete proof"));

    await waitFor(() => expect(shownIds()).toEqual(["paid10k"]));
    const [url, options] = fetch.mock.calls[0];
    expect(url).toMatch(/\/candidates\/row1\/proofs\/lost0526\?view=row1$/);
    expect(options).toMatchObject({ method: "DELETE", credentials: "include" });
    expect(document.querySelector(".cand-proofs-count").textContent).toBe("1");
    expect(line("Verified proofs").textContent).toContain("1");
    expect(line("Expected").textContent).toContain("20,000");
    expect(line("Verified received").textContent).toContain("10,000");
    expect(line("Outstanding").textContent).toContain("10,000");
    expect(onServerChange).toHaveBeenCalledTimes(1);
  });

  it("keeps a verified record the server refused to delete, and says why", async () => {
    const refusal =
      "This record is the only evidence of a verified ₹10,000 payment, so it was kept: deleting it would change the received total.";
    fetch.mockResolvedValue({
      ok: true, status: 200,
      json: async () => ({ status: "error", reason: "verified_payment_evidence", message: refusal }),
    });
    const onServerChange = renderModal();
    await askToDelete("paid10k");
    fireEvent.click(dialogButton("Delete proof"));

    expect(await screen.findByText(refusal)).toBeInTheDocument();
    expect(shownIds()).toEqual(["paid10k", "lost0526"]);
    expect(onServerChange).not.toHaveBeenCalled();
  });

  it("an answer that is not JSON reads as a failed delete, not a parser error", async () => {
    fetch.mockResolvedValue({
      ok: false, status: 502,
      json: async () => { throw new SyntaxError("Unexpected token '<'"); },
    });
    renderModal();
    await askToDelete("lost0526");
    fireEvent.click(dialogButton("Delete proof"));

    expect(await screen.findByText("Delete failed (HTTP 502)")).toBeInTheDocument();
    expect(shownIds()).toEqual(["paid10k", "lost0526"]);
  });
});
