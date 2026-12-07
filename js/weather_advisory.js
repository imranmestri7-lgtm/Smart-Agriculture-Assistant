/**
 * AgriSmart - Feature Upgrade 10, Part 1: Smart Weather Advisory Foundation
 * Dashboard Farm Weather Summary & Basic Weather Risk Controller
 */

(function () {
    "use strict";

    const SELECTED_FARM_STORAGE_KEY = "agriSmartWeatherFarmId";

    let lastAdvisoryPayload = null;
    let selectedFarmId = localStorage.getItem(SELECTED_FARM_STORAGE_KEY) || "";
    let isLoading = false;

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
        if (lvl === "high") {
            return { cls: "risk-badge-high", label: t("weather_risk_high", "High Risk"), icon: "🔴" };
        }
        if (lvl === "moderate") {
            return { cls: "risk-badge-moderate", label: t("weather_risk_moderate", "Moderate Risk"), icon: "🟠" };
        }
        if (lvl === "low") {
            return { cls: "risk-badge-low", label: t("weather_risk_low", "Low Risk"), icon: "🟡" };
        }
        return { cls: "risk-badge-normal", label: t("weather_risk_normal", "Normal"), icon: "🟢" };
    }

    function getRiskTypeIcon(riskType) {
        switch (riskType) {
            case "heavy_rainfall": return "🌧️";
            case "high_temperature": return "🌡️";
            case "strong_wind": return "💨";
            case "dry_conditions": return "☀️";
            default: return "⚠️";
        }
    }

    function getRiskLocalizedTitle(risk) {
        if (risk && risk.title_key) {
            return t(risk.title_key, risk.title);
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
            if (payload && payload.last_updated) {
                updatedLabel.textContent = `🕒 ${t("weather_last_updated_lbl", "Last updated")}: ${payload.last_updated}`;
            } else if (payload && payload.fetched_at) {
                updatedLabel.textContent = `🕒 ${t("weather_checked_at_lbl", "Checked")}: ${payload.fetched_at.slice(0, 16).replace("T", " ")}`;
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
            <button type="button" class="btn-weather-retry" onclick="WeatherAdvisory.refresh()">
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
        `;
    }

    async function loadFarmWeather(farmIdOverride = null) {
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

        try {
            const res = await fetch(`/api/weather/farm-advisory?${params.toString()}`, {
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await res.json();

            // If previously cached farm_id was deleted or invalid, retry once without farm_id
            if (res.status === 404 && targetFarmId && data && data.error_code === "FARM_NOT_FOUND") {
                localStorage.removeItem(SELECTED_FARM_STORAGE_KEY);
                selectedFarmId = "";
                isLoading = false;
                return loadFarmWeather("");
            }

            lastAdvisoryPayload = data;
            populateFarmSelector(data.farms || [], data.selected_farm);
            setMetaLabels(data);
            renderWeatherAdvisory(data);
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
                loadFarmWeather(newFarmId);
            });
        }

        const refreshBtn = document.getElementById("btnRefreshFarmWeather");
        if (refreshBtn) {
            refreshBtn.addEventListener("click", () => {
                loadFarmWeather(selectedFarmId);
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
            loadFarmWeather(selectedFarmId);
        });
    }

    function init() {
        const section = document.getElementById("farmWeatherDashboardSection");
        if (!section) return;
        bindEvents();
        loadFarmWeather();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }

    window.WeatherAdvisory = {
        refresh: () => loadFarmWeather(selectedFarmId),
        loadFarmWeather,
        getLastPayload: () => lastAdvisoryPayload
    };
})();
