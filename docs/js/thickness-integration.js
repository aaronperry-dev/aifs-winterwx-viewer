// Wire 1000-500 hPa thickness toggle & rendering into AIFS Winter Weather Viewer
import { drawThicknessContours } from "./thickness_contours.js";

export function initThicknessToggle(opts = {}) {
  const defaultEnabled = opts.defaultEnabled ?? false;
  let enabled = defaultEnabled;

  const pillBtn = document.getElementById("btn-thickness") || createPillButton();
  const layerCheckbox = document.getElementById("toggle-thickness-dam");

  function syncState(nextVal) {
    enabled = Boolean(nextVal);
    if (layerCheckbox) layerCheckbox.checked = enabled;
    pillBtn.setAttribute("aria-pressed", String(enabled));
    pillBtn.classList.toggle("is-active", enabled);
    if (typeof opts.onChange === "function") opts.onChange(enabled);
  }

  function createPillButton() {
    const anchor = document.getElementById("btn-hl") || document.getElementById("btn-mslp");
    const btn = document.createElement("button");
    btn.id = "btn-thickness";
    btn.type = "button";
    btn.className = "pill-btn";
    btn.textContent = "1000-500 dam";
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
      if (!enabled || !stepData || !stepData.thickness_dam) return;
      drawThicknessContours(ctx, stepData.thickness_dam, stepData.header, gridMeta, projectFn, renderOpts);
    },
  };
}
