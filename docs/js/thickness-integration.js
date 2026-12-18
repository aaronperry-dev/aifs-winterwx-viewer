// Reusable ES module helper to wire the 1000-500 hPa thickness pill button
// (#pill-thickness) and Layers checkbox (#toggle-thickness-dam) into the
// AIFS Winter Weather Viewer using drawThicknessContours from thickness_contours.js.
// Note: docs/index.html currently runs the equivalent inline ThicknessCanvasLayer.
import { drawThicknessContours } from "./thickness_contours.js";

export function initThicknessToggle(opts = {}) {
  const defaultEnabled = opts.defaultEnabled ?? false;
  let enabled = defaultEnabled;

  const pillBtn = document.getElementById("pill-thickness")
    || document.getElementById("btn-thickness")
    || createPillButton();
  const layerCheckbox = document.getElementById("toggle-thickness-dam");

  function syncState(nextVal) {
    enabled = Boolean(nextVal);
    if (layerCheckbox) layerCheckbox.checked = enabled;
    pillBtn.setAttribute("aria-pressed", String(enabled));
    pillBtn.classList.toggle("on", enabled);
    if (typeof opts.onChange === "function") opts.onChange(enabled);
  }

  function createPillButton() {
    const anchor = document.getElementById("pill-hl")
      || document.getElementById("pill-mslp")
      || document.getElementById("btn-hl")
      || document.getElementById("btn-mslp");
    const btn = document.createElement("button");
    btn.id = "pill-thickness";
    btn.type = "button";
    btn.className = "toggle-pill thickness-pill";
    btn.title = "Toggle 1000–500 hPa thickness contours (6 dam, 540 bold)";
    const dot = document.createElement("span");
    dot.className = "dot";
    btn.appendChild(dot);
    btn.appendChild(document.createTextNode("540 / dam"));
    if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(btn, anchor.nextSibling);
    }
    return btn;
  }

  pillBtn.addEventListener("click", () => syncState(!enabled));
  if (layerCheckbox) {
    layerCheckbox.addEventListener("change", (e) => syncState(e.target.checked));
  }

  syncState(defaultEnabled);

  return {
    isEnabled: () => enabled,
    setEnabled: syncState,
    render: (ctx, stepData, gridMeta, projectFn, renderOpts = {}) => {
      const thickness = stepData && (stepData.arrays?.thickness_dam || stepData.thickness_dam);
      if (!enabled || !stepData || !thickness) return;
      drawThicknessContours(ctx, thickness, stepData.header, gridMeta, projectFn, renderOpts);
    },
  };
}
