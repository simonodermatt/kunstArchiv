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
    tabBtns: [...document.querySelectorAll(".tab-btn")],
    panels: {
      inbox: document.getElementById("panel-inbox"),
      archive: document.getElementById("panel-archive"),
      categories: document.getElementById("panel-categories"),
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
      state.categoriesConfig = await apiJson("./api/categories");
      populateSelects();
      await Promise.all([loadScans(), loadArtworks()]);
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
