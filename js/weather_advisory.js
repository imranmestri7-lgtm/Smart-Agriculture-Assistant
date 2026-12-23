/**
 * AgriSmart - Feature Upgrade 10 (Phases 1, 2 & 3):
 * Smart Weather Advisory, Crop-Specific Risk Recommendations, & Smart Weather Alerts Controller
 */

(function () {
    "use strict";

    const SELECTED_FARM_STORAGE_KEY = "agriSmartWeatherFarmId";

    let lastAdvisoryPayload = null;
    let selectedFarmId = localStorage.getItem(SELECTED_FARM_STORAGE_KEY) || "";
    let isLoading = false;
    let cropRiskFilterMode = "all"; // 'all' | 'at_risk'
    let alertStatusFilter = "active"; // 'active' | 'resolved' | 'all'

    function getAuthToken() {
        return localStorage.getItem("agriSmartToken") || localStorage.getItem("token");
    }

    function t(key, fallback = "") {
        if (window.i18n && typeof window.i18n.t === "function") {
            const val = window.i18n.t(key);
            if (val && val !== key) return val;
        }
        return fallback || key;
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

    function escapeHtml(text) {
        if (text === null || text === undefined) return "";
        return String(text)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function formatShortDay(dateStr) {
        if (!dateStr) return "";
        const dt = new Date(dateStr + "T00:00:00");
        if (isNaN(dt.getTime())) return dateStr;
        const shortKeys = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
        const key = "weather_day_" + shortKeys[dt.getDay()];
        const fallback = dt.toLocaleDateString("en-US", { weekday: "short" });
        return t(key, fallback);
    }

    function formatShortDate(dateStr) {
        if (!dateStr) return "";
        const parts = dateStr.split("-");
        if (parts.length !== 3) return dateStr;
        return `${parts[2]}/${parts[1]}`;
    }

    function getRiskBadgeInfo(level) {
        const lvl = String(level || "").toLowerCase();
        if (lvl === "critical") {
            return { cls: "risk-badge-critical", label: t("weather_risk_critical", "Critical"), icon: "🚨" };
        }
        if (lvl === "high") {
            return { cls: "risk-badge-high", label: t("weather_risk_high", "High Risk"), icon: "🔴" };
        }
        if (lvl === "moderate") {
            return { cls: "risk-badge-moderate", label: t("weather_risk_moderate", "Moderate Risk"), icon: "🟠" };
        }
        if (lvl === "low") {
            return { cls: "risk-badge-low", label: t("weather_risk_low", "Low Risk"), icon: "🟡" };
        }
        if (lvl === "safe") {
            return { cls: "risk-badge-safe", label: t("weather_risk_safe", "Safe"), icon: "🟢" };
        }
        return { cls: "risk-badge-normal", label: t("weather_risk_normal", "Normal"), icon: "🟢" };
    }

    function getRiskTypeIcon(riskType) {
        switch (riskType) {
            case "heavy_rainfall": return "🌧️";
            case "high_temperature": return "🌡️";
            case "low_temperature": return "❄️";
            case "strong_wind": return "💨";
            case "dry_conditions": return "☀️";
            default: return "⚠️";
        }
    }

    function getRiskTypeTitle(riskType, fallbackTitle = "") {
        const keyMap = {
            heavy_rainfall: "risk_heavy_rainfall_title",
            high_temperature: "risk_high_temp_title",
            low_temperature: "risk_low_temp_title",
            strong_wind: "risk_strong_wind_title",
            dry_conditions: "risk_dry_conditions_title",
        };
        const k = keyMap[riskType];
        if (k) return t(k, fallbackTitle || riskType);
        return fallbackTitle || riskType;
    }

    function getStageLabel(stageKey, fallbackLabel) {
        const map = {
            seedling: "stage_seedling_lbl",
            vegetative: "stage_vegetative_lbl",
            flowering: "stage_flowering_lbl",
            fruiting: "stage_fruiting_lbl",
            near_harvest: "stage_near_harvest_lbl",
        };
        const key = map[stageKey];
        if (key) {
            const localized = t(key, "");
            if (localized && localized !== key) return localized;
        }
        return fallbackLabel || stageKey || "";
    }

    function getRiskLocalizedTitle(risk) {
        if (risk && risk.title_key) {
            return t(risk.title_key, risk.title);
        }
        if (risk && risk.risk_type) {
            return getRiskTypeTitle(risk.risk_type, risk.title || risk.risk_type);
        }
        return (risk && risk.title) || "";
    }

    function getRiskLocalizedAdvice(risk) {
        if (risk && risk.advice_key) {
            return t(risk.advice_key, risk.precautionary_advice);
        }
        return (risk && risk.precautionary_advice) || "";
    }

    function populateFarmSelector(farms, activeFarm) {
        const selectEl = document.getElementById("weatherFarmSelect");
        if (!selectEl) return;

        if (!Array.isArray(farms) || farms.length === 0) {
            selectEl.innerHTML = `<option value="">${escapeHtml(t("weather_no_farms_opt", "No registered farms"))}</option>`;
            selectEl.disabled = true;
            return;
        }

        selectEl.disabled = false;
        const activeId = activeFarm ? String(activeFarm.id) : "";

        selectEl.innerHTML = farms.map((farm) => {
            const locText = farm.location ? ` (${farm.location})` : ` (${t("weather_no_location_short", "No location")})`;
            const isSelected = String(farm.id) === activeId ? "selected" : "";
            return `<option value="${farm.id}" ${isSelected}>${escapeHtml(farm.farm_name)}${escapeHtml(locText)}</option>`;
        }).join("");

        if (activeId) {
            selectedFarmId = activeId;
            localStorage.setItem(SELECTED_FARM_STORAGE_KEY, activeId);
        }
    }

    function setMetaLabels(payload) {
        const locLabel = document.getElementById("weatherDashLocationLabel");
        const updatedLabel = document.getElementById("weatherDashLastUpdated");

        if (locLabel) {
            if (payload && payload.location_resolved && payload.location_resolved.name) {
                const r = payload.location_resolved;
                const regionPart = r.region ? `, ${r.region}` : "";
                locLabel.textContent = `📍 ${r.name}${regionPart}`;
            } else if (payload && payload.selected_farm && payload.selected_farm.location) {
                locLabel.textContent = `📍 ${payload.selected_farm.location}`;
            } else {
                locLabel.textContent = "";
            }
        }

        if (updatedLabel) {
            const cacheBadge = payload && payload.cache_hit
                ? ` · ⚡ ${t("weather_cached_lbl", "Cached")}`
                : "";
            if (payload && payload.last_updated) {
                updatedLabel.textContent = `🕒 ${t("weather_last_updated_lbl", "Last updated")}: ${payload.last_updated}${cacheBadge}`;
            } else if (payload && payload.fetched_at) {
                updatedLabel.textContent = `🕒 ${t("weather_checked_at_lbl", "Checked")}: ${payload.fetched_at.slice(0, 16).replace("T", " ")}${cacheBadge}`;
            } else {
                updatedLabel.textContent = "";
            }
        }
    }

    function renderLoadingState() {
        const container = document.getElementById("farmWeatherContent");
        if (!container) return;
        container.innerHTML = `
            <div class="weather-loading-state">
                <span class="weather-spinner">⏳</span>
                <p>${escapeHtml(t("loading_farm_weather", "Fetching live weather & forecast for your farm..."))}</p>
            </div>
        `;
    }

    function renderUnavailableState(payload) {
        const container = document.getElementById("farmWeatherContent");
        if (!container) return;

        const errCode = (payload && payload.error_code) || "UNAVAILABLE";
        let icon = "⚠️";
        let title = t("weather_unavailable_title", "Weather Data Unavailable");
        let desc = (payload && payload.message) || t("weather_unavailable_desc", "Unable to retrieve live weather right now.");
        let actionHtml = `
            <button type="button" class="btn-weather-retry" onclick="WeatherAdvisory.refresh(true)">
                🔄 ${escapeHtml(t("btn_retry", "Try Again"))}
            </button>
        `;

        if (errCode === "NO_FARMS") {
            icon = "🏡";
            title = t("weather_no_farms_title", "Register Your Farm for Local Weather");
            desc = t("weather_no_farms_desc", "Add a farm with its city or village location to see real-time conditions and weather risk advisories.");
            actionHtml = `
                <a href="#farmCropSection" class="btn-weather-action-link">
                    ➕ ${escapeHtml(t("btn_register_farm_weather", "Go to Farm Management"))}
                </a>
            `;
        } else if (errCode === "NO_FARM_LOCATION") {
            icon = "📍";
            title = t("weather_no_location_title", "Farm Location Missing");
            desc = t("weather_no_location_desc", "Add a city or district location to the selected farm to unlock localized weather forecasts and risk alerts.");
            actionHtml = `
                <a href="#farmCropSection" class="btn-weather-action-link">
                    ✏️ ${escapeHtml(t("btn_update_farm_loc", "Update Farm Location"))}
                </a>
            `;
        } else if (errCode === "RATE_LIMIT_EXCEEDED") {
            icon = "⏳";
            title = t("weather_rate_limit_title", "Weather Service Temporarily Busy");
        }

        container.innerHTML = `
            <div class="weather-unavailable-card">
                <div class="weather-unavailable-icon">${icon}</div>
                <div class="weather-unavailable-body">
                    <h4>${escapeHtml(title)}</h4>
                    <p>${escapeHtml(desc)}</p>
                    <p class="weather-honest-note">${escapeHtml(t("weather_no_fake_note", "AgriSmart only displays verified live weather observations and never fabricates fallback readings."))}</p>
                </div>
                <div class="weather-unavailable-actions">
                    ${actionHtml}
                </div>
            </div>
        `;
    }

    function getPushStatusBadgeHtml() {
        const supported = ("Notification" in window) && ("serviceWorker" in navigator);
        if (!supported) {
            return `<span class="dwa-push-pill status-inapp" title="${escapeHtml(t("dwa_push_inapp_only_hint", "Browser push is unavailable; alerts are delivered in-app."))}">🔔 ${escapeHtml(t("dwa_inapp_only", "In-App Alerts"))}</span>`;
        }
        const perm = Notification.permission;
        if (perm === "granted") {
            return `<span class="dwa-push-pill status-granted">🔔 ${escapeHtml(t("dwa_push_permitted", "Device Alerts Ready"))}</span>`;
        }
        if (perm === "denied") {
            return `<span class="dwa-push-pill status-inapp" title="${escapeHtml(t("dwa_push_denied_hint", "Browser notifications blocked; delivering in-app notifications."))}">🔕 ${escapeHtml(t("dwa_inapp_only", "In-App Alerts"))}</span>`;
        }
        return `
            <button type="button" class="btn-dwa-enable-push" onclick="WeatherAdvisory.enablePushFromUserAction()">
                🔔 ${escapeHtml(t("btn_enable_push_alerts", "Enable Device Push"))}
            </button>
        `;
    }

    function renderDashboardWeatherAlertsHtml(payload) {
        const summary = (payload && payload.weather_alerts_summary) || {};
        const counts = summary.counts || { active: 0, resolved: 0, unread: 0, total: 0 };
        const allAlerts = Array.isArray(summary.alerts) ? summary.alerts : [];

        let filtered = allAlerts;
        if (alertStatusFilter === "active") {
            filtered = allAlerts.filter((a) => a.status === "active");
        } else if (alertStatusFilter === "resolved") {
            filtered = allAlerts.filter((a) => a.status === "resolved");
        }

        const listHtml = filtered.length > 0
            ? filtered.map((a) => {
                const rBadge = getRiskBadgeInfo(a.risk_level);
                const hIcon = getRiskTypeIcon(a.risk_type);
                const hTitle = getRiskTypeTitle(a.risk_type, a.risk_type);
                const isResolved = a.status === "resolved";
                const statusPill = isResolved
                    ? `<span class="dwa-status-pill status-resolved">✅ ${escapeHtml(t("dwa_status_resolved", "Resolved"))}</span>`
                    : `<span class="dwa-status-pill status-active">⚡ ${escapeHtml(t("dwa_status_active", "Active"))}</span>`;
                const unreadDot = (!a.is_read && a.status === "active")
                    ? `<span class="dwa-unread-dot" title="${escapeHtml(t("dwa_unread_lbl", "Unread"))}"></span>`
                    : "";

                const readToggleBtn = a.notification_id
                    ? (a.is_read
                        ? `<button type="button" class="btn-dwa-toggle" onclick="WeatherAdvisory.toggleAlertRead(${a.notification_id}, false)">↺ ${escapeHtml(t("mark_as_unread", "Mark Unread"))}</button>`
                        : `<button type="button" class="btn-dwa-toggle" onclick="WeatherAdvisory.toggleAlertRead(${a.notification_id}, true)">✓ ${escapeHtml(t("mark_as_read", "Mark Read"))}</button>`)
                    : "";

                const irrigPrec = (a.precautions && a.precautions.irrigation_timing) || "";
                const protPrec = (a.precautions && a.precautions.field_protection) || "";

                return `
                    <div class="dwa-alert-card ${isResolved ? "is-resolved" : escapeHtml(rBadge.cls)} ${!a.is_read && !isResolved ? "is-unread" : ""}">
                        <div class="dwa-card-top">
                            <div class="dwa-card-title">
                                ${unreadDot}
                                <span>${hIcon}</span>
                                <strong>${escapeHtml(a.crop_name)} — ${escapeHtml(hTitle)}</strong>
                                <span class="dwa-farm-chip">🏡 ${escapeHtml(a.farm_name)}</span>
                            </div>
                            <div class="dwa-card-badges">
                                ${statusPill}
                                <span class="risk-level-pill ${escapeHtml(rBadge.cls)}">${rBadge.icon} ${escapeHtml(rBadge.label)}</span>
                            </div>
                        </div>
                        <div class="dwa-card-meta">
                            <span>🗓️ ${escapeHtml(a.forecast_period || t("dwa_current_window", "Current window"))}</span>
                            ${a.observed_metric ? `<span>📊 ${escapeHtml(a.observed_metric)}</span>` : ""}
                        </div>
                        ${a.why_affected ? `<p class="dwa-why">${escapeHtml(a.why_affected)}</p>` : ""}
                        ${(irrigPrec || protPrec) ? `
                            <div class="dwa-precautions">
                                ${irrigPrec ? `<div><strong>💧 ${escapeHtml(t("lbl_irrig_precaution", "Irrigation:"))}</strong> ${escapeHtml(irrigPrec)}</div>` : ""}
                                ${protPrec ? `<div><strong>🛡️ ${escapeHtml(t("lbl_prot_precaution", "Protection:"))}</strong> ${escapeHtml(protPrec)}</div>` : ""}
                            </div>
                        ` : ""}
                        <div class="dwa-card-actions">
                            <a href="#cropWeatherRisksPanel" class="btn-dwa-link">🌾 ${escapeHtml(t("btn_view_crop_risk_sec", "Crop Risk Info →"))}</a>
                            <a href="#notificationSection" class="btn-dwa-link" onclick="if(window.agriSmartNotifications){window.agriSmartNotifications.loadNotifications();}">🔔 ${escapeHtml(t("btn_open_notif_center", "Notification Center →"))}</a>
                            ${readToggleBtn}
                        </div>
                    </div>
                `;
            }).join("")
            : `
                <div class="dwa-empty-box">
                    <span>✅</span>
                    <span>${escapeHtml(alertStatusFilter === "resolved"
                        ? t("dwa_no_resolved_alerts", "No resolved weather alerts recorded for this farm yet.")
                        : t("dwa_no_active_alerts", "No active weather alerts for this farm right now."))}</span>
                </div>
            `;

        return `
            <div class="dashboard-weather-alerts-panel" id="dashboardWeatherAlertsPanel">
                <div class="dwa-header">
                    <div class="dwa-title-block">
                        <div class="dwa-heading-row">
                            <span>🔔</span>
                            <h4>${escapeHtml(t("dwa_panel_title", "Active Weather Alerts & Center Sync"))}</h4>
                        </div>
                        <div class="dwa-counts-bar">
                            <span class="dwa-count-pill count-active">${escapeHtml(t("dwa_cnt_active", "Active"))}: <strong id="dwaActiveCount">${counts.active}</strong></span>
                            <span class="dwa-count-pill count-unread">${escapeHtml(t("dwa_cnt_unread", "Unread"))}: <strong id="dwaUnreadCount">${counts.unread}</strong></span>
                            <span class="dwa-count-pill count-resolved">${escapeHtml(t("dwa_cnt_resolved", "Resolved"))}: <strong id="dwaResolvedCount">${counts.resolved}</strong></span>
                        </div>
                    </div>
                    <div class="dwa-controls">
                        <div class="cwr-filter-pills">
                            <button type="button" class="cwr-filter-btn ${alertStatusFilter === "active" ? "active" : ""}" onclick="WeatherAdvisory.setAlertFilter('active')">
                                ${escapeHtml(t("dwa_tab_active", "Active"))} (${counts.active})
                            </button>
                            <button type="button" class="cwr-filter-btn ${alertStatusFilter === "resolved" ? "active" : ""}" onclick="WeatherAdvisory.setAlertFilter('resolved')">
                                ${escapeHtml(t("dwa_tab_resolved", "Resolved"))} (${counts.resolved})
                            </button>
                            <button type="button" class="cwr-filter-btn ${alertStatusFilter === "all" ? "active" : ""}" onclick="WeatherAdvisory.setAlertFilter('all')">
                                ${escapeHtml(t("dwa_tab_all", "All"))} (${counts.total})
                            </button>
                        </div>
                        ${getPushStatusBadgeHtml()}
                        <button type="button" class="btn-dwa-prefs" onclick="if(window.agriSmartNotifications && window.agriSmartNotifications.openPreferencesModal){window.agriSmartNotifications.openPreferencesModal();}">
                            ⚙️ ${escapeHtml(t("btn_alert_prefs", "Alert Preferences"))}
                        </button>
                    </div>
                </div>
                <div class="dwa-alerts-list">
                    ${listHtml}
                </div>
            </div>
        `;
    }

    function renderCropRiskSectionHtml(payload) {
        const cropAnalysis = payload && payload.crop_risk_analysis;

        if (!cropAnalysis || !cropAnalysis.analysis_available) {
            return `
                <div class="crop-weather-risks-panel" id="cropWeatherRisksPanel">
                    <div class="cwr-header">
                        <div class="cwr-title-wrap">
                            <span>🌾</span>
                            <h4>${escapeHtml(t("crop_weather_risk_heading", "Crop-Specific Weather Risks & Precautions"))}</h4>
                        </div>
                    </div>
                    <div class="cwr-empty-state">
                        <span>⛅</span>
                        <div>
                            <strong>${escapeHtml(t("cwr_weather_unavail_title", "Crop Risk Analysis Waiting on Forecast Data"))}</strong>
                            <p>${escapeHtml(t("cwr_weather_unavail_desc", "Live forecast information is required to evaluate crop-specific weather hazards."))}</p>
                        </div>
                    </div>
                </div>
            `;
        }

        const cropsAnalyzed = Array.isArray(cropAnalysis.crops_analyzed) ? cropAnalysis.crops_analyzed : [];
        const risks = Array.isArray(cropAnalysis.risks) ? cropAnalysis.risks : [];
        const counts = cropAnalysis.summary_counts || {};

        if (cropAnalysis.reason_code === "NO_CROPS_REGISTERED" || cropsAnalyzed.length === 0) {
            return `
                <div class="crop-weather-risks-panel" id="cropWeatherRisksPanel">
                    <div class="cwr-header">
                        <div class="cwr-title-wrap">
                            <span>🌾</span>
                            <h4>${escapeHtml(t("crop_weather_risk_heading", "Crop-Specific Weather Risks & Precautions"))}</h4>
                        </div>
                    </div>
                    <div class="cwr-empty-state">
                        <span>🌱</span>
                        <div style="flex:1;">
                            <strong>${escapeHtml(t("cwr_no_crops_title", "No Active Crops on This Farm Yet"))}</strong>
                            <p>${escapeHtml(t("cwr_no_crops_desc", "Register planted crops or create crop plans for this farm to unlock stage-aware weather risk analysis and precautions."))}</p>
                        </div>
                        <a href="#farmCropSection" class="btn-weather-action-link">
                            ➕ ${escapeHtml(t("btn_add_crops_for_risk", "Add Crops"))}
                        </a>
                    </div>
                </div>
            `;
        }

        const overallCropBadge = getRiskBadgeInfo(cropAnalysis.overall_level);

        const safeCrops = cropsAnalyzed.filter((c) => c.risk_count === 0);
        const safeChipsHtml = safeCrops.length > 0
            ? `
                <div class="cwr-safe-strip">
                    <span class="cwr-safe-lbl">✅ ${escapeHtml(t("cwr_safe_crops_lbl", "Within Optimal Range"))}:</span>
                    ${safeCrops.map((c) => `
                        <span class="cwr-safe-chip">
                            ${escapeHtml(c.crop_name)} (${escapeHtml(getStageLabel(c.stage_key, c.growth_stage))})
                        </span>
                    `).join("")}
                </div>
            `
            : "";

        const visibleRisks = cropRiskFilterMode === "at_risk"
            ? risks.filter((r) => ["Moderate", "High", "Critical"].includes(r.risk_level))
            : risks;

        const cardsHtml = visibleRisks.length > 0
            ? `
                <div class="crop-risk-cards-grid">
                    ${visibleRisks.map((risk) => {
                        const globalIdx = risks.indexOf(risk);
                        const rBadge = getRiskBadgeInfo(risk.risk_level);
                        const hIcon = getRiskTypeIcon(risk.risk_type);
                        const hTitle = getRiskTypeTitle(risk.risk_type, risk.risk_type);
                        const stageLabel = getStageLabel(risk.stage_key, risk.growth_stage);
                        const sourceLabel = risk.source === "crop_plan"
                            ? t("cwr_source_plan", "Crop Plan")
                            : t("cwr_source_planted", "Planted Crop");
                        const varietyPart = risk.variety ? ` (${risk.variety})` : "";
                        const datesParts = [];
                        if (risk.planting_date) datesParts.push(`${t("lbl_sown_short", "Sown")}: ${risk.planting_date}`);
                        if (risk.expected_harvest_date) datesParts.push(`${t("lbl_harvest_short", "Harvest")}: ${risk.expected_harvest_date}`);
                        const datesLine = datesParts.join(" · ");
                        const irrigAdvice = (risk.recommendations && risk.recommendations.irrigation_timing) || "";
                        const protAdvice = (risk.recommendations && risk.recommendations.field_protection) || "";

                        return `
                            <article class="crop-risk-card ${escapeHtml(rBadge.cls)}" data-risk-level="${escapeHtml(risk.risk_level)}">
                                <div class="crc-top">
                                    <div class="crc-crop-ident">
                                        <div class="crc-crop-title">
                                            <strong>${escapeHtml(risk.crop_name)}${escapeHtml(varietyPart)}</strong>
                                            <span class="crc-source-tag">${escapeHtml(sourceLabel)}</span>
                                        </div>
                                        <div class="crc-stage-meta">
                                            <span>🌱 ${escapeHtml(stageLabel)}${risk.stage_inferred ? ` <em>(${escapeHtml(t("lbl_estimated", "est."))})</em>` : ""}</span>
                                            ${datesLine ? `<span>📅 ${escapeHtml(datesLine)}</span>` : ""}
                                        </div>
                                    </div>
                                    <span class="risk-level-pill ${escapeHtml(rBadge.cls)}">${rBadge.icon} ${escapeHtml(rBadge.label)}</span>
                                </div>

                                <div class="crc-hazard-bar">
                                    <span>${hIcon} <strong>${escapeHtml(hTitle)}</strong></span>
                                    <span class="crc-period">🗓️ ${escapeHtml(risk.forecast_period)}</span>
                                </div>

                                <p class="crc-why">${escapeHtml(risk.why_affected)}</p>

                                <div class="crc-precaution-preview">
                                    <div><strong>💧 ${escapeHtml(t("lbl_irrig_precaution", "Irrigation:"))}</strong> ${escapeHtml(irrigAdvice)}</div>
                                    <div><strong>🛡️ ${escapeHtml(t("lbl_prot_precaution", "Protection:"))}</strong> ${escapeHtml(protAdvice)}</div>
                                </div>

                                <div class="crc-actions">
                                    <button type="button" class="btn-crop-risk-detail" onclick="WeatherAdvisory.openRiskDetail(${globalIdx})">
                                        🔍 ${escapeHtml(t("btn_view_risk_details", "View Precautions & Details"))}
                                    </button>
                                </div>
                            </article>
                        `;
                    }).join("")}
                </div>
            `
            : `
                <div class="weather-risk-normal-box">
                    <span class="normal-check">✅</span>
                    <div>
                        <strong>${escapeHtml(t("cwr_all_crops_safe_title", "All Registered Crops Safe Under Forecast Conditions"))}</strong>
                        <p>${escapeHtml(t("cwr_all_crops_safe_desc", "No Moderate, High, or Critical crop-specific weather stresses were detected for your crops on this farm."))}</p>
                    </div>
                </div>
            `;

        return `
            <div class="crop-weather-risks-panel" id="cropWeatherRisksPanel">
                <div class="cwr-header">
                    <div class="cwr-title-wrap">
                        <span>🌾</span>
                        <div>
                            <h4>${escapeHtml(t("crop_weather_risk_heading", "Crop-Specific Weather Risks & Precautions"))}</h4>
                            <small class="cwr-sub">${escapeHtml(t("cwr_analyzed_prefix", "Analyzed crops"))}: <strong>${cropsAnalyzed.length}</strong> · ${escapeHtml(t("cwr_critical_lbl", "Critical"))}: ${counts.Critical || 0} · ${escapeHtml(t("cwr_high_lbl", "High"))}: ${counts.High || 0} · ${escapeHtml(t("cwr_moderate_lbl", "Moderate"))}: ${counts.Moderate || 0}</small>
                        </div>
                    </div>
                    <div class="cwr-header-right">
                        <div class="cwr-filter-pills">
                            <button type="button" class="cwr-filter-btn ${cropRiskFilterMode === "all" ? "active" : ""}" onclick="WeatherAdvisory.setFilterMode('all')">
                                ${escapeHtml(t("cwr_filter_all", "All Risks"))} (${risks.length})
                            </button>
                            <button type="button" class="cwr-filter-btn ${cropRiskFilterMode === "at_risk" ? "active" : ""}" onclick="WeatherAdvisory.setFilterMode('at_risk')">
                                ${escapeHtml(t("cwr_filter_elevated", "Elevated Only"))}
                            </button>
                        </div>
                        <span class="risk-overall-pill ${escapeHtml(overallCropBadge.cls)}">
                            ${overallCropBadge.icon} ${escapeHtml(overallCropBadge.label)}
                        </span>
                    </div>
                </div>

                <div class="weather-risk-disclaimer">
                    <span>ℹ️</span>
                    <span>${escapeHtml(t("cwr_advisory_note", "Crop-stage advisories reflect forecast weather risks & AgriSmart irrigation rules — they do not represent confirmed crop damage or modify irrigation schedules/crop plans automatically."))}</span>
                </div>

                ${safeChipsHtml}
                ${cardsHtml}
            </div>
        `;
    }

    function renderWeatherAdvisory(payload) {
        const container = document.getElementById("farmWeatherContent");
        if (!container) return;

        if (!payload || !payload.weather_available) {
            renderUnavailableState(payload);
            return;
        }

        const curr = payload.current || {};
        const forecast = Array.isArray(payload.forecast) ? payload.forecast : [];
        const assessment = payload.risk_assessment || {};
        const risks = Array.isArray(assessment.risks) ? assessment.risks : [];
        const overallBadge = getRiskBadgeInfo(assessment.overall_level);
        const thresholds = assessment.thresholds || {};

        const tempDisplay = curr.temp_c !== null && curr.temp_c !== undefined ? `${Math.round(curr.temp_c)}°C` : "--";
        const feelsDisplay = curr.feelslike_c !== null && curr.feelslike_c !== undefined ? `${Math.round(curr.feelslike_c)}°C` : "--";
        const humDisplay = curr.humidity !== null && curr.humidity !== undefined ? `${curr.humidity}%` : "--";
        const windDisplay = curr.wind_kph !== null && curr.wind_kph !== undefined ? `${curr.wind_kph} km/h` : "--";
        const rainDisplay = curr.precip_mm !== null && curr.precip_mm !== undefined ? `${curr.precip_mm} mm` : "0 mm";

        const iconHtml = curr.condition_icon
            ? `<img src="${escapeHtml(curr.condition_icon)}" alt="${escapeHtml(curr.condition_text)}" width="58" height="58">`
            : `<span style="font-size:2.4rem;">🌦️</span>`;

        const forecastHtml = forecast.length > 0
            ? forecast.slice(0, 5).map((day) => {
                const maxT = day.maxtemp_c !== null && day.maxtemp_c !== undefined ? `${Math.round(day.maxtemp_c)}°` : "--";
                const minT = day.mintemp_c !== null && day.mintemp_c !== undefined ? `${Math.round(day.mintemp_c)}°` : "--";
                const rainProb = day.daily_chance_of_rain !== null && day.daily_chance_of_rain !== undefined ? `${day.daily_chance_of_rain}%` : "0%";
                const rainMm = day.totalprecip_mm !== null && day.totalprecip_mm !== undefined ? `${day.totalprecip_mm}mm` : "";
                const fIcon = day.condition_icon
                    ? `<img src="${escapeHtml(day.condition_icon)}" alt="${escapeHtml(day.condition_text)}" width="36" height="36">`
                    : `<span>🌤️</span>`;
                return `
                    <div class="dash-forecast-item" title="${escapeHtml(day.condition_text)}">
                        <div class="df-day">${escapeHtml(formatShortDay(day.date))}</div>
                        <div class="df-date">${escapeHtml(formatShortDate(day.date))}</div>
                        <div class="df-icon">${fIcon}</div>
                        <div class="df-temps"><strong>${escapeHtml(maxT)}</strong> <span>/ ${escapeHtml(minT)}</span></div>
                        <div class="df-rain">💧 ${escapeHtml(rainProb)}${rainMm ? ` · ${escapeHtml(rainMm)}` : ""}</div>
                    </div>
                `;
            }).join("")
            : `<div class="weather-forecast-missing">${escapeHtml(t("weather_forecast_unavailable", "Multi-day forecast data is currently unavailable from provider."))}</div>`;

        const risksContentHtml = risks.length > 0
            ? risks.map((risk) => {
                const rBadge = getRiskBadgeInfo(risk.risk_level);
                const rIcon = getRiskTypeIcon(risk.risk_type);
                const rTitle = getRiskLocalizedTitle(risk);
                const rAdvice = getRiskLocalizedAdvice(risk);
                return `
                    <div class="weather-risk-item ${escapeHtml(rBadge.cls)}">
                        <div class="risk-item-top">
                            <div class="risk-item-title">
                                <span class="risk-type-emoji">${rIcon}</span>
                                <strong>${escapeHtml(rTitle)}</strong>
                            </div>
                            <span class="risk-level-pill ${escapeHtml(rBadge.cls)}">${rBadge.icon} ${escapeHtml(rBadge.label)}</span>
                        </div>
                        <div class="risk-item-reason">
                            <span class="risk-lbl">${escapeHtml(t("lbl_weather_reason", "Trigger:"))}</span>
                            ${escapeHtml(risk.reason)}
                        </div>
                        <div class="risk-item-advice">
                            <span class="risk-lbl">${escapeHtml(t("lbl_weather_precaution", "Precaution:"))}</span>
                            ${escapeHtml(rAdvice)}
                        </div>
                    </div>
                `;
            }).join("")
            : `
                <div class="weather-risk-normal-box">
                    <span class="normal-check">✅</span>
                    <div>
                        <strong>${escapeHtml(t("weather_conditions_normal_title", "Conditions Within Normal Agricultural Range"))}</strong>
                        <p>${escapeHtml(t("weather_conditions_normal_desc", "No heavy rainfall, extreme heat, strong wind, or dry-spell thresholds are currently exceeded for this farm."))}</p>
                    </div>
                </div>
            `;

        const threshSummary = `${t("lbl_active_thresholds", "Active thresholds")}: `
            + `${t("thresh_rain", "Rain")} ≥ ${thresholds.rain_moderate_mm ?? 15}mm | `
            + `${t("thresh_temp", "Heat")} ≥ ${thresholds.temp_moderate_c ?? 35}°C | `
            + `${t("thresh_wind", "Wind")} ≥ ${thresholds.wind_moderate_kph ?? 25} km/h | `
            + `${t("thresh_dry", "Dry RH")} ≤ ${thresholds.dry_humidity_max_pct ?? 35}%`;

        const alertsPanelHtml = renderDashboardWeatherAlertsHtml(payload);
        const cropRisksSectionHtml = renderCropRiskSectionHtml(payload);

        container.innerHTML = `
            <div class="farm-weather-grid">
                <!-- Left Column: Current Weather & Metrics -->
                <div class="weather-current-panel">
                    <div class="wc-hero">
                        <div class="wc-icon-wrap">${iconHtml}</div>
                        <div class="wc-temp-block">
                            <div class="wc-temp">${escapeHtml(tempDisplay)}</div>
                            <div class="wc-condition">${escapeHtml(curr.condition_text || "")}</div>
                            <div class="wc-feels">${escapeHtml(t("lbl_feels_like", "Feels like"))} ${escapeHtml(feelsDisplay)}</div>
                        </div>
                    </div>
                    <div class="wc-metrics-grid">
                        <div class="wc-metric-pill">
                            <span class="wcm-icon">💧</span>
                            <div>
                                <small>${escapeHtml(t("weather_humidity", "Humidity"))}</small>
                                <strong>${escapeHtml(humDisplay)}</strong>
                            </div>
                        </div>
                        <div class="wc-metric-pill">
                            <span class="wcm-icon">💨</span>
                            <div>
                                <small>${escapeHtml(t("weather_wind", "Wind Speed"))}</small>
                                <strong>${escapeHtml(windDisplay)}</strong>
                            </div>
                        </div>
                        <div class="wc-metric-pill">
                            <span class="wcm-icon">🌧️</span>
                            <div>
                                <small>${escapeHtml(t("weather_rain", "Rainfall"))}</small>
                                <strong>${escapeHtml(rainDisplay)}</strong>
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Right Column: Upcoming Multi-Day Forecast -->
                <div class="weather-forecast-panel">
                    <div class="wf-panel-head">
                        <span>📅 ${escapeHtml(t("forecast_title", "5-Day Forecast"))}</span>
                        <small class="wf-source-badge">WeatherAPI</small>
                    </div>
                    <div class="weather-forecast-strip">
                        ${forecastHtml}
                    </div>
                </div>
            </div>

            <!-- Active Smart Weather Alerts Panel (Phase 3) -->
            ${alertsPanelHtml}

            <!-- Basic Weather Risk Detection Panel -->
            <div class="weather-risk-panel">
                <div class="weather-risk-header">
                    <div class="risk-header-title">
                        <span>🛡️</span>
                        <h4>${escapeHtml(t("weather_risk_heading", "Potential Weather Risk Detection"))}</h4>
                    </div>
                    <span class="risk-overall-pill ${escapeHtml(overallBadge.cls)}">
                        ${overallBadge.icon} ${escapeHtml(overallBadge.label)}
                    </span>
                </div>

                <div class="weather-risk-disclaimer">
                    <span>ℹ️</span>
                    <span>${escapeHtml(t("weather_advisory_disclaimer", "Potential weather risk advisory based on forecast thresholds — not confirmed field crop damage. Inspect your crops before taking major action."))}</span>
                </div>

                <div class="weather-risk-list">
                    ${risksContentHtml}
                </div>

                <div class="weather-thresholds-footer">
                    <span>⚙️ ${escapeHtml(threshSummary)}</span>
                </div>
            </div>

            <!-- Crop-Specific Weather Risk & Recommendations Panel (Phase 2) -->
            ${cropRisksSectionHtml}
        `;
    }

    function openRiskDetail(riskIndex) {
        const risks = lastAdvisoryPayload && lastAdvisoryPayload.crop_risk_analysis && lastAdvisoryPayload.crop_risk_analysis.risks;
        if (!Array.isArray(risks) || !risks[riskIndex]) return;

        const risk = risks[riskIndex];
        const modal = document.getElementById("cropRiskDetailModal");
        const titleEl = document.getElementById("cropRiskModalTitle");
        const badgeEl = document.getElementById("cropRiskModalBadge");
        const bodyEl = document.getElementById("cropRiskModalBody");
        if (!modal || !bodyEl) return;

        const rBadge = getRiskBadgeInfo(risk.risk_level);
        const hIcon = getRiskTypeIcon(risk.risk_type);
        const hTitle = getRiskTypeTitle(risk.risk_type, risk.risk_type);
        const stageLabel = getStageLabel(risk.stage_key, risk.growth_stage);
        const recs = risk.recommendations || {};

        if (titleEl) {
            titleEl.textContent = `${hIcon} ${risk.crop_name} — ${hTitle}`;
        }
        if (badgeEl) {
            badgeEl.className = `risk-level-pill ${rBadge.cls}`;
            badgeEl.textContent = `${rBadge.icon} ${rBadge.label}`;
        }

        bodyEl.innerHTML = `
            <div class="crd-summary-grid">
                <div class="crd-meta-box">
                    <small>${escapeHtml(t("crd_lbl_crop", "Crop & Variety"))}</small>
                    <strong>${escapeHtml(risk.crop_name)}${risk.variety ? ` (${escapeHtml(risk.variety)})` : ""}</strong>
                </div>
                <div class="crd-meta-box">
                    <small>${escapeHtml(t("crd_lbl_stage", "Growth Stage"))}</small>
                    <strong>🌱 ${escapeHtml(stageLabel)}</strong>
                </div>
                <div class="crd-meta-box">
                    <small>${escapeHtml(t("crd_lbl_period", "Forecast Period"))}</small>
                    <strong>🗓️ ${escapeHtml(risk.forecast_period)}</strong>
                </div>
                <div class="crd-meta-box">
                    <small>${escapeHtml(t("crd_lbl_metric", "Observed / Forecast Metric"))}</small>
                    <strong>${escapeHtml(risk.observed_metric || "")}</strong>
                </div>
            </div>

            <div class="crd-why-box">
                <h5>🔍 ${escapeHtml(t("crd_why_heading", "Why This Condition May Affect This Crop"))}</h5>
                <p>${escapeHtml(risk.why_affected)}</p>
                ${risk.reference_note ? `<small class="crd-ref-note">📚 ${escapeHtml(risk.reference_note)}</small>` : ""}
            </div>

            <h5 class="crd-rec-section-title">🌾 ${escapeHtml(t("crd_recs_heading", "Recommended Agricultural Precautions"))}</h5>
            <div class="risk-detail-rec-grid">
                <div class="crd-rec-card crd-rec-irrig">
                    <div class="crd-rec-head">💧 ${escapeHtml(t("crd_pillar_irrigation", "Irrigation Timing"))}</div>
                    <p>${escapeHtml(recs.irrigation_timing || "")}</p>
                </div>
                <div class="crd-rec-card crd-rec-drain">
                    <div class="crd-rec-head">🌊 ${escapeHtml(t("crd_pillar_drainage", "Drainage & Water Flow"))}</div>
                    <p>${escapeHtml(recs.drainage || "")}</p>
                </div>
                <div class="crd-rec-card crd-rec-mon">
                    <div class="crd-rec-head">👁️ ${escapeHtml(t("crd_pillar_monitoring", "Crop Monitoring"))}</div>
                    <p>${escapeHtml(recs.crop_monitoring || "")}</p>
                </div>
                <div class="crd-rec-card crd-rec-prot">
                    <div class="crd-rec-head">🛡️ ${escapeHtml(t("crd_pillar_protection", "Field Protection"))}</div>
                    <p>${escapeHtml(recs.field_protection || "")}</p>
                </div>
            </div>

            <div class="weather-risk-disclaimer" style="margin-top: 14px; margin-bottom: 0;">
                <span>ℹ️</span>
                <span>${escapeHtml(t("cwr_advisory_note", "Crop-stage advisories reflect forecast weather risks & AgriSmart irrigation rules — they do not represent confirmed crop damage or modify irrigation schedules/crop plans automatically."))}</span>
            </div>
        `;

        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
    }

    function closeRiskDetail() {
        const modal = document.getElementById("cropRiskDetailModal");
        if (!modal) return;
        modal.classList.remove("open");
        modal.setAttribute("aria-hidden", "true");
    }

    function setFilterMode(mode) {
        cropRiskFilterMode = mode === "at_risk" ? "at_risk" : "all";
        if (lastAdvisoryPayload) {
            renderWeatherAdvisory(lastAdvisoryPayload);
        }
    }

    function setAlertFilter(mode) {
        alertStatusFilter = ["active", "resolved", "all"].includes(mode) ? mode : "active";
        if (lastAdvisoryPayload) {
            renderWeatherAdvisory(lastAdvisoryPayload);
        }
    }

    async function refreshAlertsOnly() {
        const token = getAuthToken();
        if (!token || !lastAdvisoryPayload || !lastAdvisoryPayload.weather_available) return;

        const farmId = (lastAdvisoryPayload.selected_farm && lastAdvisoryPayload.selected_farm.id) || selectedFarmId;
        const params = new URLSearchParams();
        if (farmId) params.set("farm_id", String(farmId));

        try {
            const res = await fetch(`/api/weather/alerts?${params.toString()}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                const alertData = await parseJsonSafe(res);
                lastAdvisoryPayload.weather_alerts_summary = {
                    counts: alertData.counts,
                    alerts: alertData.alerts
                };
                renderWeatherAdvisory(lastAdvisoryPayload);
            }
        } catch (err) {
            console.warn("Could not refresh weather alerts summary:", err);
        }
    }

    async function toggleAlertRead(notificationId, markRead) {
        const token = getAuthToken();
        if (!token || !notificationId) return;

        const endpoint = markRead
            ? `/api/notifications/${notificationId}/read`
            : `/api/notifications/${notificationId}/unread`;

        try {
            const res = await fetch(endpoint, {
                method: "PATCH",
                headers: { "Authorization": `Bearer ${token}` }
            });
            if (res.ok) {
                await refreshAlertsOnly();
                if (window.agriSmartNotifications) {
                    window.agriSmartNotifications.loadUnreadCount();
                    window.agriSmartNotifications.loadNotifications();
                }
            }
        } catch (err) {
            console.error("Failed to toggle weather alert read status:", err);
        }
    }

    async function enablePushFromUserAction() {
        if (window.agriSmartNotifications && typeof window.agriSmartNotifications.requestPushPermissionAndSubscribe === "function") {
            const granted = await window.agriSmartNotifications.requestPushPermissionAndSubscribe();
            if (granted) {
                // Re-render badge cleanly
                if (lastAdvisoryPayload) {
                    renderWeatherAdvisory(lastAdvisoryPayload);
                }
            }
        }
    }

    async function loadFarmWeather(farmIdOverride = null, bypassCache = false) {
        const token = getAuthToken();
        if (!token) return;
        if (isLoading) return;

        isLoading = true;
        renderLoadingState();

        const targetFarmId = farmIdOverride !== null ? farmIdOverride : selectedFarmId;
        const params = new URLSearchParams({ days: "5" });
        if (targetFarmId) {
            params.set("farm_id", String(targetFarmId));
        }
        if (bypassCache) {
            params.set("refresh", "true");
        }

        try {
            const res = await fetch(`/api/weather/farm-advisory?${params.toString()}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);

            if (!res.ok && data && data.non_json) {
                lastAdvisoryPayload = {
                    weather_available: false,
                    error_code: "HTTP_ERROR",
                    message: data.message
                };
                renderUnavailableState(lastAdvisoryPayload);
                return;
            }

            if (res.status === 404 && targetFarmId && data && data.error_code === "FARM_NOT_FOUND") {
                localStorage.removeItem(SELECTED_FARM_STORAGE_KEY);
                selectedFarmId = "";
                isLoading = false;
                return loadFarmWeather("", bypassCache);
            }

            lastAdvisoryPayload = data;
            populateFarmSelector(data.farms || [], data.selected_farm);
            setMetaLabels(data);
            renderWeatherAdvisory(data);

            // Sync navbar bell and Notification Center badges after weather alerts evaluate
            if (window.agriSmartNotifications) {
                window.agriSmartNotifications.loadUnreadCount();
            }
        } catch (err) {
            console.error("Failed to fetch farm weather advisory:", err);
            lastAdvisoryPayload = {
                weather_available: false,
                error_code: "NETWORK_ERROR",
                message: t("weather_network_error", "Network error while fetching weather data. Please check your connection.")
            };
            renderUnavailableState(lastAdvisoryPayload);
        } finally {
            isLoading = false;
        }
    }

    function bindEvents() {
        const selectEl = document.getElementById("weatherFarmSelect");
        if (selectEl) {
            selectEl.addEventListener("change", (e) => {
                const newFarmId = e.target.value;
                selectedFarmId = newFarmId;
                if (newFarmId) {
                    localStorage.setItem(SELECTED_FARM_STORAGE_KEY, newFarmId);
                }
                loadFarmWeather(newFarmId, false);
            });
        }

        const refreshBtn = document.getElementById("btnRefreshFarmWeather");
        if (refreshBtn) {
            refreshBtn.addEventListener("click", () => {
                loadFarmWeather(selectedFarmId, true);
            });
        }

        const btnCloseModal = document.getElementById("btnCloseCropRiskDetail");
        const btnDismissModal = document.getElementById("btnDismissCropRiskDetail");
        const modalBackdrop = document.getElementById("cropRiskDetailModal");
        if (btnCloseModal) btnCloseModal.addEventListener("click", closeRiskDetail);
        if (btnDismissModal) btnDismissModal.addEventListener("click", closeRiskDetail);
        if (modalBackdrop) {
            modalBackdrop.addEventListener("click", (e) => {
                if (e.target === modalBackdrop) closeRiskDetail();
            });
        }

        window.addEventListener("languageChanged", () => {
            if (lastAdvisoryPayload) {
                populateFarmSelector(lastAdvisoryPayload.farms || [], lastAdvisoryPayload.selected_farm);
                setMetaLabels(lastAdvisoryPayload);
                renderWeatherAdvisory(lastAdvisoryPayload);
            }
        });

        window.addEventListener("farmsUpdated", () => {
            loadFarmWeather(selectedFarmId, false);
        });

        window.addEventListener("cropsUpdated", () => {
            loadFarmWeather(selectedFarmId, false);
        });

        window.addEventListener("notificationsUpdated", () => {
            refreshAlertsOnly();
        });
    }

    function init() {
        const section = document.getElementById("farmWeatherDashboardSection");
        if (!section) return;
        bindEvents();
        loadFarmWeather(null, false);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }

    window.WeatherAdvisory = {
        refresh: (force = true) => loadFarmWeather(selectedFarmId, force),
        loadFarmWeather,
        openRiskDetail,
        closeRiskDetail,
        setFilterMode,
        setAlertFilter,
        toggleAlertRead,
        enablePushFromUserAction,
        refreshAlertsOnly,
        getLastPayload: () => lastAdvisoryPayload
    };
})();
