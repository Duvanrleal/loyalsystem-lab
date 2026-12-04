/* Controlador de modales accesibles, cálculos en vivo y notificaciones LoyalSystem */
(function () {
  "use strict";

  let activeModal = null;
  let lastTrigger = null;

  function formatNumberCO(value) {
    const n = Math.floor(Number(value) || 0);
    return n.toLocaleString("es-CO");
  }

  function openModal(modalId, triggerEl) {
    const modal = document.getElementById(modalId);
    if (!modal) return;
    if (activeModal && activeModal !== modal) {
      closeModal(activeModal);
    }
    lastTrigger = triggerEl || document.activeElement;
    modal.hidden = false;
    activeModal = modal;
    document.body.style.overflow = "hidden";

    const firstInput = modal.querySelector(
      'input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])'
    );
    if (firstInput) {
      window.setTimeout(() => firstInput.focus(), 20);
    }
  }

  function closeModal(modal) {
    if (!modal) return;
    modal.hidden = true;
    if (activeModal === modal) {
      activeModal = null;
      document.body.style.overflow = "";
    }
    if (lastTrigger && typeof lastTrigger.focus === "function") {
      lastTrigger.focus();
      lastTrigger = null;
    }
  }

  // Cerrar con Escape (modales y barra lateral móvil)
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (activeModal) {
        closeModal(activeModal);
        return;
      }
      const sidebar = document.getElementById("mobile-sidebar");
      const backdrop = document.getElementById("mobile-sidebar-backdrop");
      if (sidebar && !sidebar.classList.contains("-translate-x-full")) {
        sidebar.classList.add("-translate-x-full");
        if (backdrop) backdrop.classList.add("hidden");
        document.body.style.overflow = "";
      }
    }
  });

  // Delegación global de clics para modales y sidebar móvil
  document.addEventListener("click", function (e) {
    const closeBtn = e.target.closest("[data-modal-close]");
    if (closeBtn) {
      const parentModal = closeBtn.closest(".modal-backdrop");
      if (parentModal) closeModal(parentModal);
      return;
    }

    if (e.target.classList && e.target.classList.contains("modal-backdrop")) {
      closeModal(e.target);
      return;
    }

    const openBtn = e.target.closest("[data-modal-open]");
    if (openBtn) {
      const modalId = openBtn.getAttribute("data-modal-open");
      prepareModal(modalId, openBtn);
      openModal(modalId, openBtn);
      return;
    }

    if (e.target.closest("[data-mobile-nav-open]")) {
      const sidebar = document.getElementById("mobile-sidebar");
      const backdrop = document.getElementById("mobile-sidebar-backdrop");
      if (sidebar) sidebar.classList.remove("-translate-x-full");
      if (backdrop) backdrop.classList.remove("hidden");
      document.body.style.overflow = "hidden";
      return;
    }

    if (e.target.closest("[data-mobile-nav-close]") || e.target.id === "mobile-sidebar-backdrop") {
      const sidebar = document.getElementById("mobile-sidebar");
      const backdrop = document.getElementById("mobile-sidebar-backdrop");
      if (sidebar) sidebar.classList.add("-translate-x-full");
      if (backdrop) backdrop.classList.add("hidden");
      document.body.style.overflow = "";
    }
  });

  // Preparación dinámica de cada modal según los data-* del botón
  function prepareModal(modalId, btn) {
    if (modalId === "service-modal") {
      const clientSel = document.getElementById("svc-client");
      const serviceSel = document.getElementById("svc-category");
      const reqIdInput = document.getElementById("svc-request-id");
      const deviceInput = document.getElementById("svc-device");
      const reasonInput = document.getElementById("svc-reason");
      const manualToggle = document.getElementById("svc-manual-toggle");
      const pointsInput = document.getElementById("svc-points");

      if (manualToggle && pointsInput) {
        manualToggle.dataset.manual = "false";
        manualToggle.textContent = "Ajustar manual";
        pointsInput.readOnly = true;
      }

      if (clientSel && btn.dataset.clientId) {
        clientSel.value = btn.dataset.clientId;
      }
      if (serviceSel && btn.dataset.serviceId) {
        serviceSel.value = btn.dataset.serviceId;
      }
      if (reqIdInput) {
        reqIdInput.value = btn.dataset.requestId || "";
      }
      if (deviceInput) {
        deviceInput.value = btn.dataset.deviceInfo || "";
      }
      if (reasonInput) {
        reasonInput.value = btn.dataset.notes || "";
      }

      syncServiceModalDefaults(true);
    }

    if (modalId === "redeem-modal") {
      const clientSel = document.getElementById("redeem-client");
      if (clientSel && btn.dataset.clientId) {
        clientSel.value = btn.dataset.clientId;
      }
      const rewardHidden = document.getElementById("redeem-reward-id");
      const reasonInput = document.getElementById("redeem-reason");
      const pointsInput = document.getElementById("redeem-points");
      if (rewardHidden) rewardHidden.value = "custom";
      if (reasonInput) reasonInput.value = "";
      if (pointsInput && clientSel) {
        const avail = getSelectedClientPoints(clientSel);
        pointsInput.value = avail >= 100 ? "100" : String(Math.max(1, avail));
      }
      highlightSelectedReward("custom");
      updateRedeemPreview();
    }

    if (modalId === "portal-redeem-modal") {
      const idInput = document.getElementById("portal-redeem-reward-id");
      const titleEl = document.getElementById("portal-redeem-title");
      const costEl = document.getElementById("portal-redeem-cost");
      const remainEl = document.getElementById("portal-redeem-remaining");
      const cost = Number(btn.dataset.rewardCost || 0);
      const balance = Number(btn.dataset.clientPoints || 0);
      if (idInput) idInput.value = btn.dataset.rewardId || "";
      if (titleEl) titleEl.textContent = btn.dataset.rewardTitle || "";
      if (costEl) costEl.textContent = formatNumberCO(cost) + " puntos";
      if (remainEl) remainEl.textContent = formatNumberCO(Math.max(0, balance - cost)) + " pts";
    }

    if (modalId === "portal-request-modal") {
      const svcInput = document.getElementById("portal-req-service-id");
      const svcLabel = document.getElementById("portal-req-service-name");
      const devInput = document.getElementById("portal-req-device");
      const notesInput = document.getElementById("portal-req-notes");
      if (svcInput) svcInput.value = btn.dataset.serviceId || "";
      if (svcLabel) svcLabel.textContent = btn.dataset.serviceName || "";
      if (devInput) devInput.value = "";
      if (notesInput) notesInput.value = "";
    }

    if (modalId === "catalog-service-modal") {
      const form = document.getElementById("catalog-service-form");
      const title = document.getElementById("catalog-service-modal-title");
      if (!form) return;
      const isEdit = Boolean(btn.dataset.serviceId);
      if (title) title.textContent = isEdit ? "Editar línea de servicio" : "Nueva línea de servicio";
      form.querySelector('[name="service_id"]').value = btn.dataset.serviceId || "";
      form.querySelector('[name="name"]').value = btn.dataset.name || "";
      form.querySelector('[name="short_name"]').value = btn.dataset.shortName || "";
      form.querySelector('[name="description"]').value = btn.dataset.description || "";
      form.querySelector('[name="base_points"]').value = btn.dataset.basePoints || "100";
      form.querySelector('[name="suggested_price"]').value = btn.dataset.suggestedPrice || "80000";
      form.querySelector('[name="highlights_text"]').value = btn.dataset.highlights || "";
      form.querySelector('[name="warranty_note"]').value = btn.dataset.warranty || "";
      form.querySelector('[name="icon_key"]').value = btn.dataset.iconKey || "wrench";
      form.querySelector('[name="is_active"]').value = btn.dataset.isActive === "0" ? "0" : "1";
    }

    if (modalId === "catalog-reward-modal") {
      const form = document.getElementById("catalog-reward-form");
      const title = document.getElementById("catalog-reward-modal-title");
      if (!form) return;
      const isEdit = Boolean(btn.dataset.rewardId);
      if (title) title.textContent = isEdit ? "Editar recompensa" : "Nueva recompensa";
      form.querySelector('[name="reward_id"]').value = btn.dataset.rewardId || "";
      form.querySelector('[name="title"]').value = btn.dataset.title || "";
      form.querySelector('[name="description"]').value = btn.dataset.description || "";
      form.querySelector('[name="points_cost"]').value = btn.dataset.pointsCost || "150";
      form.querySelector('[name="is_active"]').value = btn.dataset.isActive === "0" ? "0" : "1";
    }

    if (modalId === "catalog-product-modal") {
      const form = document.getElementById("catalog-product-form");
      const title = document.getElementById("catalog-product-modal-title");
      if (!form) return;
      const isEdit = Boolean(btn.dataset.productId);
      if (title) title.textContent = isEdit ? "Editar producto en venta" : "Publicar producto en venta";
      form.querySelector('[name="product_id"]').value = btn.dataset.productId || "";
      form.querySelector('[name="title"]').value = btn.dataset.title || "";
      form.querySelector('[name="badge_text"]').value =
        btn.dataset.badgeText || "EQUIPO EN VENTA · VERIFICADO EN LABORATORIO";
      form.querySelector('[name="price_cop"]').value = btn.dataset.priceCop || "1200000";
      form.querySelector('[name="points_bonus"]').value = btn.dataset.pointsBonus || "500";
      form.querySelector('[name="specs"]').value = btn.dataset.specs || "";
      form.querySelector('[name="description"]').value = btn.dataset.description || "";
      form.querySelector('[name="image_url"]').value = btn.dataset.imageUrl || "";
      const fileInput = form.querySelector('[name="image_file"]');
      if (fileInput) fileInput.value = "";
      const folderSel = form.querySelector('[name="folder_image"]');
      if (folderSel) folderSel.value = "";
      form.querySelector('[name="is_featured_popup"]').value =
        btn.dataset.isFeatured === "0" ? "0" : "1";
      form.querySelector('[name="is_active"]').value = btn.dataset.isActive === "0" ? "0" : "1";
      updateProductImagePreview(btn.dataset.imageUrl || "");
    }
  }

  // ---- Vista previa de imagen de producto en el modal ----
  function updateProductImagePreview(src) {
    const wrap = document.getElementById("product-image-preview-wrap");
    const img = document.getElementById("product-image-preview");
    if (!wrap || !img) return;
    if (src) {
      img.src = src;
      wrap.hidden = false;
    } else {
      img.src = "";
      wrap.hidden = true;
    }
  }

  const prodFileInput = document.getElementById("prod-image-file");
  if (prodFileInput) {
    prodFileInput.addEventListener("change", function () {
      const file = prodFileInput.files && prodFileInput.files[0];
      if (!file) return;
      const folderSel = document.getElementById("prod-folder-image");
      if (folderSel) folderSel.value = "";
      const reader = new FileReader();
      reader.onload = () => updateProductImagePreview(String(reader.result || ""));
      reader.readAsDataURL(file);
    });
  }

  const prodFolderSel = document.getElementById("prod-folder-image");
  if (prodFolderSel) {
    prodFolderSel.addEventListener("change", function () {
      const opt = prodFolderSel.options[prodFolderSel.selectedIndex];
      const url = opt ? opt.dataset.url || "" : "";
      if (url) {
        const urlInput = document.getElementById("prod-image-url");
        if (urlInput) urlInput.value = url;
        if (prodFileInput) prodFileInput.value = "";
        updateProductImagePreview(url);
      }
    });
  }

  const prodClearBtn = document.getElementById("product-image-clear");
  if (prodClearBtn) {
    prodClearBtn.addEventListener("click", function () {
      const urlInput = document.getElementById("prod-image-url");
      if (urlInput) urlInput.value = "";
      if (prodFileInput) prodFileInput.value = "";
      if (prodFolderSel) prodFolderSel.value = "";
      updateProductImagePreview("");
    });
  }

  // ---- Lógica en vivo del Modal de Servicio ----
  function getCatalogContext() {
    const meta = document.getElementById("loyalsystem-meta");
    if (!meta) return { services: {}, config: { mode: "hybrid", amount_per_point: 1000 } };
    try {
      return {
        services: JSON.parse(meta.dataset.services || "{}"),
        config: JSON.parse(meta.dataset.config || '{"mode":"hybrid","amount_per_point":1000}'),
      };
    } catch (_) {
      return { services: {}, config: { mode: "hybrid", amount_per_point: 1000 } };
    }
  }

  function calcSuggestedPoints(basePts, amountCOP, cfg) {
    const safeBase = Math.max(0, Math.floor(Number(basePts) || 0));
    const safeAmount = Math.max(0, Math.floor(Number(amountCOP) || 0));
    const ratio = Math.max(1, Math.floor(Number(cfg.amount_per_point) || 1000));
    const amountPts = safeAmount > 0 ? Math.floor(safeAmount / ratio) : 0;

    if (cfg.mode === "fixed") return safeBase;
    if (cfg.mode === "amount") return Math.max(amountPts, 10);
    return safeBase + Math.floor(amountPts * 0.5);
  }

  function getSelectedClientPoints(selectEl) {
    if (!selectEl) return 0;
    const opt = selectEl.options[selectEl.selectedIndex];
    return opt ? Number(opt.dataset.points || 0) : 0;
  }

  function syncServiceModalDefaults(resetAmount) {
    const serviceSel = document.getElementById("svc-category");
    const amountInput = document.getElementById("svc-amount");
    const pointsInput = document.getElementById("svc-points");
    const descEl = document.getElementById("svc-description");
    const manualToggle = document.getElementById("svc-manual-toggle");
    if (!serviceSel || !amountInput || !pointsInput) return;

    const { services, config } = getCatalogContext();
    const svc = services[serviceSel.value];
    if (svc && descEl) {
      descEl.textContent = svc.description || "";
    }
    const isManual = manualToggle && manualToggle.dataset.manual === "true";
    if (resetAmount && svc && !isManual) {
      amountInput.value = String(svc.suggested_price || 0);
    }
    if (!isManual && svc) {
      const pts = calcSuggestedPoints(svc.base_points, amountInput.value, config);
      pointsInput.value = String(pts);
    }
    updateServiceBalancePreview();
  }

  function updateServiceBalancePreview() {
    const clientSel = document.getElementById("svc-client");
    const pointsInput = document.getElementById("svc-points");
    const previewName = document.getElementById("svc-preview-client");
    const previewBalance = document.getElementById("svc-preview-balance");
    if (!clientSel || !pointsInput || !previewBalance) return;

    const opt = clientSel.options[clientSel.selectedIndex];
    if (!opt) return;
    const currentPts = Number(opt.dataset.points || 0);
    const addPts = Math.max(0, Math.floor(Number(pointsInput.value) || 0));
    if (previewName) previewName.textContent = opt.dataset.name || "";
    previewBalance.textContent = formatNumberCO(currentPts + addPts) + " pts";
  }

  const svcCat = document.getElementById("svc-category");
  if (svcCat) {
    svcCat.addEventListener("change", () => syncServiceModalDefaults(true));
  }
  const svcAmount = document.getElementById("svc-amount");
  if (svcAmount) {
    svcAmount.addEventListener("input", () => syncServiceModalDefaults(false));
  }
  const svcPoints = document.getElementById("svc-points");
  if (svcPoints) {
    svcPoints.addEventListener("input", updateServiceBalancePreview);
  }
  const svcClient = document.getElementById("svc-client");
  if (svcClient) {
    svcClient.addEventListener("change", updateServiceBalancePreview);
  }
  const manualToggleBtn = document.getElementById("svc-manual-toggle");
  if (manualToggleBtn && svcPoints) {
    manualToggleBtn.addEventListener("click", function () {
      const currentlyManual = manualToggleBtn.dataset.manual === "true";
      const nextManual = !currentlyManual;
      manualToggleBtn.dataset.manual = String(nextManual);
      manualToggleBtn.textContent = nextManual ? "Usar cálculo automático" : "Ajustar manual";
      svcPoints.readOnly = !nextManual;
      svcPoints.classList.toggle("bg-white", nextManual);
      svcPoints.classList.toggle("border-blue-400", nextManual);
      svcPoints.classList.toggle("text-[#111214]", nextManual);
      svcPoints.classList.toggle("bg-neutral-50", !nextManual);
      svcPoints.classList.toggle("border-neutral-200", !nextManual);
      svcPoints.classList.toggle("text-emerald-700", !nextManual);
      if (!nextManual) {
        syncServiceModalDefaults(false);
      } else {
        svcPoints.focus();
      }
    });
  }

  // ---- Lógica en vivo del Modal de Canje ----
  function highlightSelectedReward(rewardId) {
    document.querySelectorAll("[data-redeem-preset]").forEach(function (el) {
      const active = el.getAttribute("data-redeem-preset") === rewardId;
      el.classList.toggle("border-[#111214]", active);
      el.classList.toggle("bg-neutral-50", active);
      el.classList.toggle("border-neutral-200", !active);
      el.classList.toggle("bg-white", !active);
    });
  }

  function updateRedeemPreview() {
    const clientSel = document.getElementById("redeem-client");
    const pointsInput = document.getElementById("redeem-points");
    const availEl = document.getElementById("redeem-available");
    const remainEl = document.getElementById("redeem-remaining");
    const warnEl = document.getElementById("redeem-warning");
    const submitBtn = document.getElementById("redeem-submit");
    if (!clientSel || !pointsInput) return;

    const avail = getSelectedClientPoints(clientSel);
    const reqPts = Math.floor(Number(pointsInput.value) || 0);
    const exceeds = reqPts > avail;

    if (availEl) availEl.textContent = formatNumberCO(avail) + " pts";
    if (remainEl) {
      remainEl.textContent = exceeds
        ? "Saldo insuficiente"
        : formatNumberCO(Math.max(0, avail - reqPts)) + " pts";
    }
    if (warnEl) {
      warnEl.hidden = !exceeds;
      warnEl.textContent = "Supera los " + formatNumberCO(avail) + " pts disponibles.";
    }
    if (submitBtn) {
      submitBtn.disabled = exceeds || reqPts <= 0 || avail <= 0;
    }

    document.querySelectorAll("[data-redeem-preset]").forEach(function (el) {
      const cost = Number(el.dataset.cost || 0);
      if (cost > 0) {
        el.classList.toggle("opacity-55", avail < cost);
      }
    });
  }

  document.querySelectorAll("[data-redeem-preset]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const rid = btn.getAttribute("data-redeem-preset");
      const rewardHidden = document.getElementById("redeem-reward-id");
      const pointsInput = document.getElementById("redeem-points");
      const reasonInput = document.getElementById("redeem-reason");
      if (rewardHidden) rewardHidden.value = rid;
      if (rid !== "custom") {
        if (pointsInput) pointsInput.value = btn.dataset.cost || "100";
        if (reasonInput) reasonInput.value = btn.dataset.title || "";
      }
      highlightSelectedReward(rid);
      updateRedeemPreview();
    });
  });

  const redeemClient = document.getElementById("redeem-client");
  if (redeemClient) redeemClient.addEventListener("change", updateRedeemPreview);

  const redeemPoints = document.getElementById("redeem-points");
  if (redeemPoints) {
    redeemPoints.addEventListener("input", function () {
      const rewardHidden = document.getElementById("redeem-reward-id");
      if (rewardHidden) rewardHidden.value = "custom";
      highlightSelectedReward("custom");
      updateRedeemPreview();
    });
  }

  // ---- Auto-cierre del Toast Banner ----
  const toast = document.getElementById("toast-banner");
  if (toast) {
    const closeBtn = toast.querySelector("[data-toast-close]");
    const dismiss = () => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(8px)";
      window.setTimeout(() => toast.remove(), 200);
    };
    if (closeBtn) closeBtn.addEventListener("click", dismiss);
    window.setTimeout(dismiss, 5200);
  }

  // ---- Ventana Emergente (Popup) de Producto en Venta en el Portal ----
  const promoModal = document.getElementById("promo-product-modal");
  if (promoModal) {
    const promoId = promoModal.dataset.promoId || "default";
    const storageKey = "loyalsystem_promo_seen_" + promoId;

    document.querySelectorAll("[data-promo-dismiss]").forEach(function (el) {
      el.addEventListener("click", function () {
        try {
          window.sessionStorage.setItem(storageKey, "1");
        } catch (_) {}
      });
    });

    if (promoModal.dataset.autoOpen === "true") {
      let alreadySeen = false;
      try {
        alreadySeen = window.sessionStorage.getItem(storageKey) === "1";
      } catch (_) {}

      if (!alreadySeen) {
        window.setTimeout(function () {
          if (!activeModal) {
            openModal("promo-product-modal");
          }
        }, 700);
      }
    }
  }

  // ---- Alertas en vivo en el Panel del Laboratorio (polling cada 25 s) ----
  const alertHost = document.querySelector("[data-admin-alerts-poll]");
  if (alertHost) {
    const pollUrl = alertHost.getAttribute("data-admin-alerts-poll");
    let knownPending = Number(alertHost.dataset.initialPending || 0);

    function showLiveAlert(titleText, descText) {
      const existing = document.getElementById("live-alert-toast");
      if (existing) existing.remove();

      const wrap = document.createElement("div");
      wrap.id = "live-alert-toast";
      wrap.setAttribute("role", "status");
      wrap.className =
        "fixed bottom-5 right-5 z-50 max-w-md w-[calc(100%-2.5rem)] bg-white border border-amber-300 rounded-xl p-4 shadow-xl";

      const row = document.createElement("div");
      row.className = "flex items-start justify-between gap-3";

      const body = document.createElement("div");
      const badge = document.createElement("p");
      badge.className = "text-xs font-bold text-amber-700";
      badge.textContent = "Nueva solicitud de servicio";

      const title = document.createElement("p");
      title.className = "text-sm font-semibold text-[#111214] mt-0.5";
      title.textContent = titleText;

      const desc = document.createElement("p");
      desc.className = "text-xs text-neutral-600 mt-1";
      desc.textContent = descText;

      const link = document.createElement("a");
      link.href = "/admin";
      link.className =
        "inline-block mt-2.5 px-3 py-1.5 text-xs font-semibold text-white bg-[#111214] rounded-lg hover:bg-neutral-800";
      link.textContent = "Ver en Panel General";

      body.appendChild(badge);
      body.appendChild(title);
      body.appendChild(desc);
      body.appendChild(link);

      const close = document.createElement("button");
      close.type = "button";
      close.textContent = "✕";
      close.setAttribute("aria-label", "Cerrar alerta");
      close.className = "p-1 text-neutral-400 hover:text-neutral-700";
      close.addEventListener("click", () => wrap.remove());

      row.appendChild(body);
      row.appendChild(close);
      wrap.appendChild(row);
      document.body.appendChild(wrap);
    }

    async function checkAdminAlerts() {
      if (document.hidden || !pollUrl) return;
      try {
        const res = await fetch(pollUrl, { credentials: "same-origin" });
        if (!res.ok) return;
        const data = await res.json();
        const total = Number(data.total_alerts || 0);
        const pending = Number(data.pending_requests_count || 0);

        const sidebarBadge = document.getElementById("sidebar-alerts-badge");
        const topbarPill = document.getElementById("topbar-alerts-pill");
        const topbarCount = document.getElementById("topbar-alerts-count");

        if (sidebarBadge) {
          sidebarBadge.textContent = String(total);
          sidebarBadge.hidden = total <= 0;
        }
        if (topbarPill && topbarCount) {
          topbarCount.textContent = String(total);
          topbarPill.hidden = total <= 0;
        }

        if (pending > knownPending && data.latest_request) {
          const lr = data.latest_request;
          showLiveAlert(
            (lr.client_name || "Cliente") + " · " + (lr.service_name || "Servicio"),
            lr.device_info
              ? "Equipo: " + lr.device_info + ". Tienes " + pending + " solicitud(es) pendientes."
              : "Tienes " + pending + " solicitud(es) pendientes por atender."
          );
        }
        knownPending = pending;
      } catch (_) {}
    }

    window.setInterval(checkAdminAlerts, 25000);
  }
})();
