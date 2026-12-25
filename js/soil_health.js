/**
 * AgriSmart - Feature Upgrade 11, Phase 1: Soil Health Foundation Controller
 * Allows farmers to record, view, edit, filter, and delete soil laboratory test records
 * strictly scoped to the authenticated farmer without fabricating soil values.
 */

(function () {
    "use strict";

    let soilRecords = [];
    let contextFarms = [];
    let isSaving = false;

    const SOIL_TYPES = [
        { key: "black", i18nKey: "soil_type_black", fallback: "Black Cotton Soil (Regur)" },
        { key: "loamy", i18nKey: "soil_type_loamy", fallback: "Loamy / Alluvial Soil" },
        { key: "sandy", i18nKey: "soil_type_sandy", fallback: "Sandy Loam / Sandy Soil" },
        { key: "red", i18nKey: "soil_type_red", fallback: "Red / Laterite Soil" },
        { key: "clay", i18nKey: "soil_type_clay", fallback: "Clay Soil" },
        { key: "silt", i18nKey: "soil_type_silt", fallback: "Silt Soil" }
    ];

    function getAuthToken() {
        return localStorage.getItem("agriSmartToken") || localStorage.getItem("token") || "";
    }

    function t(key, fallback) {
        if (window.i18n && typeof window.i18n.t === "function") {
            const val = window.i18n.t(key);
            if (val && val !== key) return val;
        }
        return fallback || key;
    }

    function escapeHtml(text) {
        if (text === null || text === undefined) return "";
        return String(text)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    async function parseJsonSafe(res) {
        if (window.safeParseJsonResponse) {
            return window.safeParseJsonResponse(res);
        }
        const txt = await res.text();
        try {
            return txt ? JSON.parse(txt) : {};
        } catch {
            return {
                status: "error",
                non_json: true,
                http_status: res.status,
                message: `Server returned HTTP ${res.status} instead of JSON.`
            };
        }
    }

    function getLocalizedSoilName(soilKey, fallbackName) {
        const match = SOIL_TYPES.find((s) => s.key === soilKey);
        if (match) {
            return t(match.i18nKey, match.fallback);
        }
        return fallbackName || soilKey || "—";
    }

    function showSectionAlert(msg, type = "error") {
        const box = document.getElementById("soilHealthAlert");
        if (!box) return;
        box.textContent = msg;
        box.className = `soil-alert-banner ${type === "success" ? "soil-alert-success" : "soil-alert-error"}`;
        box.style.display = "block";
        if (type === "success") {
            setTimeout(() => {
                if (box.textContent === msg) box.style.display = "none";
            }, 4000);
        }
    }

    function hideSectionAlert() {
        const box = document.getElementById("soilHealthAlert");
        if (box) box.style.display = "none";
    }

    function showModalError(msg) {
        const box = document.getElementById("soilFormError");
        if (!box) return;
        box.textContent = msg;
        box.style.display = msg ? "block" : "none";
    }

    async function loadFarmsForSoil() {
        const token = getAuthToken();
        if (!token) return;
        try {
            const res = await fetch("/api/farms", {
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data && Array.isArray(data.farms)) {
                contextFarms = data.farms;
                populateFarmSelectors();
            }
        } catch (err) {
            console.warn("Could not load farms for soil health selector:", err);
        }
    }

    function populateFarmSelectors() {
        const filterEl = document.getElementById("soilFilterFarm");
        const modalEl = document.getElementById("soilFarmSelect");

        if (filterEl) {
            const prev = filterEl.value || "all";
            let html = `<option value="all">${escapeHtml(t("opt_all_farms", "All Farms"))}</option>`;
            contextFarms.forEach((f) => {
                const loc = f.location ? ` (${f.location})` : "";
                html += `<option value="${f.id}">${escapeHtml(f.farm_name + loc)}</option>`;
            });
            filterEl.innerHTML = html;
            if ([...filterEl.options].some((o) => o.value === prev)) {
                filterEl.value = prev;
            }
        }

        if (modalEl) {
            const prev = modalEl.value || "";
            let html = `<option value="">${escapeHtml(t("opt_soil_no_farm", "General / No specific farm"))}</option>`;
            contextFarms.forEach((f) => {
                const loc = f.location ? ` (${f.location})` : "";
                html += `<option value="${f.id}">${escapeHtml(f.farm_name + loc)}</option>`;
            });
            modalEl.innerHTML = html;
            if ([...modalEl.options].some((o) => o.value === prev)) {
                modalEl.value = prev;
            }
        }
    }

    function populateSoilTypeDropdowns() {
        const filterEl = document.getElementById("soilFilterType");
        const modalEl = document.getElementById("soilTypeSelect");

        if (filterEl) {
            const prev = filterEl.value || "all";
            let html = `<option value="all">${escapeHtml(t("opt_all_soil_types", "All Soil Types"))}</option>`;
            SOIL_TYPES.forEach((s) => {
                html += `<option value="${s.key}">${escapeHtml(t(s.i18nKey, s.fallback))}</option>`;
            });
            filterEl.innerHTML = html;
            if ([...filterEl.options].some((o) => o.value === prev)) {
                filterEl.value = prev;
            }
        }

        if (modalEl) {
            const prev = modalEl.value || "black";
            let html = "";
            SOIL_TYPES.forEach((s) => {
                html += `<option value="${s.key}">${escapeHtml(t(s.i18nKey, s.fallback))}</option>`;
            });
            modalEl.innerHTML = html;
            if ([...modalEl.options].some((o) => o.value === prev)) {
                modalEl.value = prev;
            }
        }
    }

    async function loadSummary() {
        const token = getAuthToken();
        if (!token) return;

        const farmFilter = document.getElementById("soilFilterFarm")?.value || "all";
        const qs = farmFilter && farmFilter !== "all" ? `?farm_id=${encodeURIComponent(farmFilter)}` : "";

        try {
            const res = await fetch(`/api/soil-health/summary${qs}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || data.status !== "success") return;

            renderSummary(data);
        } catch (err) {
            console.warn("Could not load soil summary:", err);
        }
    }

    function renderSummary(data) {
        const s = (data && data.summary) || {};
        const total = Number(s.total_records || 0);
        const farmsTested = Number(s.farms_tested || 0);
        const latest = s.latest_record || null;

        const totalEl = document.getElementById("kpiSoilTotalRecords");
        const farmsEl = document.getElementById("kpiSoilFarmsTested");
        const phEl = document.getElementById("kpiSoilLatestPh");
        const ocEl = document.getElementById("kpiSoilLatestOc");
        const badgeEl = document.getElementById("cardSoilHealthBadge");
        const avgBanner = document.getElementById("soilAveragesBanner");

        if (totalEl) totalEl.textContent = String(total);
        if (farmsEl) farmsEl.textContent = String(farmsTested);
        if (phEl) phEl.textContent = latest && latest.soil_ph !== null ? String(latest.soil_ph) : "—";
        if (ocEl) ocEl.textContent = latest && latest.organic_carbon !== null ? `${latest.organic_carbon}%` : "—";

        if (badgeEl) {
            if (total > 0) {
                badgeEl.textContent = String(total);
                badgeEl.style.display = "inline-flex";
            } else {
                badgeEl.style.display = "none";
            }
        }

        if (avgBanner) {
            if (total > 0 && s.averages) {
                const a = s.averages;
                const ecPart = a.electrical_conductivity !== null && a.electrical_conductivity !== undefined
                    ? ` · EC: <strong>${a.electrical_conductivity} dS/m</strong>`
                    : "";
                avgBanner.innerHTML = `
                    <span>🧪</span>
                    <span>
                        <strong>${escapeHtml(t("lbl_soil_averages_prefix", "Recorded Averages"))}:</strong>
                        pH <strong>${a.soil_ph}</strong> ·
                        N <strong>${a.nitrogen_level} kg/ha</strong> ·
                        P <strong>${a.phosphorus_level} kg/ha</strong> ·
                        K <strong>${a.potassium_level} kg/ha</strong> ·
                        OC <strong>${a.organic_carbon}%</strong>${ecPart}
                    </span>
                `;
            } else {
                avgBanner.innerHTML = `
                    <span>ℹ️</span>
                    <span>${escapeHtml(t("lbl_soil_no_averages", "Recorded nutrient averages will appear once you add soil test reports."))}</span>
                `;
            }
        }
    }

    async function loadRecords() {
        const token = getAuthToken();
        if (!token) return;

        hideSectionAlert();
        const farmFilter = document.getElementById("soilFilterFarm")?.value || "all";
        const typeFilter = document.getElementById("soilFilterType")?.value || "all";

        const params = new URLSearchParams();
        if (farmFilter && farmFilter !== "all") params.set("farm_id", farmFilter);
        if (typeFilter && typeFilter !== "all") params.set("soil_type", typeFilter);

        const qs = params.toString() ? `?${params.toString()}` : "";

        try {
            const res = await fetch(`/api/soil-health/records${qs}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || data.status !== "success") {
                showSectionAlert((data && data.message) || t("err_soil_load", "Failed to load soil test records."));
                return;
            }
            soilRecords = Array.isArray(data.records) ? data.records : [];
            renderRecordsTable();
        } catch (err) {
            console.error("Failed to fetch soil test records:", err);
            showSectionAlert(t("err_soil_load", "Failed to load soil test records."));
        }
    }

    function renderRecordsTable() {
        const tbody = document.getElementById("soilHealthTableBody");
        const emptyBox = document.getElementById("soilHealthEmptyState");
        const tableWrap = document.getElementById("soilHealthTableWrap");
        if (!tbody || !emptyBox) return;

        if (!soilRecords.length) {
            tbody.innerHTML = "";
            if (tableWrap) tableWrap.style.display = "none";
            emptyBox.style.display = "flex";
            return;
        }

        if (tableWrap) tableWrap.style.display = "block";
        emptyBox.style.display = "none";

        tbody.innerHTML = soilRecords.map((rec) => {
            const soilLabel = getLocalizedSoilName(rec.soil_type, rec.soil_display_name);
            const farmLabel = rec.farm_name
                ? `${rec.farm_name}${rec.farm_location ? ` (${rec.farm_location})` : ""}`
                : t("opt_soil_no_farm", "General / No specific farm");
            const ecText = rec.electrical_conductivity !== null && rec.electrical_conductivity !== undefined
                ? `${rec.electrical_conductivity} dS/m`
                : "—";
            const labText = rec.laboratory_name ? rec.laboratory_name : "—";

            return `
                <tr data-record-id="${rec.id}">
                    <td><strong>${escapeHtml(rec.testing_date || "")}</strong></td>
                    <td>${escapeHtml(farmLabel)}</td>
                    <td><span class="soil-type-badge soil-badge-${escapeHtml(rec.soil_type)}">${escapeHtml(soilLabel)}</span></td>
                    <td><strong>${escapeHtml(String(rec.soil_ph))}</strong></td>
                    <td>
                        <span class="soil-npk-pill">N: ${escapeHtml(String(rec.nitrogen_level))}</span>
                        <span class="soil-npk-pill">P: ${escapeHtml(String(rec.phosphorus_level))}</span>
                        <span class="soil-npk-pill">K: ${escapeHtml(String(rec.potassium_level))}</span>
                    </td>
                    <td>${escapeHtml(String(rec.organic_carbon))}%</td>
                    <td>${escapeHtml(ecText)}</td>
                    <td>${escapeHtml(labText)}</td>
                    <td class="soil-actions-cell">
                        <button type="button" class="btn-soil-action btn-soil-view" onclick="window.SoilHealth.openDetailModal(${rec.id})" title="${escapeHtml(t("btn_view", "View"))}">👁️</button>
                        <button type="button" class="btn-soil-action btn-soil-edit" onclick="window.SoilHealth.openEditModal(${rec.id})" title="${escapeHtml(t("btn_edit", "Edit"))}">✏️</button>
                        <button type="button" class="btn-soil-action btn-soil-del" onclick="window.SoilHealth.deleteRecord(${rec.id})" title="${escapeHtml(t("btn_delete", "Delete"))}">🗑️</button>
                    </td>
                </tr>
            `;
        }).join("");
    }

    function openAddModal() {
        const modal = document.getElementById("soilTestModal");
        const titleEl = document.getElementById("soilModalTitle");
        const form = document.getElementById("soilTestForm");
        if (!modal || !form) return;

        form.reset();
        document.getElementById("soilRecordIdInput").value = "";
        document.getElementById("soilTestingDateInput").value = new Date().toISOString().slice(0, 10);
        if (titleEl) titleEl.textContent = t("modal_add_soil_title", "Add Soil Test Record");
        showModalError("");

        populateFarmSelectors();
        populateSoilTypeDropdowns();

        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
    }

    async function openEditModal(recordId) {
        const token = getAuthToken();
        if (!token || !recordId) return;

        try {
            const res = await fetch(`/api/soil-health/records/${recordId}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || !data.record) {
                showSectionAlert((data && data.message) || t("err_soil_load", "Failed to load soil test record."));
                return;
            }
            const r = data.record;
            const modal = document.getElementById("soilTestModal");
            const titleEl = document.getElementById("soilModalTitle");
            if (!modal) return;

            populateFarmSelectors();
            populateSoilTypeDropdowns();

            document.getElementById("soilRecordIdInput").value = String(r.id);
            document.getElementById("soilFarmSelect").value = r.farm_id ? String(r.farm_id) : "";
            document.getElementById("soilTypeSelect").value = r.soil_type || "black";
            document.getElementById("soilTestingDateInput").value = r.testing_date || "";
            document.getElementById("soilPhInput").value = r.soil_ph !== null ? String(r.soil_ph) : "";
            document.getElementById("soilNitrogenInput").value = r.nitrogen_level !== null ? String(r.nitrogen_level) : "";
            document.getElementById("soilPhosphorusInput").value = r.phosphorus_level !== null ? String(r.phosphorus_level) : "";
            document.getElementById("soilPotassiumInput").value = r.potassium_level !== null ? String(r.potassium_level) : "";
            document.getElementById("soilOrganicCarbonInput").value = r.organic_carbon !== null ? String(r.organic_carbon) : "";
            document.getElementById("soilEcInput").value = r.electrical_conductivity !== null && r.electrical_conductivity !== undefined ? String(r.electrical_conductivity) : "";
            document.getElementById("soilLabNameInput").value = r.laboratory_name || "";
            document.getElementById("soilNotesInput").value = r.notes || "";

            if (titleEl) titleEl.textContent = t("modal_edit_soil_title", "Edit Soil Test Record");
            showModalError("");

            modal.classList.add("open");
            modal.setAttribute("aria-hidden", "false");
        } catch (err) {
            console.error("Could not load soil test record:", err);
        }
    }

    function closeSoilModal() {
        const modal = document.getElementById("soilTestModal");
        if (!modal) return;
        modal.classList.remove("open");
        modal.setAttribute("aria-hidden", "true");
        showModalError("");
    }

    async function openDetailModal(recordId) {
        const token = getAuthToken();
        if (!token || !recordId) return;

        try {
            const res = await fetch(`/api/soil-health/records/${recordId}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || !data.record) {
                showSectionAlert((data && data.message) || t("err_soil_load", "Failed to load soil test record."));
                return;
            }
            const r = data.record;
            const modal = document.getElementById("soilTestDetailModal");
            const body = document.getElementById("soilDetailBody");
            if (!modal || !body) return;

            const farmLabel = r.farm_name
                ? `${r.farm_name}${r.farm_location ? ` (${r.farm_location})` : ""}`
                : t("opt_soil_no_farm", "General / No specific farm");
            const soilLabel = getLocalizedSoilName(r.soil_type, r.soil_display_name);

            body.innerHTML = `
                <div class="soil-detail-grid">
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_date", "Testing Date"))}</small><strong>${escapeHtml(r.testing_date || "—")}</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_farm", "Farm"))}</small><strong>${escapeHtml(farmLabel)}</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_type", "Soil Type"))}</small><strong>${escapeHtml(soilLabel)}</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_ph", "Soil pH"))}</small><strong>${escapeHtml(String(r.soil_ph))}</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("lbl_soil_n_req", "Nitrogen (kg/ha)").replace(/\s*\*$/, ""))}</small><strong>${escapeHtml(String(r.nitrogen_level))} kg/ha</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("lbl_soil_p_req", "Phosphorus (kg/ha)").replace(/\s*\*$/, ""))}</small><strong>${escapeHtml(String(r.phosphorus_level))} kg/ha</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("lbl_soil_k_req", "Potassium (kg/ha)").replace(/\s*\*$/, ""))}</small><strong>${escapeHtml(String(r.potassium_level))} kg/ha</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("lbl_soil_oc_req", "Organic Carbon (%)").replace(/\s*\*$/, ""))}</small><strong>${escapeHtml(String(r.organic_carbon))}%</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_ec", "EC (dS/m)"))}</small><strong>${r.electrical_conductivity !== null && r.electrical_conductivity !== undefined ? escapeHtml(String(r.electrical_conductivity)) + " dS/m" : "—"}</strong></div>
                    <div class="soil-detail-item"><small>${escapeHtml(t("th_soil_lab", "Laboratory"))}</small><strong>${escapeHtml(r.laboratory_name || "—")}</strong></div>
                </div>
                <div class="soil-detail-notes">
                    <small>${escapeHtml(t("lbl_soil_notes_opt", "Notes (Optional)"))}</small>
                    <p>${escapeHtml(r.notes || "—")}</p>
                </div>
            `;

            modal.classList.add("open");
            modal.setAttribute("aria-hidden", "false");
        } catch (err) {
            console.error("Failed to open soil record detail:", err);
        }
    }

    function closeDetailModal() {
        const modal = document.getElementById("soilTestDetailModal");
        if (!modal) return;
        modal.classList.remove("open");
        modal.setAttribute("aria-hidden", "true");
    }

    async function handleFormSubmit(event) {
        event.preventDefault();
        if (isSaving) return;

        const token = getAuthToken();
        if (!token) return;

        const recordId = document.getElementById("soilRecordIdInput").value.trim();
        const farmVal = document.getElementById("soilFarmSelect").value.trim();
        const ecRaw = document.getElementById("soilEcInput").value.trim();

        const payload = {
            farm_id: farmVal ? Number(farmVal) : null,
            soil_type: document.getElementById("soilTypeSelect").value,
            testing_date: document.getElementById("soilTestingDateInput").value,
            soil_ph: document.getElementById("soilPhInput").value,
            nitrogen_level: document.getElementById("soilNitrogenInput").value,
            phosphorus_level: document.getElementById("soilPhosphorusInput").value,
            potassium_level: document.getElementById("soilPotassiumInput").value,
            organic_carbon: document.getElementById("soilOrganicCarbonInput").value,
            electrical_conductivity: ecRaw !== "" ? ecRaw : null,
            laboratory_name: document.getElementById("soilLabNameInput").value.trim() || null,
            notes: document.getElementById("soilNotesInput").value.trim() || null
        };

        const saveBtn = document.getElementById("btnSaveSoilModal");
        isSaving = true;
        if (saveBtn) saveBtn.disabled = true;
        showModalError("");

        try {
            const url = recordId ? `/api/soil-health/records/${recordId}` : "/api/soil-health/records";
            const method = recordId ? "PUT" : "POST";

            const res = await fetch(url, {
                method,
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify(payload)
            });
            const data = await parseJsonSafe(res);

            if (!res.ok || data.status !== "success") {
                showModalError((data && data.message) || t("err_soil_save", "Unable to save soil test record."));
                return;
            }

            closeSoilModal();
            showSectionAlert(
                recordId
                    ? t("soil_updated_msg", "Soil test record updated successfully.")
                    : t("soil_saved_msg", "Soil test record saved successfully."),
                "success"
            );
            await reload();
        } catch (err) {
            console.error("Failed to save soil test record:", err);
            showModalError(t("err_soil_save", "Unable to save soil test record."));
        } finally {
            isSaving = false;
            if (saveBtn) saveBtn.disabled = false;
        }
    }

    async function deleteRecord(recordId) {
        const token = getAuthToken();
        if (!token || !recordId) return;

        const confirmTxt = t("soil_delete_confirm", "Delete this soil test record? This action cannot be undone.");
        if (!window.confirm(confirmTxt)) return;

        try {
            const res = await fetch(`/api/soil-health/records/${recordId}`, {
                method: "DELETE",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || data.status !== "success") {
                showSectionAlert((data && data.message) || t("err_soil_delete", "Could not delete soil test record."));
                return;
            }
            showSectionAlert(t("soil_deleted_msg", "Soil test record deleted."), "success");
            await reload();
        } catch (err) {
            console.error("Failed to delete soil record:", err);
            showSectionAlert(t("err_soil_delete", "Could not delete soil test record."));
        }
    }

    async function reload() {
        await Promise.all([loadSummary(), loadRecords()]);
    }

    function bindEvents() {
        const addBtn = document.getElementById("btnAddSoilTestRecord");
        if (addBtn) addBtn.addEventListener("click", openAddModal);

        const refreshBtn = document.getElementById("btnRefreshSoilHealth");
        if (refreshBtn) refreshBtn.addEventListener("click", reload);

        const farmFilter = document.getElementById("soilFilterFarm");
        if (farmFilter) farmFilter.addEventListener("change", reload);

        const typeFilter = document.getElementById("soilFilterType");
        if (typeFilter) typeFilter.addEventListener("change", loadRecords);

        const form = document.getElementById("soilTestForm");
        if (form) form.addEventListener("submit", handleFormSubmit);

        const cancelBtn = document.getElementById("btnCancelSoilModal");
        const closeModalBtn = document.getElementById("btnCloseSoilModal");
        const modalBackdrop = document.getElementById("soilTestModal");
        if (cancelBtn) cancelBtn.addEventListener("click", closeSoilModal);
        if (closeModalBtn) closeModalBtn.addEventListener("click", closeSoilModal);
        if (modalBackdrop) {
            modalBackdrop.addEventListener("click", (e) => {
                if (e.target === modalBackdrop) closeSoilModal();
            });
        }

        const closeDet = document.getElementById("btnCloseSoilDetail");
        const dismissDet = document.getElementById("btnDismissSoilDetail");
        const detBackdrop = document.getElementById("soilTestDetailModal");
        if (closeDet) closeDet.addEventListener("click", closeDetailModal);
        if (dismissDet) dismissDet.addEventListener("click", closeDetailModal);
        if (detBackdrop) {
            detBackdrop.addEventListener("click", (e) => {
                if (e.target === detBackdrop) closeDetailModal();
            });
        }

        window.addEventListener("farmsUpdated", async () => {
            await loadFarmsForSoil();
            await reload();
        });

        window.addEventListener("languageChanged", () => {
            populateFarmSelectors();
            populateSoilTypeDropdowns();
            loadSummary();
            renderRecordsTable();
        });
    }

    async function init() {
        const section = document.getElementById("soilHealthSection");
        if (!section) return;
        populateSoilTypeDropdowns();
        bindEvents();
        await loadFarmsForSoil();
        await reload();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }

    window.SoilHealth = {
        reload,
        openAddModal,
        openEditModal,
        openDetailModal,
        deleteRecord
    };
})();
