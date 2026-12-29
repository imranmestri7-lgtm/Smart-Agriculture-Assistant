/**
 * AgriSmart - Feature Upgrade 11, Phase 1: Soil Health Foundation Controller
 * Allows farmers to record, view, edit, filter, and delete soil laboratory test records
 * strictly scoped to the authenticated farmer without fabricating soil values.
 */

(function () {
    "use strict";

    let soilRecords = [];
    let contextFarms = [];
    let soilStatusContext = null;
    let currentAnalysis = null;
    let currentRecommendation = null;
    let soilAlertsPayload = null;
    let soilDashboardPayload = null;
    let soilAlertStatusFilter = "active";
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
                        <button type="button" class="btn-soil-action btn-soil-analyze" onclick="window.SoilHealth.analyzeRecord(${rec.id})" title="${escapeHtml(t("btn_analyze_record", "Analyze Soil & Crop Nutrients"))}">🔬</button>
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

    function getLocalizedParamStatus(status) {
        if (status === "Low") return { cls: "low", label: t("soil_status_low", "Low") };
        if (status === "High") return { cls: "high", label: t("soil_status_high", "High") };
        if (status === "Normal") return { cls: "normal", label: t("soil_status_normal", "Normal") };
        return { cls: "untested", label: t("soil_status_not_tested", "Not tested") };
    }

    function getLocalizedOverallStatus(overall) {
        if (overall === "Needs Attention") return { cls: "soil-overall-attention", label: t("soil_overall_attention", "Needs Attention") };
        if (overall === "Moderate Balance") return { cls: "soil-overall-moderate", label: t("soil_overall_moderate", "Moderate Balance") };
        return { cls: "soil-overall-balanced", label: t("soil_overall_balanced", "Balanced") };
    }

    function populateAnalysisSelectors() {
        const recSel = document.getElementById("analysisRecordSelect");
        const cropSel = document.getElementById("analysisCropSelect");

        if (recSel) {
            const prevRec = recSel.value;
            let html = "";
            soilRecords.forEach((r) => {
                const farmPart = r.farm_name ? ` — ${r.farm_name}` : "";
                const soilPart = getLocalizedSoilName(r.soil_type, r.soil_display_name);
                html += `<option value="${r.id}">${escapeHtml(`${r.testing_date}${farmPart} (${soilPart})`)}</option>`;
            });
            recSel.innerHTML = html;
            if (prevRec && [...recSel.options].some((o) => o.value === prevRec)) {
                recSel.value = prevRec;
            }
        }

        if (cropSel) {
            const prevCrop = cropSel.value;
            const seen = new Set();
            const options = [];

            const ctx = soilStatusContext || {};
            (ctx.farmer_crops || []).forEach((c) => {
                if (c.crop_name && !seen.has(c.crop_name.toLowerCase())) {
                    seen.add(c.crop_name.toLowerCase());
                    options.push({
                        value: c.crop_name,
                        label: `${c.crop_name}${c.farm_name ? ` (${c.farm_name})` : ""}`
                    });
                }
            });
            (ctx.farmer_crop_plans || []).forEach((p) => {
                if (p.crop_name && !seen.has(p.crop_name.toLowerCase())) {
                    seen.add(p.crop_name.toLowerCase());
                    options.push({
                        value: p.crop_name,
                        label: `${p.crop_name} [${p.season || "Plan"}]`
                    });
                }
            });
            const fallbackCrops = ctx.supported_crops || [
                "Wheat", "Rice", "Soybean", "Cotton", "Sugarcane",
                "Maize", "Tomato", "Potato", "Onion", "Chickpea",
                "Groundnut", "Chili", "Banana", "Sorghum"
            ];
            fallbackCrops.forEach((name) => {
                if (!seen.has(name.toLowerCase())) {
                    seen.add(name.toLowerCase());
                    options.push({ value: name, label: name });
                }
            });

            cropSel.innerHTML = options.map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`).join("");
            if (prevCrop && [...cropSel.options].some((o) => o.value === prevCrop)) {
                cropSel.value = prevCrop;
            }
        }
    }

    function renderAnalysisOverview(analysis) {
        const emptyEl = document.getElementById("soilAnalysisEmptyState");
        const contentEl = document.getElementById("soilAnalysisContent");
        const overallBadge = document.getElementById("soilOverallStatusBadge");
        const ctxNoteEl = document.getElementById("soilContextNoteBanner");
        const gridEl = document.getElementById("soilNutrientCardsGrid");
        const refFooter = document.getElementById("soilReferencesFooter");

        if (!soilRecords.length || !analysis) {
            if (emptyEl) emptyEl.style.display = "flex";
            if (contentEl) contentEl.style.display = "none";
            if (overallBadge) overallBadge.style.display = "none";
            return;
        }

        if (emptyEl) emptyEl.style.display = "none";
        if (contentEl) contentEl.style.display = "block";

        const ov = getLocalizedOverallStatus(analysis.overall_status);
        if (overallBadge) {
            overallBadge.className = `soil-overall-badge ${ov.cls}`;
            overallBadge.textContent = ov.label;
            overallBadge.style.display = "inline-flex";
        }

        if (ctxNoteEl && analysis.soil_context_note) {
            ctxNoteEl.textContent = `🌍 ${analysis.soil_context_note}`;
            ctxNoteEl.style.display = "block";
        }

        if (gridEl) {
            const labelKeys = {
                soil_ph: t("th_soil_ph", "Soil pH"),
                nitrogen_level: t("lbl_soil_n_card", "Nitrogen (N)"),
                phosphorus_level: t("lbl_soil_p_card", "Phosphorus (P)"),
                potassium_level: t("lbl_soil_k_card", "Potassium (K)"),
                organic_carbon: t("lbl_soil_oc_card", "Organic Carbon"),
                electrical_conductivity: t("lbl_soil_ec_card", "Electrical Conductivity (EC)")
            };

            gridEl.innerHTML = (analysis.parameters || []).map((p) => {
                const st = getLocalizedParamStatus(p.status);
                const valText = p.value !== null && p.value !== undefined
                    ? `${p.value}${p.unit ? ` ${p.unit}` : ""}`
                    : t("soil_status_not_tested", "Not tested");
                return `
                    <div class="soil-nutrient-card card-${st.cls}" data-param-key="${escapeHtml(p.key)}">
                        <div class="snc-top">
                            <span class="snc-label">${escapeHtml(labelKeys[p.key] || p.label)}</span>
                            <span class="snc-status-pill snc-status-${st.cls}">${escapeHtml(st.label)}</span>
                        </div>
                        <div class="snc-value">${escapeHtml(valText)}</div>
                        <div class="snc-ref">${escapeHtml(t("lbl_soil_ref_range", "Ref"))}: ${escapeHtml(p.reference_range || "—")}</div>
                        <p class="snc-note">${escapeHtml(p.interpretation || "")}</p>
                    </div>
                `;
            }).join("");
        }

        if (refFooter && Array.isArray(analysis.references)) {
            refFooter.innerHTML = `<strong>📚 ${escapeHtml(t("lbl_soil_references", "Reference Basis"))}:</strong> `
                + analysis.references.map((r) => `${escapeHtml(r.source)} (${escapeHtml(r.scope)})`).join(" · ");
        }
    }

    function renderRecommendationsPanel(recPayload) {
        const container = document.getElementById("soilRecommendationsContainer");
        if (!container) return;

        if (!recPayload || !Array.isArray(recPayload.recommendations)) {
            container.style.display = "none";
            return;
        }

        const plan = recPayload.crop_plan;
        const planChip = plan
            ? `<span class="soil-plan-tag">📅 ${escapeHtml(`${plan.season} ${plan.planning_year} Plan (${plan.status})`)}</span>`
            : "";
        const stageChip = recPayload.growth_stage
            ? `<span class="soil-plan-tag">🌱 ${escapeHtml(recPayload.growth_stage)}</span>`
            : "";

        const cardsHtml = recPayload.recommendations.map((item) => {
            const st = getLocalizedParamStatus(item.status);
            const prioCls = `rec-priority-${(item.priority || "info").toLowerCase()}`;
            const practicesHtml = (item.practices || []).map((pr) => `<li>${escapeHtml(pr)}</li>`).join("");

            return `
                <div class="soil-rec-card ${prioCls}">
                    <div class="src-head">
                        <strong>${escapeHtml(item.nutrient_name)}</strong>
                        <span class="snc-status-pill snc-status-${st.cls}">${escapeHtml(st.label)}</span>
                    </div>
                    <div class="src-indicator">📊 ${escapeHtml(item.indicator || "")}</div>
                    <p class="src-why"><strong>${escapeHtml(t("lbl_soil_why_important", "Why it matters"))}:</strong> ${escapeHtml(item.why_important || "")}</p>
                    <ul class="src-practices">${practicesHtml}</ul>
                    <div class="src-retest">🗓️ ${escapeHtml(t("lbl_soil_retest", "Retesting"))}: ${escapeHtml(item.retest_guidance || "")}</div>
                </div>
            `;
        }).join("");

        container.innerHTML = `
            <div class="soil-recs-header">
                <h4>🌾 ${escapeHtml(t("soil_recs_for_prefix", "Nutrient & Soil Guidance for"))} ${escapeHtml(recPayload.crop_name)}</h4>
                <div style="display:flex; gap:6px; flex-wrap:wrap;">${stageChip}${planChip}</div>
            </div>
            <div class="soil-rec-cards">${cardsHtml}</div>
            <div class="soil-disclaimer-box">ℹ️ ${escapeHtml(recPayload.disclaimer || "")}</div>
        `;
        container.style.display = "block";
    }

    function renderRecommendationHistory(historyList) {
        const box = document.getElementById("soilRecHistoryContainer");
        if (!box) return;
        if (!Array.isArray(historyList) || !historyList.length) {
            box.style.display = "none";
            return;
        }
        const itemsHtml = historyList.slice(0, 5).map((h) => {
            const ov = getLocalizedOverallStatus(h.overall_status);
            const datePart = h.created_at ? String(h.created_at).slice(0, 10) : (h.testing_date || "");
            return `
                <div class="soil-rec-hist-item">
                    <span><strong>${escapeHtml(h.crop_name)}</strong>${h.growth_stage ? ` (${escapeHtml(h.growth_stage)})` : ""}${h.farm_name ? ` · ${escapeHtml(h.farm_name)}` : ""}</span>
                    <span>
                        <span class="soil-overall-badge ${ov.cls}" style="padding:2px 8px; font-size:0.74rem;">${escapeHtml(ov.label)}</span>
                        <small style="color:#64748b; margin-left:6px;">${escapeHtml(datePart)}</small>
                    </span>
                </div>
            `;
        }).join("");
        box.innerHTML = `<h5>📜 ${escapeHtml(t("soil_rec_history_title", "Recent Crop Nutrient Assessments"))}</h5>${itemsHtml}`;
        box.style.display = "block";
    }

    async function loadSoilStatusAndAnalysis() {
        const token = getAuthToken();
        if (!token) return;

        const farmFilter = document.getElementById("soilFilterFarm")?.value || "all";
        const qs = farmFilter && farmFilter !== "all" ? `?farm_id=${encodeURIComponent(farmFilter)}` : "";

        try {
            const [statusRes, histRes] = await Promise.all([
                fetch(`/api/soil-health/status${qs}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                }),
                fetch("/api/soil-health/recommendations/history", {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                })
            ]);

            const statusData = await parseJsonSafe(statusRes);
            if (statusRes.ok && statusData.status === "success") {
                soilStatusContext = statusData;
                populateAnalysisSelectors();
                currentAnalysis = statusData.latest_analysis || null;
                renderAnalysisOverview(currentAnalysis);

                if (statusData.has_records && document.getElementById("analysisCropSelect")?.value) {
                    await runCropRecommendations(false);
                } else {
                    const recContainer = document.getElementById("soilRecommendationsContainer");
                    if (recContainer) recContainer.style.display = "none";
                }
            }

            const histData = await parseJsonSafe(histRes);
            if (histRes.ok && histData.status === "success") {
                renderRecommendationHistory(histData.history || []);
            }
        } catch (err) {
            console.warn("Could not load soil status & analysis:", err);
        }
    }

    async function loadAnalysisForRecord(recordId, cropNameOverride = null) {
        const token = getAuthToken();
        if (!token || !recordId) return;

        const cropVal = cropNameOverride || document.getElementById("analysisCropSelect")?.value || "";
        const qs = cropVal ? `?crop_name=${encodeURIComponent(cropVal)}` : "";

        try {
            const res = await fetch(`/api/soil-health/records/${recordId}/analysis${qs}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data.status === "success" && data.analysis) {
                currentAnalysis = data.analysis;
                renderAnalysisOverview(currentAnalysis);
            }
        } catch (err) {
            console.warn("Could not load record analysis:", err);
        }
    }

    async function runCropRecommendations(saveHistory = true) {
        const token = getAuthToken();
        const recSel = document.getElementById("analysisRecordSelect");
        const cropSel = document.getElementById("analysisCropSelect");
        const stageSel = document.getElementById("analysisStageSelect");
        const btn = document.getElementById("btnAnalyzeSoilCrop");

        const recordId = recSel ? Number(recSel.value) : null;
        const cropName = cropSel ? cropSel.value : "";
        const growthStage = stageSel ? stageSel.value : "";

        if (!token || !recordId || !cropName) return;

        if (btn && saveHistory) btn.disabled = true;
        try {
            const res = await fetch("/api/soil-health/recommendations", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify({
                    record_id: recordId,
                    crop_name: cropName,
                    growth_stage: growthStage || null,
                    save_history: saveHistory
                })
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || data.status !== "success") {
                showSectionAlert((data && data.message) || t("err_soil_load", "Unable to analyze soil test record."));
                return;
            }
            currentRecommendation = data.recommendation;
            currentAnalysis = data.recommendation.analysis;
            renderAnalysisOverview(currentAnalysis);
            renderRecommendationsPanel(currentRecommendation);

            if (saveHistory) {
                const hRes = await fetch("/api/soil-health/recommendations/history", {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                });
                const hData = await parseJsonSafe(hRes);
                if (hRes.ok && hData.status === "success") {
                    renderRecommendationHistory(hData.history || []);
                }
            }
        } catch (err) {
            console.error("Failed to generate soil nutrient recommendations:", err);
        } finally {
            if (btn && saveHistory) btn.disabled = false;
        }
    }

    async function analyzeRecord(recordId) {
        const recSel = document.getElementById("analysisRecordSelect");
        if (recSel && [...recSel.options].some((o) => Number(o.value) === Number(recordId))) {
            recSel.value = String(recordId);
        }
        await runCropRecommendations(false);
        const panel = document.getElementById("soilAnalysisPanel");
        if (panel) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    function getLocalizedSeverity(sev) {
        if (sev === "High") return { cls: "high", label: t("soil_sev_high", "High") };
        if (sev === "Low") return { cls: "low", label: t("soil_sev_low", "Low") };
        return { cls: "medium", label: t("soil_sev_medium", "Medium") };
    }

    function renderDashboardSoilSummaryCard(data) {
        const body = document.getElementById("dashSoilSummaryBody");
        if (!body) return;

        if (!data || !data.has_records) {
            body.innerHTML = `
                <div class="dss-empty">
                    <span>🧪</span>
                    <div>
                        <strong>${escapeHtml(t("dash_soil_empty_title", "No Soil Test Records Recorded Yet"))}</strong>
                        <p>${escapeHtml(t("dash_soil_empty_desc", "Record your laboratory soil test report in Soil Health below to monitor nutrient issues, alerts, and retesting dates."))}</p>
                    </div>
                </div>
            `;
            return;
        }

        const ov = data.overall_soil_status
            ? getLocalizedOverallStatus(data.overall_soil_status)
            : { cls: "soil-overall-moderate", label: t("soil_status_not_tested", "Not tested") };

        const attn = Array.isArray(data.attention_nutrients) ? data.attention_nutrients : [];
        const attnHtml = attn.length > 0
            ? attn.map((n) => {
                const st = getLocalizedParamStatus(n.status);
                return `<span class="dss-attn-pill pill-${st.cls}">${escapeHtml(n.label)}: ${escapeHtml(String(n.value))}${n.unit ? ` ${escapeHtml(n.unit)}` : ""} (${escapeHtml(st.label)})</span>`;
            }).join("")
            : `<span class="dss-attn-pill pill-normal">✅ ${escapeHtml(t("dash_soil_no_issues", "No nutrient issues on latest test"))}</span>`;

        const alerts = Array.isArray(data.active_alerts) ? data.active_alerts : [];
        const retests = Array.isArray(data.retest_reminders) ? data.retest_reminders : [];

        const previewHtml = alerts.length > 0
            ? `<div class="dss-alert-preview"><span>⚠️</span> <strong>${escapeHtml(alerts[0].title)}</strong>${alerts.length > 1 ? ` <small>(+${alerts.length - 1} ${escapeHtml(t("lbl_more", "more"))})</small>` : ""}</div>`
            : (retests.length > 0
                ? `<div class="dss-alert-preview"><span>🗓️</span> <strong>${escapeHtml(retests[0].title)}</strong></div>`
                : "");

        body.innerHTML = `
            <div class="dss-metrics-row">
                <div class="dss-metric-box">
                    <small>${escapeHtml(t("dash_soil_latest_date", "Latest Soil Test"))}</small>
                    <strong>📅 ${escapeHtml(data.latest_testing_date || "—")}</strong>
                    ${data.latest_farm_name ? `<small class="dss-sub">${escapeHtml(data.latest_farm_name)}</small>` : ""}
                </div>
                <div class="dss-metric-box">
                    <small>${escapeHtml(t("dash_soil_overall_status", "Overall Soil Status"))}</small>
                    <span class="soil-overall-badge ${ov.cls}">${escapeHtml(ov.label)}</span>
                </div>
                <div class="dss-metric-box">
                    <small>${escapeHtml(t("dash_soil_active_alerts", "Active Soil Alerts"))}</small>
                    <strong class="dss-num-alert" id="dashSoilAlertsCount">${Number(data.active_alerts_count || 0)}</strong>
                    <small class="dss-sub">${Number(data.unread_alerts_count || 0)} ${escapeHtml(t("dwa_cnt_unread", "Unread"))}</small>
                </div>
                <div class="dss-metric-box">
                    <small>${escapeHtml(t("dash_soil_retest_reminders", "Retesting Reminders"))}</small>
                    <strong id="dashSoilRemindersCount">${Number(data.upcoming_retest_reminders_count || 0)}</strong>
                    <small class="dss-sub">${escapeHtml(t("dash_soil_interval_prefix", "Interval"))}: ${Number(data.retest_interval_days || 180)}d</small>
                </div>
            </div>
            <div class="dss-attention-row">
                <span class="dss-attn-lbl">${escapeHtml(t("dash_soil_attention_lbl", "Nutrients Requiring Attention"))}:</span>
                <div class="dss-attn-pills">${attnHtml}</div>
            </div>
            ${previewHtml}
        `;
    }

    function renderSoilAlertsPanel(payload) {
        const countsBar = document.getElementById("soilAlertsCountsBar");
        const listEl = document.getElementById("soilAlertsList");
        const retestBlock = document.getElementById("soilRetestRemindersBlock");
        const retestListEl = document.getElementById("soilRetestRemindersList");
        if (!listEl) return;

        const counts = (payload && payload.counts) || {};
        if (countsBar) {
            countsBar.innerHTML = `
                <span class="dwa-count-pill count-active">${escapeHtml(t("dwa_cnt_active", "Active"))}: <strong id="soilAlertsActiveCnt">${Number(counts.active_alerts || 0)}</strong></span>
                <span class="dwa-count-pill count-unread">${escapeHtml(t("dwa_cnt_unread", "Unread"))}: <strong id="soilAlertsUnreadCnt">${Number(counts.unread_alerts || 0)}</strong></span>
                <span class="dwa-count-pill count-resolved">${escapeHtml(t("dwa_cnt_resolved", "Resolved"))}: <strong id="soilAlertsResolvedCnt">${Number(counts.resolved_alerts || 0)}</strong></span>
            `;
        }

        const alerts = Array.isArray(payload && payload.alerts) ? payload.alerts : [];
        if (!alerts.length) {
            const emptyMsg = soilAlertStatusFilter === "resolved"
                ? t("soil_no_resolved_alerts", "No resolved soil alerts recorded yet.")
                : t("soil_no_active_alerts", "No active soil health alerts. Alerts appear when recorded parameters fall outside normal thresholds.");
            listEl.innerHTML = `
                <div class="dwa-empty-state">
                    <span>✅</span>
                    <span>${escapeHtml(emptyMsg)}</span>
                </div>
            `;
        } else {
            listEl.innerHTML = alerts.map((a) => {
                const sev = getLocalizedSeverity(a.severity);
                const isRes = a.status === "resolved" || a.status === "completed";
                const statusBadge = isRes
                    ? `<span class="dwa-status-pill status-resolved">✅ ${escapeHtml(t("dwa_status_resolved", "Resolved"))}</span>`
                    : `<span class="dwa-status-pill status-active">⚡ ${escapeHtml(t("dwa_status_active", "Active"))}</span>`;
                const readBtn = !isRes
                    ? `<button type="button" class="btn-dwa-toggle" onclick="window.SoilHealth.toggleAlertRead(${a.id}, ${!a.is_read})">${a.is_read ? escapeHtml(t("mark_as_unread", "Mark Unread")) : `✓ ${escapeHtml(t("mark_as_read", "Mark Read"))}`}</button>`
                    : "";
                const resolveBtn = !isRes
                    ? `<button type="button" class="btn-soil-resolve" onclick="window.SoilHealth.resolveAlert(${a.id})">✅ ${escapeHtml(t("btn_resolve_alert", "Resolve"))}</button>`
                    : "";

                return `
                    <div class="soil-alert-card sev-${sev.cls} ${a.is_read ? "is-read" : "is-unread"} ${isRes ? "is-resolved" : ""}" data-soil-alert-id="${a.id}">
                        <div class="sac-top">
                            <div class="sac-title-row">
                                ${!a.is_read && !isRes ? `<span class="dwa-unread-dot"></span>` : ""}
                                <strong>🧪 ${escapeHtml(a.title)}</strong>
                                ${a.farm_name ? `<span class="cwr-stage-chip">🏡 ${escapeHtml(a.farm_name)}</span>` : ""}
                            </div>
                            <div class="sac-badges">
                                ${statusBadge}
                                <span class="soil-sev-badge sev-${sev.cls}">${escapeHtml(sev.label)}</span>
                            </div>
                        </div>
                        <div class="sac-meta">
                            <span>📌 ${escapeHtml(t("lbl_affected_param", "Parameter"))}: <strong>${escapeHtml(a.parameter)}</strong></span>
                            ${a.testing_date ? `<span>📅 ${escapeHtml(t("th_soil_date", "Testing Date"))}: ${escapeHtml(a.testing_date)}</span>` : ""}
                            ${a.created_at ? `<span>🕒 ${escapeHtml(a.created_at.slice(0, 10))}</span>` : ""}
                        </div>
                        <p class="sac-desc">${escapeHtml(a.description || "")}</p>
                        <div class="sac-action-box">💡 <strong>${escapeHtml(t("lbl_recommended_action", "Recommended Action"))}:</strong> ${escapeHtml(a.recommended_action || "")}</div>
                        <div class="sac-footer">
                            <button type="button" class="dwa-link-btn" onclick="window.SoilHealth.analyzeRecord(${a.record_id})">🔬 ${escapeHtml(t("btn_view_soil_analysis", "View Analysis →"))}</button>
                            <div style="display:flex; gap:6px; flex-wrap:wrap;">${readBtn}${resolveBtn}</div>
                        </div>
                    </div>
                `;
            }).join("");
        }

        const reminders = Array.isArray(payload && payload.reminders) ? payload.reminders : [];
        if (retestBlock && retestListEl) {
            if (!reminders.length) {
                retestBlock.style.display = "none";
            } else {
                retestBlock.style.display = "block";
                retestListEl.innerHTML = reminders.map((rem) => {
                    const sev = getLocalizedSeverity(rem.severity);
                    const done = rem.status === "completed" || rem.status === "resolved";
                    const post = rem.status === "postponed";
                    const stPill = done
                        ? `<span class="dwa-status-pill status-resolved">✅ ${escapeHtml(t("soil_rem_completed", "Completed"))}</span>`
                        : (post
                            ? `<span class="dwa-status-pill">⏳ ${escapeHtml(t("soil_rem_postponed", "Postponed"))} (${escapeHtml(rem.postponed_until || "")})</span>`
                            : `<span class="dwa-status-pill status-active">🗓️ ${escapeHtml(t("soil_rem_due", "Due"))}: ${escapeHtml(rem.due_date || "")}</span>`);

                    const actionsHtml = !done
                        ? `
                            <button type="button" class="btn-soil-resolve" onclick="window.SoilHealth.completeReminder(${rem.id})">✅ ${escapeHtml(t("btn_complete_reminder", "Mark Completed"))}</button>
                            <button type="button" class="btn-dwa-toggle" onclick="window.SoilHealth.postponeReminder(${rem.id}, 14)">⏳ ${escapeHtml(t("btn_postpone_14d", "Postpone 14d"))}</button>
                        `
                        : "";

                    return `
                        <div class="soil-retest-card" data-retest-id="${rem.id}">
                            <div class="sac-top">
                                <strong>${escapeHtml(rem.title)}</strong>
                                <div class="sac-badges">
                                    ${stPill}
                                    <span class="soil-sev-badge sev-${sev.cls}">${escapeHtml(sev.label)}</span>
                                </div>
                            </div>
                            <p class="sac-desc">${escapeHtml(rem.retest_reason || rem.description || "")}</p>
                            <div class="sac-footer">
                                <span style="font-size:0.8rem; color:#475569;">${escapeHtml(rem.recommended_action || "")}</span>
                                <div style="display:flex; gap:6px; flex-wrap:wrap;">${actionsHtml}</div>
                            </div>
                        </div>
                    `;
                }).join("");
            }
        }
    }

    async function loadAlertsAndDashboardSummary() {
        const token = getAuthToken();
        if (!token) return;

        try {
            const [dashRes, alertsRes] = await Promise.all([
                fetch("/api/soil-health/dashboard-summary", {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                }),
                fetch(`/api/soil-health/alerts?status=${encodeURIComponent(soilAlertStatusFilter)}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                })
            ]);

            const dashData = await parseJsonSafe(dashRes);
            if (dashRes.ok && dashData.status === "success") {
                soilDashboardPayload = dashData;
                renderDashboardSoilSummaryCard(dashData);
            }

            const alertsData = await parseJsonSafe(alertsRes);
            if (alertsRes.ok && alertsData.status === "success") {
                soilAlertsPayload = alertsData;
                renderSoilAlertsPanel(alertsData);
            }
        } catch (err) {
            console.warn("Could not load soil alerts & dashboard summary:", err);
        }
    }

    async function syncAlertsNow() {
        const token = getAuthToken();
        if (!token) return;
        try {
            const res = await fetch("/api/soil-health/alerts/sync", {
                method: "POST",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data.status === "success") {
                await loadAlertsAndDashboardSummary();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to sync soil alerts:", err);
        }
    }

    async function toggleAlertRead(alertId, markRead) {
        const token = getAuthToken();
        if (!token || !alertId) return;
        try {
            const res = await fetch(`/api/soil-health/alerts/${alertId}/read`, {
                method: "PATCH",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify({ is_read: !!markRead })
            });
            if (res.ok) {
                await loadAlertsAndDashboardSummary();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to toggle soil alert read state:", err);
        }
    }

    async function resolveAlert(alertId) {
        const token = getAuthToken();
        if (!token || !alertId) return;
        try {
            const res = await fetch(`/api/soil-health/alerts/${alertId}/resolve`, {
                method: "PATCH",
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                await loadAlertsAndDashboardSummary();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to resolve soil alert:", err);
        }
    }

    async function completeReminder(reminderId) {
        const token = getAuthToken();
        if (!token || !reminderId) return;
        try {
            const res = await fetch(`/api/soil-health/reminders/${reminderId}/complete`, {
                method: "PATCH",
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                await loadAlertsAndDashboardSummary();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to complete retest reminder:", err);
        }
    }

    async function postponeReminder(reminderId, days = 14) {
        const token = getAuthToken();
        if (!token || !reminderId) return;
        try {
            const res = await fetch(`/api/soil-health/reminders/${reminderId}/postpone`, {
                method: "PATCH",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify({ days })
            });
            if (res.ok) {
                await loadAlertsAndDashboardSummary();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to postpone retest reminder:", err);
        }
    }

    async function reload() {
        await Promise.all([loadSummary(), loadRecords()]);
        await Promise.all([loadSoilStatusAndAnalysis(), loadAlertsAndDashboardSummary()]);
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

        const recSelect = document.getElementById("analysisRecordSelect");
        if (recSelect) {
            recSelect.addEventListener("change", () => runCropRecommendations(false));
        }

        const cropSelect = document.getElementById("analysisCropSelect");
        if (cropSelect) {
            cropSelect.addEventListener("change", () => runCropRecommendations(false));
        }

        const stageSelect = document.getElementById("analysisStageSelect");
        if (stageSelect) {
            stageSelect.addEventListener("change", () => runCropRecommendations(false));
        }

        const analyzeBtn = document.getElementById("btnAnalyzeSoilCrop");
        if (analyzeBtn) {
            analyzeBtn.addEventListener("click", () => runCropRecommendations(true));
        }

        document.querySelectorAll("#soilHealthAlertsPanel .cwr-filter-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                document.querySelectorAll("#soilHealthAlertsPanel .cwr-filter-btn").forEach((b) => b.classList.remove("active"));
                btn.classList.add("active");
                soilAlertStatusFilter = btn.getAttribute("data-status") || "active";
                loadAlertsAndDashboardSummary();
            });
        });

        const syncBtn1 = document.getElementById("btnSyncSoilAlertsPanel");
        const syncBtn2 = document.getElementById("btnDashSyncSoilAlerts");
        if (syncBtn1) syncBtn1.addEventListener("click", syncAlertsNow);
        if (syncBtn2) syncBtn2.addEventListener("click", syncAlertsNow);

        const soilPrefsBtn = document.getElementById("btnSoilAlertPrefs");
        if (soilPrefsBtn) {
            soilPrefsBtn.addEventListener("click", () => {
                if (window.agriSmartNotifications && window.agriSmartNotifications.openPreferencesModal) {
                    window.agriSmartNotifications.openPreferencesModal();
                }
            });
        }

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

        window.addEventListener("cropsUpdated", async () => {
            await loadSoilStatusAndAnalysis();
        });

        window.addEventListener("notificationsUpdated", async () => {
            await loadAlertsAndDashboardSummary();
        });

        window.addEventListener("languageChanged", () => {
            populateFarmSelectors();
            populateSoilTypeDropdowns();
            populateAnalysisSelectors();
            loadSummary();
            renderRecordsTable();
            if (currentAnalysis) renderAnalysisOverview(currentAnalysis);
            if (currentRecommendation) renderRecommendationsPanel(currentRecommendation);
            if (soilDashboardPayload) renderDashboardSoilSummaryCard(soilDashboardPayload);
            if (soilAlertsPayload) renderSoilAlertsPanel(soilAlertsPayload);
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
        deleteRecord,
        analyzeRecord,
        loadAnalysisForRecord,
        runCropRecommendations,
        syncAlertsNow,
        toggleAlertRead,
        resolveAlert,
        completeReminder,
        postponeReminder
    };
})();
