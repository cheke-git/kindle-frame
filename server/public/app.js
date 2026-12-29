(() => {
  let manifest = null;
  let toastTimer = null;
  let galleryPage = 0;
  const PHOTOS_PER_PAGE = 12; // 3 columns x 4 rows

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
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

  function formatDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
  }

  function renderGallery() {
    const gallery = $("gallery");
    const pager = $("gallery-pagination");
    const photos = manifest?.photos || [];
    $("photo-count-badge").textContent = `${photos.length} photo${photos.length === 1 ? "" : "s"}`;

    if (!photos.length) {
      gallery.innerHTML = `<p class="muted">No photos yet. Upload one above to generate E-Ink dithered PNGs.</p>`;
      pager.hidden = true;
      return;
    }

    const totalPages = Math.max(1, Math.ceil(photos.length / PHOTOS_PER_PAGE));
    galleryPage = Math.max(0, Math.min(galleryPage, totalPages - 1));
    const start = galleryPage * PHOTOS_PER_PAGE;
    const pagePhotos = photos.slice(start, start + PHOTOS_PER_PAGE);

    gallery.innerHTML = "";
    pagePhotos.forEach((p, offset) => {
      const idx = start + offset;
      const card = document.createElement("div");
      card.className = "photo-card";

      const isLandscape = p.naturalOrientation === "landscape";
      const orientTag = isLandscape ? "Landscape" : "Portrait";
      const ownerTag = p.uploadedBy ? ` · by ${p.uploadedBy}` : "";
      const previewUrl = isLandscape ? `${p.imageUrl}?upright=1` : p.imageUrl;
      card.innerHTML = `
        <div class="photo-frame">
          <img src="${previewUrl}" alt="${escapeHtml(p.caption || p.id)}" loading="lazy" />
        </div>
        <div class="photo-meta">
          <div class="photo-caption" title="${escapeHtml(p.caption || p.id)}">${escapeHtml(p.caption || p.id)}</div>
          <div class="photo-hash">${orientTag}${escapeHtml(ownerTag)} · ${p.sha256.slice(0, 8)}…</div>
          <div class="photo-actions">
            <button type="button" class="btn btn-sm" data-move="-1" ${idx === 0 ? "disabled" : ""} title="Move earlier">←</button>
            <button type="button" class="btn btn-sm" data-move="1" ${idx === photos.length - 1 ? "disabled" : ""} title="Move later">→</button>
            <button type="button" class="btn btn-sm btn-danger" data-delete="${p.id}">Delete</button>
          </div>
        </div>
      `;

      card.querySelectorAll("[data-move]").forEach((btn) => {
        btn.addEventListener("click", () => movePhoto(idx, Number(btn.dataset.move)));
      });
      card.querySelector("[data-delete]").addEventListener("click", () => deletePhoto(p.id));
      gallery.appendChild(card);
    });

    pager.hidden = totalPages <= 1;
    $("gallery-page-info").textContent = `Page ${galleryPage + 1} of ${totalPages}`;
    $("gallery-prev").disabled = galleryPage === 0;
    $("gallery-next").disabled = galleryPage >= totalPages - 1;
  }

  function renderNote() {
    const list = $("notes-list");
    const badge = $("unread-badge");
    const markAllBtn = $("mark-all-read-btn");
    const notes = manifest?.dashboard?.notes || [];
    const unread = manifest?.dashboard?.unreadCount || 0;

    badge.textContent = `${unread} unread`;
    markAllBtn.hidden = unread === 0;

    if (!notes.length) {
      list.innerHTML = `<p class="muted">No messages yet.</p>`;
      return;
    }

    list.innerHTML = "";
    notes.forEach((n) => {
      const item = document.createElement("div");
      item.className = `note-item ${n.read ? "read" : "unread"}`;
      item.innerHTML = `
        <div class="note-item-head">
          <span class="note-meta"><strong>${escapeHtml(n.author)}</strong> · ${escapeHtml(formatDate(n.createdAt))}</span>
          <span class="badge">${n.read ? "Read" : "Unread"}</span>
        </div>
        <p class="note-item-body">${escapeHtml(n.text)}</p>
        <div class="note-item-actions">
          <button type="button" class="btn btn-sm" data-toggle-read="${n.id}" data-next-read="${n.read ? "0" : "1"}">${n.read ? "Mark Unread" : "Mark Read"}</button>
          <button type="button" class="btn btn-sm btn-danger" data-delete-note="${n.id}">Delete</button>
        </div>
      `;

      item.querySelector("[data-toggle-read]").addEventListener("click", async (e) => {
        const nextRead = e.currentTarget.dataset.nextRead === "1";
        try {
          await api(`/api/notes/${encodeURIComponent(n.id)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ read: nextRead }),
          });
          await refreshManifest();
          showToast(nextRead ? "Marked as read" : "Marked as unread");
        } catch (err) {
          showToast(`Failed: ${err.message}`);
        }
      });

      item.querySelector("[data-delete-note]").addEventListener("click", async () => {
        try {
          await api(`/api/notes/${encodeURIComponent(n.id)}`, { method: "DELETE" });
          await refreshManifest();
          showToast("Message deleted");
        } catch (err) {
          showToast(`Failed: ${err.message}`);
        }
      });

      list.appendChild(item);
    });
  }

  function renderConfig() {
    const cfg = manifest?.config;
    if (!cfg) return;

    $("cfg-orientation").value = cfg.orientation;
    $("cfg-photoMode").value = cfg.photoMode;
    $("cfg-timer-hours").value = cfg.refreshTimer.hours;
    $("cfg-timer-minutes").value = cfg.refreshTimer.minutes;

    $("cfg-showPhotoOverlay").checked = cfg.showPhotoOverlay;
    $("cfg-ov-notes").checked = cfg.photoOverlay.notes;
    $("cfg-ov-weather").checked = cfg.photoOverlay.weather;
    $("cfg-ov-date").checked = cfg.photoOverlay.date;
    syncOverlayToggleState();

    $("cfg-dw-time").checked = cfg.dashboardWidgets.time;
    $("cfg-dw-battery").checked = cfg.dashboardWidgets.battery;
    $("cfg-dw-weather").checked = cfg.dashboardWidgets.weather;
    $("cfg-dw-notes").checked = cfg.dashboardWidgets.notes;
    $("cfg-dw-photoControls").checked = cfg.dashboardWidgets.photoControls;

    $("cfg-weatherLocation").value = cfg.weatherLocation;
    $("cfg-weatherLocations").value = (cfg.weatherLocations || []).join("\n");
    $("cfg-tempUnit").value = cfg.tempUnit;
    $("cfg-timeFormat").value = cfg.timeFormat;
    $("cfg-powerMode").value = cfg.powerMode;
    $("cfg-idleSleepSeconds").value = cfg.idleSleepSeconds;
    const br = cfg.dashboardBrightness ?? 8;
    $("cfg-dashboardBrightness").value = br;
    $("cfg-brightness-val").textContent = String(br);
    $("cfg-syncOnManualWake").checked = cfg.syncOnManualWake;
  }

  function syncOverlayToggleState() {
    const on = $("cfg-showPhotoOverlay").checked;
    $("overlay-subtoggles").classList.toggle("disabled", !on);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function refreshManifest() {
    manifest = await api("/api/manifest.json");
    renderGallery();
    renderNote();
    renderConfig();
    await refreshInvites();
  }

  async function refreshInvites() {
    const list = $("invites-list");
    const badge = $("invites-count-badge");
    if (!list) return;
    try {
      const data = await api("/api/invites");
      const invites = data?.invites || [];
      const activeCount = invites.filter((i) => i.active).length;
      badge.textContent = `${activeCount} active`;

      if (!invites.length) {
        list.innerHTML = `<p class="muted">No guest invites yet. Create one above to share a private link.</p>`;
        return;
      }

      list.innerHTML = "";
      invites.forEach((inv) => {
        const shareUrl = `${window.location.origin}/invite/${inv.code}`;
        const row = document.createElement("div");
        row.className = `invite-item ${inv.active ? "" : "paused"}`;
        row.innerHTML = `
          <div class="invite-head">
            <div>
              <strong>${escapeHtml(inv.name)}</strong>
              <span class="badge">${inv.usedCount} / ${inv.maxPhotos} photos</span>
              <span class="badge">${inv.active ? "Active" : "Paused"}</span>
            </div>
          </div>
          <div class="invite-actions">
            <button type="button" class="btn btn-sm btn-primary" data-copy-link="${escapeHtml(shareUrl)}">Copy Link</button>
            <button type="button" class="btn btn-sm" data-edit-limit="${inv.id}">Limit (${inv.maxPhotos})</button>
            <button type="button" class="btn btn-sm" data-toggle-invite="${inv.id}">${inv.active ? "Pause" : "Resume"}</button>
            <button type="button" class="btn btn-sm btn-danger" data-delete-invite="${inv.id}">Delete</button>
          </div>
        `;

        row.querySelector("[data-copy-link]").addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(shareUrl);
            showToast(`Copied invite link for ${inv.name}`);
          } catch (_) {
            prompt("Copy this invite link:", shareUrl);
          }
        });

        row.querySelector("[data-edit-limit]").addEventListener("click", async () => {
          const val = prompt(`Max photos for ${inv.name} (1–200):`, String(inv.maxPhotos));
          if (val === null) return;
          const n = Number(val);
          if (!Number.isInteger(n) || n < 1 || n > 200) {
            showToast("Enter a whole number between 1 and 200");
            return;
          }
          try {
            await api(`/api/invites/${encodeURIComponent(inv.id)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ maxPhotos: n }),
            });
            await refreshInvites();
            showToast(`Limit updated to ${n}`);
          } catch (err) {
            showToast(`Failed: ${err.message}`);
          }
        });

        row.querySelector("[data-toggle-invite]").addEventListener("click", async () => {
          try {
            await api(`/api/invites/${encodeURIComponent(inv.id)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ active: !inv.active }),
            });
            await refreshInvites();
            showToast(inv.active ? "Invite paused" : "Invite resumed");
          } catch (err) {
            showToast(`Failed: ${err.message}`);
          }
        });

        row.querySelector("[data-delete-invite]").addEventListener("click", async () => {
          if (!confirm(`Delete ${inv.name}'s invite link? Their existing photos will stay on your frame.`)) return;
          try {
            await api(`/api/invites/${encodeURIComponent(inv.id)}`, { method: "DELETE" });
            await refreshInvites();
            showToast("Invite deleted (photos kept)");
          } catch (err) {
            showToast(`Failed: ${err.message}`);
          }
        });

        list.appendChild(row);
      });
    } catch (_) {}
  }

  async function movePhoto(index, delta) {
    const ids = manifest.photos.map((p) => p.id);
    const target = index + delta;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    try {
      await api("/api/photos/reorder", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order: ids }),
      });
      await refreshManifest();
      showToast("Photo order updated");
    } catch (err) {
      showToast(`Reorder failed: ${err.message}`);
    }
  }

  async function deletePhoto(id) {
    if (!confirm("Delete this photo from the frame?")) return;
    try {
      await api(`/api/photos/${encodeURIComponent(id)}`, { method: "DELETE" });
      await refreshManifest();
      showToast("Photo deleted");
    } catch (err) {
      showToast(`Delete failed: ${err.message}`);
    }
  }

  function bindEvents() {
    // Gallery pagination
    $("gallery-prev").addEventListener("click", () => {
      if (galleryPage > 0) {
        galleryPage -= 1;
        renderGallery();
      }
    });
    $("gallery-next").addEventListener("click", () => {
      const total = Math.max(1, Math.ceil((manifest?.photos?.length || 0) / PHOTOS_PER_PAGE));
      if (galleryPage < total - 1) {
        galleryPage += 1;
        renderGallery();
      }
    });

    // File input label — single file opens Crop & B&W Studio modal automatically
    $("photo-files").addEventListener("change", (e) => {
      const files = e.target.files;
      if (files.length === 1) {
        openCropStudio(files[0]);
        return;
      }
      $("file-label").textContent = files.length
        ? `${files.length} files selected (bulk upload)`
        : "Tap to choose photo(s) — 1 opens Crop & B&W Studio";
    });

    // Bulk upload photos (2+ files, or if user submitted directly)
    $("upload-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const files = $("photo-files").files;
      if (!files.length) return;
      if (files.length === 1) {
        openCropStudio(files[0]);
        return;
      }

      const btn = $("upload-btn");
      btn.disabled = true;
      btn.textContent = "Optimizing…";

      try {
        const fd = new FormData();
        for (const f of files) fd.append("files", f);
        fd.append("caption", $("photo-caption").value);
        fd.append("preset", $("bulk-preset").value);

        const res = await api("/api/photos", { method: "POST", body: fd });
        $("upload-form").reset();
        $("file-label").textContent = "Tap to choose photo(s) — 1 opens Crop & B&W Studio";
        if (manifest && Array.isArray(res?.uploaded)) {
          manifest.photos = [...(manifest.photos || []), ...res.uploaded];
          galleryPage = Math.max(0, Math.ceil(manifest.photos.length / PHOTOS_PER_PAGE) - 1);
          renderGallery();
        }
        await refreshManifest();
        showToast("Photos uploaded & dithered for E-Ink");
      } catch (err) {
        showToast(`Upload failed: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "Upload & Dither";
      }
    });

    // Remember author name locally
    const savedAuthor = localStorage.getItem("kindleFrameAuthor");
    if (savedAuthor) $("note-author").value = savedAuthor;

    // Live character counter (500 max)
    $("note-text").addEventListener("input", () => {
      $("note-char-count").textContent = `${$("note-text").value.length} / 500`;
    });

    // Post note
    $("note-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const author = $("note-author").value.trim();
      const text = $("note-text").value.trim();
      if (!author || !text) return;

      try {
        localStorage.setItem("kindleFrameAuthor", author);
        await api("/api/notes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ author, text }),
        });
        $("note-text").value = "";
        $("note-char-count").textContent = "0 / 500";
        await refreshManifest();
        showToast("Message sent");
      } catch (err) {
        showToast(`Note failed: ${err.message}`);
      }
    });

    // Mark all read
    $("mark-all-read-btn").addEventListener("click", async () => {
      try {
        await api("/api/notes/mark-all-read", { method: "POST" });
        await refreshManifest();
        showToast("All messages marked as read");
      } catch (err) {
        showToast(`Failed: ${err.message}`);
      }
    });

    // Timer presets
    document.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        $("cfg-timer-hours").value = chip.dataset.h;
        $("cfg-timer-minutes").value = chip.dataset.m;
      });
    });

    $("cfg-showPhotoOverlay").addEventListener("change", syncOverlayToggleState);
    $("cfg-dashboardBrightness").addEventListener("input", () => {
      $("cfg-brightness-val").textContent = $("cfg-dashboardBrightness").value;
    });

    // Create guest invite
    $("invite-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = $("invite-name").value.trim();
      const maxPhotos = Number($("invite-max").value);
      if (!name || !maxPhotos) return;
      try {
        const inv = await api("/api/invites", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, maxPhotos }),
        });
        $("invite-form").reset();
        $("invite-max").value = "5";
        await refreshInvites();
        const url = `${window.location.origin}/invite/${inv.code}`;
        try {
          await navigator.clipboard.writeText(url);
          showToast(`Invite created & link copied for ${inv.name}`);
        } catch (_) {
          showToast(`Invite created for ${inv.name}`);
        }
      } catch (err) {
        showToast(`Invite failed: ${err.message}`);
      }
    });

    // Save config
    $("config-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        orientation: $("cfg-orientation").value,
        photoMode: $("cfg-photoMode").value,
        refreshTimer: {
          hours: Number($("cfg-timer-hours").value),
          minutes: Number($("cfg-timer-minutes").value),
        },
        showPhotoOverlay: $("cfg-showPhotoOverlay").checked,
        photoOverlay: {
          notes: $("cfg-ov-notes").checked,
          weather: $("cfg-ov-weather").checked,
          date: $("cfg-ov-date").checked,
        },
        dashboardWidgets: {
          time: $("cfg-dw-time").checked,
          battery: $("cfg-dw-battery").checked,
          weather: $("cfg-dw-weather").checked,
          notes: $("cfg-dw-notes").checked,
          photoControls: $("cfg-dw-photoControls").checked,
        },
        weatherLocation: $("cfg-weatherLocation").value.trim(),
        weatherLocations: $("cfg-weatherLocations").value
          .split(/\r?\n/)
          .map((s) => s.trim())
          .filter(Boolean)
          .slice(0, 8),
        tempUnit: $("cfg-tempUnit").value,
        timeFormat: $("cfg-timeFormat").value,
        powerMode: $("cfg-powerMode").value,
        idleSleepSeconds: Number($("cfg-idleSleepSeconds").value),
        dashboardBrightness: Number($("cfg-dashboardBrightness").value),
        syncOnManualWake: $("cfg-syncOnManualWake").checked,
      };

      try {
        await api("/api/config", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        await refreshManifest();
        showToast("Settings saved");
      } catch (err) {
        showToast(`Save failed: ${err.message}`);
      }
    });
  }

  // ===== Interactive Crop & B&W Preset Studio =====
  const cropState = {
    img: null,
    fileName: "photo.jpg",
    orient: "portrait", // portrait (758x1024) | landscape (1024x758)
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
    return cropState.orient === "landscape"
      ? { w: 1024, h: 758 }
      : { w: 758, h: 1024 };
  }

  function clampPan() {
    if (!cropState.img) return;
    const { w, h } = cropTargetDims();
    const baseScale = Math.max(w / cropState.img.width, h / cropState.img.height);
    const scale = baseScale * cropState.zoom;
    const drawW = cropState.img.width * scale;
    const drawH = cropState.img.height * scale;
    const maxPanX = Math.max(0, (drawW - w) / 2);
    const maxPanY = Math.max(0, (drawH - h) / 2);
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
    const baseScale = Math.max(w / cropState.img.width, h / cropState.img.height);
    const scale = baseScale * cropState.zoom;
    const drawW = cropState.img.width * scale;
    const drawH = cropState.img.height * scale;
    const dx = (w - drawW) / 2 + cropState.panX;
    const dy = (h - drawH) / 2 + cropState.panY;

    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(cropState.img, dx, dy, drawW, drawH);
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

      const res = await fetch("/api/photos/preview", { method: "POST", body: fd });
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
    $("crop-dims-hint").textContent = `${label} · Drag to pan · Pick a B&W preset to preview real E-Ink`;
  }

  function openCropStudio(file) {
    // Clear any previous preview/canvas state immediately so stale photos never flash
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
        cropState.preset = $("bulk-preset").value || "balanced";

        $("crop-zoom").value = "1";
        $("crop-caption").value = $("photo-caption").value || "";
        document.querySelectorAll(".preset-pill").forEach((b) =>
          b.classList.toggle("active", b.dataset.preset === cropState.preset)
        );
        updateCropStageClass();
        setPreviewMode(false);
        drawCropCanvas();
        $("crop-modal").hidden = false;
      };
      img.onerror = () => showToast("Could not decode selected image");
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function closeCropStudio() {
    $("crop-modal").hidden = true;
    $("upload-form").reset();
    $("file-label").textContent = "Tap to choose photo(s) — 1 opens Crop & B&W Studio";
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

  function bindCropEvents() {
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
      const dx = (e.clientX - cropState.lastX) * (w / rect.width);
      const dy = (e.clientY - cropState.lastY) * (h / rect.height);
      cropState.lastX = e.clientX;
      cropState.lastY = e.clientY;
      cropState.panX += dx;
      cropState.panY += dy;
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
      if (cropState.showingPreview) {
        setPreviewMode(false);
      } else {
        refreshEinkPreview();
      }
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
      const saveBtn = $("crop-save-btn");
      saveBtn.disabled = true;
      saveBtn.textContent = "Saving…";
      try {
        const blob = await exportCroppedBlob();
        const fd = new FormData();
        fd.append("files", blob, cropState.fileName);
        fd.append("caption", $("crop-caption").value);
        fd.append("preset", cropState.preset);

        const res = await api("/api/photos", { method: "POST", body: fd });
        closeCropStudio();
        if (manifest && Array.isArray(res?.uploaded)) {
          manifest.photos = [...(manifest.photos || []), ...res.uploaded];
          galleryPage = Math.max(0, Math.ceil(manifest.photos.length / PHOTOS_PER_PAGE) - 1);
          renderGallery();
        }
        await refreshManifest();
        showToast("Cropped photo saved & dithered for E-Ink");
      } catch (err) {
        showToast(`Save failed: ${err.message}`);
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = "Save to Frame";
      }
    });
  }

  async function initAuthAndBoot() {
    try {
      const status = await api("/api/auth/status");
      if (status.protected && !status.authenticated) {
        $("app-topbar").hidden = true;
        $("app-main").hidden = true;
        $("login-screen").hidden = false;
        $("logout-btn").hidden = true;
        $("login-password").focus();
        return;
      }
      $("login-screen").hidden = true;
      $("app-topbar").hidden = false;
      $("app-main").hidden = false;
      $("logout-btn").hidden = !status.protected;
      await refreshManifest();
    } catch (err) {
      showToast(`Failed to load: ${err.message}`);
    }
  }

  function bindAuthEvents() {
    $("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const pw = $("login-password").value;
      const btn = $("login-btn");
      $("login-error").hidden = true;
      btn.disabled = true;
      btn.textContent = "Unlocking…";
      try {
        await api("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ password: pw }),
        });
        $("login-password").value = "";
        await initAuthAndBoot();
      } catch (_) {
        $("login-error").hidden = false;
        $("login-password").select();
      } finally {
        btn.disabled = false;
        btn.textContent = "Unlock";
      }
    });

    $("logout-btn").addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
        await initAuthAndBoot();
        showToast("Locked");
      } catch (err) {
        showToast(`Logout failed: ${err.message}`);
      }
    });
  }

  bindEvents();
  bindCropEvents();
  bindAuthEvents();
  initAuthAndBoot();
})();
