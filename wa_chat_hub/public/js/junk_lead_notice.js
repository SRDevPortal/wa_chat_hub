/* Temporary AI attribution only. No browser storage, polling loop, or business-field writes. */
(() => {
  if (window.waJunkNoticeLoaded) return;
  window.waJunkNoticeLoaded = true;
  const method = "wa_chat_hub.ai.junk_monitor.get_notice";
  const noticeId = "wa-junk-lead-notice";
  let generation = 0;
  let signature = "";
  let currentLead = "";
  let currentStatus = "";
  let currentNotice = null;
  let queued = false;
  let expiryTimer;

  function remove() { clearTimeout(expiryTimer); document.getElementById(noticeId)?.remove(); }
  function show(target, notice) {
    remove();
    if (!target || !notice || (notice.expires_at && notice.expires_at * 1000 <= Date.now())) return;
    const node = document.createElement("div");
    node.id = noticeId;
    node.setAttribute("role", "status");
    node.textContent = notice.message;
    node.style.cssText = "font-size:12px;font-weight:700;line-height:1.4;white-space:nowrap;color:#7c4700;background:#fff8e6;border:1px solid #f3d48c;border-radius:5px;padding:6px 8px;margin-top:6px;width:max-content;max-width:100%;box-sizing:border-box;overflow-x:auto;";
    target.insertAdjacentElement("afterend", node);
    if (notice.expires_at) expiryTimer = setTimeout(remove, Math.max(0, notice.expires_at * 1000 - Date.now()));
  }
  async function fetchNotice(lead) {
    const response = await fetch(`/api/method/${method}?lead=${encodeURIComponent(lead)}`, {
      credentials: "same-origin", headers: { Accept: "application/json" },
    });
    if (!response.ok) return null;
    return (await response.json()).message || null;
  }

  // Desk CRM Lead form: attach directly to the actual status field wrapper.
  if (window.frappe?.ui?.form) {
    const refresh = async (frm) => {
      const request = ++generation;
      remove();
      if (frm.is_new()) return;
      try {
        const notice = await fetchNotice(frm.doc.name);
        if (request !== generation || window.cur_frm !== frm || frm.doc.status !== notice?.status) return;
        show(frm.fields_dict.status?.$wrapper?.[0], notice);
      } catch (_) { /* A notice failure must not interrupt the form. */ }
    };
    frappe.ui.form.on("CRM Lead", { refresh, status: refresh, after_save: refresh });
    frappe.realtime?.on("wa_junk_lead_updated", ({ lead }) => {
      if (window.cur_frm?.doctype === "CRM Lead" && cur_frm.doc.name === lead && !cur_frm.is_dirty()) cur_frm.reload_doc();
    });
    frappe.router?.on("change", () => { generation++; remove(); });
    return;
  }

  // CRM 1.54 renders Status in its header. Keep this adapter scoped to lead pages.
  function routeLead() {
    const match = window.location.pathname.match(/^\/crm\/leads\/([^/]+)\/?$/);
    return match ? decodeURIComponent(match[1]) : "";
  }
  function statusButton() {
    const header = (document.querySelector("#app-header header") || document.querySelector("header"));
    if (!header) return null;
    return Array.from(header.querySelectorAll("button")).find(button =>
      button.querySelector("svg") && button.textContent.trim() === currentStatus);
  }
  async function inspect(force = false) {
    const lead = routeLead();
    if (!lead) {
      if (currentLead) { generation++; signature = ""; currentLead = ""; currentNotice = null; remove(); }
      return;
    }
    const header = (document.querySelector("#app-header header") || document.querySelector("header"));
    if (!header) return;
    // Ignore this adapter's own node when checking for CRM's status updates.
    const text = Array.from(header.querySelectorAll("button")).map(b => b.textContent.trim()).join("|");
    const next = lead + ":" + text;
    if (!force && next === signature) {
      if (currentNotice && !document.getElementById(noticeId)) show(statusButton(), currentNotice);
      return;
    }
    signature = next; currentLead = lead; currentNotice = null; remove();
    const request = ++generation;
    try {
      const notice = await fetchNotice(lead);
      if (request !== generation || routeLead() !== lead) return;
      currentNotice = notice; currentStatus = notice?.status || "";
      show(statusButton(), notice);
    } catch (_) { /* Leave CRM unchanged when notices are unavailable. */ }
  }
  function enqueueInspect() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; inspect(); });
  }
  const observer = new MutationObserver(enqueueInspect);
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) inspect(true); });
  window.addEventListener("popstate", enqueueInspect);
  window.addEventListener("pagehide", () => observer.disconnect(), { once: true });
  inspect();
})();
