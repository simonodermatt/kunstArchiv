export const SIMON_BIRTHDATE_UTC = Date.UTC(1970, 10, 3);

export function calculateDaysSinceBirth(dateStr) {
  if (!dateStr || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr.trim())) {
    return null;
  }
  const [y, m, d] = dateStr.trim().split("-").map(Number);
  const targetUtc = Date.UTC(y, m - 1, d);
  if (!Number.isFinite(targetUtc) || targetUtc < SIMON_BIRTHDATE_UTC) {
    return null;
  }
  return Math.floor((targetUtc - SIMON_BIRTHDATE_UTC) / 86400000);
}

export function calculateArtworkCode(prefix, dateStr) {
  const cleanPrefix = String(prefix || "")
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "");
  const days = calculateDaysSinceBirth(dateStr);
  if (!cleanPrefix || days === null) return null;
  return {
    code: `${cleanPrefix}_${days}`,
    days,
    year: Number(dateStr.slice(0, 4)),
  };
}

export function slugifyTitle(title, maxLen = 40) {
  if (!title) return "";
  const map = { ä: "ae", ö: "oe", ü: "ue", Ä: "Ae", Ö: "Oe", Ü: "Ue", ß: "ss" };
  let out = String(title).trim();
  for (const [k, v] of Object.entries(map)) {
    out = out.replaceAll(k, v);
  }
  out = out
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return out.slice(0, maxLen).replace(/-+$/, "");
}

