/**
 * Add / Edit candidate: one Technical Designation, chosen from the master.
 *
 * Driven through the real dialog (CandidateEditModal), its Save and what it
 * hands the save route, with the real taxonomy file:
 *   - the old Technology list and its "Other…" box are gone;
 *   - the form holds one Technical Designation dropdown and nothing else of
 *     the classification: no stack, skills or review controls;
 *   - a new candidate needs a designation; its technology is the
 *     designation's name;
 *   - a saved candidate keeps the technology, stack and skills it holds:
 *     they ride through a save unseen;
 *   - opening the dialog asks the server nothing.
 *
 * Synthetic names and numbers only (the repository is public).
 */
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { CandidateEditModal } from "./candidatesModule.jsx";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { resetTaxonomyCache } from "../designations/designationsApi.js";

const TAXONOMY = JSON.parse(readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), "../../../features/designation_taxonomy.json"), "utf8"));

beforeEach(() => {
  resetTaxonomyCache();
  vi.stubGlobal("fetch", vi.fn(async (url) => {
    if (String(url).includes("/designations/taxonomy")) {
      return { ok: true, status: 200, json: async () => ({ status: "ok", taxonomy: TAXONOMY, can_edit: false }) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(initial, { isAdmin = false } = {}) {
  const onSave = vi.fn(async () => {});
  render(
    <ConfirmProvider>
      <CandidateEditModal initial={initial} handlerReference="Test Owner" onClose={vi.fn()} onSave={onSave} isAdmin={isAdmin} />
    </ConfirmProvider>,
  );
  return onSave;
}

const field = (label) => screen.getByText(label, { selector: ".cand-field-label" }).closest("label").querySelector("input, select");
const picker = (name) => screen.getByRole("button", { name });
async function choose(name, option) {
  fireEvent.click(picker(name));
  const list = await screen.findByRole("listbox", { name });
  await waitFor(() => expect(within(list).queryByRole("option", { name: option })).not.toBeNull());
  fireEvent.click(within(list).getByRole("option", { name: option }));
}
function fillNewCandidate() {
  fireEvent.change(field("Candidate name *"), { target: { value: "Gita Example" } });
  fireEvent.change(field("Phone"), { target: { value: "9000000301" } });
  fireEvent.change(field("% on CTC *"), { target: { value: "10" } });
}
const submit = () => fireEvent.submit(document.querySelector("form.cand-modal"));
const defaultStack = (id) => TAXONOMY.designations.find((d) => d.id === id).default_stack;
function expectOnlyTheDesignation() {
  expect(picker("Technical Designation")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Technology stack" })).toBeNull();
  expect(screen.queryByText("Technology stack", { selector: ".cand-field-label" })).toBeNull();
  expect(screen.queryByText("Secondary skills", { selector: ".cand-field-label" })).toBeNull();
  expect(screen.queryByLabelText("Add a secondary skill")).toBeNull();
  expect(screen.queryByRole("button", { name: "Add" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Review and verify" })).toBeNull();
}

describe("Add candidate", () => {
  it("has no Technology list and no Other… box; opening it asks the server nothing", () => {
    open(null);
    expect(screen.queryByText("Technology", { selector: ".cand-field-label" })).toBeNull();
    expect(screen.queryByRole("option", { name: "Other…" })).toBeNull();
    expect(screen.queryByLabelText("Technology (type it)")).toBeNull();
    expect(picker("Technical Designation")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("needs a Technical Designation", async () => {
    const onSave = open(null);
    fillNewCandidate();
    submit();
    expect(await screen.findByText("Technical Designation is required — choose one from the list.")).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("offers one Technical Designation dropdown and no stack, skills or review controls", () => {
    open(null);
    expectOnlyTheDesignation();
  });

  it("saves the designation's name as the technology, with the designation's default stack and no skills", async () => {
    const onSave = open(null);
    fillNewCandidate();
    await choose("Technical Designation", "Java Full Stack Developer");
    expectOnlyTheDesignation();
    submit();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const sent = onSave.mock.calls[0][0];
    expect(sent.technology).toBe("Java Full Stack Developer");
    expect(sent.classification).toEqual({
      designation_id: "java_full_stack_developer", stack_id: defaultStack("java_full_stack_developer"), secondary_skills: [],
    });
  });
});

describe("Edit candidate", () => {
  const SAVED = {
    id: "cand-form-1", name: "Hema Example", phone: "9000000302", email: "", technology: "React JS",
    reference: "Test Owner", stage: "in_progress", service_type: "profile_service", ctc_percentage: 10,
    expected_payment: 20000, payment: 0, payment_proofs: [],
    designation_id: "react_js_developer", designation: "React.js Developer", designation_specific: true,
    technology_stack_id: "react", technology_stack: "React.js", secondary_skills: ["Redux"],
    classification_status: "provisional", classification_status_label: "Provisional",
  };

  it("opens on the designation the record holds, shows nothing else of it, and keeps its technology, stack and skills", async () => {
    const onSave = open(SAVED);
    expect(picker("Technical Designation").textContent).toContain("React.js Developer");
    expectOnlyTheDesignation();
    expect(screen.queryByText(/as entered/i)).toBeNull();
    expect(screen.queryByText(/^(Provisional|Verified|Verification required)$/)).toBeNull();
    expect(document.querySelector(".desig-badge, .desig-badge__dot")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
    submit();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const sent = onSave.mock.calls[0][0];
    expect(sent.technology).toBe("React JS");
    expect(sent.classification).toEqual({ designation_id: "react_js_developer", stack_id: "react", secondary_skills: ["Redux"] });
  });

  it("choosing back the designation it opened on restores its stack and skills exactly", async () => {
    const onSave = open(SAVED);
    await choose("Technical Designation", "Java Full Stack Developer");
    await choose("Technical Designation", "React.js Developer");
    submit();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].classification).toEqual({ designation_id: "react_js_developer", stack_id: "react", secondary_skills: ["Redux"] });
  });

  it("another designation takes its own default stack, keeps the skills, and never a stack of the old role", async () => {
    const onSave = open(SAVED);
    await choose("Technical Designation", "Java Full Stack Developer");
    submit();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].classification).toEqual({
      designation_id: "java_full_stack_developer", stack_id: defaultStack("java_full_stack_developer"), secondary_skills: ["Redux"],
    });
    expect(onSave.mock.calls[0][0].technology).toBe("React JS");
  });

  it("a verified record is read-only to a handler, open to an administrator, and neither sees review controls", () => {
    const verified = { ...SAVED, classification_status: "verified", classification_status_label: "Verified" };
    open(verified);
    expect(picker("Technical Designation")).toBeDisabled();
    expect(screen.getByText("Only an administrator can change this designation.")).toBeInTheDocument();
    expectOnlyTheDesignation();
    cleanup();
    open(verified, { isAdmin: true });
    expect(picker("Technical Designation")).not.toBeDisabled();
    expect(screen.queryByText("Only an administrator can change this designation.")).toBeNull();
    expectOnlyTheDesignation();
  });

  it("an unclassified record opens with no designation chosen, and saves without one", async () => {
    const onSave = open({ ...SAVED, technology: "Cloud", designation_id: "unclassified", designation: "Unclassified",
      technology_stack_id: "not_recorded", technology_stack: "Not recorded", secondary_skills: [] });
    expect(picker("Technical Designation").textContent).toContain("Choose a designation");
    submit();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].classification).toBeUndefined();
    expect(onSave.mock.calls[0][0].technology).toBe("Cloud");
  });
});
