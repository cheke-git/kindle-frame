(() => {
  const parts = window.location.pathname.split("/").filter(Boolean);
  const code = parts[parts.length - 1] || "";

  let guestData = null;
  let toastTimer = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(url, options = {}) {
    const res = await fetch(url, { cache: "no-store", ...options });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        detail = body.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    if (res.status === 204) return null;
    return res.json();
  }

  function renderGuestView() {
    const inv = guestData.invite;
    const photos = guestData.photos || [];

    $("guest-greeting").textContent = `Hi ${inv.name} · Share photos to this Kindle Frame`;
    $("guest-quota-badge").textContent = `${photos.length} / ${inv.maxPhotos} photos`;

    if (!inv.active) {
      $("guest-main").hidden = true;
      $("guest-error-box").hidden = false;
      $("guest-error-title").textContent = "Invite Paused";
      $("guest-error-msg").textContent = "This invite link is currently paused by the frame owner.";
      return;
    }

    $("guest-error-box").hidden = true;
    $("guest-main").hidden = false;

    const full = photos.length >= inv.maxPhotos;
    $("quota-full-banner").hidden = !full;
    $("guest-upload-wrap").hidden = full;

    const gallery = $("guest-gallery");
    if (!photos.length) {
      gallery.innerHTML = `<p class="muted">You haven't added any photos yet. Tap above to share your first one!</p>`;
      return;
    }

    gallery.innerHTML = "";
    photos.forEach((p) => {
      const card = document.createElement("div");
      card.className = "photo-card";
      const isLandscape = p.naturalOrientation === "landscape";
      const previewUrl = isLandscape ? `${p.imageUrl}?upright=1` : p.imageUrl;
      card.innerHTML = `
        <div class="photo-frame">
          <img src="${previewUrl}" alt="${escapeHtml(p.caption || p.id)}" loading="lazy" />
        </div>
        <div class="photo-meta">
          <div class="photo-caption" title="${escapeHtml(p.caption || "(No note)")}">${escapeHtml(p.caption || "(No note)")}</div>
          <div class="photo-hash">${isLandscape ? "Landscape" : "Portrait"}</div>
          <div class="photo-actions">
            <button type="button" class="btn btn-sm btn-danger" data-delete="${p.id}">Remove</button>
          </div>
        </div>
      `;
      card.querySelector("[data-delete]").addEventListener("click", () => deletePhoto(p.id));
      gallery.appendChild(card);
    });
  }

  async function refreshGuest() {
    try {
      guestData = await api(`/api/invite/${encodeURIComponent(code)}`);
      renderGuestView();
    } catch (err) {
      $("guest-greeting").textContent = "Invite not found";
      $("guest-main").hidden = true;
      $("guest-error-box").hidden = false;
      $("guest-error-msg").textContent = err.message;
    }
  }

  async function deletePhoto(photoId) {
    if (!confirm("Remove this photo from the frame?")) return;
    try {
      await api(`/api/invite/${encodeURIComponent(code)}/photos/${encodeURIComponent(photoId)}`, {
        method: "DELETE",
      });
      await refreshGuest();
      showToast("Photo removed");
    } catch (err) {
      showToast(`Remove failed: ${err.message}`);
    }
  }

  // ===== Crop & B&W Preset Studio =====
  const cropState = {
    img: null,
    fileName: "photo.jpg",
    orient: "portrait",
    zoom: 1,
    panX: 0,
    panY: 0,
    preset: "balanced",
    showingPreview: false,
    wantAutoPreview: false,
    dragging: false,
    lastX: 0,
    lastY: 0,
    previewBlobUrl: null,
  };

  function cropTargetDims() {
    return cropState.orient === "landscape" ? { w: 1024, h: 758 } : { w: 758, h: 1024 };
  }

  function clampPan() {
    if (!cropState.img) return;
    const { w, h } = cropTargetDims();
    const scale = Math.max(w / cropState.img.width, h / cropState.img.height) * cropState.zoom;
    const maxPanX = Math.max(0, (cropState.img.width * scale - w) / 2);
    const maxPanY = Math.max(0, (cropState.img.height * scale - h) / 2);
    cropState.panX = Math.max(-maxPanX, Math.min(maxPanX, cropState.panX));
    cropState.panY = Math.max(-maxPanY, Math.min(maxPanY, cropState.panY));
  }

  function drawCropCanvas() {
    if (!cropState.img) return;
    const canvas = $("crop-canvas");
    const { w, h } = cropTargetDims();
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    clampPan();
    const scale = Math.max(w / cropState.img.width, h / cropState.img.height) * cropState.zoom;
    const drawW = cropState.img.width * scale;
    const drawH = cropState.img.height * scale;
    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(cropState.img, (w - drawW) / 2 + cropState.panX, (h - drawH) / 2 + cropState.panY, drawW, drawH);
  }

  function setPreviewMode(on) {
    cropState.showingPreview = on;
    $("eink-preview-img").hidden = !on;
    $("crop-mode-btn").textContent = on ? "Adjust Crop" : "Preview E-Ink";
  }

  function exportCroppedBlob() {
    drawCropCanvas();
    return new Promise((resolve, reject) => {
      $("crop-canvas").toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error("Canvas export failed"))),
        "image/jpeg",
        0.92
      );
    });
  }

  async function refreshEinkPreview() {
    if (!cropState.img) return;
    $("eink-loading").hidden = false;
    try {
      const blob = await exportCroppedBlob();
      const fd = new FormData();
      fd.append("file", blob, "crop.jpg");
      fd.append("preset", cropState.preset);
      const res = await fetch(`/api/invite/${encodeURIComponent(code)}/preview`, {
        method: "POST",
        body: fd,
        cache: "no-store",
      });
      if (!res.ok) throw new Error(`Preview HTTP ${res.status}`);
      const pngBlob = await res.blob();
      if (cropState.previewBlobUrl) URL.revokeObjectURL(cropState.previewBlobUrl);
      cropState.previewBlobUrl = URL.createObjectURL(pngBlob);
      $("eink-preview-img").src = cropState.previewBlobUrl;
      setPreviewMode(true);
    } catch (err) {
      showToast(`Preview failed: ${err.message}`);
      setPreviewMode(false);
    } finally {
      $("eink-loading").hidden = true;
    }
  }

  function updateCropStageClass() {
    const stage = $("crop-stage");
    stage.classList.toggle("portrait", cropState.orient === "portrait");
    stage.classList.toggle("landscape", cropState.orient === "landscape");
    const label = cropState.orient === "landscape" ? "Landscape (1024×758)" : "Portrait (758×1024)";
    $("crop-dims-hint").textContent = `${label} · Drag to pan · Pick a B&W preset to preview`;
  }

  function openCropStudio(file) {
    if (cropState.previewBlobUrl) {
      URL.revokeObjectURL(cropState.previewBlobUrl);
      cropState.previewBlobUrl = null;
    }
    $("eink-preview-img").removeAttribute("src");
    cropState.wantAutoPreview = false;
    setPreviewMode(false);

    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        cropState.img = img;
        cropState.fileName = file.name || "photo.jpg";
        cropState.orient = img.width > img.height ? "landscape" : "portrait";
        cropState.zoom = 1;
        cropState.panX = 0;
        cropState.panY = 0;
        cropState.preset = "balanced";
        $("crop-zoom").value = "1";
        $("crop-caption").value = "";
        document.querySelectorAll(".preset-pill").forEach((b) =>
          b.classList.toggle("active", b.dataset.preset === "balanced")
        );
        updateCropStageClass();
        drawCropCanvas();
        $("crop-modal").hidden = false;
      };
      img.onerror = () => showToast("Could not decode image");
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function closeCropStudio() {
    $("crop-modal").hidden = true;
    $("guest-photo-file").value = "";
    if (cropState.previewBlobUrl) {
      URL.revokeObjectURL(cropState.previewBlobUrl);
      cropState.previewBlobUrl = null;
    }
    $("eink-preview-img").removeAttribute("src");
    cropState.wantAutoPreview = false;
    setPreviewMode(false);
    const canvas = $("crop-canvas");
    const ctx = canvas.getContext("2d");
    if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
    cropState.img = null;
  }

  function bindEvents() {
    $("guest-photo-file").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (file) openCropStudio(file);
    });

    const stage = $("crop-stage");
    stage.addEventListener("pointerdown", (e) => {
      if (!cropState.img) return;
      e.preventDefault();
      if (cropState.showingPreview) {
        cropState.wantAutoPreview = true;
        setPreviewMode(false);
      }
      cropState.dragging = true;
      cropState.lastX = e.clientX;
      cropState.lastY = e.clientY;
      stage.setPointerCapture(e.pointerId);
    });

    stage.addEventListener("pointermove", (e) => {
      if (!cropState.dragging || !cropState.img) return;
      e.preventDefault();
      const rect = stage.getBoundingClientRect();
      const { w, h } = cropTargetDims();
      cropState.panX += (e.clientX - cropState.lastX) * (w / rect.width);
      cropState.panY += (e.clientY - cropState.lastY) * (h / rect.height);
      cropState.lastX = e.clientX;
      cropState.lastY = e.clientY;
      drawCropCanvas();
    });

    const endDrag = () => {
      if (!cropState.dragging) return;
      cropState.dragging = false;
      if (cropState.wantAutoPreview) {
        cropState.wantAutoPreview = false;
        refreshEinkPreview();
      }
    };
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);

    $("crop-zoom").addEventListener("input", (e) => {
      cropState.zoom = Number(e.target.value);
      if (cropState.showingPreview) {
        cropState.wantAutoPreview = true;
        setPreviewMode(false);
      }
      drawCropCanvas();
    });
    $("crop-zoom").addEventListener("change", () => {
      if (cropState.wantAutoPreview) {
        cropState.wantAutoPreview = false;
        refreshEinkPreview();
      }
    });

    $("crop-flip-btn").addEventListener("click", () => {
      cropState.orient = cropState.orient === "portrait" ? "landscape" : "portrait";
      cropState.panX = 0;
      cropState.panY = 0;
      updateCropStageClass();
      setPreviewMode(false);
      drawCropCanvas();
    });

    $("crop-mode-btn").addEventListener("click", () => {
      if (cropState.showingPreview) setPreviewMode(false);
      else refreshEinkPreview();
    });

    document.querySelectorAll(".preset-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        cropState.preset = btn.dataset.preset;
        document.querySelectorAll(".preset-pill").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        refreshEinkPreview();
      });
    });

    $("crop-close-btn").addEventListener("click", closeCropStudio);
    $("crop-cancel-btn").addEventListener("click", closeCropStudio);

    $("crop-save-btn").addEventListener("click", async () => {
      if (!cropState.img) return;
      const btn = $("crop-save-btn");
      btn.disabled = true;
      btn.textContent = "Sending…";
      try {
        const blob = await exportCroppedBlob();
        const fd = new FormData();
        fd.append("file", blob, cropState.fileName);
        fd.append("caption", $("crop-caption").value);
        fd.append("preset", cropState.preset);

        await api(`/api/invite/${encodeURIComponent(code)}/photos`, { method: "POST", body: fd });
        closeCropStudio();
        await refreshGuest();
        showToast("Photo sent to the Kindle Frame!");
      } catch (err) {
        showToast(`Upload failed: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "Send to Frame";
      }
    });
  }

  bindEvents();
  refreshGuest();
})();