export function formatBytes(bytes) {
  if (!Number.isFinite(Number(bytes))) return "—";
  const n = Number(bytes);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatCount(n) {
  return String(Math.max(0, Number(n) || 0)).padStart(2, "0");
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

function thumbUrl(relPath, size = 400) {
  return `./api/thumbnail?path=${encodeURIComponent(relPath)}&size=${size}`;
}

function initApp() {
  const state = {
    activeTab: "inbox",
    categoriesConfig: { folderGroups: [], categories: [] },
    pricingConfig: null,
    reviewQueue: { items: [], running: false, schedule_time: "22:00", last_run_at: null },
    scans: [],
    selectedScan: null,
    stitchSelection: new Set(),
    activeStitchJob: null,
    artworks: [],
    selectedArtwork: null,
    archiveGroupFilter: "ALL",
    archiveQuery: "",
    deferredInstallPrompt: null,
  };

  const els = {
    installBtn: document.getElementById("install-btn"),
    toast: document.getElementById("toast"),
    countInbox: document.getElementById("count-inbox"),
    countArchive: document.getElementById("count-archive"),
    countCategories: document.getElementById("count-categories"),
    countReview: document.getElementById("count-review"),
    tabBtns: [...document.querySelectorAll(".tab-btn")],
    panels: {
      inbox: document.getElementById("panel-inbox"),
      archive: document.getElementById("panel-archive"),
      categories: document.getElementById("panel-categories"),
      review: document.getElementById("panel-review"),
    },
    // Inbox
    inboxListView: document.getElementById("inbox-list-view"),
    inboxProcessView: document.getElementById("inbox-process-view"),
    inboxStitchView: document.getElementById("inbox-stitch-view"),
    inboxEmpty: document.getElementById("inbox-empty"),
    inboxList: document.getElementById("inbox-list"),
    stitchBar: document.getElementById("stitch-bar"),
    stitchSelectedCount: document.getElementById("stitch-selected-count"),
    btnStitchClear: document.getElementById("btn-stitch-clear"),
    btnStitchStart: document.getElementById("btn-stitch-start"),
    btnBackStitch: document.getElementById("btn-back-stitch"),
    stitchStatusLabel: document.getElementById("stitch-status-label"),
    stitchLoading: document.getElementById("stitch-loading"),
    stitchResult: document.getElementById("stitch-result"),
    stitchStats: document.getElementById("stitch-stats"),
    stitchPreviewImg: document.getElementById("stitch-preview-img"),
    stitchSeamBlock: document.getElementById("stitch-seam-block"),
    stitchSeamImg: document.getElementById("stitch-seam-img"),
    stitchFilenameInput: document.getElementById("stitch-filename-input"),
    btnStitchDiscard: document.getElementById("btn-stitch-discard"),
    btnStitchCommit: document.getElementById("btn-stitch-commit"),
    btnRefreshInbox: document.getElementById("btn-refresh-inbox"),
    btnBackInbox: document.getElementById("btn-back-inbox"),
    processFilename: document.getElementById("process-filename"),
    processPreviewImg: document.getElementById("process-preview-img"),
    processPreviewEmpty: document.getElementById("process-preview-empty"),
    processFileMeta: document.getElementById("process-file-meta"),
    processExifActions: document.getElementById("process-exif-actions"),
    btnUseExifDate: document.getElementById("btn-use-exif-date"),
    photoRefStatusText: document.getElementById("photo-ref-status-text"),
    btnPhotoRefSearch: document.getElementById("btn-photo-ref-search"),
    btnPhotoRefReindex: document.getElementById("btn-photo-ref-reindex"),
    photoRefHint: document.getElementById("photo-ref-hint"),
    photoRefResults: document.getElementById("photo-ref-results"),
    processForm: document.getElementById("process-form"),
    processCodeBanner: document.getElementById("process-code-banner"),
    previewCodeValue: document.getElementById("preview-code-value"),
    previewTargetPath: document.getElementById("preview-target-path"),
    btnSubmitProcess: document.getElementById("btn-submit-process"),
    pPhotoDetails: document.getElementById("p-photo-details"),
    pAutoInvert: document.getElementById("p-auto-invert"),
    pAutoFoil: document.getElementById("p-auto-foil"),
    // Archive
    archiveListView: document.getElementById("archive-list-view"),
    archiveDetailView: document.getElementById("archive-detail-view"),
    archiveGroupPills: document.getElementById("archive-group-pills"),
    archiveSearch: document.getElementById("archive-search"),
    archiveEmpty: document.getElementById("archive-empty"),
    archiveList: document.getElementById("archive-list"),
    btnBackArchive: document.getElementById("btn-back-archive"),
    detailRelDir: document.getElementById("detail-rel-dir"),
    detailPreviewImg: document.getElementById("detail-preview-img"),
    detailPreviewEmpty: document.getElementById("detail-preview-empty"),
    detailFilesList: document.getElementById("detail-files-list"),
    detailReadonlyMeta: document.getElementById("detail-readonly-meta"),
    detailMdRaw: document.getElementById("detail-md-raw"),
    uploadRole: document.getElementById("upload-role"),
    uploadFileInput: document.getElementById("upload-file-input"),
    uploadProgress: document.getElementById("upload-progress"),
    uploadProgressBar: document.getElementById("upload-progress-bar"),
    uploadProgressText: document.getElementById("upload-progress-text"),
    btnUploadFile: document.getElementById("btn-upload-file"),
    scriptSourceFile: document.getElementById("script-source-file"),
    btnRunInvert: document.getElementById("btn-run-invert"),
    btnRunFoil: document.getElementById("btn-run-foil"),
    btnPublishEndless: document.getElementById("btn-publish-endless"),
    moveTargetGroup: document.getElementById("move-target-group"),
    moveTargetYear: document.getElementById("move-target-year"),
    btnMoveArtwork: document.getElementById("btn-move-artwork"),
    editForm: document.getElementById("edit-form"),
    editCodeValue: document.getElementById("edit-code-value"),
    editFolderPath: document.getElementById("edit-folder-path"),
    btnSaveEdit: document.getElementById("btn-save-edit"),
    // Categories
    categoriesList: document.getElementById("categories-list"),
    btnAddCategory: document.getElementById("btn-add-category"),
    btnSaveCategories: document.getElementById("btn-save-categories"),
    // Morning Review
    reviewStatusMeta: document.getElementById("review-status-meta"),
    btnRefreshReview: document.getElementById("btn-refresh-review"),
    btnRunReview: document.getElementById("btn-run-review"),
    reviewEmpty: document.getElementById("review-empty"),
    reviewList: document.getElementById("review-list"),
  };

  let toastTimer = null;
  function showToast(msg, isError = false) {
    els.toast.textContent = msg;
    els.toast.classList.toggle("is-error", isError);
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      els.toast.hidden = true;
    }, 4500);
  }

  function switchTab(tab) {
    state.activeTab = tab;
    for (const btn of els.tabBtns) {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    }
    for (const [key, panel] of Object.entries(els.panels)) {
      panel.hidden = key !== tab;
    }
    if (tab === "inbox") {
      els.inboxListView.hidden = false;
      els.inboxProcessView.hidden = true;
      els.inboxStitchView.hidden = true;
      loadScans();
    } else if (tab === "archive") {
      els.archiveListView.hidden = false;
      els.archiveDetailView.hidden = true;
      loadArtworks();
    } else if (tab === "categories") {
      renderCategoriesEditor();
    } else if (tab === "review") {
      loadReviewQueue();
    }
  }

  for (const btn of els.tabBtns) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }

  function populateSelects() {
    const activeCats = state.categoriesConfig.categories.filter((c) => c.is_active !== false);
    const groups = state.categoriesConfig.folderGroups || [];

    for (const selId of ["p-category", "e-category"]) {
      const sel = document.getElementById(selId);
      const prev = sel.value;
      sel.textContent = "";
      for (const c of activeCats) {
        const opt = document.createElement("option");
        opt.value = c.slug;
        opt.textContent = `${c.prefix} · ${c.name_de}`;
        sel.append(opt);
      }
      if (prev && activeCats.some((c) => c.slug === prev)) {
        sel.value = prev;
      }
    }

    for (const selId of ["p-folder-group", "move-target-group"]) {
      const sel = document.getElementById(selId);
      const prev = sel.value;
      sel.textContent = "";
      for (const g of groups) {
        const opt = document.createElement("option");
        opt.value = g.id;
        opt.textContent = g.label;
        sel.append(opt);
      }
      if (prev && groups.some((g) => g.id === prev)) {
        sel.value = prev;
      }
    }

    // Archive group filter pills
    els.archiveGroupPills.textContent = "";
    const allGroups = [{ id: "ALL", label: "Alle" }, ...groups];
    for (const g of allGroups) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pill-btn";
      btn.classList.toggle("is-active", state.archiveGroupFilter === g.id);
      btn.textContent = g.label;
      btn.addEventListener("click", () => {
        state.archiveGroupFilter = g.id;
        populateSelects();
        loadArtworks();
      });
      els.archiveGroupPills.append(btn);
    }

    els.countCategories.textContent = formatCount(activeCats.length);
  }

  function getCategory(slug) {
    return state.categoriesConfig.categories.find((c) => c.slug === slug);
  }

  function getFolderGroup(id) {
    return state.categoriesConfig.folderGroups.find((g) => g.id === id);
  }

  // -------------------------------------------------------------------
  // TAB 01: SCAN-EINGANG
  // -------------------------------------------------------------------

  async function loadScans() {
    try {
      const data = await apiJson("./api/scans");
      state.scans = data.scans || [];
      els.countInbox.textContent = formatCount(state.scans.length);
      renderScansList();
    } catch (err) {
      showToast(`Eingang konnte nicht geladen werden: ${err.message}`, true);
    }
  }

  function updateStitchBar() {
    const validPaths = new Set(state.scans.map((s) => s.rel_path));
    for (const p of [...state.stitchSelection]) {
      if (!validPaths.has(p)) state.stitchSelection.delete(p);
    }
    const n = state.stitchSelection.size;
    els.stitchBar.hidden = n === 0;
    els.stitchSelectedCount.textContent = `${n} ${n === 1 ? "Scan" : "Scans"} ausgewählt`;
    els.btnStitchStart.disabled = n < 2;
  }

  function renderScansList() {
    els.inboxList.textContent = "";
    els.inboxEmpty.hidden = state.scans.length > 0;
    updateStitchBar();

    for (const scan of state.scans) {
      const li = document.createElement("li");
      li.className = "inbox-li";

      const checkWrap = document.createElement("label");
      checkWrap.className = "inbox-check-wrap";
      checkWrap.title = "Zum Zusammenfügen auswählen";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.stitchSelection.has(scan.rel_path);
      cb.disabled = !scan.is_image;
      cb.setAttribute("aria-label", `${scan.filename} zum Zusammenfügen auswählen`);
      cb.addEventListener("change", () => {
        if (cb.checked) state.stitchSelection.add(scan.rel_path);
        else state.stitchSelection.delete(scan.rel_path);
        updateStitchBar();
      });
      checkWrap.append(cb);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "item-row";

      const thumb = document.createElement("span");
      thumb.className = "row-thumb";
      if (scan.is_image) {
        const img = document.createElement("img");
        img.src = thumbUrl(scan.rel_path, 200);
        img.alt = "";
        img.loading = "lazy";
        thumb.append(img);
      } else {
        thumb.textContent = (scan.extension || "FILE").replace(".", "").toUpperCase();
      }

      const body = document.createElement("span");
      body.className = "row-body";

      const title = document.createElement("span");
      title.className = "row-title";
      title.textContent = scan.filename;

      const dims = scan.width_px && scan.height_px ? `${scan.width_px}×${scan.height_px} px` : "";
      const dpi = scan.dpi ? `${scan.dpi} DPI` : "";
      const subParts = [formatBytes(scan.file_size_bytes), dims, dpi].filter(Boolean);
      const sub = document.createElement("span");
      sub.className = "row-sub";
      sub.textContent = subParts.join(" · ");

      const metaParts = [];
      if (scan.exif_date) metaParts.push(`EXIF ${scan.exif_date}`);
      if (scan.coordinates) metaParts.push(`GPS ${scan.coordinates}`);
      if (metaParts.length === 0) metaParts.push(`Geändert ${scan.modified_date}`);
      const meta = document.createElement("span");
      meta.className = "row-meta";
      meta.textContent = metaParts.join(" · ");

      body.append(title, sub, meta);

      const chev = document.createElement("span");
      chev.className = "row-chevron";
      chev.textContent = "→";

      btn.append(thumb, body, chev);
      btn.addEventListener("click", () => openScanProcessor(scan));
      li.append(checkWrap, btn);
      els.inboxList.append(li);
    }
  }

  function renderKvList(container, entries) {
    container.textContent = "";
    for (const [label, value] of entries) {
      if (value === undefined || value === null || value === "") continue;
      const row = document.createElement("div");
      row.className = "meta-kv-row";
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = String(value);
      row.append(dt, dd);
      container.append(row);
    }
  }

  function updateProcessPreview() {
    if (!state.selectedScan) return;
    const catSlug = document.getElementById("p-category").value;
    const grpId = document.getElementById("p-folder-group").value;
    const dateVal = document.getElementById("p-created-date").value;
    const titleVal = document.getElementById("p-title-de").value;

    const cat = getCategory(catSlug);
    const grp = getFolderGroup(grpId);
    const calc = cat ? calculateArtworkCode(cat.prefix, dateVal) : null;

    if (!calc) {
      els.processCodeBanner.classList.remove("is-ready");
      els.previewCodeValue.textContent = "—";
      els.previewTargetPath.textContent = "Bitte zuerst Erstellungsdatum angeben (Pflichtfeld)";
      els.btnSubmitProcess.disabled = true;
      return;
    }

    const slug = slugifyTitle(titleVal);
    const folder = slug ? `${calc.code}_${slug}` : calc.code;
    const ext = state.selectedScan.extension || "";
    const prefixPath = grp?.useYearFolder === false ? `${grpId}` : `${grpId}/${calc.year}`;

    els.processCodeBanner.classList.add("is-ready");
    els.previewCodeValue.textContent = calc.code;
    els.previewTargetPath.textContent = `${prefixPath}/${folder}/01_raw/${calc.code}${ext}`;
    els.btnSubmitProcess.disabled = false;
  }

  function openScanProcessor(scan) {
    state.selectedScan = scan;
    els.inboxListView.hidden = true;
    els.inboxProcessView.hidden = false;
    els.processFilename.textContent = scan.filename;

    // Reset form cleanly
    els.processForm.reset();
    document.getElementById("p-framing-status").value = "Ohne Rahmen";
    document.getElementById("p-edition-size").value = "1";
    document.getElementById("p-edition-remaining").value = "1";

    // Preview image
    if (scan.is_image) {
      els.processPreviewImg.src = thumbUrl(scan.rel_path, 900);
      els.processPreviewImg.hidden = false;
      els.processPreviewEmpty.hidden = true;
    } else {
      els.processPreviewImg.hidden = true;
      els.processPreviewEmpty.hidden = false;
    }

    // Populate detected file & EXIF metadata
    renderKvList(els.processFileMeta, [
      ["Größe", formatBytes(scan.file_size_bytes)],
      ["Auflösung", scan.width_px && scan.height_px ? `${scan.width_px} × ${scan.height_px} px` : ""],
      ["DPI", scan.dpi ? `${scan.dpi} DPI` : ""],
      ["Farbmodus", scan.color_mode || ""],
      ["Kamera", scan.exif_camera || ""],
      ["Objektiv", scan.exif_lens || ""],
      ["Belichtung", [scan.exif_aperture, scan.exif_exposure, scan.exif_iso ? `ISO ${scan.exif_iso}` : ""].filter(Boolean).join(" · ")],
      ["EXIF-Datum", scan.exif_datetime || ""],
      ["GPS", scan.coordinates || ""],
    ]);

    els.processExifActions.hidden = !scan.exif_date;
    els.photoRefResults.hidden = true;
    els.photoRefResults.textContent = "";
    refreshPhotoRefStatus();

    // Pre-fill photo/EXIF fields when present (but keep created_date explicit so user consciously confirms date!)
    if (scan.coordinates) {
      document.getElementById("p-coordinates").value = scan.coordinates;
      els.pPhotoDetails.open = true;
    }
    if (scan.exif_camera) {
      document.getElementById("p-camera-can").value = scan.exif_camera;
    }
    if (scan.exif_aperture) {
      document.getElementById("p-aperture").value = scan.exif_aperture;
    }

    // Sync default folder group & auto-script checkboxes to initial category
    const initialCat = getCategory(document.getElementById("p-category").value);
    if (initialCat) {
      document.getElementById("p-folder-group").value = initialCat.default_folder_group;
      if (initialCat.show_photo_fields) els.pPhotoDetails.open = true;
      els.pAutoInvert.checked = initialCat.slug === "solargraphy";
      els.pAutoFoil.checked = initialCat.slug === "cyanotype";
    }

    updateProcessPreview();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  els.btnRefreshInbox.addEventListener("click", loadScans);
  els.btnBackInbox.addEventListener("click", () => {
    state.selectedScan = null;
    els.inboxProcessView.hidden = true;
    els.inboxListView.hidden = false;
  });

  els.btnStitchClear.addEventListener("click", () => {
    state.stitchSelection.clear();
    renderScansList();
  });

  els.btnStitchStart.addEventListener("click", async () => {
    const selected = [...state.stitchSelection];
    if (selected.length < 2) return;

    els.inboxListView.hidden = true;
    els.inboxProcessView.hidden = true;
    els.inboxStitchView.hidden = false;
    els.stitchLoading.hidden = false;
    els.stitchResult.hidden = true;
    els.stitchStatusLabel.textContent = `${selected.length} Scans werden gerechnet…`;
    window.scrollTo({ top: 0, behavior: "instant" });

    try {
      const job = await apiJson("./api/scans/stitch/preview", {
        method: "POST",
        body: JSON.stringify({ rel_paths: selected }),
      });
      state.activeStitchJob = job;
      els.stitchLoading.hidden = true;
      els.stitchResult.hidden = false;
      els.stitchStatusLabel.textContent = `${job.output_width}×${job.output_height} px · ${job.bit_depth}`;

      renderKvList(els.stitchStats, [
        ["Teile", `${job.source_count} Scans (${(job.sources || []).join(", ")})`],
        ["Auflösung", `${job.output_width} × ${job.output_height} px`],
        ["Farbtiefe / Größe", `${job.bit_depth} · ${job.out_48bit_mb} MB PNG`],
        ["Erkannte Drehung", job.angle_deg !== null && job.angle_deg !== undefined ? `${job.angle_deg}°` : "—"],
        ["Ausrichtungs-Fehler", job.median_error_px !== null && job.median_error_px !== undefined ? `${job.median_error_px} px (${job.inliers} Inlier)` : "—"],
      ]);

      const ts = Date.now();
      els.stitchPreviewImg.src = `./api/scans/stitch/image?job=${encodeURIComponent(job.job_id)}&kind=preview&t=${ts}`;
      if (job.has_seam_preview) {
        els.stitchSeamBlock.hidden = false;
        els.stitchSeamImg.src = `./api/scans/stitch/image?job=${encodeURIComponent(job.job_id)}&kind=seam&t=${ts}`;
      } else {
        els.stitchSeamBlock.hidden = true;
      }
      els.stitchFilenameInput.value = job.suggested_filename || "";
    } catch (err) {
      els.inboxStitchView.hidden = true;
      els.inboxListView.hidden = false;
      showToast(`Zusammenfügen fehlgeschlagen: ${err.message}`, true);
    }
  });

  async function closeStitchView(discard = false) {
    if (discard && state.activeStitchJob?.job_id) {
      try {
        await apiJson("./api/scans/stitch/discard", {
          method: "POST",
          body: JSON.stringify({ job_id: state.activeStitchJob.job_id }),
        });
      } catch {
        // Ignore cleanup errors
      }
    }
    state.activeStitchJob = null;
    els.inboxStitchView.hidden = true;
    els.inboxListView.hidden = false;
  }

  els.btnBackStitch.addEventListener("click", () => closeStitchView(true));
  els.btnStitchDiscard.addEventListener("click", async () => {
    await closeStitchView(true);
    showToast("Vorschau verworfen — Originale unverändert.");
  });

  els.btnStitchCommit.addEventListener("click", async () => {
    if (!state.activeStitchJob?.job_id) return;
    els.btnStitchCommit.disabled = true;
    try {
      const savedScan = await apiJson("./api/scans/stitch/commit", {
        method: "POST",
        body: JSON.stringify({
          job_id: state.activeStitchJob.job_id,
          filename: els.stitchFilenameInput.value.trim(),
        }),
      });
      state.activeStitchJob = null;
      state.stitchSelection.clear();
      els.inboxStitchView.hidden = true;
      await loadScans();
      showToast(`48-Bit-Scan gespeichert: ${savedScan.filename}`);
      openScanProcessor(savedScan);
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, true);
    } finally {
      els.btnStitchCommit.disabled = false;
    }
  });

  els.btnUseExifDate.addEventListener("click", () => {
    if (state.selectedScan?.exif_date) {
      document.getElementById("p-created-date").value = state.selectedScan.exif_date;
      updateProcessPreview();
    }
  });

  // -------------------------------------------------------------------
  // FOTO-ARCHIV VISUELLE SUCHE (Datum & GPS aus Foto_Referenz)
  // -------------------------------------------------------------------

  let photoRefPollTimer = null;

  function dateSourceLabel(src) {
    switch (src) {
      case "takeout_json":
        return "Google Takeout";
      case "exif":
        return "EXIF";
      case "filename":
        return "Dateiname";
      default:
        return "Datei-Datum";
    }
  }

  async function refreshPhotoRefStatus() {
    try {
      const st = await apiJson("./api/photo-ref/status");
      if (st.indexing) {
        els.photoRefStatusText.textContent = st.total
          ? `Indiziert ${st.processed}/${st.total}…`
          : "Indiziert…";
        els.photoRefHint.hidden = false;
        els.photoRefHint.textContent = st.current_file
          ? `Läuft: ${st.current_file}`
          : "Entpackt ZIP / berechnet Bild-Index…";
        els.btnPhotoRefSearch.disabled = true;
        els.btnPhotoRefReindex.disabled = true;
        clearTimeout(photoRefPollTimer);
        photoRefPollTimer = setTimeout(refreshPhotoRefStatus, 1500);
        return st;
      }

      clearTimeout(photoRefPollTimer);
      els.btnPhotoRefReindex.disabled = false;

      if (st.last_error) {
        els.photoRefStatusText.textContent = "Fehler";
        els.photoRefHint.hidden = false;
        els.photoRefHint.textContent = st.last_error;
      } else if (st.photo_count === 0 && st.zip_count === 0) {
        els.photoRefStatusText.textContent = "Leer";
        els.photoRefHint.hidden = false;
        els.photoRefHint.textContent =
          "Lege dein Google-Takeout-Album (Fotos oder ZIP) in Foto_Referenz ab und tippe auf ↻ Index.";
        els.btnPhotoRefSearch.disabled = true;
      } else {
        const parts = [`${st.indexed_count} indiziert`];
        if (st.pending_count > 0) parts.push(`${st.pending_count} neu`);
        if (st.unextracted_zip_count > 0) parts.push(`${st.unextracted_zip_count} ZIP`);
        els.photoRefStatusText.textContent = parts.join(" · ");
        els.photoRefHint.hidden = !(st.pending_count > 0 || st.unextracted_zip_count > 0);
        if (!els.photoRefHint.hidden) {
          els.photoRefHint.textContent =
            "Neue Fotos/ZIP in Foto_Referenz erkannt — tippe auf ↻ Index zum Nachindizieren.";
        }
        els.btnPhotoRefSearch.disabled = false;
      }
      return st;
    } catch {
      els.photoRefStatusText.textContent = "Nicht verfügbar";
      return null;
    }
  }

  function renderPhotoMatches(matches) {
    els.photoRefResults.textContent = "";
    if (!matches || matches.length === 0) {
      els.photoRefResults.hidden = true;
      els.photoRefHint.hidden = false;
      els.photoRefHint.textContent = "Keine Treffer im Foto-Index gefunden.";
      return;
    }

    els.photoRefHint.hidden = false;
    els.photoRefHint.textContent =
      "Prüfe die Vorschau und bestätige das passende Foto, um das Datum zu übernehmen:";
    els.photoRefResults.hidden = false;

    for (const m of matches) {
      const card = document.createElement("div");
      card.className = "photo-match-card";

      const thumbWrap = document.createElement("div");
      thumbWrap.className = "photo-match-thumb";
      const img = document.createElement("img");
      img.src = `./api/photo-ref/thumb?path=${encodeURIComponent(m.rel_path)}&size=360`;
      img.alt = m.filename;
      img.loading = "lazy";
      const badge = document.createElement("span");
      badge.className = "photo-match-score";
      badge.textContent = `${m.similarity_pct}%`;
      thumbWrap.append(img, badge);

      const meta = document.createElement("div");
      meta.className = "photo-match-meta";
      const dt = document.createElement("span");
      dt.className = "photo-match-date";
      dt.textContent = m.taken_date || "—";
      const sub = document.createElement("span");
      sub.className = "photo-match-sub";
      sub.title = m.filename;
      sub.textContent = [dateSourceLabel(m.date_source), m.coordinates ? "GPS" : ""].filter(Boolean).join(" · ");
      meta.append(dt, sub);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-ghost photo-match-btn";
      btn.textContent = "✓ Bestätigen";
      btn.addEventListener("click", () => {
        if (m.taken_date) {
          document.getElementById("p-created-date").value = m.taken_date;
          updateProcessPreview();
        }
        const coordEl = document.getElementById("p-coordinates");
        if (m.coordinates && coordEl && !coordEl.value.trim()) {
          coordEl.value = m.coordinates;
          els.pPhotoDetails.open = true;
        }
        for (const c of els.photoRefResults.querySelectorAll(".photo-match-card")) {
          c.classList.remove("is-confirmed");
        }
        card.classList.add("is-confirmed");
        showToast(
          `Bestätigt: Erstellungsdatum ${m.taken_date} (${dateSourceLabel(m.date_source)}) übernommen`
        );
      });

      card.append(thumbWrap, meta, btn);
      els.photoRefResults.append(card);
    }
  }

  els.btnPhotoRefReindex.addEventListener("click", async () => {
    els.btnPhotoRefReindex.disabled = true;
    els.btnPhotoRefSearch.disabled = true;
    try {
      await apiJson("./api/photo-ref/reindex", {
        method: "POST",
        body: JSON.stringify({ extract_zips: true, sync: false }),
      });
      showToast("Foto-Index wird aktualisiert…");
      refreshPhotoRefStatus();
    } catch (err) {
      showToast(`Indizierung fehlgeschlagen: ${err.message}`, true);
      refreshPhotoRefStatus();
    }
  });

  els.btnPhotoRefSearch.addEventListener("click", async () => {
    if (!state.selectedScan) return;
    const oldText = els.btnPhotoRefSearch.textContent;
    els.btnPhotoRefSearch.disabled = true;
    els.btnPhotoRefSearch.textContent = "Sucht…";
    try {
      const res = await apiJson("./api/photo-ref/search", {
        method: "POST",
        body: JSON.stringify({ rel_path: state.selectedScan.rel_path, top_k: 6 }),
      });
      if (res.indexing_started) {
        showToast("Erst-Indizierung gestartet — bitte kurz warten und dann erneut suchen.");
        refreshPhotoRefStatus();
      } else {
        renderPhotoMatches(res.matches || []);
      }
    } catch (err) {
      showToast(`Foto-Suche fehlgeschlagen: ${err.message}`, true);
    } finally {
      els.btnPhotoRefSearch.textContent = oldText;
      refreshPhotoRefStatus();
    }
  });

  document.getElementById("p-category").addEventListener("change", (e) => {
    const cat = getCategory(e.target.value);
    if (cat) {
      document.getElementById("p-folder-group").value = cat.default_folder_group;
      if (cat.show_photo_fields) els.pPhotoDetails.open = true;
      els.pAutoInvert.checked = cat.slug === "solargraphy";
      els.pAutoFoil.checked = cat.slug === "cyanotype";
    }
    updateProcessPreview();
  });

  for (const id of ["p-folder-group", "p-created-date", "p-title-de"]) {
    document.getElementById(id).addEventListener("input", updateProcessPreview);
    document.getElementById(id).addEventListener("change", updateProcessPreview);
  }

  els.processForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedScan) return;

    const fd = new FormData(els.processForm);
    const payload = { rel_path: state.selectedScan.rel_path };
    for (const [k, v] of fd.entries()) {
      payload[k] = v;
    }
    payload.auto_invert = Boolean(els.pAutoInvert.checked);
    payload.auto_foil = Boolean(els.pAutoFoil.checked);

    els.btnSubmitProcess.disabled = true;
    const oldText = els.btnSubmitProcess.textContent;
    els.btnSubmitProcess.textContent =
      payload.auto_invert || payload.auto_foil
        ? "Speichert & verarbeitet Bild…"
        : "Speichert & verschiebt…";
    try {
      const created = await apiJson("./api/scans/process", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const extra = created.generated_files?.length
        ? ` · erzeugt: ${created.generated_files.join(", ")}`
        : "";
      const warn = created.processing_warnings?.length
        ? ` (Hinweis: ${created.processing_warnings.join("; ")})`
        : "";
      showToast(`Abgelegt als ${created.meta.artwork_code}${extra}${warn}`, Boolean(warn));
      state.selectedScan = null;
      await Promise.all([loadScans(), loadArtworks()]);
      // Open the newly created artwork directly in Archive view
      switchTab("archive");
      openArtworkDetail(created.rel_dir);
    } catch (err) {
      showToast(`Fehler: ${err.message}`, true);
      updateProcessPreview();
    } finally {
      els.btnSubmitProcess.textContent = oldText;
    }
  });

  // -------------------------------------------------------------------
  // TAB 02: ARCHIV-BROWSER, BEARBEITEN & VERSCHIEBEN
  // -------------------------------------------------------------------

  async function loadArtworks() {
    try {
      const params = new URLSearchParams();
      if (state.archiveGroupFilter && state.archiveGroupFilter !== "ALL") {
        params.set("group", state.archiveGroupFilter);
      }
      if (state.archiveQuery.trim()) {
        params.set("q", state.archiveQuery.trim());
      }
      const data = await apiJson(`./api/artworks?${params.toString()}`);
      state.artworks = data.artworks || [];
      if (state.archiveGroupFilter === "ALL" && !state.archiveQuery.trim()) {
        els.countArchive.textContent = formatCount(state.artworks.length);
      }
      renderArchiveList();
    } catch (err) {
      showToast(`Archiv konnte nicht geladen werden: ${err.message}`, true);
    }
  }

  function renderArchiveList() {
    els.archiveList.textContent = "";
    els.archiveEmpty.hidden = state.artworks.length > 0;

    for (const art of state.artworks) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "item-row";

      const thumb = document.createElement("span");
      thumb.className = "row-thumb";
      if (art.preview_rel_path) {
        const img = document.createElement("img");
        img.src = thumbUrl(art.preview_rel_path, 200);
        img.alt = "";
        img.loading = "lazy";
        thumb.append(img);
      } else {
        thumb.textContent = "MD";
      }

      const body = document.createElement("span");
      body.className = "row-body";

      const title = document.createElement("span");
      title.className = "row-title";
      title.textContent = art.title_de ? `${art.artwork_code} · ${art.title_de}` : art.artwork_code;

      const sub = document.createElement("span");
      sub.className = "row-sub";
      sub.textContent = [art.medium || art.folder_group, art.location_name].filter(Boolean).join(" · ");

      const meta = document.createElement("span");
      meta.className = "row-meta";
      meta.textContent = [art.created_date || "—", art.folder_group, art.status].filter(Boolean).join(" · ");

      body.append(title, sub, meta);

      const chev = document.createElement("span");
      chev.className = "row-chevron";
      chev.textContent = "→";

      btn.append(thumb, body, chev);
      btn.addEventListener("click", () => openArtworkDetail(art.rel_dir));
      li.append(btn);
      els.archiveList.append(li);
    }
  }

  let searchDebounce = null;
  els.archiveSearch.addEventListener("input", (e) => {
    state.archiveQuery = e.target.value;
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(loadArtworks, 180);
  });

  async function openArtworkDetail(relDir) {
    try {
      const detail = await apiJson(`./api/artwork?dir=${encodeURIComponent(relDir)}`);
      state.selectedArtwork = detail;
      els.archiveListView.hidden = true;
      els.archiveDetailView.hidden = false;
      renderArtworkDetail(detail);
      window.scrollTo({ top: 0, behavior: "instant" });
    } catch (err) {
      showToast(`Werk konnte nicht geladen werden: ${err.message}`, true);
    }
  }

  function renderArtworkDetail(detail) {
    const m = detail.meta || {};
    els.detailRelDir.textContent = detail.rel_dir;
    els.editCodeValue.textContent = m.artwork_code || detail.folder_name;
    els.editFolderPath.textContent = detail.rel_dir;

    if (detail.preview_rel_path) {
      els.detailPreviewImg.src = thumbUrl(detail.preview_rel_path, 900);
      els.detailPreviewImg.hidden = false;
      els.detailPreviewEmpty.hidden = true;
    } else {
      els.detailPreviewImg.hidden = true;
      els.detailPreviewEmpty.hidden = false;
    }

    // Move controls
    els.moveTargetGroup.value = detail.folder_group || "Bilder_Zeichnungen";
    els.moveTargetYear.value = m.created_year || new Date().getFullYear();

    // Subfolder file overview (01_raw, 02_edit, 03_export, 04_invertiert, 05_Folien)
    els.detailFilesList.textContent = "";
    els.scriptSourceFile.textContent = "";
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "Automatisch (Standard-Bild)";
    els.scriptSourceFile.append(autoOpt);

    const subLabels = {
      "01_raw": "01_raw/ (schreibgeschützt)",
      "02_edit": "02_edit/ (bearbeitet)",
      "03_export": "03_export/ (Web / Druck)",
      "04_invertiert": "04_invertiert/ (Solargrafie)",
      "05_Folien": "05_Folien/ (Cyanotypie)",
    };

    for (const sub of ["01_raw", "02_edit", "03_export", "04_invertiert", "05_Folien"]) {
      const files = detail.files?.[sub] || [];
      if ((sub === "04_invertiert" || sub === "05_Folien") && files.length === 0) {
        continue;
      }
      const wrap = document.createElement("div");
      wrap.className = "sub-bucket";
      const name = document.createElement("div");
      name.className = "sub-bucket-name";
      name.textContent = subLabels[sub] || `${sub}/`;
      wrap.append(name);

      if (files.length === 0) {
        const empty = document.createElement("div");
        empty.style.color = "var(--ink-tertiary)";
        empty.textContent = "— leer —";
        wrap.append(empty);
      } else {
        for (const f of files) {
          const row = document.createElement("div");
          row.className = "sub-file-row";

          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "sub-file-btn";
          btn.textContent = `${f.name} (${formatBytes(f.size_bytes)})`;
          btn.title = f.is_image ? "In Vorschau anzeigen" : f.name;
          if (f.is_image) {
            btn.addEventListener("click", () => {
              els.detailPreviewImg.src = thumbUrl(f.rel_path, 1200);
              els.detailPreviewImg.hidden = false;
              els.detailPreviewEmpty.hidden = true;
            });
            const opt = document.createElement("option");
            opt.value = f.rel_path;
            opt.textContent = `${sub}/${f.name}`;
            els.scriptSourceFile.append(opt);
          }

          const dl = document.createElement("a");
          dl.className = "sub-file-dl";
          dl.href = `./api/file?path=${encodeURIComponent(f.rel_path)}`;
          dl.textContent = "↓";
          dl.title = `${f.name} herunterladen`;

          row.append(btn, dl);
          wrap.append(row);
        }
      }
      els.detailFilesList.append(wrap);
    }

    // Read-only technical metadata
    renderKvList(els.detailReadonlyMeta, [
      ["Originaldatei", m.original_filename || ""],
      ["Raw-Pfad", m.raw_file || ""],
      ["Größe", m.file_size_bytes ? formatBytes(m.file_size_bytes) : ""],
      ["Auflösung", m.width_px && m.height_px ? `${m.width_px} × ${m.height_px} px` : ""],
      ["DPI", m.dpi ? `${m.dpi} DPI` : ""],
      ["EXIF-Kamera", m.exif_camera || ""],
      ["Tage seit Geburt", m.days_since_birth ?? ""],
    ]);

    // Populate edit form
    const setVal = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.value = val ?? "";
    };
    setVal("e-category", m.category || "drawing");
    setVal("e-created-date", m.created_date || "");
    setVal("e-title-de", m.title_de || "");
    setVal("e-title-en", m.title_en || "");
    setVal("e-medium", m.medium || "");
    setVal("e-material-spec", m.material_spec || "");
    setVal("e-dimensions-mm", m.dimensions_mm || "");
    setVal("e-format-label", m.format_label || "");
    setVal("e-framing-status", m.framing_status || "Ohne Rahmen");
    setVal("e-color-mood", m.color_mood || "");
    setVal("e-series-name", m.series_name || "");
    setVal("e-location-name", m.location_name || "");
    setVal("e-coordinates", m.coordinates || "");
    setVal("e-exposure-start", m.exposure_start || "");
    setVal("e-exposure-end", m.exposure_end || "");
    setVal("e-exposure-time", m.exposure_time || "");
    setVal("e-camera-can", m.camera_can || "");
    setVal("e-aperture", m.aperture || "");
    setVal("e-uv-source", m.uv_source || "");
    setVal("e-solargraphy-map-id", m.solargraphy_map_id || "");
    setVal("e-status", m.status || "draft");
    setVal("e-price-chf", m.price_chf ?? "");
    setVal("e-edition-type", m.edition_type || "original");
    setVal("e-shipping-category", m.shipping_category || "flat_a5");
    setVal("e-edition-size", m.edition_size ?? 1);
    setVal("e-edition-remaining", m.edition_remaining ?? 1);
    setVal("e-tags", Array.isArray(m.tags) ? m.tags.join(", ") : m.tags || "");
    setVal("e-description-de", detail.description_de || "");
    els.detailMdRaw.textContent = detail.info_md_raw || "(Noch keine info.md vorhanden)";
  }

  els.btnBackArchive.addEventListener("click", () => {
    state.selectedArtwork = null;
    els.archiveDetailView.hidden = true;
    els.archiveListView.hidden = false;
    loadArtworks();
  });

  els.editForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedArtwork) return;

    const fd = new FormData(els.editForm);
    const payload = { rel_dir: state.selectedArtwork.rel_dir };
    for (const [k, v] of fd.entries()) {
      payload[k] = v;
    }

    els.btnSaveEdit.disabled = true;
    try {
      const updated = await apiJson("./api/artwork", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.selectedArtwork = updated;
      renderArtworkDetail(updated);
      showToast("info.md gespeichert");
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, true);
    } finally {
      els.btnSaveEdit.disabled = false;
    }
  });

  els.btnMoveArtwork.addEventListener("click", async () => {
    if (!state.selectedArtwork) return;
    const targetGroup = els.moveTargetGroup.value;
    const targetYear = els.moveTargetYear.value;
    els.btnMoveArtwork.disabled = true;
    try {
      const moved = await apiJson("./api/artwork/move", {
        method: "POST",
        body: JSON.stringify({
          rel_dir: state.selectedArtwork.rel_dir,
          target_group: targetGroup,
          target_year: targetYear ? Number(targetYear) : null,
        }),
      });
      state.selectedArtwork = moved;
      renderArtworkDetail(moved);
      showToast(`Verschoben nach ${moved.rel_dir}`);
      loadArtworks();
    } catch (err) {
      showToast(`Verschieben fehlgeschlagen: ${err.message}`, true);
    } finally {
      els.btnMoveArtwork.disabled = false;
    }
  });

  // Streaming file upload with live progress bar
  els.btnUploadFile.addEventListener("click", () => {
    if (!state.selectedArtwork) return;
    const file = els.uploadFileInput.files?.[0];
    if (!file) {
      showToast("Bitte zuerst eine Datei auswählen.", true);
      return;
    }

    const role = els.uploadRole.value;
    const url =
      `./api/artwork/upload?dir=${encodeURIComponent(state.selectedArtwork.rel_dir)}` +
      `&role=${encodeURIComponent(role)}` +
      `&filename=${encodeURIComponent(file.name)}`;

    els.btnUploadFile.disabled = true;
    els.uploadProgress.hidden = false;
    els.uploadProgressBar.style.width = "0%";
    els.uploadProgressText.textContent = "0 %";

    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 0) {
        const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
        els.uploadProgressBar.style.width = `${pct}%`;
        els.uploadProgressText.textContent = pct < 100 ? `${pct} %` : "Verarbeitet…";
      }
    };

    xhr.onload = () => {
      els.btnUploadFile.disabled = false;
      els.uploadProgress.hidden = true;
      let data = {};
      try {
        data = JSON.parse(xhr.responseText || "{}");
      } catch {
        data = {};
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        els.uploadFileInput.value = "";
        state.selectedArtwork = data;
        renderArtworkDetail(data);
        const extra = data.generated_files?.length
          ? ` + Folie: ${data.generated_files.join(", ")}`
          : "";
        showToast(`Hochgeladen: ${data.uploaded_file}${extra}`);
      } else {
        showToast(`Upload fehlgeschlagen: ${data.error || `HTTP ${xhr.status}`}`, true);
      }
    };

    xhr.onerror = () => {
      els.btnUploadFile.disabled = false;
      els.uploadProgress.hidden = true;
      showToast("Netzwerkfehler beim Hochladen.", true);
    };

    xhr.send(file);
  });

  async function runArtworkScript(action, btnEl) {
    if (!state.selectedArtwork) return;
    const oldText = btnEl.textContent;
    btnEl.disabled = true;
    btnEl.textContent = "Verarbeitet…";
    try {
      const updated = await apiJson("./api/artwork/process-script", {
        method: "POST",
        body: JSON.stringify({
          rel_dir: state.selectedArtwork.rel_dir,
          action,
          source_rel_path: els.scriptSourceFile.value || "",
        }),
      });
      state.selectedArtwork = updated;
      renderArtworkDetail(updated);
      showToast(`Erzeugt: ${updated.generated_file}`);
    } catch (err) {
      showToast(`Verarbeitung fehlgeschlagen: ${err.message}`, true);
    } finally {
      btnEl.disabled = false;
      btnEl.textContent = oldText;
    }
  }

  els.btnRunInvert.addEventListener("click", () => runArtworkScript("invert", els.btnRunInvert));
  els.btnRunFoil.addEventListener("click", () => runArtworkScript("foil", els.btnRunFoil));

  if (els.btnPublishEndless) {
    els.btnPublishEndless.addEventListener("click", async () => {
      if (!state.selectedArtwork) return;
      const meta = state.selectedArtwork.meta || {};
      let titleOverride = null;
      if (!meta.title_de) {
        const entered = window.prompt(
          `Kein Titel gesetzt – Titel für amZeichnen.ch eingeben (leer = ${meta.artwork_code}):`,
          ""
        );
        if (entered === null) return;
        titleOverride = entered.trim() || null;
      }
      const btnEl = els.btnPublishEndless;
      const oldText = btnEl.textContent;
      btnEl.disabled = true;
      btnEl.textContent = "Übertrage nach amZeichnen.ch …";
      try {
        const updated = await apiJson("./api/artwork/publish-endless", {
          method: "POST",
          body: JSON.stringify({
            rel_dir: state.selectedArtwork.rel_dir,
            is_published: false,
            title_de: titleOverride,
            source_rel_path: els.scriptSourceFile.value || "",
          }),
        });
        state.selectedArtwork = updated;
        renderArtworkDetail(updated);
        const code = updated.endless?.artwork_code || meta.artwork_code;
        showToast(`Übertragen: ${code} (Entwurf in amZeichnen.ch /admin)`);
      } catch (err) {
        showToast(`Übertragung fehlgeschlagen: ${err.message}`, true);
      } finally {
        btnEl.disabled = false;
        btnEl.textContent = oldText;
      }
    });
  }

  // -------------------------------------------------------------------
  // TAB 03: KATEGORIEN-VERWALTUNG
  // -------------------------------------------------------------------

  function renderCategoriesEditor() {
    els.categoriesList.textContent = "";
    const groups = state.categoriesConfig.folderGroups || [];

    for (const cat of state.categoriesConfig.categories) {
      const row = document.createElement("div");
      row.className = "cat-row";
      row.dataset.slug = cat.slug;

      const makeField = (label, inputEl) => {
        const wrap = document.createElement("label");
        wrap.className = "field";
        const sp = document.createElement("span");
        sp.textContent = label;
        wrap.append(sp, inputEl);
        return wrap;
      };

      const inpPrefix = document.createElement("input");
      inpPrefix.value = cat.prefix;
      inpPrefix.dataset.key = "prefix";
      inpPrefix.placeholder = "PEN";

      const inpNameDe = document.createElement("input");
      inpNameDe.value = cat.name_de;
      inpNameDe.dataset.key = "name_de";
      inpNameDe.placeholder = "Name (DE)";

      const inpSlug = document.createElement("input");
      inpSlug.value = cat.slug;
      inpSlug.dataset.key = "slug";
      inpSlug.placeholder = "slug";

      const selGroup = document.createElement("select");
      selGroup.dataset.key = "default_folder_group";
      for (const g of groups) {
        const opt = document.createElement("option");
        opt.value = g.id;
        opt.textContent = g.label;
        selGroup.append(opt);
      }
      selGroup.value = cat.default_folder_group || "Bilder_Zeichnungen";

      const checks = document.createElement("div");
      checks.className = "cat-checks";

      const lPhoto = document.createElement("label");
      const cbPhoto = document.createElement("input");
      cbPhoto.type = "checkbox";
      cbPhoto.checked = Boolean(cat.show_photo_fields);
      cbPhoto.dataset.key = "show_photo_fields";
      lPhoto.append(cbPhoto, "Foto-Felder");

      const lActive = document.createElement("label");
      const cbActive = document.createElement("input");
      cbActive.type = "checkbox";
      cbActive.checked = cat.is_active !== false;
      cbActive.dataset.key = "is_active";
      lActive.append(cbActive, "Aktiv");

      checks.append(lPhoto, lActive);

      row.append(
        makeField("Kürzel", inpPrefix),
        makeField("Name (DE)", inpNameDe),
        makeField("Schlüssel (slug)", inpSlug),
        makeField("Standard-Ablage", selGroup),
        checks
      );
      els.categoriesList.append(row);
    }
  }

  els.btnAddCategory.addEventListener("click", () => {
    const idx = state.categoriesConfig.categories.length + 1;
    state.categoriesConfig.categories.push({
      slug: `neu_${idx}`,
      prefix: `K${idx}`,
      name_de: "Neue Kategorie",
      name_en: "",
      default_folder_group: "Bilder_Zeichnungen",
      show_photo_fields: false,
      sort_order: idx * 10,
      is_active: true,
    });
    renderCategoriesEditor();
  });

  els.btnSaveCategories.addEventListener("click", async () => {
    const rows = [...els.categoriesList.querySelectorAll(".cat-row")];
    const nextCats = rows.map((row, idx) => {
      const get = (k) => row.querySelector(`[data-key="${k}"]`);
      return {
        slug: get("slug").value.trim(),
        prefix: get("prefix").value.trim().toUpperCase(),
        name_de: get("name_de").value.trim(),
        name_en: state.categoriesConfig.categories[idx]?.name_en || "",
        default_folder_group: get("default_folder_group").value,
        show_photo_fields: get("show_photo_fields").checked,
        is_active: get("is_active").checked,
        sort_order: (idx + 1) * 10,
      };
    });

    els.btnSaveCategories.disabled = true;
    try {
      const saved = await apiJson("./api/categories", {
        method: "PUT",
        body: JSON.stringify({ categories: nextCats }),
      });
      state.categoriesConfig = saved;
      populateSelects();
      renderCategoriesEditor();
      showToast("Kategorien gespeichert");
    } catch (err) {
      showToast(`Fehler: ${err.message}`, true);
    } finally {
      els.btnSaveCategories.disabled = false;
    }
  });

  // -------------------------------------------------------------------
  // TAB 04: MORGEN-FREIGABE (ABEND-JOB)
  // -------------------------------------------------------------------

  function computeClientPrice(wMm, hMm, category, framingStatus) {
    const cfg = state.pricingConfig || {};
    const anchor = cfg.anchor || { width_mm: 297, height_mm: 420, artist_factor: 1.5, price_chf: 535 };
    const step = Number(cfg.rounding_step_chf || 5);
    const catMult = Number((cfg.category_multipliers || {})[category] ?? 1.0);
    const txt = String(framingStatus || "").toLowerCase();
    const hasWood = txt.includes("holz") || txt.includes("panel") || txt.includes("wood");
    const hasFrame = (txt.includes("gerahmt") || txt.includes("rahmen")) && !txt.includes("ohne rahmen");
    let presKey = "unframed";
    if (hasWood && hasFrame) presKey = "wood_and_framed";
    else if (hasFrame) presKey = "framed_no_glass";
    else if (hasWood) presKey = "wood_mounted";
    const presMult = Number(((cfg.presentation_multipliers || {})[presKey] || {}).multiplier ?? 1.0);

    const aGeo = Math.sqrt((Number(anchor.width_mm) / 10) * (Number(anchor.height_mm) / 10));
    const geo = Math.sqrt(Math.max(1, wMm / 10) * Math.max(1, hMm / 10));
    const curFactor = Number(cfg.artist_factor || anchor.artist_factor || 1.5);
    const raw = Number(anchor.price_chf || 535) * (geo / aGeo) * catMult * presMult * (curFactor / Number(anchor.artist_factor || 1.5));
    const price = Math.round(raw / step) * step;

    const longMm = Math.max(wMm, hMm);
    const shortMm = Math.min(wMm, hMm);
    let ship = "flat_a5";
    if (category === "relief_3d" || presKey === "framed_no_glass" || presKey === "wood_and_framed") {
      ship = longMm > 800 ? "pickup_only" : "wood_crate";
    } else if (presKey === "wood_mounted") {
      ship = longMm > 800 ? "pickup_only" : longMm <= 310 && shortMm <= 220 ? "flat_a3" : "wood_crate";
    } else if (longMm <= 220 && shortMm <= 155) {
      ship = "flat_a5";
    } else if (longMm <= 430 && shortMm <= 310) {
      ship = "flat_a3";
    } else {
      ship = "tube_oversize";
    }
    return { price_chf: price, shipping_category: ship };
  }

  let reviewPollTimer = null;

  async function loadReviewQueue() {
    if (!els.reviewList) return;
    try {
      const data = await apiJson("./api/review/queue");
      state.reviewQueue = data;
      renderReviewQueue();
      if (data.running) {
        clearTimeout(reviewPollTimer);
        reviewPollTimer = setTimeout(loadReviewQueue, 2000);
      }
    } catch (err) {
      showToast(`Freigabe-Liste konnte nicht geladen werden: ${err.message}`, true);
    }
  }

  function renderReviewQueue() {
    const q = state.reviewQueue || { items: [] };
    const items = q.items || [];
    if (els.countReview) {
      els.countReview.textContent = String(items.length).padStart(2, "0");
    }
    if (els.reviewStatusMeta) {
      const parts = [`Zeitplan: Täglich ${q.schedule_time || "22:00"} (${q.timezone || "Europe/Zurich"})`];
      if (q.last_run_at) parts.push(`Letzter Lauf: ${q.last_run_at}`);
      if (q.running) parts.push("Läuft gerade …");
      if (q.unprepared_count > 0) parts.push(`${q.unprepared_count} noch unvorbereitet`);
      els.reviewStatusMeta.textContent = parts.join(" · ");
    }
    if (els.btnRunReview) {
      els.btnRunReview.disabled = Boolean(q.running);
      els.btnRunReview.textContent = q.running ? "Analysiere Scans …" : "Jetzt vorbereiten";
    }

    els.reviewList.textContent = "";
    els.reviewEmpty.hidden = items.length > 0;
    if (!items.length) return;

    const activeCats = (state.categoriesConfig.categories || []).filter((c) => c.is_active !== false);

    for (const item of items) {
      const crop = item.crop_proposal || {};
      const card = document.createElement("article");
      card.className = "review-card";

      // Left column: preview + crop badge + photo-ref matches
      const previewCol = document.createElement("div");
      previewCol.className = "review-preview-col";

      const imgFrame = document.createElement("div");
      imgFrame.className = "review-preview-frame";
      const img = document.createElement("img");
      img.loading = "lazy";
      img.alt = item.filename;
      img.src = `./api/review/crop-preview?path=${encodeURIComponent(item.rel_path)}&size=900&t=${item.mtime_ns || 0}`;
      imgFrame.appendChild(img);
      previewCol.appendChild(imgFrame);

      const cropBadge = document.createElement("div");
      cropBadge.className = "review-crop-badge";
      if (crop.needs_crop) {
        const tm = crop.trimmed_mm || {};
        const trimParts = Object.entries(tm)
          .filter(([, v]) => Number(v) > 0)
          .map(([k, v]) => `${k}: ${v} mm`);
        cropBadge.textContent = `✂️ Zuschnitt-Vorschlag (${trimParts.join(", ")}) → ${Math.round(crop.net_w_mm)} × ${Math.round(crop.net_h_mm)} mm`;
      } else {
        cropBadge.textContent = `Ränder sauber · ${Math.round(item.width_mm)} × ${Math.round(item.height_mm)} mm`;
      }
      previewCol.appendChild(cropBadge);

      const matches = item.photo_matches || [];
      if (matches.length) {
        const matchLabel = document.createElement("div");
        matchLabel.className = "mono-meta";
        matchLabel.textContent = "Foto-Index-Treffer (Klick übernimmt Datum):";
        previewCol.appendChild(matchLabel);

        const matchRow = document.createElement("div");
        matchRow.className = "review-matches-row";
        for (const m of matches.slice(0, 3)) {
          const mc = document.createElement("div");
          mc.className = "photo-match-card";
          const mt = document.createElement("div");
          mt.className = "photo-match-thumb";
          const mi = document.createElement("img");
          mi.loading = "lazy";
          mi.alt = m.filename || "";
          mi.src = `./api/photo-ref/thumb?path=${encodeURIComponent(m.rel_path)}&size=240`;
          const ms = document.createElement("span");
          ms.className = "photo-match-score";
          ms.textContent = `${m.similarity_pct}%`;
          mt.append(mi, ms);

          const mm = document.createElement("div");
          mm.className = "photo-match-meta";
          const md = document.createElement("span");
          md.className = "photo-match-date";
          md.textContent = m.taken_date || "–";
          mm.appendChild(md);

          const mbtn = document.createElement("button");
          mbtn.type = "button";
          mbtn.className = "btn btn-ghost btn-sm photo-match-btn";
          mbtn.textContent = "Datum";
          mbtn.addEventListener("click", () => {
            if (m.taken_date) {
              dateInput.value = m.taken_date;
              showToast(`Datum ${m.taken_date} übernommen`);
            }
          });
          mc.append(mt, mm, mbtn);
          matchRow.appendChild(mc);
        }
        previewCol.appendChild(matchRow);
      }

      // Right column: editable approval form
      const formCol = document.createElement("div");
      formCol.className = "review-form-col";

      const head = document.createElement("div");
      head.className = "review-head";
      const titleEl = document.createElement("span");
      titleEl.className = "review-title";
      titleEl.textContent = item.filename;
      const metaEl = document.createElement("span");
      metaEl.className = "mono-meta";
      metaEl.textContent = `${item.width_px}×${item.height_px} px @ ${item.dpi} DPI · ${item.format_label || ""}`;
      head.append(titleEl, metaEl);
      formCol.appendChild(head);

      const grid = document.createElement("div");
      grid.className = "review-grid";

      const makeField = (labelText, inputEl, span2 = false) => {
        const lbl = document.createElement("label");
        lbl.className = span2 ? "field review-span-2" : "field";
        const sp = document.createElement("span");
        sp.textContent = labelText;
        lbl.append(sp, inputEl);
        return lbl;
      };

      const dateInput = document.createElement("input");
      dateInput.type = "date";
      dateInput.value = item.suggested_date || "";

      const catSelect = document.createElement("select");
      for (const c of activeCats) {
        const opt = document.createElement("option");
        opt.value = c.slug;
        opt.textContent = `${c.prefix} · ${c.name_de}`;
        if (c.slug === (item.suggested_category || "drawing")) opt.selected = true;
        catSelect.appendChild(opt);
      }

      const rotSelect = document.createElement("select");
      for (const [val, label] of [
        ["0", "0° (keine Drehung)"],
        ["90", "90° nach rechts ↻"],
        ["180", "180°"],
        ["270", "90° nach links ↺"],
      ]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        rotSelect.appendChild(opt);
      }

      const framingInput = document.createElement("input");
      framingInput.type = "text";
      framingInput.setAttribute("list", "framing-presets");
      framingInput.value = "Ohne Rahmen";

      const materialInput = document.createElement("input");
      materialInput.type = "text";
      materialInput.placeholder = "z. B. 200 g/m² Fabriano Watercolor 25% Cotton";

      const titleInput = document.createElement("input");
      titleInput.type = "text";
      titleInput.placeholder = "Optional (leer = Werk-Code)";

      const priceInput = document.createElement("input");
      priceInput.type = "number";
      priceInput.step = "5";
      priceInput.min = "0";

      const shipSelect = document.createElement("select");
      for (const [val, label] of [
        ["flat_a5", "Flach A5 (flat_a5)"],
        ["flat_a3", "Flach A3 (flat_a3)"],
        ["tube_oversize", "Rolle / Übergröße (tube_oversize)"],
        ["wood_crate", "Holzkiste (wood_crate)"],
        ["pickup_only", "Nur Abholung (pickup_only)"],
      ]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        shipSelect.appendChild(opt);
      }

      const moodInput = document.createElement("input");
      moodInput.type = "text";
      moodInput.value = item.color_mood || "";

      const descInput = document.createElement("input");
      descInput.type = "text";
      descInput.placeholder = "Optionale Infos / Notizen";

      const chkCrop = document.createElement("input");
      chkCrop.type = "checkbox";
      chkCrop.checked = Boolean(crop.needs_crop);
      chkCrop.disabled = !crop.needs_crop;

      const chkEndless = document.createElement("input");
      chkEndless.type = "checkbox";
      chkEndless.checked = true;

      const recalcPrice = () => {
        const useCrop = chkCrop.checked && crop.needs_crop;
        const wMm = useCrop ? Number(crop.net_w_mm || item.width_mm) : Number(item.width_mm);
        const hMm = useCrop ? Number(crop.net_h_mm || item.height_mm) : Number(item.height_mm);
        const calc = computeClientPrice(wMm, hMm, catSelect.value, framingInput.value);
        priceInput.value = String(calc.price_chf);
        shipSelect.value = calc.shipping_category;
      };
      catSelect.addEventListener("change", recalcPrice);
      framingInput.addEventListener("input", recalcPrice);
      chkCrop.addEventListener("change", recalcPrice);
      recalcPrice();

      grid.append(
        makeField("Erstellungsdatum *", dateInput),
        makeField("Kategorie", catSelect),
        makeField("Drehung (48-Bit)", rotSelect),
        makeField("Rahmung / Präsentation", framingInput),
        makeField("Material / Papier", materialInput),
        makeField("Titel (DE, optional)", titleInput),
        makeField("Preis (CHF)", priceInput),
        makeField("Versandkategorie", shipSelect),
        makeField("Farbstimmung", moodInput, true),
        makeField("Notizen / Beschreibung", descInput, true)
      );
      formCol.appendChild(grid);

      const checksBox = document.createElement("div");
      checksBox.className = "review-checks";
      const lblCrop = document.createElement("label");
      lblCrop.append(chkCrop, document.createTextNode("Vorgeschlagenen Zuschnitt anwenden (48-Bit)"));
      const lblEndless = document.createElement("label");
      lblEndless.append(chkEndless, document.createTextNode("Direkt als Entwurf an amZeichnen.ch senden"));
      checksBox.append(lblCrop, lblEndless);
      formCol.appendChild(checksBox);

      const actions = document.createElement("div");
      actions.className = "review-actions";

      const btnSkip = document.createElement("button");
      btnSkip.type = "button";
      btnSkip.className = "btn btn-ghost btn-sm";
      btnSkip.textContent = "Überspringen";
      btnSkip.addEventListener("click", async () => {
        btnSkip.disabled = true;
        try {
          state.reviewQueue = await apiJson("./api/review/skip", {
            method: "POST",
            body: JSON.stringify({ rel_path: item.rel_path }),
          });
          renderReviewQueue();
          showToast(`${item.filename} übersprungen`);
        } catch (err) {
          showToast(`Fehler: ${err.message}`, true);
          btnSkip.disabled = false;
        }
      });

      const btnApprove = document.createElement("button");
      btnApprove.type = "button";
      btnApprove.className = "btn btn-primary btn-sm";
      btnApprove.textContent = "✓ Freigeben & Einbuchen";
      btnApprove.addEventListener("click", async () => {
        if (!dateInput.value) {
          showToast("Bitte zuerst ein Erstellungsdatum wählen.", true);
          dateInput.focus();
          return;
        }
        btnApprove.disabled = true;
        btnSkip.disabled = true;
        const oldText = btnApprove.textContent;
        btnApprove.textContent = "Verarbeite (48-Bit) & buche ein …";
        try {
          const res = await apiJson("./api/review/approve", {
            method: "POST",
            body: JSON.stringify({
              rel_path: item.rel_path,
              created_date: dateInput.value,
              category: catSelect.value,
              rot90: Number(rotSelect.value || 0),
              apply_crop: Boolean(chkCrop.checked && crop.needs_crop),
              framing_status: framingInput.value.trim() || "Ohne Rahmen",
              material_spec: materialInput.value.trim(),
              title_de: titleInput.value.trim(),
              color_mood: moodInput.value.trim(),
              description_de: descInput.value.trim(),
              price_chf: priceInput.value ? Number(priceInput.value) : null,
              shipping_category: shipSelect.value,
              publish_endless: Boolean(chkEndless.checked),
            }),
          });
          state.reviewQueue = res.queue || state.reviewQueue;
          renderReviewQueue();
          await Promise.all([loadScans(), loadArtworks()]);
          const code = res.artwork?.meta?.artwork_code || "Werk";
          if (res.endless_error) {
            showToast(`${code} eingebucht (amZeichnen.ch Fehler: ${res.endless_error})`, true);
          } else if (res.endless) {
            showToast(`✓ ${code} eingebucht & als Entwurf an amZeichnen.ch gesendet`);
          } else {
            showToast(`✓ ${code} eingebucht`);
          }
        } catch (err) {
          showToast(`Freigabe fehlgeschlagen: ${err.message}`, true);
          btnApprove.disabled = false;
          btnSkip.disabled = false;
          btnApprove.textContent = oldText;
        }
      });

      actions.append(btnSkip, btnApprove);
      formCol.appendChild(actions);

      card.append(previewCol, formCol);
      els.reviewList.appendChild(card);
    }
  }

  if (els.btnRefreshReview) {
    els.btnRefreshReview.addEventListener("click", loadReviewQueue);
  }
  if (els.btnRunReview) {
    els.btnRunReview.addEventListener("click", async () => {
      els.btnRunReview.disabled = true;
      els.btnRunReview.textContent = "Analysiere Scans …";
      try {
        state.reviewQueue = await apiJson("./api/review/run", {
          method: "POST",
          body: JSON.stringify({ sync: false, force: false }),
        });
        renderReviewQueue();
        showToast("Vorbereitung gestartet – Ergebnisse erscheinen automatisch.");
        clearTimeout(reviewPollTimer);
        reviewPollTimer = setTimeout(loadReviewQueue, 2000);
      } catch (err) {
        showToast(`Start fehlgeschlagen: ${err.message}`, true);
        els.btnRunReview.disabled = false;
        els.btnRunReview.textContent = "Jetzt vorbereiten";
      }
    });
  }

  // -------------------------------------------------------------------
  // PWA Install & Service Worker
  // -------------------------------------------------------------------

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.deferredInstallPrompt = e;
    els.installBtn.hidden = false;
  });

  els.installBtn.addEventListener("click", async () => {
    if (!state.deferredInstallPrompt) return;
    els.installBtn.disabled = true;
    try {
      await state.deferredInstallPrompt.prompt();
      await state.deferredInstallPrompt.userChoice;
    } finally {
      state.deferredInstallPrompt = null;
      els.installBtn.disabled = false;
      els.installBtn.hidden = true;
    }
  });

  window.addEventListener("appinstalled", () => {
    state.deferredInstallPrompt = null;
    els.installBtn.hidden = true;
  });

  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {});
    });
  }

  // Bootstrap
  (async () => {
    try {
      const [cats, pricing] = await Promise.all([
        apiJson("./api/categories"),
        apiJson("./api/pricing").catch(() => null),
      ]);
      state.categoriesConfig = cats;
      state.pricingConfig = pricing;
      populateSelects();
      await Promise.all([loadScans(), loadArtworks(), loadReviewQueue()]);
    } catch (err) {
      showToast(`Initialisierung fehlgeschlagen: ${err.message}`, true);
    }
  })();
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initApp);
  } else {
    initApp();
  }
}
