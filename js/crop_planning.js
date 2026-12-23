/**
 * AgriSmart - Smart Crop Planning Foundation (Feature Upgrade 9, Prompt 1)
 * Client-Side Controller
 */

(function () {
    "use strict";

    // Module State
    let cropPlans = [];
    let upcomingPlans = [];
    let summaryData = null;
    let contextFarms = [];
    let contextCrops = [];
    let isSubmitting = false;
    let rotationAnalyses = [];
    let allRecommendations = [];
    let recommendationContext = null;
    let selectedRecSeason = "all";
    let selectedRecFarm = "";
    let selectedRecCompatibility = "all";
    let currentDetailCrop = null;

    async function parseJsonSafe(res) {
        if (window.safeParseJsonResponse) {
            return window.safeParseJsonResponse(res);
        }
        const txt = await res.text();
        try {
            return txt ? JSON.parse(txt) : {};
        } catch {
            return { status: "error", non_json: true, http_status: res.status, message: `Server returned HTTP ${res.status} instead of JSON.` };
        }
    }

    // Crop Calendar State (Phase 3 Part 1)
    let calView = "month"; // 'month' | 'week'
    const todayObj = new Date();
    let calYear = todayObj.getFullYear();
    let calMonth = todayObj.getMonth() + 1; // 1-12
    let calRefDate = new Date();
    let calFilterFarm = "all";
    let calFilterSeason = "all";
    let calFilterCrop = "all";
    let calData = null;
    let selectedCalDay = null;

    // Filters
    const filters = {
        season: "all",
        status: "all",
        farm_id: "all",
        year: "all",
        search: ""
    };

    // Season Visual Metaphors & Icons
    const SEASON_CONFIG = {
        "Kharif": { icon: "🌧️", badgeClass: "season-badge-kharif", label: "Kharif (Monsoon)" },
        "Rabi": { icon: "❄️", badgeClass: "season-badge-rabi", label: "Rabi (Winter)" },
        "Zaid": { icon: "☀️", badgeClass: "season-badge-zaid", label: "Zaid (Summer)" },
        "Year-round": { icon: "🔄", badgeClass: "season-badge-yearround", label: "Year-round" }
    };

    const STATUS_BADGE_CLASS = {
        "Draft": "badge-status-draft",
        "Planned": "badge-status-planned",
        "In Progress": "badge-status-progress",
        "Completed": "badge-status-completed",
        "Cancelled": "badge-status-cancelled"
    };

    function getAuthToken() {
        return localStorage.getItem("agriSmartToken") || localStorage.getItem("token");
    }

    function t(key, fallback = "") {
        if (window.i18n && typeof window.i18n.t === "function") {
            return window.i18n.t(key);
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
            .replace(/'/g, "&#39;");
    }

    function showToast(message, type = "success") {
        const toast = document.createElement("div");
        toast.className = `smart-toast smart-toast-${type}`;
        toast.textContent = message;
        document.body.appendChild(toast);
        setTimeout(() => toast.classList.add("visible"), 50);
        setTimeout(() => {
            toast.classList.remove("visible");
            setTimeout(() => toast.remove(), 300);
        }, 3200);
    }

    /**
     * Fetch Form Context (Farms, Crops, Seasons, Units)
     */
    async function loadFormContext() {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch("/api/crop-plans/form-context", {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success") {
                    contextFarms = data.farms || [];
                    contextCrops = data.crops || [];
                    populateFormContextUI(data);
                }
            }
        } catch (err) {
            console.error("Failed to load crop plan form context:", err);
        }
    }

    function populateFormContextUI(data) {
        // Populate Farm Select in Filter
        const filterFarm = document.getElementById("planFilterFarm");
        if (filterFarm) {
            const currentVal = filterFarm.value;
            filterFarm.innerHTML = `<option value="all">${t("lbl_filter_farm", "All Farms / Fields")}</option>` +
                contextFarms.map(f => `<option value="${f.id}">${escapeHtml(f.farm_name)} (${f.total_area} ${escapeHtml(f.area_unit)})</option>`).join("");
            filterFarm.value = currentVal || "all";
        }

        // Populate Farm Select in Modal Form
        const planFarm = document.getElementById("planFarmSelect");
        if (planFarm) {
            planFarm.innerHTML = `<option value="">-- ${t("select_farm_placeholder", "Select Farm / Field (Optional)")} --</option>` +
                contextFarms.map(f => `<option value="${f.id}">${escapeHtml(f.farm_name)} (${f.total_area} ${escapeHtml(f.area_unit)})</option>`).join("");
        }

        // Populate Farm Select in Rotation Analysis
        const rotFarmSelect = document.getElementById("rotationFarmSelect");
        if (rotFarmSelect) {
            const currentRotVal = rotFarmSelect.value;
            rotFarmSelect.innerHTML = `<option value="all">${t("lbl_all_farms", "All Farms / Fields")}</option>` +
                contextFarms.map(f => `<option value="${f.id}">${escapeHtml(f.farm_name)} (${f.total_area} ${escapeHtml(f.area_unit)})</option>`).join("");
            rotFarmSelect.value = currentRotVal || "all";
        }

        // Populate Farm Select in Recommendations Filter
        const recFarmSelect = document.getElementById("recFilterFarm");
        if (recFarmSelect) {
            const currentRecVal = recFarmSelect.value;
            recFarmSelect.innerHTML = `<option value="">${t("lbl_all_farms", "All Farms / Primary Farm")}</option>` +
                contextFarms.map(f => `<option value="${f.id}">${escapeHtml(f.farm_name)} (${f.total_area} ${escapeHtml(f.area_unit)})</option>`).join("");
            recFarmSelect.value = currentRecVal || "";
        }

        // Populate Common Crops Datalist
        const cropDatalist = document.getElementById("commonCropsList");
        const cropsList = Array.isArray(data.crops)
            ? data.crops.map(c => typeof c === "string" ? c : (c.crop_name || String(c)))
            : (data.common_crops || []);
        const allUniqueCrops = Array.from(new Set(cropsList.filter(Boolean))).sort();

        if (cropDatalist) {
            cropDatalist.innerHTML = allUniqueCrops.map(c => `<option value="${escapeHtml(c)}"></option>`).join("");
        }

        // Populate Farm Select in Calendar Filter
        const calFarmSelect = document.getElementById("calFilterFarm");
        if (calFarmSelect) {
            const currentCalFarm = calFarmSelect.value;
            calFarmSelect.innerHTML = `<option value="all">${t("lbl_all_farms", "All Farms / Fields")}</option>` +
                contextFarms.map(f => `<option value="${f.id}">${escapeHtml(f.farm_name)} (${f.total_area} ${escapeHtml(f.area_unit)})</option>`).join("");
            calFarmSelect.value = currentCalFarm || "all";
        }

        // Populate Crop Select in Calendar Filter
        const calCropSelect = document.getElementById("calFilterCrop");
        if (calCropSelect) {
            const currentCalCrop = calCropSelect.value;
            calCropSelect.innerHTML = `<option value="all">${t("opt_all_crops", "All Crops")}</option>` +
                allUniqueCrops.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
            calCropSelect.value = currentCalCrop || "all";
        }
    }

    /**
     * Load KPI Summary
     */
    async function loadSummary() {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/summary?_t=${Date.now()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success") {
                    summaryData = data.summary;
                    console.log("[loadSummary] Summary total_plans:", summaryData ? summaryData.total_plans : "none");
                    renderSummaryUI(summaryData);
                }
            }
        } catch (err) {
            console.error("Failed to load crop plan summary:", err);
        }
    }

    function renderSummaryUI(s) {
        if (!s) return;

        const setTxt = (id, val) => {
            const el = document.getElementById(id);
            if (el) el.textContent = val;
        };

        setTxt("kpiTotalCropPlans", s.total_plans || 0);
        setTxt("kpiKharifPlans", s.kharif_plans || 0);
        setTxt("kpiRabiPlans", s.rabi_plans || 0);
        setTxt("kpiZaidPlans", s.zaid_plans || 0);

        const areaEl = document.getElementById("kpiTotalPlannedArea");
        if (areaEl) {
            const area = Number(s.total_planned_area || 0);
            areaEl.textContent = area > 0 ? area.toFixed(1) : "0";
        }

        // Update dashboard card badge
        const badge = document.getElementById("cardCropPlanBadge");
        if (badge) {
            const activeCount = (s.planned_status_count || 0) + (s.in_progress_count || 0);
            if (activeCount > 0) {
                badge.textContent = activeCount;
                badge.style.display = "inline-flex";
            } else {
                badge.style.display = "none";
            }
        }
    }

    /**
     * Load Upcoming Crop Plans (for Dashboard Banner & Section List)
     */
    async function loadUpcomingPlans() {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/upcoming?limit=4&_t=${Date.now()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success") {
                    upcomingPlans = data.plans || data.upcoming_plans || [];
                    renderUpcomingDashboardUI(upcomingPlans);
                }
            }
        } catch (err) {
            console.error("Failed to load upcoming crop plans:", err);
        }
    }

    function renderUpcomingDashboardUI(plans) {
        // Dashboard widget on home screen
        const container = document.getElementById("dashboardUpcomingPlansContainer");
        const countSpan = document.getElementById("dashboardUpcomingPlansCount");
        if (countSpan) countSpan.textContent = plans.length;

        if (!container) return;

        if (!plans || plans.length === 0) {
            container.innerHTML = `
                <div class="upcoming-plan-empty">
                    <span class="empty-icon">🌱</span>
                    <p data-i18n="no_upcoming_crop_plans">${t("no_upcoming_crop_plans", "No upcoming crop plans scheduled.")}</p>
                    <button type="button" class="btn-sm btn-primary" onclick="CropPlanning.openCreateModal()">
                        ${t("btn_new_crop_plan", "➕ New Crop Plan")}
                    </button>
                </div>
            `;
            return;
        }

        container.innerHTML = plans.map(p => {
            const seasonCfg = SEASON_CONFIG[p.season] || { icon: "🌱", badgeClass: "season-badge-kharif", label: p.season };
            let countdownText = "";
            let countdownBadgeClass = "countdown-chip-future";

            if (p.days_until_sowing !== null && p.days_until_sowing !== undefined) {
                if (p.days_until_sowing > 0) {
                    countdownText = t("sowing_in_days", `Sowing in ${p.days_until_sowing} days`).replace("{days}", p.days_until_sowing);
                } else if (p.days_until_sowing === 0) {
                    countdownText = t("sowing_today", "Sowing Scheduled Today");
                    countdownBadgeClass = "countdown-chip-today";
                } else {
                    const absDays = Math.abs(p.days_until_sowing);
                    countdownText = t("sown_days_ago", `Sown ${absDays} days ago`).replace("{days}", absDays);
                    countdownBadgeClass = "countdown-chip-past";
                }
            }

            return `
                <div class="upcoming-plan-card" onclick="CropPlanning.openEditModal(${p.id})">
                    <div class="upcoming-card-top">
                        <span class="season-badge ${seasonCfg.badgeClass}">
                            ${seasonCfg.icon} ${escapeHtml(p.season)}
                        </span>
                        <span class="countdown-chip ${countdownBadgeClass}">${escapeHtml(countdownText)}</span>
                    </div>
                    <div class="upcoming-card-body">
                        <h4 class="upcoming-crop-name">${escapeHtml(p.crop_name)} ${p.variety ? `<small class="crop-variety">(${escapeHtml(p.variety)})</small>` : ""}</h4>
                        <div class="upcoming-meta">
                            <span>📅 <strong>${escapeHtml(p.planned_sowing_date)}</strong></span>
                            ${p.farm_name ? `<span>🏡 ${escapeHtml(p.farm_name)}</span>` : ""}
                            ${p.land_area ? `<span>📐 ${p.land_area} ${escapeHtml(p.area_unit || "Acres")}</span>` : ""}
                        </div>
                    </div>
                </div>
            `;
        }).join("");
    }

    /**
     * Load All Crop Plans with active filters
     */
    async function loadCropPlans() {
        const token = getAuthToken();
        if (!token) return;

        const listContainer = document.getElementById("cropPlansList");
        if (listContainer) {
            listContainer.innerHTML = `
                <div class="plans-loading-state">
                    <div class="smart-spinner"></div>
                    <p>${t("loading_crop_plans", "Loading crop plans...")}</p>
                </div>
            `;
        }

        const params = new URLSearchParams();
        params.append("_t", Date.now());
        if (filters.season !== "all") params.append("season", filters.season);
        if (filters.status !== "all") params.append("status", filters.status);
        if (filters.farm_id !== "all") params.append("farm_id", filters.farm_id);
        if (filters.year !== "all") params.append("year", filters.year);

        try {
            const res = await fetch(`/api/crop-plans?${params.toString()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success") {
                    cropPlans = data.plans || [];
                    console.log("[loadCropPlans] Loaded plans count:", cropPlans.length, "names:", cropPlans.map(p => p.crop_name).join(", "));
                    renderCropPlansUI(cropPlans);
                } else {
                    renderPlansError(data.error || "Failed to load crop plans");
                }
            } else {
                renderPlansError("Server returned error");
            }
        } catch (err) {
            console.error("Failed to load crop plans:", err);
            renderPlansError("Network connection error");
        }
    }

    function renderPlansError(msg) {
        const listContainer = document.getElementById("cropPlansList");
        if (listContainer) {
            listContainer.innerHTML = `<div class="plan-error-state"><p>⚠️ ${escapeHtml(msg)}</p></div>`;
        }
    }

    function renderCropPlansUI(plans) {
        const container = document.getElementById("cropPlansList");
        if (!container) return;

        // Apply client-side search if any
        let filtered = plans;
        if (filters.search && filters.search.trim()) {
            const q = filters.search.trim().toLowerCase();
            filtered = plans.filter(p =>
                (p.crop_name && p.crop_name.toLowerCase().includes(q)) ||
                (p.variety && p.variety.toLowerCase().includes(q)) ||
                (p.farm_name && p.farm_name.toLowerCase().includes(q)) ||
                (p.field_location && p.field_location.toLowerCase().includes(q)) ||
                (p.notes && p.notes.toLowerCase().includes(q))
            );
        }

        // Populate Reminder plan filter if present
        const remPlanSelect = document.getElementById("remFilterPlan");
        if (remPlanSelect && plans && plans.length > 0) {
            const currentVal = remPlanSelect.value;
            let optionsHtml = `<option value="all">${t("opt_all_plans", "All Crop Plans")}</option>`;
            plans.forEach(p => {
                optionsHtml += `<option value="${p.id}">${escapeHtml(p.crop_name)} (${escapeHtml(p.season)} ${p.planning_year || ""})</option>`;
            });
            remPlanSelect.innerHTML = optionsHtml;
            if (currentVal && remPlanSelect.querySelector(`option[value="${currentVal}"]`)) {
                remPlanSelect.value = currentVal;
            }
        }

        if (filtered.length === 0) {
            container.innerHTML = `
                <div class="crop-plans-empty">
                    <div class="empty-illustration">🌾</div>
                    <h4 data-i18n="no_crop_plans_found">${t("no_crop_plans_found", "No crop plans found for selected filters.")}</h4>
                    <p data-i18n="empty_crop_plans_sub">${t("empty_crop_plans_sub", "Create your first seasonal crop plan to schedule sowing dates, predict harvests, and track field allocation.")}</p>
                    <button type="button" class="btn-primary" onclick="CropPlanning.openCreateModal()">
                        ${t("btn_new_crop_plan", "➕ New Crop Plan")}
                    </button>
                </div>
            `;
            return;
        }

        container.innerHTML = filtered.map(p => {
            const seasonCfg = SEASON_CONFIG[p.season] || { icon: "🌱", badgeClass: "season-badge-kharif", label: p.season };
            const statusClass = STATUS_BADGE_CLASS[p.status] || "badge-status-planned";

            let countdownHtml = "";
            if (p.days_until_sowing !== null && p.days_until_sowing !== undefined) {
                if (p.days_until_sowing > 0) {
                    countdownHtml = `<span class="timeline-chip chip-future">⏳ ${t("sowing_in_days", `Sowing in ${p.days_until_sowing} days`).replace("{days}", p.days_until_sowing)}</span>`;
                } else if (p.days_until_sowing === 0) {
                    countdownHtml = `<span class="timeline-chip chip-today">⚡ ${t("sowing_today", "Sowing Scheduled Today")}</span>`;
                } else {
                    const absDays = Math.abs(p.days_until_sowing);
                    countdownHtml = `<span class="timeline-chip chip-past">🌱 ${t("sown_days_ago", `Sown ${absDays} days ago`).replace("{days}", absDays)}</span>`;
                }
            }

            let durationHtml = "";
            if (p.crop_duration_days) {
                durationHtml = `<span class="duration-chip">⏱️ ${t("duration_days", `${p.crop_duration_days} days cycle`).replace("{days}", p.crop_duration_days)}</span>`;
            }

            return `
                <div class="crop-plan-card" id="crop-plan-${p.id}">
                    <div class="plan-card-header">
                        <div class="header-badges">
                            <span class="season-badge ${seasonCfg.badgeClass}">
                                ${seasonCfg.icon} ${escapeHtml(p.season)} (${p.planning_year || ""})
                            </span>
                            <span class="status-badge ${statusClass}">
                                ${escapeHtml(p.status)}
                            </span>
                        </div>
                        <div class="plan-card-actions">
                            <button type="button" class="btn-icon" title="${t("btn_edit", "Edit")}" onclick="CropPlanning.openEditModal(${p.id})">
                                ✏️
                            </button>
                            <button type="button" class="btn-icon btn-icon-delete" title="${t("btn_delete", "Delete")}" onclick="CropPlanning.confirmDeletePlan(${p.id})">
                                🗑️
                            </button>
                        </div>
                    </div>

                    <div class="plan-card-title-row">
                        <h3 class="plan-crop-name">
                            ${escapeHtml(p.crop_name)}
                            ${p.variety ? `<span class="plan-variety">(${escapeHtml(p.variety)})</span>` : ""}
                        </h3>
                    </div>

                    <div class="plan-timeline-bar">
                        ${countdownHtml}
                        ${durationHtml}
                    </div>

                    <div class="plan-details-grid">
                        <div class="detail-item">
                            <span class="detail-label">🏡 ${t("lbl_farm_field", "Farm / Field")}</span>
                            <span class="detail-val">${p.farm_name ? escapeHtml(p.farm_name) : "—"}</span>
                        </div>
                        <div class="detail-item">
                            <span class="detail-label">📍 ${t("lbl_field_location", "Plot Location")}</span>
                            <span class="detail-val">${p.field_location ? escapeHtml(p.field_location) : "—"}</span>
                        </div>
                        <div class="detail-item">
                            <span class="detail-label">🌱 ${t("lbl_planned_sowing_date", "Sowing Date")}</span>
                            <span class="detail-val font-semibold">${escapeHtml(p.planned_sowing_date)}</span>
                        </div>
                        <div class="detail-item">
                            <span class="detail-label">🌾 ${t("lbl_expected_harvest_date", "Harvest Date")}</span>
                            <span class="detail-val">${p.expected_harvest_date ? escapeHtml(p.expected_harvest_date) : "—"}</span>
                        </div>
                        <div class="detail-item">
                            <span class="detail-label">📐 ${t("lbl_land_area", "Land Area")}</span>
                            <span class="detail-val highlight">${p.land_area ? `${p.land_area} ${escapeHtml(p.area_unit || "Acres")}` : "—"}</span>
                        </div>
                        <div class="detail-item">
                            <span class="detail-label">🎯 ${t("lbl_target_yield", "Target Yield")}</span>
                            <span class="detail-val">${p.target_yield ? `${p.target_yield} ${escapeHtml(p.target_yield_unit || "")}` : "—"}</span>
                        </div>
                        ${p.estimated_budget ? `
                        <div class="detail-item">
                            <span class="detail-label">💰 ${t("lbl_estimated_budget", "Est. Budget")}</span>
                            <span class="detail-val">₹${Number(p.estimated_budget).toLocaleString("en-IN")}</span>
                        </div>
                        ` : ""}
                    </div>

                    ${p.notes ? `
                        <div class="plan-notes-box">
                            <small class="notes-label">📝 ${t("lbl_plan_notes", "Strategy / Notes")}:</small>
                            <p class="notes-text">${escapeHtml(p.notes)}</p>
                        </div>
                    ` : ""}
                </div>
            `;
        }).join("");
    }

    /**
     * Modal Operations
     */
    function openCreateModal() {
        const form = document.getElementById("cropPlanForm");
        if (form) form.reset();

        document.getElementById("cropPlanId").value = "";
        document.getElementById("cropPlanModalTitle").textContent = t("modal_add_crop_plan_title", "Create New Crop Plan");
        document.getElementById("planYear").value = new Date().getFullYear();

        // Default sowing date to today
        const todayStr = new Date().toISOString().split("T")[0];
        document.getElementById("planSowingDate").value = todayStr;

        const modal = document.getElementById("cropPlanModal");
        if (modal) modal.classList.add("open");
    }

    function openEditModal(planId) {
        const plan = cropPlans.find(p => p.id === planId) || upcomingPlans.find(p => p.id === planId);
        if (!plan) {
            // Fetch directly
            fetchPlanAndOpenModal(planId);
            return;
        }
        populateModalForm(plan);
    }

    async function fetchPlanAndOpenModal(planId) {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/${planId}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success" && data.plan) {
                    populateModalForm(data.plan);
                }
            }
        } catch (err) {
            console.error("Failed to fetch plan:", err);
            showToast("Failed to fetch crop plan details", "error");
        }
    }

    function populateModalForm(p) {
        document.getElementById("cropPlanId").value = p.id;
        document.getElementById("cropPlanModalTitle").textContent = t("modal_edit_crop_plan_title", "Edit Crop Plan");
        document.getElementById("planCropName").value = p.crop_name || "";
        document.getElementById("planVariety").value = p.variety || "";
        document.getElementById("planFarmSelect").value = p.farm_id || "";
        document.getElementById("planSeason").value = p.season || "Kharif";
        document.getElementById("planYear").value = p.planning_year || new Date().getFullYear();
        document.getElementById("planSowingDate").value = p.planned_sowing_date || "";
        document.getElementById("planHarvestDate").value = p.expected_harvest_date || "";
        document.getElementById("planLandArea").value = p.land_area || "";
        document.getElementById("planAreaUnit").value = p.area_unit || "Acres";
        document.getElementById("planFieldLocation").value = p.field_location || "";
        document.getElementById("planTargetYield").value = p.target_yield || "";
        document.getElementById("planTargetYieldUnit").value = p.target_yield_unit || "Quintals";
        document.getElementById("planEstimatedBudget").value = p.estimated_budget || "";
        document.getElementById("planStatus").value = p.status || "Planned";
        document.getElementById("planNotes").value = p.notes || "";

        const modal = document.getElementById("cropPlanModal");
        if (modal) modal.classList.add("open");
    }

    function closeModal() {
        const modal = document.getElementById("cropPlanModal");
        if (modal) modal.classList.remove("open");
    }

    /**
     * Submit Create / Edit Form
     */
    async function handleFormSubmit(e) {
        if (e && e.preventDefault) e.preventDefault();
        console.log("[handleFormSubmit] called. Current isSubmitting =", isSubmitting);
        if (isSubmitting) {
            console.warn("[handleFormSubmit] Rejected submit because isSubmitting is true!");
            return;
        }

        const token = getAuthToken();
        if (!token) {
            showToast("Session expired. Please log in again.", "error");
            return;
        }

        const planId = document.getElementById("cropPlanId").value;
        const cropName = document.getElementById("planCropName").value.trim();
        const sowingDate = document.getElementById("planSowingDate").value;
        console.log("[handleFormSubmit] planId:", planId, "cropName:", cropName, "sowingDate:", sowingDate);

        if (!cropName) {
            showToast("Please enter crop name", "error");
            return;
        }
        if (!sowingDate) {
            showToast("Please select planned sowing date", "error");
            return;
        }

        const payload = {
            crop_name: cropName,
            variety: document.getElementById("planVariety").value.trim() || null,
            farm_id: document.getElementById("planFarmSelect").value ? parseInt(document.getElementById("planFarmSelect").value, 10) : null,
            season: document.getElementById("planSeason").value,
            planning_year: parseInt(document.getElementById("planYear").value, 10) || new Date().getFullYear(),
            planned_sowing_date: sowingDate,
            expected_harvest_date: document.getElementById("planHarvestDate").value || null,
            land_area: document.getElementById("planLandArea").value ? parseFloat(document.getElementById("planLandArea").value) : null,
            area_unit: document.getElementById("planAreaUnit").value || "Acres",
            field_location: document.getElementById("planFieldLocation").value.trim() || null,
            target_yield: document.getElementById("planTargetYield").value ? parseFloat(document.getElementById("planTargetYield").value) : null,
            target_yield_unit: document.getElementById("planTargetYieldUnit").value.trim() || null,
            estimated_budget: document.getElementById("planEstimatedBudget").value ? parseFloat(document.getElementById("planEstimatedBudget").value) : null,
            status: document.getElementById("planStatus").value || "Planned",
            notes: document.getElementById("planNotes").value.trim() || null
        };

        const isEdit = Boolean(planId);
        const url = isEdit ? `/api/crop-plans/${planId}` : "/api/crop-plans";
        const method = isEdit ? "PUT" : "POST";

        const submitBtn = document.getElementById("btnSaveCropPlan");
        if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.textContent = "Saving...";
        }
        isSubmitting = true;

        try {
            const res = await fetch(url, {
                method: method,
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify(payload)
            });

            const data = await parseJsonSafe(res);
            console.log("[handleFormSubmit] Response for", payload.crop_name, ": status =", res.status, "data =", data);
            if (res.ok && data.status === "success") {
                showToast(isEdit ? t("plan_updated_success", "Crop plan updated successfully!") : t("plan_created_success", "Crop plan created successfully!"), "success");
                closeModal();
                await Promise.all([loadCropPlans(), loadUpcomingPlans(), loadSummary(), loadRotationAnalysis(), loadRecommendations(), loadCropCalendar(), loadCropReminders()]);
            } else {
                console.error("Save plan failed with response:", data);
                showToast(data.error || "Failed to save crop plan", "error");
            }
        } catch (err) {
            console.error("Error saving crop plan:", err);
            showToast("Network error while saving crop plan", "error");
        } finally {
            isSubmitting = false;
            console.log("[handleFormSubmit] Finished. isSubmitting reset to false.");
            if (submitBtn) {
                submitBtn.disabled = false;
                submitBtn.textContent = t("btn_save_crop_plan", "Save Crop Plan");
            }
        }
    }

    /**
     * Delete Confirmation & Execution
     */
    async function confirmDeletePlan(planId) {
        const confirmed = window.confirm(t("confirm_delete_plan", "Are you sure you want to delete this crop plan?"));
        if (!confirmed) return;

        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/${planId}`, {
                method: "DELETE",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data.status === "success") {
                showToast(t("plan_deleted_success", "Crop plan deleted successfully!"), "success");
                await Promise.all([loadCropPlans(), loadUpcomingPlans(), loadSummary(), loadRotationAnalysis(), loadRecommendations(), loadCropCalendar(), loadCropReminders()]);
            } else {
                showToast(data.error || "Failed to delete crop plan", "error");
            }
        } catch (err) {
            console.error("Error deleting crop plan:", err);
            showToast("Network error while deleting crop plan", "error");
        }
    }

    /**
     * Load Crop Rotation & Soil Health Analysis (Phase 2 Part 1)
     */
    async function loadRotationAnalysis(farmId = null) {
        const token = getAuthToken();
        if (!token) return;

        const content = document.getElementById("cropRotationContent");
        if (content && (!rotationAnalyses || rotationAnalyses.length === 0)) {
            content.innerHTML = `<div class="loading-spinner-wrap" style="text-align:center; padding:32px;"><span style="font-size:24px;">🔄</span><p style="color:#64748b; font-size:13px; margin-top:8px;">${t("analyzing_rotation", "Analyzing crop rotation patterns and soil health...")}</p></div>`;
        }

        try {
            let url = `/api/crop-plans/rotation-analysis?_t=${Date.now()}`;
            if (farmId && farmId !== "all") {
                url += `&farm_id=${encodeURIComponent(farmId)}`;
            }

            const res = await fetch(url, {
                headers: { "Authorization": `Bearer ${token}` }
            });

            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success" && Array.isArray(data.farm_analyses)) {
                    rotationAnalyses = data.farm_analyses;
                    renderRotationUI(rotationAnalyses);
                }
            } else {
                console.error("Rotation analysis failed:", res.status);
            }
        } catch (err) {
            console.error("Failed to load crop rotation analysis:", err);
        }
    }

    /**
     * Render Crop Rotation UI
     */
    function renderRotationUI(analyses) {
        const container = document.getElementById("cropRotationContent");
        if (!container) return;

        if (!analyses || analyses.length === 0) {
            container.innerHTML = `
                <div class="rotation-insufficient-card">
                    <div class="rotation-insufficient-icon">🌱</div>
                    <h4 class="rotation-insufficient-title">${t("no_farms_found", "No Farms or Field Records Found")}</h4>
                    <p class="rotation-insufficient-msg">${t("register_farm_first", "Add farm plots and register crop plans or past harvests to enable automated rotation analysis.")}</p>
                </div>
            `;
            return;
        }

        let html = "";
        analyses.forEach(farmAnalysis => {
            const farmName = escapeHtml(farmAnalysis.farm_name || t("unassigned_farm", "General Farm"));
            const farmLocation = farmAnalysis.location ? escapeHtml(farmAnalysis.location) : "";
            const hasHistory = farmAnalysis.has_sufficient_history;
            const score = farmAnalysis.rotation_score;
            const rating = farmAnalysis.rotation_rating;

            let scoreBadgeClass = "score-neutral";
            let scoreBadgeText = `${t("insufficient_data_badge", "Insufficient History")} (${farmAnalysis.crop_count || 0} ${t("crops_recorded", "crops")})`;

            if (hasHistory) {
                if (score >= 80) {
                    scoreBadgeClass = "score-green";
                } else if (score >= 50) {
                    scoreBadgeClass = "score-amber";
                } else {
                    scoreBadgeClass = "score-red";
                }
                const ratingKey = rating ? rating.toLowerCase().replace(/\s+/g, "_") : "rating";
                scoreBadgeText = `${t("rotation_score_lbl", "Score")}: ${score}/100 • ${t(ratingKey, rating)}`;
            }

            html += `
                <div class="rotation-farm-card" data-farm-id="${farmAnalysis.farm_id || ""}">
                    <div class="rotation-farm-card-header">
                        <div class="rotation-farm-identity">
                            <div class="rotation-farm-icon">🏡</div>
                            <div>
                                <h4 class="rotation-farm-title">${farmName}</h4>
                                ${farmLocation ? `<span class="rotation-farm-location">📍 ${farmLocation}</span>` : ""}
                            </div>
                        </div>
                        <div class="rotation-score-container">
                            <span class="rotation-score-pill ${scoreBadgeClass}">
                                ${scoreBadgeText}
                            </span>
                        </div>
                    </div>
            `;

            // If insufficient history (< 2 crops)
            if (!hasHistory) {
                const reason = farmAnalysis.insufficient_reason || t("insufficient_rotation_reason", "At least 2 sequential crop records (past harvests or seasonal crop plans) are required to evaluate rotation health.");
                html += `
                    <div class="rotation-insufficient-card">
                        <div class="rotation-insufficient-icon">⏳</div>
                        <h5 class="rotation-insufficient-title">${t("insufficient_history_title", "Need More Crop History for Rotation Analysis")}</h5>
                        <p class="rotation-insufficient-msg">${escapeHtml(reason)}</p>
                        
                        <div class="rotation-general-advice">
                            <h5>💡 ${t("rotation_best_practices_title", "Standard Legume Rotation Best Practices")}</h5>
                            <p>${t("rotation_best_practices_desc", "In Indian agriculture, alternating heavy cereal or nightshade crops with leguminous pulses (such as Chickpea, Soybean, or Moong) biologically fixes atmospheric nitrogen, enhances soil organic humus, and breaks consecutive fungal and nematode pest cycles.")}</p>
                        </div>
                    </div>
                `;
            } else {
                // Unified timeline
                const timeline = farmAnalysis.timeline || [];
                if (timeline.length > 0) {
                    html += `
                        <div class="rotation-timeline-strip">
                            ${timeline.map(item => {
                                const isLeg = item.is_legume;
                                const famClass = isLeg ? "timeline-crop-family family-legume" : "timeline-crop-family";
                                const sourceTag = item.source === "history" ? t("harvested_crop", "Harvested") : t("planned_crop", "Planned");
                                return `
                                    <div class="rotation-timeline-item">
                                        <div class="timeline-crop-name">
                                            <span>${isLeg ? "🫘" : "🌾"}</span>
                                            <strong>${escapeHtml(item.crop_name)}</strong>
                                        </div>
                                        <div class="timeline-crop-date">${item.date ? item.date.slice(0, 10) : t("date_unspecified", "Date unset")}</div>
                                        <span class="${famClass}">${escapeHtml(item.family)}</span>
                                        <span class="timeline-crop-source">${sourceTag}</span>
                                    </div>
                                `;
                            }).join("")}
                        </div>
                    `;
                }

                // Issues & Risk Alerts
                const issues = farmAnalysis.issues || [];
                if (issues.length > 0) {
                    html += `
                        <div class="rotation-issues-section">
                            <h5 class="rotation-subhead">⚠️ ${t("detected_rotation_hazards", "Detected Agronomic Issues & Hazards")} (${issues.length})</h5>
                            ${issues.map(iss => {
                                const sevClass = `severity-${(iss.severity || "high").toLowerCase()}`;
                                const risksList = Array.isArray(iss.risks) && iss.risks.length > 0 ? `
                                    <ul class="rotation-risks-list">
                                        ${iss.risks.map(r => `<li>${escapeHtml(r)}</li>`).join("")}
                                    </ul>
                                ` : "";
                                return `
                                    <div class="rotation-issue-card ${sevClass}">
                                        <div class="rotation-issue-header">
                                            <span class="rotation-issue-title">${escapeHtml(iss.title)}</span>
                                            <span class="rotation-severity-tag">${escapeHtml(iss.severity)}</span>
                                        </div>
                                        <p class="rotation-issue-desc">${escapeHtml(iss.description)}</p>
                                        ${risksList}
                                    </div>
                                `;
                            }).join("")}
                        </div>
                    `;
                }

                // Positive Patterns (Beneficial Legume Rotation)
                const positives = farmAnalysis.positive_patterns || [];
                if (positives.length > 0) {
                    html += `
                        <div class="rotation-positive-section">
                            <h5 class="rotation-subhead">✅ ${t("healthy_rotation_practices", "Beneficial Rotation Practices Detected")}</h5>
                            ${positives.map(pos => `
                                <div class="rotation-positive-card">
                                    <div class="rotation-positive-title">🌱 ${escapeHtml(pos.title)}</div>
                                    <p class="rotation-positive-desc">${escapeHtml(pos.description)}</p>
                                    ${pos.benefits ? `
                                        <ul class="rotation-risks-list" style="color: #15803d;">
                                            ${pos.benefits.map(b => `<li>${escapeHtml(b)}</li>`).join("")}
                                        </ul>
                                    ` : ""}
                                </div>
                            `).join("")}
                        </div>
                    `;
                }

                // Legume & Crop Rotation Recommendations
                const suggestions = farmAnalysis.suggestions || [];
                if (suggestions.length > 0) {
                    html += `
                        <div class="rotation-suggestions-section">
                            <h5 class="rotation-subhead">💡 ${t("rotation_recommendations_title", "Agronomic Rotation Suggestions & Legume Alternatives")}</h5>
                            ${suggestions.map(sugg => {
                                const cropsChips = Array.isArray(sugg.suitable_crops) ? `
                                    <div class="rotation-sugg-crops">
                                        ${sugg.suitable_crops.map(c => `<span class="rotation-crop-chip">🫘 ${escapeHtml(c)}</span>`).join("")}
                                    </div>
                                ` : "";
                                const benefitsList = Array.isArray(sugg.benefits) ? `
                                    <ul class="rotation-benefits-list">
                                        ${sugg.benefits.map(b => `<li>${escapeHtml(b)}</li>`).join("")}
                                    </ul>
                                ` : "";
                                return `
                                    <div class="rotation-suggestion-card">
                                        <div class="rotation-sugg-target">
                                            <span>🎯</span>
                                            <strong>${escapeHtml(sugg.context || sugg.target_family)}</strong>
                                        </div>
                                        ${cropsChips}
                                        <p class="rotation-sugg-reason">${escapeHtml(sugg.agronomic_reason)}</p>
                                        ${benefitsList}
                                    </div>
                                `;
                            }).join("")}
                        </div>
                    `;
                }
            }

            html += `</div>`; // Close rotation-farm-card
        });

        container.innerHTML = html;
    }

    /**
     * Smart Crop Recommendations (Feature Upgrade 9 - Phase 2 Part 3)
     */
    function getCropVisualIcon(cropName) {
        if (!cropName) return "🌿";
        const name = cropName.toLowerCase();
        if (name.includes("cotton")) return "☁️";
        if (name.includes("soybean") || name.includes("soya")) return "🌱";
        if (name.includes("onion")) return "🧅";
        if (name.includes("wheat")) return "🌾";
        if (name.includes("chickpea") || name.includes("gram") || name.includes("harbara") || name.includes("chana")) return "🫘";
        if (name.includes("tomato")) return "🍅";
        if (name.includes("groundnut") || name.includes("peanut")) return "🥜";
        if (name.includes("sugarcane")) return "🎋";
        if (name.includes("maize") || name.includes("corn")) return "🌽";
        if (name.includes("tur") || name.includes("pigeon")) return "🫘";
        if (name.includes("mustard") || name.includes("sarson") || name.includes("rai")) return "🌼";
        if (name.includes("turmeric") || name.includes("haldi")) return "🪴";
        if (name.includes("green gram") || name.includes("moong")) return "🫘";
        if (name.includes("watermelon")) return "🍉";
        if (name.includes("okra") || name.includes("bhendi")) return "🥬";
        if (name.includes("chilli") || name.includes("mirchi")) return "🌶️";
        if (name.includes("sorghum") || name.includes("jowar")) return "🌾";
        if (name.includes("sunflower")) return "🌻";
        return "🌿";
    }

    async function loadRecommendations(farmId, season, compatibility) {
        if (farmId !== undefined) selectedRecFarm = farmId;
        if (season !== undefined) selectedRecSeason = season;
        if (compatibility !== undefined) selectedRecCompatibility = compatibility;

        const listContainer = document.getElementById("cropRecommendationsList");
        if (listContainer) {
            listContainer.innerHTML = `
                <div class="crop-rec-loading" style="grid-column: 1 / -1; text-align: center; padding: 40px 20px;">
                    <div class="spinner" style="margin: 0 auto 12px auto;"></div>
                    <p data-i18n="loading_recommendations">${t("loading_recommendations", "Analyzing soil and season for crop recommendations...")}</p>
                </div>
            `;
        }

        const token = getAuthToken();
        if (!token) return;

        const params = new URLSearchParams();
        if (selectedRecFarm && selectedRecFarm !== "all") {
            params.append("farm_id", selectedRecFarm);
        }
        if (selectedRecSeason && selectedRecSeason !== "all") {
            params.append("season", selectedRecSeason);
        }
        params.append("limit", "20");

        try {
            const res = await fetch(`/api/crop-plans/recommendations?${params.toString()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.status === 401) {
                console.warn("Session expired fetching recommendations");
                return;
            }
            const data = await parseJsonSafe(res);
            if (data.status === "success") {
                recommendationContext = data.farm_context || null;
                allRecommendations = data.recommendations || [];
                renderRecommendationsUI();
            } else {
                renderRecommendationsError(data.message || t("error_loading_recommendations", "Failed to load crop recommendations."));
            }
        } catch (err) {
            console.error("Error loading crop recommendations:", err);
            renderRecommendationsError(t("error_loading_recommendations", "Failed to load crop recommendations. Please check your connection and try again."));
        }
    }

    function renderRecommendationsError(msg) {
        const listContainer = document.getElementById("cropRecommendationsList");
        if (!listContainer) return;
        listContainer.innerHTML = `
            <div class="rec-empty-state" style="border-color:#fca5a5; background:#fef2f2;">
                <div class="rec-empty-icon">⚠️</div>
                <h4 class="rec-empty-title" style="color:#991b1b;">${t("error_loading_recommendations", "Unable to Load Recommendations")}</h4>
                <p class="rec-empty-msg" style="color:#b91c1c;">${escapeHtml(msg)}</p>
                <button type="button" class="btn-farm-action btn-refresh-rec" onclick="CropPlanning.loadRecommendations()">
                    🔄 ${t("btn_retry", "Retry")}
                </button>
            </div>
        `;
    }

    function renderRecommendationsUI() {
        const contextStrip = document.getElementById("recContextStrip");
        const listContainer = document.getElementById("cropRecommendationsList");
        if (!listContainer) return;

        const currentLang = getCurrentLang();

        // 1. Render Farm & Soil Context Strip
        if (contextStrip && recommendationContext) {
            contextStrip.style.display = "flex";
            const isMissingSoil = !recommendationContext.soil_known;
            if (isMissingSoil) {
                contextStrip.classList.add("notice-missing-soil");
            } else {
                contextStrip.classList.remove("notice-missing-soil");
            }

            const soilLabel = isMissingSoil
                ? `<span class="rec-context-tag" style="background:#fef3c7; border-color:#fcd34d; color:#b45309;">⚠️ ${t("soil_unknown", "Soil Type Unspecified")}</span>`
                : `<span class="rec-context-tag">🌱 ${t("registered_farm_soil_lbl", "Registered Soil")}: <strong>${escapeHtml(recommendationContext.soil_display_name || recommendationContext.soil_type)}</strong></span>`;

            const prevCropInfo = recommendationContext.previous_crop
                ? `<span class="rec-context-tag">🌾 ${t("previous_crop_lbl", "Preceding Crop")}: <strong>${escapeHtml(recommendationContext.previous_crop.crop_name)}</strong></span>`
                : "";

            const limitationMsg = recommendationContext.soil_limitation_notice
                ? `<div style="width: 100%; font-size: 12px; margin-top: 6px; line-height: 1.45; color: #92400e;">⚠️ ${escapeHtml(t("soil_limitation_notice", recommendationContext.soil_limitation_notice))}</div>`
                : "";

            contextStrip.innerHTML = `
                <div class="rec-context-main">
                    <span class="rec-context-tag">🏡 ${escapeHtml(recommendationContext.farm_name || "General Farm")}</span>
                    ${soilLabel}
                    ${prevCropInfo}
                </div>
                ${limitationMsg}
            `;
        } else if (contextStrip) {
            contextStrip.style.display = "none";
        }

        // 2. Filter Recommendations by Soil Compatibility
        let filtered = allRecommendations || [];
        if (selectedRecCompatibility && selectedRecCompatibility !== "all") {
            filtered = filtered.filter(r => {
                if (selectedRecCompatibility === "Optimal") return r.soil_compatibility === "Optimal";
                if (selectedRecCompatibility === "Compatible") return r.soil_compatibility === "Compatible";
                if (selectedRecCompatibility === "Moderate") return r.soil_compatibility === "Moderate";
                if (selectedRecCompatibility === "Unsuitable") return r.soil_compatibility === "Unsuitable";
                return true;
            });
        }

        // 3. Render Empty State if No Matches
        if (!filtered || filtered.length === 0) {
            listContainer.innerHTML = `
                <div class="rec-empty-state">
                    <div class="rec-empty-icon">🌾</div>
                    <h4 class="rec-empty-title" data-i18n="no_recommendations_found">${t("no_recommendations_found", "No matching crop recommendations found for the selected season and soil.")}</h4>
                    <p class="rec-empty-msg" data-i18n="no_rec_filter_match">${t("no_rec_filter_match", "No crop recommendations match your selected filters. Try switching the season tab or resetting the soil compatibility filter.")}</p>
                    <button type="button" class="btn-farm-action btn-refresh-rec" onclick="CropPlanning.resetRecommendationFilters()">
                        ${t("btn_reset_filters", "↺ Reset Filters")}
                    </button>
                </div>
            `;
            return;
        }

        // 4. Render Recommendation Cards
        let html = "";
        filtered.forEach((item) => {
            const globalIdx = allRecommendations.indexOf(item);

            // Soil card theme
            let cardModClass = "rec-card-compatible";
            let soilBadgeClass = "badge-compatible";
            let soilText = t("soil_compatible", "Compatible");

            if (item.soil_compatibility === "Optimal") {
                cardModClass = "rec-card-optimal";
                soilBadgeClass = "badge-optimal";
                soilText = `⭐ ${t("soil_optimal", "Optimal Match")}`;
            } else if (item.soil_compatibility === "Moderate") {
                cardModClass = "rec-card-moderate";
                soilBadgeClass = "badge-moderate";
                soilText = `⚖️ ${t("soil_moderate", "Moderate")}`;
            } else if (item.soil_compatibility === "Unsuitable") {
                cardModClass = "rec-card-unsuitable";
                soilBadgeClass = "badge-unsuitable";
                soilText = `⚠️ ${t("soil_unsuitable", "Unsuitable")}`;
            } else if (item.soil_compatibility && item.soil_compatibility.includes("General")) {
                cardModClass = "rec-card-compatible";
                soilBadgeClass = "badge-general";
                soilText = `ℹ️ ${t("soil_unknown", "General Guidance")}`;
            }

            // Localized name
            const localName = (item.local_names && item.local_names[currentLang]) ? item.local_names[currentLang] : item.crop_name;
            const icon = getCropVisualIcon(item.crop_name);

            // Rotation status badge
            let rotationBadgeHtml = "";
            if (item.is_rotation_benefit || item.rotation_risk_level === "benefit") {
                rotationBadgeHtml = `<span class="rec-rotation-badge badge-rot-benefit" title="${escapeHtml(item.rotation_notes || '')}">🫘 ${escapeHtml(item.rotation_status)}</span>`;
            } else if (item.is_rotation_hazard || item.rotation_risk_level === "warning" || item.rotation_risk_level === "high") {
                rotationBadgeHtml = `<span class="rec-rotation-badge badge-rot-hazard" title="${escapeHtml(item.rotation_notes || '')}">⚠️ ${escapeHtml(item.rotation_status)}</span>`;
            } else if (item.rotation_status) {
                rotationBadgeHtml = `<span class="rec-rotation-badge badge-rot-neutral">🔄 ${escapeHtml(item.rotation_status)}</span>`;
            }

            // Season pill
            let seasonIcon = "🌱";
            if (item.season === "Kharif") seasonIcon = "🌧️";
            else if (item.season === "Rabi") seasonIcon = "❄️";
            else if (item.season === "Zaid") seasonIcon = "☀️";

            // Top reason
            const primaryReason = (Array.isArray(item.recommendation_reasons) && item.recommendation_reasons.length > 0)
                ? item.recommendation_reasons[0]
                : (item.soil_compatibility_reason || "");

            // Hazard callout if rotation hazard
            let hazardCalloutHtml = "";
            if (item.is_rotation_hazard && item.rotation_notes) {
                const altChips = (Array.isArray(item.alternatives) && item.alternatives.length > 0)
                    ? `<div class="rec-alternatives-row">
                        <span style="font-size:10px; font-weight:700;">${t("alternatives_lbl", "Alternative Crops")}:</span>
                        ${item.alternatives.slice(0, 3).map(a => `<span class="rec-alt-chip">${escapeHtml(a)}</span>`).join("")}
                       </div>`
                    : "";
                hazardCalloutHtml = `
                    <div class="rec-hazard-callout">
                        <strong>⚠️ ${t("rotation_hazard_warning", "Consecutive Family Planting Hazard")}:</strong> ${escapeHtml(item.rotation_notes)}
                        ${altChips}
                    </div>
                `;
            }

            html += `
                <div class="crop-rec-card ${cardModClass}" data-rec-index="${globalIdx}">
                    <div>
                        <div class="rec-card-header">
                            <div class="rec-crop-identity">
                                <div class="rec-crop-icon">${icon}</div>
                                <div class="rec-crop-titles">
                                    <h4 class="rec-crop-name">${escapeHtml(item.crop_name)}</h4>
                                    ${localName !== item.crop_name ? `<span style="font-size:12px; font-weight:600; color:#059669;">${escapeHtml(localName)}</span>` : ""}
                                    <span class="rec-sci-name">${escapeHtml(item.scientific_name)} (${escapeHtml(item.family)})</span>
                                </div>
                            </div>
                            <span class="rec-season-pill">${seasonIcon} ${escapeHtml(item.season)}</span>
                        </div>

                        <div class="rec-badge-row">
                            <span class="rec-soil-badge ${soilBadgeClass}">${soilText}</span>
                            ${rotationBadgeHtml}
                        </div>

                        <div class="rec-metrics-grid">
                            <div class="rec-metric-item">
                                <span class="rec-metric-label" data-i18n="sowing_window_lbl">${t("sowing_window_lbl", "Sowing Period")}</span>
                                <span class="rec-metric-val">📅 ${escapeHtml(item.sowing_window)}</span>
                            </div>
                            <div class="rec-metric-item">
                                <span class="rec-metric-label" data-i18n="crop_duration_lbl">${t("crop_duration_lbl", "Crop Duration")}</span>
                                <span class="rec-metric-val">⏱️ ${escapeHtml(item.crop_duration)}</span>
                            </div>
                            <div class="rec-metric-item">
                                <span class="rec-metric-label" data-i18n="harvest_window_lbl">${t("harvest_window_lbl", "Harvest Period")}</span>
                                <span class="rec-metric-val">🌾 ${escapeHtml(item.expected_harvest_window)}</span>
                            </div>
                            <div class="rec-metric-item">
                                <span class="rec-metric-label" data-i18n="soil_score_lbl">${t("soil_score_lbl", "Suitability Score")}</span>
                                <span class="rec-metric-val" style="color:#059669;">📊 ${item.soil_suitability_score}%</span>
                            </div>
                        </div>

                        <div class="rec-reason-box">
                            ${escapeHtml(primaryReason)}
                        </div>

                        ${hazardCalloutHtml}
                    </div>

                    <div class="rec-card-actions">
                        <button type="button" class="btn-rec-details" onclick="CropPlanning.openRecommendationDetailsModal(${globalIdx})" data-i18n="btn_view_details">
                            ${t("btn_view_details", "View Details")}
                        </button>
                        <button type="button" class="btn-rec-add-plan" onclick="CropPlanning.openCreateModalFromRecommendation(${globalIdx})" data-i18n="btn_add_to_plan">
                            ${t("btn_add_to_plan", "➕ Add to Crop Plan")}
                        </button>
                    </div>
                </div>
            `;
        });

        listContainer.innerHTML = html;
    }

    function openRecommendationDetailsModal(idx) {
        const item = allRecommendations[idx];
        if (!item) return;

        currentDetailCrop = item;
        const currentLang = getCurrentLang();
        const modal = document.getElementById("recDetailsModal");
        const titleElem = document.getElementById("recModalTitle");
        const scopeBadge = document.getElementById("recModalScopeBadge");
        const bodyElem = document.getElementById("recModalBody");

        // Set Scope Badge
        if (scopeBadge) {
            if (item.advice_scope === "location_specific") {
                scopeBadge.className = "rec-scope-pill";
                scopeBadge.textContent = "📍 " + t("location_specific_advice", "Field-Specific Advice");
            } else {
                scopeBadge.className = "rec-scope-pill scope-general";
                scopeBadge.textContent = "🌐 " + t("general_guidance_advice", "General Regional Guidance");
            }
        }

        // Set Title
        const localName = (item.local_names && item.local_names[currentLang]) ? item.local_names[currentLang] : item.crop_name;
        if (titleElem) {
            titleElem.textContent = `${item.crop_name} ${localName !== item.crop_name ? `(${localName})` : ""}`;
        }

        // Build Body HTML
        if (bodyElem) {
            const icon = getCropVisualIcon(item.crop_name);
            const soilBarWidth = Math.max(10, Math.min(100, item.soil_suitability_score || 50));
            const soilScoreColor = item.soil_suitability_score >= 80 ? "#10b981" : (item.soil_suitability_score >= 60 ? "#0284c7" : (item.soil_suitability_score >= 40 ? "#f59e0b" : "#ef4444"));

            let highlightsHtml = "";
            if (Array.isArray(item.recommendation_reasons) && item.recommendation_reasons.length > 0) {
                highlightsHtml = `
                    <div class="rec-detail-section">
                        <h4>💡 <span data-i18n="reasons_benefits_lbl">${t("reasons_benefits_lbl", "Agronomic Highlights & Reasons")}</span></h4>
                        <ul class="rec-detail-list">
                            ${item.recommendation_reasons.map(r => `<li>${escapeHtml(r)}</li>`).join("")}
                        </ul>
                    </div>
                `;
            }

            let alternativesHtml = "";
            if (Array.isArray(item.alternatives) && item.alternatives.length > 0) {
                alternativesHtml = `
                    <div class="rec-detail-section">
                        <h4>🔄 <span data-i18n="alternatives_lbl">${t("alternatives_lbl", "Alternative Crops")}</span></h4>
                        <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:6px;">
                            ${item.alternatives.map(a => `<span class="rec-alt-chip" style="font-size:12px; padding:4px 10px; border-color:#cbd5e1; color:#334155; background:#f8fafc;">🌿 ${escapeHtml(a)}</span>`).join("")}
                        </div>
                    </div>
                `;
            }

            bodyElem.innerHTML = `
                <div style="display:flex; align-items:center; gap:14px; margin-bottom:18px; padding-bottom:14px; border-bottom:1px solid #f1f5f9;">
                    <div class="rec-crop-icon" style="font-size:32px; width:52px; height:52px;">${icon}</div>
                    <div>
                        <div style="font-size:18px; font-weight:700; color:#0f172a;">${escapeHtml(item.crop_name)}</div>
                        <div style="font-size:13px; color:#64748b; font-style:italic;">${escapeHtml(item.scientific_name)} — <span style="font-style:normal; font-weight:600;">Family: ${escapeHtml(item.family)}</span></div>
                        <div style="font-size:12px; color:#059669; font-weight:600; margin-top:2px;">Season: ${escapeHtml(item.season)} | Sowing: ${escapeHtml(item.sowing_window)}</div>
                    </div>
                </div>

                <!-- Soil Suitability Section -->
                <div class="rec-detail-section" style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:14px; margin-bottom:16px;">
                    <h4>🌱 <span data-i18n="soil_compatibility_lbl">${t("soil_compatibility_lbl", "Soil Compatibility")}</span> — <strong style="color:${soilScoreColor};">${escapeHtml(item.soil_compatibility)} (${item.soil_suitability_score}%)</strong></h4>
                    <div style="background:#e2e8f0; height:8px; border-radius:4px; overflow:hidden; margin:8px 0 10px 0;">
                        <div style="background:${soilScoreColor}; width:${soilBarWidth}%; height:100%; border-radius:4px;"></div>
                    </div>
                    <p style="margin:0; font-size:12px; color:#334155; line-height:1.5;">${escapeHtml(item.soil_compatibility_reason || "")}</p>
                </div>

                <!-- Crop Rotation & Health Section -->
                <div class="rec-detail-section" style="background:${item.is_rotation_hazard ? '#fff1f2' : '#f0fdf4'}; border:1px solid ${item.is_rotation_hazard ? '#fecdd3' : '#bbf7d0'}; border-radius:10px; padding:14px; margin-bottom:16px;">
                    <h4 style="color:${item.is_rotation_hazard ? '#9f1239' : '#166534'};">🔄 <span data-i18n="rotational_context_lbl">${t("rotational_context_lbl", "Crop Rotation Context")}</span> — <span>${escapeHtml(item.rotation_status)}</span></h4>
                    <p style="margin:0; font-size:12px; color:${item.is_rotation_hazard ? '#881337' : '#14532d'}; line-height:1.5;">
                        ${escapeHtml(item.rotation_notes || (item.is_legume ? "Nitrogen-fixing legume pulse crop enriching soil fertility." : "Standard rotation crop pattern."))}
                    </p>
                </div>

                <!-- Agronomic Highlights & Best Practices -->
                ${highlightsHtml}

                <!-- Alternative Crops -->
                ${alternativesHtml}
            `;
        }

        // Connect modal add to plan button
        const btnModalAddToPlan = document.getElementById("btnModalAddToPlan");
        if (btnModalAddToPlan) {
            btnModalAddToPlan.onclick = () => {
                openCreateModalFromRecommendation(idx);
            };
        }

        if (modal) modal.classList.add("open");
    }

    function closeRecommendationDetailsModal() {
        const modal = document.getElementById("recDetailsModal");
        if (modal) modal.classList.remove("open");
        currentDetailCrop = null;
    }

    function calculateSuggestedDates(crop) {
        const now = new Date();
        const currentYear = now.getFullYear();
        const currentMonth = now.getMonth() + 1;

        let sowingYear = currentYear;
        let sowingMonth = 6;
        let sowingDay = 20;

        if (crop.season === "Kharif") {
            sowingMonth = 6;
            sowingDay = 20;
            if (currentMonth > 8) sowingYear += 1;
        } else if (crop.season === "Rabi") {
            sowingMonth = 10;
            sowingDay = 25;
            if (currentMonth > 12 || (currentMonth >= 1 && currentMonth < 6)) {
                if (currentMonth >= 1 && currentMonth < 6) sowingYear = currentYear - 1;
            }
        } else if (crop.season === "Zaid") {
            sowingMonth = 2;
            sowingDay = 15;
            if (currentMonth > 4) sowingYear += 1;
        }

        const pad = (n) => String(n).padStart(2, "0");
        const sowingDateStr = `${sowingYear}-${pad(sowingMonth)}-${pad(sowingDay)}`;

        const sowingObj = new Date(sowingYear, sowingMonth - 1, sowingDay);
        const durationDays = crop.duration_days_min || 90;
        const harvestObj = new Date(sowingObj.getTime() + durationDays * 24 * 60 * 60 * 1000);
        const harvestDateStr = `${harvestObj.getFullYear()}-${pad(harvestObj.getMonth() + 1)}-${pad(harvestObj.getDate())}`;

        return { sowingDateStr, harvestDateStr, sowingYear };
    }

    function openCreateModalFromRecommendation(idxOrCrop) {
        const crop = typeof idxOrCrop === "number" ? allRecommendations[idxOrCrop] : idxOrCrop;
        if (!crop) return;

        const confirmMsg = t("confirm_add_rec_to_plan", "Pre-fill new crop plan with this recommended crop? You can review and adjust all dates, land area, and field details before saving.");
        if (!confirm(confirmMsg)) {
            return;
        }

        // Close details modal if open
        closeRecommendationDetailsModal();

        const form = document.getElementById("cropPlanForm");
        if (form) form.reset();

        document.getElementById("cropPlanId").value = "";
        document.getElementById("cropPlanModalTitle").textContent = t("title_create_from_rec", "Create Crop Plan (From Recommendation)");

        const { sowingDateStr, harvestDateStr, sowingYear } = calculateSuggestedDates(crop);

        document.getElementById("planCropName").value = crop.crop_name || "";
        document.getElementById("planVariety").value = crop.variety || "";
        document.getElementById("planSeason").value = crop.season || "Kharif";
        document.getElementById("planYear").value = sowingYear;
        document.getElementById("planStatus").value = "Planned";

        // Assign farm if available
        const planFarmSelect = document.getElementById("planFarmSelect");
        if (planFarmSelect) {
            if (recommendationContext && recommendationContext.farm_id) {
                planFarmSelect.value = recommendationContext.farm_id;
            } else if (contextFarms.length > 0) {
                planFarmSelect.value = contextFarms[0].id;
            }
        }

        // Land Area default
        const targetFarm = contextFarms.find(f => String(f.id) === String(planFarmSelect?.value));
        if (targetFarm) {
            document.getElementById("planLandArea").value = targetFarm.total_area || "";
            document.getElementById("planAreaUnit").value = targetFarm.area_unit || "Acres";
            document.getElementById("planFieldLocation").value = targetFarm.location || "";
        }

        document.getElementById("planSowingDate").value = sowingDateStr;
        document.getElementById("planHarvestDate").value = harvestDateStr;

        document.getElementById("planNotes").value = `Recommended based on ${crop.season} season and ${crop.soil_compatibility} soil match (${crop.soil_suitability_score}% suitability). Botanical Family: ${crop.family}.`;

        const modal = document.getElementById("cropPlanModal");
        if (modal) modal.classList.add("open");

        showToast(t("rec_added_prefill_toast", "Crop plan pre-filled with recommended crop details. Please customize land area and dates, then click Save."), "info");
    }

    function resetRecommendationFilters() {
        selectedRecSeason = "all";
        selectedRecCompatibility = "all";

        const seasonBtns = document.querySelectorAll("#recSeasonTabs .rec-season-btn");
        seasonBtns.forEach(btn => {
            if (btn.dataset.season === "all") {
                btn.classList.add("active");
            } else {
                btn.classList.remove("active");
            }
        });

        const filterCompat = document.getElementById("recFilterCompatibility");
        if (filterCompat) filterCompat.value = "all";

        loadRecommendations();
    }

    /**
     * Crop Planning Calendar (Feature Upgrade 9 - Phase 3 Part 1)
     */
    function formatDateIso(d) {
        if (!d) return "";
        const pad = (n) => String(n).padStart(2, "0");
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    }

    async function loadCropCalendar() {
        const bodyEl = document.getElementById("cropCalBody");
        if (bodyEl) {
            bodyEl.innerHTML = `
                <div class="crop-cal-loading" style="padding: 40px 20px; text-align: center;">
                    <div class="spinner" style="margin: 0 auto 12px auto;"></div>
                    <p data-i18n="loading_crop_calendar">${t("loading_crop_calendar", "Loading crop planning calendar...")}</p>
                </div>
            `;
        }

        const token = getAuthToken();
        if (!token) return;

        const params = new URLSearchParams();
        params.append("view", calView);

        if (calView === "week") {
            params.append("date", formatDateIso(calRefDate));
        } else {
            params.append("year", calYear);
            params.append("month", calMonth);
        }

        if (calFilterFarm && calFilterFarm !== "all") {
            params.append("farm_id", calFilterFarm);
        }
        if (calFilterSeason && calFilterSeason !== "all") {
            params.append("season", calFilterSeason);
        }
        if (calFilterCrop && calFilterCrop !== "all") {
            params.append("crop", calFilterCrop);
        }

        try {
            const res = await fetch(`/api/crop-plans/calendar?${params.toString()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.status === 401) {
                console.warn("Session expired fetching crop calendar");
                return;
            }
            const data = await parseJsonSafe(res);
            if (data.status === "success") {
                calData = data;
                renderCropCalendarUI();
            } else {
                renderCalendarError(data.message || t("error_loading_calendar", "Failed to load crop calendar."));
            }
        } catch (err) {
            console.error("Error loading crop calendar:", err);
            renderCalendarError(t("error_loading_calendar", "Failed to load crop calendar. Please check your connection and try again."));
        }
    }

    function renderCalendarError(msg) {
        const bodyEl = document.getElementById("cropCalBody");
        if (!bodyEl) return;
        bodyEl.innerHTML = `
            <div class="rec-empty-state" style="border-color:#fca5a5; background:#fef2f2; margin: 20px 0;">
                <div class="rec-empty-icon">⚠️</div>
                <h4 class="rec-empty-title" style="color:#991b1b;">${t("error_loading_calendar", "Unable to Load Calendar")}</h4>
                <p class="rec-empty-msg" style="color:#b91c1c;">${escapeHtml(msg)}</p>
                <button type="button" class="btn-farm-action btn-refresh-cal" onclick="CropPlanning.loadCropCalendar()">
                    🔄 ${t("btn_retry", "Retry")}
                </button>
            </div>
        `;
    }

    function renderCropCalendarUI() {
        if (!calData) return;

        // 1. Update Navigation Period Label
        const periodLabel = document.getElementById("cropCalPeriodLabel");
        if (periodLabel) {
            if (calView === "week") {
                const startD = calData.start_date;
                const endD = calData.end_date;
                periodLabel.textContent = `${startD}  ➔  ${endD}`;
            } else {
                const monthKeys = [
                    "month_jan", "month_feb", "month_mar", "month_apr", "month_may", "month_jun",
                    "month_jul", "month_aug", "month_sep", "month_oct", "month_nov", "month_dec"
                ];
                const localizedMonth = t(monthKeys[calMonth - 1], calData.month_name || "Month");
                periodLabel.textContent = `${localizedMonth} ${calYear}`;
            }
        }

        // 2. Render Month or Week View
        if (calView === "week") {
            renderWeekCalendar();
        } else {
            renderMonthCalendar();
        }

        // 3. Render Selected Day Detail if active
        if (selectedCalDay) {
            const dayObj = (calData.days || []).find(d => d.date === selectedCalDay);
            if (dayObj) {
                renderDayDetailDrawer(dayObj);
            } else {
                const detailEl = document.getElementById("cropCalDayDetail");
                if (detailEl) detailEl.style.display = "none";
            }
        } else {
            const detailEl = document.getElementById("cropCalDayDetail");
            if (detailEl) detailEl.style.display = "none";
        }
    }

    function renderMonthCalendar() {
        const bodyEl = document.getElementById("cropCalBody");
        if (!bodyEl) return;

        const weekdayKeys = ["weekday_sun", "weekday_mon", "weekday_tue", "weekday_wed", "weekday_thu", "weekday_fri", "weekday_sat"];
        const weekdayDefaults = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

        let html = `<div class="crop-month-grid">`;

        // Weekday Headers
        weekdayDefaults.forEach((wDef, idx) => {
            html += `<div class="cal-weekday-header">${escapeHtml(t(weekdayKeys[idx], wDef))}</div>`;
        });

        // Compute day of week for the 1st day of the month
        const firstDayObj = new Date(calYear, calMonth - 1, 1);
        const startDayOfWeek = firstDayObj.getDay(); // 0 = Sun, 1 = Mon ... 6 = Sat

        // Padding cells for previous month
        const prevMonthLastDate = new Date(calYear, calMonth - 1, 0).getDate();
        for (let i = startDayOfWeek - 1; i >= 0; i--) {
            html += `
                <div class="crop-cal-day-cell other-month">
                    <div class="day-cell-top">
                        <span class="day-cell-num">${prevMonthLastDate - i}</span>
                    </div>
                </div>
            `;
        }

        // Days of current month
        (calData.days || []).forEach(day => {
            const isToday = day.is_today;
            const isSelected = (day.date === selectedCalDay);
            let cellClasses = "crop-cal-day-cell";
            if (isToday) cellClasses += " is-today";
            if (isSelected) cellClasses += " selected";

            let eventsHtml = "";

            // Sowing events
            (day.sowing_events || []).forEach(e => {
                eventsHtml += `
                    <span class="cal-event-pill event-sowing" title="${escapeHtml(e.label)} (${escapeHtml(e.farm_name || '')})" onclick="event.stopPropagation(); CropPlanning.openPlanDetailModal(${e.plan_id});">
                        🌱 ${escapeHtml(e.crop_name)}
                    </span>
                `;
            });

            // Harvest events
            (day.harvest_events || []).forEach(e => {
                eventsHtml += `
                    <span class="cal-event-pill event-harvest" title="${escapeHtml(e.label)} (${escapeHtml(e.farm_name || '')})" onclick="event.stopPropagation(); CropPlanning.openPlanDetailModal(${e.plan_id});">
                        🌾 ${escapeHtml(e.crop_name)}
                    </span>
                `;
            });

            // Active growing crops chip
            const growingCount = (day.growing_crops || []).length;
            if (growingCount > 0) {
                eventsHtml += `
                    <span class="cal-event-pill event-growing-chip" title="${growingCount} active growing crops">
                        🌿 ${growingCount} ${t("cal_growing_status", "Growing")}
                    </span>
                `;
            }

            // Reminders pill if day has reminders
            const dayReminders = day.reminders || [];
            if (dayReminders.length > 0) {
                const remCount = dayReminders.length;
                const remTitles = dayReminders.map(r => r.title).join(" | ");
                const hasPending = day.has_pending_reminders;
                eventsHtml += `
                    <span class="cal-event-pill event-reminder-chip ${hasPending ? 'has-pending' : 'all-done'}" title="${escapeHtml(remTitles)}">
                        ${hasPending ? '⏰' : '✅'} ${remCount} ${remCount > 1 ? t("lbl_reminders_plural", "Reminders") : t("lbl_reminder_singular", "Reminder")}
                    </span>
                `;
            }

            html += `
                <div class="${cellClasses}" data-date="${day.date}" onclick="CropPlanning.selectCalendarDay('${day.date}')">
                    <div class="day-cell-top">
                        <span class="day-cell-num">${day.day}</span>
                    </div>
                    <div class="day-cell-chips">
                        ${eventsHtml}
                    </div>
                </div>
            `;
        });

        // Padding cells for next month to complete the row
        const totalRendered = startDayOfWeek + (calData.days || []).length;
        const remainder = (7 - (totalRendered % 7)) % 7;
        for (let i = 1; i <= remainder; i++) {
            html += `
                <div class="crop-cal-day-cell other-month">
                    <div class="day-cell-top">
                        <span class="day-cell-num">${i}</span>
                    </div>
                </div>
            `;
        }

        html += `</div>`;
        bodyEl.innerHTML = html;
    }

    function renderWeekCalendar() {
        const bodyEl = document.getElementById("cropCalBody");
        if (!bodyEl) return;

        const weekdayKeys = ["weekday_mon", "weekday_tue", "weekday_wed", "weekday_thu", "weekday_fri", "weekday_sat", "weekday_sun"];
        const weekdayDefaults = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

        let html = `<div class="crop-week-grid">`;

        (calData.days || []).forEach((day, idx) => {
            const isToday = day.is_today;
            let colClasses = "crop-week-col";
            if (isToday) colClasses += " is-today";

            const dayName = t(weekdayKeys[day.weekday !== undefined ? day.weekday : idx], weekdayDefaults[day.weekday !== undefined ? day.weekday : idx]);

            let eventsHtml = "";

            // Sowing Cards
            (day.sowing_events || []).forEach(e => {
                eventsHtml += `
                    <div class="week-event-card card-sowing" onclick="CropPlanning.openPlanDetailModal(${e.plan_id})">
                        <div class="week-card-title">🌱 ${escapeHtml(e.crop_name)} ${e.variety ? `<small>(${escapeHtml(e.variety)})</small>` : ""}</div>
                        <div class="week-card-farm">🏡 ${escapeHtml(e.farm_name || "General Farm")} • ${escapeHtml(e.season)}</div>
                        <div style="font-size:10px; font-weight:700; margin-top:3px; color:#065f46;">${t("sowing_milestone_lbl", "Planned Sowing")}</div>
                    </div>
                `;
            });

            // Harvest Cards
            (day.harvest_events || []).forEach(e => {
                eventsHtml += `
                    <div class="week-event-card card-harvest" onclick="CropPlanning.openPlanDetailModal(${e.plan_id})">
                        <div class="week-card-title">🌾 ${escapeHtml(e.crop_name)} ${e.variety ? `<small>(${escapeHtml(e.variety)})</small>` : ""}</div>
                        <div class="week-card-farm">🏡 ${escapeHtml(e.farm_name || "General Farm")} • ${escapeHtml(e.season)}</div>
                        <div style="font-size:10px; font-weight:700; margin-top:3px; color:#92400e;">${t("harvest_milestone_lbl", "Expected Harvest")}</div>
                    </div>
                `;
            });

            // Growing Cards
            (day.growing_crops || []).forEach(g => {
                eventsHtml += `
                    <div class="week-event-card card-growing" onclick="CropPlanning.openPlanDetailModal(${g.plan_id})">
                        <div class="week-card-title">🌿 ${escapeHtml(g.crop_name)}</div>
                        <div class="week-card-farm">🏡 ${escapeHtml(g.farm_name || "General Farm")}</div>
                        <div style="display:flex; justify-content:space-between; font-size:10px; margin-top:3px;">
                            <span>Day ${g.days_growing} of ${g.total_duration}</span>
                            <span style="font-weight:700;">${g.progress_pct}%</span>
                        </div>
                        <div class="crop-growing-bar-wrap">
                            <div class="crop-growing-bar-fill" style="width: ${g.progress_pct}%;"></div>
                        </div>
                    </div>
                `;
            });

            // Reminder Cards in Week View
            (day.reminders || []).forEach(r => {
                const isPending = (r.status === "pending");
                eventsHtml += `
                    <div class="week-event-card card-reminder ${isPending ? 'rem-pending' : 'rem-done'}" onclick="CropPlanning.filterRemindersByPlan(${r.plan_id})">
                        <div class="week-card-title">${isPending ? '⏰' : '✅'} ${escapeHtml(r.title)}</div>
                        <div class="week-card-farm">🏡 ${escapeHtml(r.farm_name || "General Farm")} • ${escapeHtml(r.crop_name)}</div>
                        <div style="font-size:10px; font-weight:700; margin-top:3px; color:#6d28d9;">
                            ${r.is_estimated ? '📅 ' + t("lbl_estimated_stage", "Estimated Stage") : t("lbl_milestone", "Milestone")} (${escapeHtml(r.status)})
                        </div>
                    </div>
                `;
            });

            if ((day.sowing_events || []).length === 0 && (day.harvest_events || []).length === 0 && (day.growing_crops || []).length === 0 && (day.reminders || []).length === 0) {
                eventsHtml = `<div style="font-size:11px; color:#94a3b8; text-align:center; padding:18px 4px;">—</div>`;
            }

            html += `
                <div class="${colClasses}">
                    <div class="week-col-header">
                        <div class="week-col-dayname">${escapeHtml(dayName)}</div>
                        <div class="week-col-date">${day.date.split("-")[2]}</div>
                    </div>
                    <div class="week-col-events">
                        ${eventsHtml}
                    </div>
                </div>
            `;
        });

        html += `</div>`;
        bodyEl.innerHTML = html;
    }

    function selectCalendarDay(dateStr) {
        selectedCalDay = (selectedCalDay === dateStr) ? null : dateStr;
        renderCropCalendarUI();
    }

    function renderDayDetailDrawer(dayData) {
        const detailEl = document.getElementById("cropCalDayDetail");
        if (!detailEl) return;

        detailEl.style.display = "block";

        const sowingList = dayData.sowing_events || [];
        const harvestList = dayData.harvest_events || [];
        const growingList = dayData.growing_crops || [];

        let sectionsHtml = "";

        if (sowingList.length > 0) {
            sectionsHtml += `
                <div class="day-detail-box" style="border-left: 3px solid #10b981;">
                    <h5 style="color:#065f46;">🌱 ${t("sowing_milestone_lbl", "Planned Sowing Milestones")}</h5>
                    <div class="day-detail-list">
                        ${sowingList.map(s => `
                            <div class="day-detail-item">
                                <div>
                                    <div class="day-detail-item-title">${escapeHtml(s.crop_name)} ${s.variety ? `<small>(${escapeHtml(s.variety)})</small>` : ""}</div>
                                    <div class="day-detail-item-sub">🏡 ${escapeHtml(s.farm_name || "General Farm")} • ${escapeHtml(s.season)} • ${s.land_area} ${escapeHtml(s.area_unit || "Acres")}</div>
                                </div>
                                <button type="button" class="btn-view-plan-pill" onclick="CropPlanning.openPlanDetailModal(${s.plan_id})">
                                    ${t("view_details", "Details")}
                                </button>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `;
        }

        if (harvestList.length > 0) {
            sectionsHtml += `
                <div class="day-detail-box" style="border-left: 3px solid #f59e0b;">
                    <h5 style="color:#92400e;">🌾 ${t("harvest_milestone_lbl", "Expected Harvest Milestones")}</h5>
                    <div class="day-detail-list">
                        ${harvestList.map(h => `
                            <div class="day-detail-item">
                                <div>
                                    <div class="day-detail-item-title">${escapeHtml(h.crop_name)} ${h.variety ? `<small>(${escapeHtml(h.variety)})</small>` : ""}</div>
                                    <div class="day-detail-item-sub">🏡 ${escapeHtml(h.farm_name || "General Farm")} • ${escapeHtml(h.season)} • ${h.land_area} ${escapeHtml(h.area_unit || "Acres")}</div>
                                </div>
                                <button type="button" class="btn-view-plan-pill" onclick="CropPlanning.openPlanDetailModal(${h.plan_id})">
                                    ${t("view_details", "Details")}
                                </button>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `;
        }

        if (growingList.length > 0) {
            sectionsHtml += `
                <div class="day-detail-box" style="border-left: 3px solid #0284c7;">
                    <h5 style="color:#075985;">🌿 ${t("active_growing_crops_lbl", "Active Growing Crops in Field")}</h5>
                    <div class="day-detail-list">
                        ${growingList.map(g => `
                            <div class="day-detail-item">
                                <div>
                                    <div class="day-detail-item-title">${escapeHtml(g.crop_name)}</div>
                                    <div class="day-detail-item-sub">🏡 ${escapeHtml(g.farm_name || "General Farm")} • Sown ${escapeHtml(g.sowing_date)} • ${g.days_growing} days in ground (${g.progress_pct}%)</div>
                                </div>
                                <button type="button" class="btn-view-plan-pill" onclick="CropPlanning.openPlanDetailModal(${g.plan_id})">
                                    ${t("view_details", "Details")}
                                </button>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `;
        }

        const remindersList = dayData.reminders || [];
        if (remindersList.length > 0) {
            sectionsHtml += `
                <div class="day-detail-box" style="border-left: 3px solid #8b5cf6;">
                    <h5 style="color:#6d28d9;">⏰ ${t("crop_reminders_title", "Crop Reminders & Advisories")}</h5>
                    <div class="day-detail-list">
                        ${remindersList.map(r => {
                            const isPending = (r.status === "pending");
                            const badgeClass = r.status === "completed" ? "rel-badge-completed" : (r.status === "dismissed" ? "rel-badge-dismissed" : "rel-badge-today");
                            return `
                                <div class="day-detail-item" style="flex-direction:column; align-items:flex-start; gap:6px;">
                                    <div style="display:flex; justify-content:space-between; width:100%; align-items:center;">
                                        <div class="day-detail-item-title">${escapeHtml(r.title)}</div>
                                        <span class="rem-relative-badge ${badgeClass}">${escapeHtml(r.status)}</span>
                                    </div>
                                    <div class="day-detail-item-sub">🏡 ${escapeHtml(r.farm_name || "General Farm")} • ${escapeHtml(r.crop_name)} ${r.variety ? `(${escapeHtml(r.variety)})` : ""}</div>
                                    ${r.guidance ? `<div class="reminder-guidance-box" style="width:100%; font-size:11px; margin-top:4px;">${escapeHtml(r.guidance)}</div>` : ""}
                                    <div style="display:flex; gap:6px; margin-top:4px; align-self:flex-end;">
                                        ${isPending ? `
                                            <button type="button" class="btn-rem-action btn-rem-complete" style="font-size:11px; padding:3px 8px;" onclick="CropPlanning.updateReminderStatus(${r.id}, 'completed')">
                                                ✓ ${t("btn_mark_completed", "Complete")}
                                            </button>
                                            <button type="button" class="btn-rem-action btn-rem-dismiss" style="font-size:11px; padding:3px 8px;" onclick="CropPlanning.updateReminderStatus(${r.id}, 'dismissed')">
                                                ✕ ${t("btn_dismiss", "Dismiss")}
                                            </button>
                                            <button type="button" class="btn-rem-action btn-rem-activity" style="font-size:11px; padding:3px 8px;" onclick="CropPlanning.addReminderToActivity(${r.id})">
                                                📋 ${t("btn_add_to_activity", "Add to Tasks")}
                                            </button>
                                        ` : `
                                            <button type="button" class="btn-rem-action btn-rem-reopen" style="font-size:11px; padding:3px 8px;" onclick="CropPlanning.updateReminderStatus(${r.id}, 'pending')">
                                                ↺ ${t("btn_reopen", "Reopen")}
                                            </button>
                                        `}
                                    </div>
                                </div>
                            `;
                        }).join("")}
                    </div>
                </div>
            `;
        }

        if (sowingList.length === 0 && harvestList.length === 0 && growingList.length === 0 && remindersList.length === 0) {
            sectionsHtml = `
                <p style="margin:0; font-size:13px; color:#64748b;">
                    ${t("no_events_on_day", "No planned sowing, harvest, active growing crops or reminders on this date.")}
                </p>
            `;
        }

        detailEl.innerHTML = `
            <div class="cal-day-detail-header">
                <h4>📅 ${t("selected_date_plans", "Crop Plans for")} ${dayData.date}</h4>
                <button type="button" class="btn-close-day-detail" onclick="CropPlanning.selectCalendarDay(null)">✕</button>
            </div>
            <div class="day-detail-sections-grid">
                ${sectionsHtml}
            </div>
        `;
    }

    async function openPlanDetailModal(planId) {
        let plan = (calData && calData.plans) ? calData.plans.find(p => p.id === planId) : null;
        if (!plan) {
            plan = cropPlans.find(p => p.id === planId) || upcomingPlans.find(p => p.id === planId);
        }

        if (!plan) {
            const token = getAuthToken();
            if (!token) return;
            try {
                const res = await fetch(`/api/crop-plans/${planId}`, {
                    headers: { "Authorization": `Bearer ${token}` }
                });
                if (res.ok) {
                    const data = await parseJsonSafe(res);
                    if (data.status === "success" && data.plan) {
                        plan = data.plan;
                    }
                }
            } catch (e) {
                console.error("Error fetching plan detail:", e);
            }
        }

        if (!plan) {
            showToast("Failed to load plan details", "error");
            return;
        }

        const modal = document.getElementById("cropPlanDetailModal");
        const titleEl = document.getElementById("planDetailCropTitle");
        const statusBadge = document.getElementById("planDetailStatusBadge");
        const bodyEl = document.getElementById("planDetailModalBody");
        const editBtn = document.getElementById("btnEditPlanFromDetail");

        if (titleEl) {
            titleEl.textContent = `${plan.crop_name} ${plan.variety ? `(${plan.variety})` : ""}`;
        }
        if (statusBadge) {
            statusBadge.textContent = plan.status || "Planned";
            const badgeClass = STATUS_BADGE_CLASS[plan.status] || "badge-status-planned";
            statusBadge.className = `plan-status-pill ${badgeClass}`;
        }

        if (bodyEl) {
            bodyEl.innerHTML = `
                <div class="plan-info-grid">
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="lbl_filter_farm">Farm / Field</span>
                        <span class="plan-info-val">🏡 ${escapeHtml(plan.farm_name || "General Farm")}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="lbl_season">Season & Year</span>
                        <span class="plan-info-val">${escapeHtml(plan.season)} (${plan.planning_year || ""})</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="sowing_milestone_lbl">Planned Sowing Date</span>
                        <span class="plan-info-val" style="color:#059669;">🌱 ${escapeHtml(plan.planned_sowing_date || "—")}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="harvest_milestone_lbl">Expected Harvest Date</span>
                        <span class="plan-info-val" style="color:#d97706;">🌾 ${escapeHtml(plan.expected_harvest_date || "—")}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="lbl_land_area">Land Area</span>
                        <span class="plan-info-val">📐 ${plan.land_area} ${escapeHtml(plan.area_unit || "Acres")}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label" data-i18n="lbl_field_location">Field Location</span>
                        <span class="plan-info-val">📍 ${escapeHtml(plan.field_location || plan.farm_location || "—")}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label">Target Yield</span>
                        <span class="plan-info-val">${plan.target_yield ? `${plan.target_yield} ${escapeHtml(plan.yield_unit || "")}` : "—"}</span>
                    </div>
                    <div class="plan-info-item">
                        <span class="plan-info-label">Estimated Budget</span>
                        <span class="plan-info-val">${plan.estimated_budget ? `₹${Number(plan.estimated_budget).toLocaleString("en-IN")}` : "—"}</span>
                    </div>
                </div>

                ${plan.notes ? `
                    <div style="background:#f8fafc; border:1px solid #f1f5f9; border-radius:8px; padding:10px 14px; margin-top:12px;">
                        <span class="plan-info-label" style="display:block; margin-bottom:4px;">Notes</span>
                        <p style="margin:0; font-size:12px; color:#334155; line-height:1.5;">${escapeHtml(plan.notes)}</p>
                    </div>
                ` : ""}
            `;
        }

        if (editBtn) {
            editBtn.onclick = () => {
                closePlanDetailModal();
                openEditModal(plan.id);
            };
        }

        if (modal) modal.classList.add("open");
    }

    function closePlanDetailModal() {
        const modal = document.getElementById("cropPlanDetailModal");
        if (modal) modal.classList.remove("open");
    }

    function navigateCalendar(direction) {
        if (calView === "week") {
            if (direction === "prev") {
                calRefDate = new Date(calRefDate.getTime() - 7 * 24 * 60 * 60 * 1000);
            } else if (direction === "next") {
                calRefDate = new Date(calRefDate.getTime() + 7 * 24 * 60 * 60 * 1000);
            } else if (direction === "today") {
                calRefDate = new Date();
                calYear = calRefDate.getFullYear();
                calMonth = calRefDate.getMonth() + 1;
            }
        } else {
            if (direction === "prev") {
                calMonth -= 1;
                if (calMonth < 1) {
                    calMonth = 12;
                    calYear -= 1;
                }
            } else if (direction === "next") {
                calMonth += 1;
                if (calMonth > 12) {
                    calMonth = 1;
                    calYear += 1;
                }
            } else if (direction === "today") {
                const now = new Date();
                calYear = now.getFullYear();
                calMonth = now.getMonth() + 1;
                calRefDate = new Date();
            }
        }
        selectedCalDay = null;
        loadCropCalendar();
    }

    /**
     * Smart Crop Reminders Controller (Feature Upgrade 9 - Phase 3 Parts 2 & 3)
     */
    let remindersData = [];
    let reminderCounts = { total: 0, upcoming: 0, today: 0, overdue: 0, completed: 0, dismissed: 0 };
    let remFilterStatus = "all";
    let remFilterType = "all";
    let remFilterPlan = "all";

    async function loadCropReminders() {
        const listContainer = document.getElementById("cropRemindersList");
        if (listContainer) {
            listContainer.innerHTML = `
                <div class="plans-loading-state" style="padding: 24px; text-align: center;">
                    <div class="smart-spinner"></div>
                    <p>${t("loading_crop_reminders", "Loading crop reminders...")}</p>
                </div>
            `;
        }

        const token = getAuthToken();
        if (!token) return;

        const params = new URLSearchParams();
        if (remFilterStatus && remFilterStatus !== "all") params.append("status", remFilterStatus);
        if (remFilterType && remFilterType !== "all") params.append("type", remFilterType);
        if (remFilterPlan && remFilterPlan !== "all") params.append("plan_id", remFilterPlan);

        try {
            const res = await fetch(`/api/crop-plans/reminders?${params.toString()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const data = await parseJsonSafe(res);
                if (data.status === "success") {
                    remindersData = data.reminders || [];
                    reminderCounts = data.counts || reminderCounts;
                    updateRemindersKPIs();
                    renderCropRemindersUI();
                    updateDashboardReminderWidgets();
                }
            } else {
                if (listContainer) {
                    listContainer.innerHTML = `<div class="plan-error-state"><p>⚠️ Failed to load crop reminders.</p></div>`;
                }
            }
        } catch (err) {
            console.error("Error loading crop reminders:", err);
            if (listContainer) {
                listContainer.innerHTML = `<div class="plan-error-state"><p>⚠️ Network error loading reminders.</p></div>`;
            }
        }
    }

    function updateRemindersKPIs() {
        const kTotal = document.getElementById("kpiTotalReminders");
        const kUpcoming = document.getElementById("kpiUpcomingReminders");
        const kToday = document.getElementById("kpiTodayReminders");
        const kOverdue = document.getElementById("kpiOverdueReminders");
        const kCompleted = document.getElementById("kpiCompletedReminders");

        if (kTotal) kTotal.textContent = reminderCounts.total || 0;
        if (kUpcoming) kUpcoming.textContent = reminderCounts.upcoming || 0;
        if (kToday) kToday.textContent = reminderCounts.today || 0;
        if (kOverdue) kOverdue.textContent = reminderCounts.overdue || 0;
        if (kCompleted) kCompleted.textContent = reminderCounts.completed || 0;
    }

    function updateDashboardReminderWidgets() {
        const bannerBadge = document.getElementById("bannerRemindersCountBadge");
        const activeCount = (reminderCounts.today || 0) + (reminderCounts.overdue || 0) + (reminderCounts.upcoming || 0);
        if (bannerBadge) {
            if (activeCount > 0) {
                bannerBadge.textContent = activeCount;
                bannerBadge.style.display = "inline-block";
            } else {
                bannerBadge.style.display = "none";
            }
        }

        const strip = document.getElementById("dashboardReminderStrip");
        const stripText = document.getElementById("dashboardReminderStripText");
        if (strip && stripText) {
            const urgentCount = (reminderCounts.today || 0) + (reminderCounts.overdue || 0);
            if (urgentCount > 0) {
                stripText.textContent = `${urgentCount} crop milestone reminder${urgentCount > 1 ? 's' : ''} require attention (due today or overdue).`;
                strip.style.display = "flex";
            } else if (activeCount > 0) {
                stripText.textContent = `${activeCount} upcoming crop milestone reminders scheduled.`;
                strip.style.display = "flex";
            } else {
                strip.style.display = "none";
            }
        }
    }

    function renderCropRemindersUI() {
        const container = document.getElementById("cropRemindersList");
        if (!container) return;

        if (remindersData.length === 0) {
            container.innerHTML = `
                <div class="crop-plans-empty" style="padding: 24px;">
                    <div class="empty-illustration">⏰</div>
                    <h4>${t("no_crop_reminders_found", "No crop reminders found for the selected filters.")}</h4>
                    <p style="color:#64748b; font-size:0.88rem;">Create crop plans or adjust your filters to view scheduled sowing, harvest and growth stage reminders.</p>
                </div>
            `;
            return;
        }

        container.innerHTML = remindersData.map(r => {
            let cardStatusClass = "rem-upcoming";
            let relBadgeClass = "rel-badge-upcoming";
            if (r.status === "completed") {
                cardStatusClass = "rem-completed";
                relBadgeClass = "rel-badge-completed";
            } else if (r.status === "dismissed") {
                cardStatusClass = "rem-dismissed";
                relBadgeClass = "rel-badge-dismissed";
            } else if (r.is_overdue) {
                cardStatusClass = "rem-overdue";
                relBadgeClass = "rel-badge-overdue";
            } else if (r.is_today) {
                cardStatusClass = "rem-today";
                relBadgeClass = "rel-badge-today";
            }

            let typeBadgeClass = "badge-sowing";
            let typeLabel = "🌱 Sowing Milestone";
            if (r.milestone_type === "harvest") {
                typeBadgeClass = "badge-harvest";
                typeLabel = "🌾 Harvest Milestone";
            } else if (r.milestone_type === "vegetative") {
                typeBadgeClass = "badge-vegetative";
                typeLabel = "🌿 Vegetative Growth";
            } else if (r.milestone_type === "flowering") {
                typeBadgeClass = "badge-flowering";
                typeLabel = "🌸 Flowering Phase";
            } else if (r.milestone_type === "fruit_development") {
                typeBadgeClass = "badge-fruit";
                typeLabel = "🍎 Grain / Fruit Filling";
            }

            const isPending = (r.status === "pending");

            return `
                <div class="crop-reminder-card ${cardStatusClass}" id="remCard-${r.id}">
                    <div class="rem-card-header">
                        <div class="rem-card-tags">
                            <span class="rem-type-badge ${typeBadgeClass}">${typeLabel}</span>
                            ${r.is_estimated ? `<span class="badge-estimated-stage">📅 ${t("lbl_estimated_stage", "Estimated Stage")}</span>` : ""}
                        </div>
                        <span class="rem-relative-badge ${relBadgeClass}">${escapeHtml(r.relative_label || r.status)}</span>
                    </div>

                    <h4 class="rem-card-title">${escapeHtml(r.title)}</h4>

                    <div class="rem-card-meta">
                        <span>📅 <strong>${escapeHtml(r.due_date)}</strong></span>
                        <span>🏡 ${escapeHtml(r.farm_name || "General Farm")}</span>
                        <span>🌱 ${escapeHtml(r.crop_name)} ${r.variety ? `(${escapeHtml(r.variety)})` : ""}</span>
                        <span>🍂 ${escapeHtml(r.season)}</span>
                    </div>

                    ${r.description ? `<p class="rem-card-desc">${escapeHtml(r.description)}</p>` : ""}

                    ${r.guidance ? `
                        <div class="reminder-guidance-box">
                            <div class="guidance-box-header">💡 ${t("guidance_header", "General Agronomic Advice")}</div>
                            <div>${escapeHtml(r.guidance)}</div>
                        </div>
                    ` : ""}

                    <div class="rem-card-actions">
                        ${isPending ? `
                            <button type="button" class="btn-rem-action btn-rem-complete" onclick="CropPlanning.updateReminderStatus(${r.id}, 'completed')">
                                ✓ ${t("btn_mark_completed", "Complete")}
                            </button>
                            <button type="button" class="btn-rem-action btn-rem-dismiss" onclick="CropPlanning.updateReminderStatus(${r.id}, 'dismissed')">
                                ✕ ${t("btn_dismiss", "Dismiss")}
                            </button>
                            <button type="button" class="btn-rem-action btn-rem-activity" onclick="CropPlanning.addReminderToActivity(${r.id})">
                                📋 ${t("btn_add_to_activity", "Add to Tasks")}
                            </button>
                        ` : `
                            <button type="button" class="btn-rem-action btn-rem-reopen" onclick="CropPlanning.updateReminderStatus(${r.id}, 'pending')">
                                ↺ ${t("btn_reopen", "Reopen")}
                            </button>
                        `}
                    </div>
                </div>
            `;
        }).join("");
    }

    async function updateReminderStatus(reminderId, newStatus) {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/reminders/${reminderId}/status`, {
                method: "PATCH",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify({ status: newStatus })
            });

            if (res.ok) {
                const data = await parseJsonSafe(res);
                showToast(data.message || `Reminder marked as ${newStatus}.`, "success");
                // Synchronize both reminders and calendar
                await Promise.all([
                    loadCropReminders(),
                    loadCropCalendar()
                ]);
                // Refresh unread notifications count if available
                if (window.Notifications && typeof window.Notifications.loadUnreadCount === "function") {
                    window.Notifications.loadUnreadCount();
                }
            } else {
                showToast("Failed to update reminder status", "error");
            }
        } catch (err) {
            console.error("Error updating reminder status:", err);
            showToast("Network error updating reminder", "error");
        }
    }

    async function addReminderToActivity(reminderId) {
        const token = getAuthToken();
        if (!token) return;

        try {
            const res = await fetch(`/api/crop-plans/reminders/${reminderId}/add-to-activity`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                }
            });

            if (res.ok) {
                const data = await parseJsonSafe(res);
                showToast(data.message || "Added to Farm Activities!", "success");
            } else {
                showToast("Failed to add to activities", "error");
            }
        } catch (err) {
            console.error("Error adding reminder to activity:", err);
            showToast("Network error adding to activities", "error");
        }
    }

    async function openReminderSettingsModal() {
        const modal = document.getElementById("cropReminderSettingsModal");
        if (!modal) return;

        const token = getAuthToken();
        if (token) {
            try {
                const res = await fetch("/api/crop-plans/reminders/settings", {
                    headers: { "Authorization": `Bearer ${token}` }
                });
                if (res.ok) {
                    const data = await parseJsonSafe(res);
                    if (data.settings) {
                        const s = data.settings;
                        const sowDays = s.sowing_lead_days || [7, 1, 0];
                        const harDays = s.harvest_lead_days || [14, 7, 0];

                        document.querySelectorAll(".cb-sow-lead").forEach(cb => {
                            cb.checked = sowDays.includes(parseInt(cb.value, 10));
                        });
                        document.querySelectorAll(".cb-har-lead").forEach(cb => {
                            cb.checked = harDays.includes(parseInt(cb.value, 10));
                        });
                        const cbGrowth = document.getElementById("cbEnableGrowthStages");
                        if (cbGrowth) cbGrowth.checked = !!s.enable_growth_stages;
                        const cbRem = document.getElementById("cbEnableCropReminders");
                        if (cbRem) cbRem.checked = (s.enable_crop_reminders !== false);
                    }
                }
            } catch (err) {
                console.error("Error fetching reminder settings:", err);
            }
        }

        modal.classList.add("open");
    }

    function closeReminderSettingsModal() {
        const modal = document.getElementById("cropReminderSettingsModal");
        if (modal) modal.classList.remove("open");
    }

    async function saveReminderSettings() {
        const token = getAuthToken();
        if (!token) return;

        const sowDays = [];
        document.querySelectorAll(".cb-sow-lead:checked").forEach(cb => {
            sowDays.push(parseInt(cb.value, 10));
        });

        const harDays = [];
        document.querySelectorAll(".cb-har-lead:checked").forEach(cb => {
            harDays.push(parseInt(cb.value, 10));
        });

        const cbGrowth = document.getElementById("cbEnableGrowthStages");
        const enableGrowth = cbGrowth ? cbGrowth.checked : true;
        const cbRem = document.getElementById("cbEnableCropReminders");
        const enableRem = cbRem ? cbRem.checked : true;

        const payload = {
            sowing_lead_days: sowDays,
            harvest_lead_days: harDays,
            enable_growth_stages: enableGrowth,
            enable_crop_reminders: enableRem
        };

        try {
            const res = await fetch("/api/crop-plans/reminders/settings", {
                method: "PUT",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify(payload)
            });

            if (res.ok) {
                showToast("Reminder settings saved and milestones synchronized!", "success");
                closeReminderSettingsModal();
                await Promise.all([
                    loadCropReminders(),
                    loadCropCalendar()
                ]);
            } else {
                showToast("Failed to save reminder settings", "error");
            }
        } catch (err) {
            console.error("Error saving reminder settings:", err);
            showToast("Network error saving settings", "error");
        }
    }

    function filterRemindersByPlan(planId) {
        remFilterPlan = String(planId);
        const sel = document.getElementById("remFilterPlan");
        if (sel) sel.value = remFilterPlan;
        loadCropReminders();
        const container = document.getElementById("cropRemindersContainer");
        if (container) {
            container.scrollIntoView({ behavior: "smooth" });
        }
    }

    /**
     * Bind Event Listeners
     */
    function bindEvents() {
        // Season filter tabs
        const seasonTabs = document.querySelectorAll(".season-tab-btn");
        seasonTabs.forEach(btn => {
            btn.addEventListener("click", () => {
                seasonTabs.forEach(b => b.classList.remove("active"));
                btn.classList.add("active");
                filters.season = btn.dataset.season || "all";
                loadCropPlans();
            });
        });

        // Farm Filter
        const filterFarm = document.getElementById("planFilterFarm");
        if (filterFarm) {
            filterFarm.addEventListener("change", (e) => {
                filters.farm_id = e.target.value;
                loadCropPlans();
            });
        }

        // Status Filter
        const filterStatus = document.getElementById("planFilterStatus");
        if (filterStatus) {
            filterStatus.addEventListener("change", (e) => {
                filters.status = e.target.value;
                loadCropPlans();
            });
        }

        // Search Input
        const searchInput = document.getElementById("planSearchInput");
        if (searchInput) {
            let timeout = null;
            searchInput.addEventListener("input", (e) => {
                clearTimeout(timeout);
                timeout = setTimeout(() => {
                    filters.search = e.target.value;
                    renderCropPlansUI(cropPlans);
                }, 250);
            });
        }

        // Open Modal Buttons
        const openBtn = document.getElementById("btnOpenNewCropPlan");
        if (openBtn) openBtn.addEventListener("click", openCreateModal);

        const openBtnSection = document.getElementById("btnSectionNewCropPlan");
        if (openBtnSection) openBtnSection.addEventListener("click", openCreateModal);

        // Modal Close Buttons
        const closeBtns = document.querySelectorAll("#cropPlanModal .modal-close-btn");
        closeBtns.forEach(btn => btn.addEventListener("click", closeModal));

        // Form Submit
        const form = document.getElementById("cropPlanForm");
        if (form) form.addEventListener("submit", handleFormSubmit);

        // Rotation Farm Select
        const rotFarmSelect = document.getElementById("rotationFarmSelect");
        if (rotFarmSelect) {
            rotFarmSelect.addEventListener("change", (e) => {
                loadRotationAnalysis(e.target.value);
            });
        }

        // Refresh Rotation Button
        const btnRefreshRotation = document.getElementById("btnRefreshRotation");
        if (btnRefreshRotation) {
            btnRefreshRotation.addEventListener("click", () => {
                const currentFarmId = document.getElementById("rotationFarmSelect")?.value || "all";
                loadRotationAnalysis(currentFarmId);
            });
        }

        // Recommendation Season Tabs
        const recSeasonTabs = document.querySelectorAll("#recSeasonTabs .rec-season-btn");
        recSeasonTabs.forEach(btn => {
            btn.addEventListener("click", () => {
                recSeasonTabs.forEach(b => b.classList.remove("active"));
                btn.classList.add("active");
                selectedRecSeason = btn.dataset.season || "all";
                loadRecommendations();
            });
        });

        // Recommendation Farm Filter
        const recFilterFarm = document.getElementById("recFilterFarm");
        if (recFilterFarm) {
            recFilterFarm.addEventListener("change", (e) => {
                selectedRecFarm = e.target.value;
                loadRecommendations();
            });
        }

        // Recommendation Compatibility Filter
        const recFilterCompat = document.getElementById("recFilterCompatibility");
        if (recFilterCompat) {
            recFilterCompat.addEventListener("change", (e) => {
                selectedRecCompatibility = e.target.value;
                renderRecommendationsUI();
            });
        }

        // Refresh Recommendations Button
        const btnRefreshRec = document.getElementById("btnRefreshRecommendations");
        if (btnRefreshRec) {
            btnRefreshRec.addEventListener("click", () => {
                loadRecommendations();
            });
        }

        // Recommendation Details Modal Close
        const btnCloseRecDetail = document.getElementById("btnCloseRecDetail");
        if (btnCloseRecDetail) {
            btnCloseRecDetail.addEventListener("click", closeRecommendationDetailsModal);
        }
        const btnDismissRecDetail = document.getElementById("btnDismissRecDetail");
        if (btnDismissRecDetail) {
            btnDismissRecDetail.addEventListener("click", closeRecommendationDetailsModal);
        }

        // Modal backdrop click to close
        const recModal = document.getElementById("recDetailsModal");
        if (recModal) {
            recModal.addEventListener("click", (e) => {
                if (e.target === recModal) {
                    closeRecommendationDetailsModal();
                }
            });
        }

        // Calendar View Switcher
        const btnCalMonth = document.getElementById("btnCalViewMonth");
        const btnCalWeek = document.getElementById("btnCalViewWeek");
        if (btnCalMonth && btnCalWeek) {
            btnCalMonth.addEventListener("click", () => {
                btnCalMonth.classList.add("active");
                btnCalWeek.classList.remove("active");
                calView = "month";
                selectedCalDay = null;
                loadCropCalendar();
            });
            btnCalWeek.addEventListener("click", () => {
                btnCalWeek.classList.add("active");
                btnCalMonth.classList.remove("active");
                calView = "week";
                selectedCalDay = null;
                loadCropCalendar();
            });
        }

        // Calendar Navigation
        const btnCalPrev = document.getElementById("btnCalPrev");
        if (btnCalPrev) btnCalPrev.addEventListener("click", () => navigateCalendar("prev"));

        const btnCalNext = document.getElementById("btnCalNext");
        if (btnCalNext) btnCalNext.addEventListener("click", () => navigateCalendar("next"));

        const btnCalToday = document.getElementById("btnCalToday");
        if (btnCalToday) btnCalToday.addEventListener("click", () => navigateCalendar("today"));

        // Calendar Filters
        const calFarmSelect = document.getElementById("calFilterFarm");
        if (calFarmSelect) {
            calFarmSelect.addEventListener("change", (e) => {
                calFilterFarm = e.target.value;
                selectedCalDay = null;
                loadCropCalendar();
            });
        }

        const calSeasonSelect = document.getElementById("calFilterSeason");
        if (calSeasonSelect) {
            calSeasonSelect.addEventListener("change", (e) => {
                calFilterSeason = e.target.value;
                selectedCalDay = null;
                loadCropCalendar();
            });
        }

        const calCropSelect = document.getElementById("calFilterCrop");
        if (calCropSelect) {
            calCropSelect.addEventListener("change", (e) => {
                calFilterCrop = e.target.value;
                selectedCalDay = null;
                loadCropCalendar();
            });
        }

        // Calendar Refresh Button
        const btnRefreshCal = document.getElementById("btnRefreshCropCalendar");
        if (btnRefreshCal) {
            btnRefreshCal.addEventListener("click", () => {
                loadCropCalendar();
            });
        }

        // Plan Detail Modal Close
        const btnClosePlanDetail = document.getElementById("btnClosePlanDetail");
        if (btnClosePlanDetail) btnClosePlanDetail.addEventListener("click", closePlanDetailModal);

        const btnDismissPlanDetail = document.getElementById("btnDismissPlanDetail");
        if (btnDismissPlanDetail) btnDismissPlanDetail.addEventListener("click", closePlanDetailModal);

        const planDetailModal = document.getElementById("cropPlanDetailModal");
        if (planDetailModal) {
            planDetailModal.addEventListener("click", (e) => {
                if (e.target === planDetailModal) closePlanDetailModal();
            });
        }

        // Reminders Filter Handlers
        const remStatusSel = document.getElementById("remFilterStatus");
        if (remStatusSel) {
            remStatusSel.addEventListener("change", (e) => {
                remFilterStatus = e.target.value;
                loadCropReminders();
            });
        }

        const remTypeSel = document.getElementById("remFilterType");
        if (remTypeSel) {
            remTypeSel.addEventListener("change", (e) => {
                remFilterType = e.target.value;
                loadCropReminders();
            });
        }

        const remPlanSel = document.getElementById("remFilterPlan");
        if (remPlanSel) {
            remPlanSel.addEventListener("change", (e) => {
                remFilterPlan = e.target.value;
                loadCropReminders();
            });
        }

        // Reminders Refresh & Settings
        const btnRefreshRem = document.getElementById("btnRefreshCropReminders");
        if (btnRefreshRem) {
            btnRefreshRem.addEventListener("click", () => loadCropReminders());
        }

        const btnSettingsRem = document.getElementById("btnReminderSettings");
        if (btnSettingsRem) {
            btnSettingsRem.addEventListener("click", openReminderSettingsModal);
        }

        const btnCloseRemSettings = document.getElementById("btnCloseReminderSettings");
        if (btnCloseRemSettings) {
            btnCloseRemSettings.addEventListener("click", closeReminderSettingsModal);
        }

        const btnCancelRemSettings = document.getElementById("btnCancelReminderSettings");
        if (btnCancelRemSettings) {
            btnCancelRemSettings.addEventListener("click", closeReminderSettingsModal);
        }

        const btnSaveRemSettings = document.getElementById("btnSaveReminderSettings");
        if (btnSaveRemSettings) {
            btnSaveRemSettings.addEventListener("click", saveReminderSettings);
        }

        const remSettingsModal = document.getElementById("cropReminderSettingsModal");
        if (remSettingsModal) {
            remSettingsModal.addEventListener("click", (e) => {
                if (e.target === remSettingsModal) closeReminderSettingsModal();
            });
        }

        // Reminder KPI card click quick-filter
        document.querySelectorAll(".rem-kpi-card").forEach(card => {
            card.addEventListener("click", () => {
                const f = card.dataset.filter || "all";
                const sel = document.getElementById("remFilterStatus");
                if (sel) {
                    sel.value = f;
                    remFilterStatus = f;
                    loadCropReminders();
                }
            });
        });

        // Language changed event
        window.addEventListener("languageChanged", () => {
            renderSummaryUI(summaryData);
            renderUpcomingDashboardUI(upcomingPlans);
            renderCropPlansUI(cropPlans);
            renderRotationUI(rotationAnalyses);
            renderRecommendationsUI();
            renderCropCalendarUI();
            renderCropRemindersUI();
        });
    }

    /**
     * Initialization
     */
    async function init() {
        bindEvents();
        await Promise.all([
            loadFormContext(),
            loadSummary(),
            loadUpcomingPlans(),
            loadCropPlans(),
            loadRotationAnalysis(),
            loadRecommendations(),
            loadCropCalendar(),
            loadCropReminders()
        ]);
    }

    // Public API
    window.CropPlanning = {
        init,
        loadCropPlans,
        loadUpcomingPlans,
        loadSummary,
        loadRotationAnalysis,
        renderRotationUI,
        loadRecommendations,
        renderRecommendationsUI,
        loadCropCalendar,
        renderCropCalendarUI,
        openPlanDetailModal,
        closePlanDetailModal,
        navigateCalendar,
        selectCalendarDay,
        openRecommendationDetailsModal,
        closeRecommendationDetailsModal,
        openCreateModalFromRecommendation,
        resetRecommendationFilters,
        openCreateModal,
        openEditModal,
        confirmDeletePlan,
        closeModal,
        handleFormSubmit,
        loadCropReminders,
        renderCropRemindersUI,
        updateReminderStatus,
        addReminderToActivity,
        openReminderSettingsModal,
        closeReminderSettingsModal,
        saveReminderSettings,
        filterRemindersByPlan
    };

    // Auto-init when DOM is ready
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
