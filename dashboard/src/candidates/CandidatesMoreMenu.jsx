import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { ActionMenu } from "../components/ui/ActionMenu.jsx";

/**
 * The ••• button on the Candidates toolbar (owner's mockup, 25 Nov): the
 * less-used page actions -- Download active CSV and, for admins, Total
 * expenditure -- in one small menu, so the toolbar keeps Filters, Sort and
 * Active on one line. Each item keeps the action's own name and runs it
 * exactly as its old button did.
 */
export function CandidatesMoreMenu({ items }) {
  return <ActionMenu items={items} label="More actions" iconSize={18} iconClassName="cand-bar__more-icon" />;
}

/** The shell header's page-action slot (App.jsx), once it is on the page. */
function useHeaderSlot() {
  const [slot, setSlot] = useState(null);
  useEffect(() => {
    setSlot(document.getElementById("page-header-actions"));
  }, []);
  return slot;
}

/**
 * Puts `children` in the shell header beside the account button when the page
 * runs inside the app shell; anywhere else (a panel rendered on its own) they
 * stay where they are written.
 */
export function HeaderAction({ children, fallback = true }) {
  const slot = useHeaderSlot();
  if (slot) return createPortal(children, slot);
  return fallback ? children : null;
}
