/**
 * AgriSmart - Feature Upgrade 12, Phase 1: Mandi Market Prices Controller
 * Displays reliable agricultural mandi price records from Agmarknet / data.gov.in
 * or verified database cache, enforces clear source & staleness transparency,
 * and handles unavailable/unconfigured upstream APIs gracefully without fabricating data.
 */

(function () {
    "use strict";

    let currentPage = 1;
    const perPage = 15;
    let lastPricesPayload = null;
    let lastSummaryPayload = null;
    let cachedLocations = { states: [], districts: [], markets: [], farmer_locations: [] };
    let cachedCommodities = { commodities: [], farmer_crops: [], catalog_crop_names: [] };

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

    function formatInrPrice(val) {
        if (val === null || val === undefined || Number.isNaN(Number(val))) {
            return t("mkt_not_reported", "Not reported");
        }
        return `₹${Number(val).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
    }

    function setLoading(isLoading) {
        const el = document.getElementById("marketLoadingState");
        if (el) el.style.display = isLoading ? "flex" : "none";
    }

    function showError(msg) {
        const box = document.getElementById("marketErrorState");
        const msgEl = document.getElementById("marketErrorMsg");
        if (!box || !msgEl) return;
        if (!msg) {
            box.style.display = "none";
            return;
        }
        msgEl.textContent = msg;
        box.style.display = "flex";
    }

    function showSyncNotice(msg, isWarning = true) {
        const box = document.getElementById("marketSyncNotice");
        if (!box) return;
        if (!msg) {
            box.style.display = "none";
            return;
        }
        box.textContent = msg;
        box.className = `market-sync-notice ${isWarning ? "is-warning" : "is-success"}`;
        box.style.display = "block";
    }

    function renderSummaryKpis(summary) {
        lastSummaryPayload = summary;
        const setEl = (id, val) => {
            const el = document.getElementById(id);
            if (el) el.textContent = val;
        };

        if (!summary) return;
        setEl("kpiMarketTotalRecords", String(Number(summary.total_records || 0)));
        setEl("kpiMarketCommodities", String(Number(summary.commodities_count || 0)));
        setEl("kpiMarketCount", String(Number(summary.markets_count || 0)));
        setEl("kpiMarketLatestDate", summary.latest_arrival_date || "—");

        const badge = document.getElementById("cardMarketPriceBadge");
        if (badge) {
            const cnt = Number(summary.total_records || 0);
            if (cnt > 0) {
                badge.textContent = String(cnt);
                badge.style.display = "inline-block";
            } else {
                badge.style.display = "none";
            }
        }
    }

    function renderSourceBanner(meta) {
        const banner = document.getElementById("marketSourceStatusBanner");
        if (!banner || !meta) return;

        const provider = meta.provider_status || {};
        const sourcesText = Array.isArray(meta.source_name) && meta.source_name.length
            ? meta.source_name.join(", ")
            : (provider.source_name || "Agmarknet (data.gov.in)");

        let statusBadge = "";
        let statusCls = "status-unavailable";
        if (meta.data_status === "live_synced" || meta.data_status === "cached_fresh") {
            statusCls = "status-fresh";
            statusBadge = `<span class="mkt-freshness-pill pill-fresh">🟢 ${escapeHtml(t("mkt_status_fresh", "Fresh / Updated"))}</span>`;
        } else if (meta.data_status === "stale_cached") {
            statusCls = "status-stale";
            statusBadge = `<span class="mkt-freshness-pill pill-stale">🕒 ${escapeHtml(t("mkt_status_stale", "Cached (Stale — Not Live)"))}</span>`;
        } else {
            statusCls = "status-unavailable";
            statusBadge = `<span class="mkt-freshness-pill pill-unavailable">⚠️ ${escapeHtml(t("mkt_status_unavailable", "No Live / Cached Prices"))}</span>`;
        }

        const updatedPart = meta.last_updated_at
            ? `${escapeHtml(t("mkt_last_updated_lbl", "Last Updated"))}: <strong>${escapeHtml(meta.last_updated_at)}</strong>`
            : escapeHtml(t("mkt_never_synced", "No market feed synced yet"));
        const arrivalPart = meta.latest_arrival_date
            ? ` · ${escapeHtml(t("mkt_latest_arrival_lbl", "Latest Arrival Date"))}: <strong>${escapeHtml(meta.latest_arrival_date)}</strong>`
            : "";

        const limitationHtml = provider.limitation
            ? `<div class="mkt-limitation-note">ℹ️ ${escapeHtml(provider.limitation)}</div>`
            : "";

        banner.className = `market-source-banner ${statusCls}`;
        banner.innerHTML = `
            <div class="mkt-source-row">
                <div>
                    <span class="mkt-source-title">🏛️ ${escapeHtml(t("mkt_source_lbl", "Data Source"))}: <strong>${escapeHtml(sourcesText)}</strong></span>
                    <div class="mkt-source-meta">${updatedPart}${arrivalPart}</div>
                </div>
                <div>${statusBadge}</div>
            </div>
            ${limitationHtml}
        `;
    }

    function populateFilterSelects() {
        const commSel = document.getElementById("marketFilterCommodity");
        const stateSel = document.getElementById("marketFilterState");
        const distSel = document.getElementById("marketFilterDistrict");
        const mktSel = document.getElementById("marketFilterMarket");

        if (commSel) {
            const prev = commSel.value || "";
            const optAll = `<option value="">${escapeHtml(t("mkt_opt_all_commodities", "All Commodities"))}</option>`;
            const recorded = (cachedCommodities.commodities || []).map(
                (c) => `<option value="${escapeHtml(c.commodity_name)}">${escapeHtml(c.commodity_name)} (${Number(c.record_count || 0)})</option>`
            );
            const recSet = new Set((cachedCommodities.commodities || []).map((c) => c.commodity_name.toLowerCase()));
            const farmerSuggestions = (cachedCommodities.farmer_crops || [])
                .filter((c) => c.crop_name && !recSet.has(c.crop_name.toLowerCase()))
                .map((c) => `<option value="${escapeHtml(c.crop_name)}">${escapeHtml(c.crop_name)} — ${escapeHtml(t("mkt_my_crop_tag", "My Crop"))}</option>`);

            let html = optAll;
            if (recorded.length) {
                html += `<optgroup label="${escapeHtml(t("mkt_group_recorded", "Available in Mandi Records"))}">${recorded.join("")}</optgroup>`;
            }
            if (farmerSuggestions.length) {
                html += `<optgroup label="${escapeHtml(t("mkt_group_farmer_crops", "Your Registered Crops"))}">${farmerSuggestions.join("")}</optgroup>`;
            }
            commSel.innerHTML = html;
            if (prev) commSel.value = prev;
        }

        if (stateSel) {
            const prevState = stateSel.value || "";
            stateSel.innerHTML = `<option value="">${escapeHtml(t("mkt_opt_all_states", "All States"))}</option>`
                + (cachedLocations.states || []).map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
            if (prevState) stateSel.value = prevState;
        }

        if (distSel) {
            const prevDist = distSel.value || "";
            distSel.innerHTML = `<option value="">${escapeHtml(t("mkt_opt_all_districts", "All Districts"))}</option>`
                + (cachedLocations.districts || []).map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join("");
            if (prevDist) distSel.value = prevDist;
        }

        if (mktSel) {
            const prevMkt = mktSel.value || "";
            mktSel.innerHTML = `<option value="">${escapeHtml(t("mkt_opt_all_markets", "All Mandis / Markets"))}</option>`
                + (cachedLocations.markets || []).map((m) => `<option value="${escapeHtml(m.market_name)}">${escapeHtml(m.market_name)} (${escapeHtml(m.district)})</option>`).join("");
            if (prevMkt) mktSel.value = prevMkt;
        }
    }

    function renderPricesTable(payload) {
        lastPricesPayload = payload;
        const wrap = document.getElementById("marketPricesTableWrap");
        const tbody = document.getElementById("marketPricesTableBody");
        const emptyEl = document.getElementById("marketEmptyState");
        const pagBar = document.getElementById("marketPaginationBar");
        const pageInfo = document.getElementById("marketPageInfo");
        const prevBtn = document.getElementById("marketPrevPageBtn");
        const nextBtn = document.getElementById("marketNextPageBtn");

        renderSourceBanner(payload.metadata || {});

        const rows = Array.isArray(payload.prices) ? payload.prices : [];
        const pag = payload.pagination || {};

        if (!rows.length) {
            if (wrap) wrap.style.display = "none";
            if (pagBar) pagBar.style.display = "none";
            if (emptyEl) emptyEl.style.display = "flex";
            return;
        }

        if (emptyEl) emptyEl.style.display = "none";
        if (wrap) wrap.style.display = "block";
        if (tbody) {
            tbody.innerHTML = rows.map((row) => {
                const staleTag = row.is_stale
                    ? `<span class="mkt-mini-stale" title="${escapeHtml(t("mkt_status_stale", "Cached (Stale — Not Live)"))}">🕒</span>`
                    : "";
                return `
                    <tr data-market-id="${row.id}">
                        <td>
                            <div class="mkt-comm-name">${escapeHtml(row.commodity_name)}</div>
                            <div class="mkt-comm-meta">${escapeHtml(row.variety || "Standard")} · ${escapeHtml(row.commodity_category || "Other")}</div>
                        </td>
                        <td>
                            <div class="mkt-loc-name">${escapeHtml(row.market_name)}</div>
                            <div class="mkt-loc-sub">${escapeHtml(row.district)}, ${escapeHtml(row.state)}</div>
                        </td>
                        <td class="mkt-price-cell">${escapeHtml(formatInrPrice(row.minimum_price))}</td>
                        <td class="mkt-price-cell mkt-modal-price">
                            <strong>${escapeHtml(formatInrPrice(row.modal_price))}</strong>
                            <small>${escapeHtml(row.price_unit || "INR/Quintal")}</small>
                        </td>
                        <td class="mkt-price-cell">${escapeHtml(formatInrPrice(row.maximum_price))}</td>
                        <td>
                            <span>${escapeHtml(row.arrival_date || "—")}</span>
                        </td>
                        <td>
                            <span class="mkt-source-pill">${escapeHtml(row.source || "—")} ${staleTag}</span>
                        </td>
                        <td style="text-align:right;">
                            <button type="button" class="btn-dwa-toggle btn-market-detail" data-price-id="${row.id}">${escapeHtml(t("btn_view_details", "Details"))}</button>
                        </td>
                    </tr>
                `;
            }).join("");
        }

        if (pagBar && pag.total_pages > 0) {
            pagBar.style.display = "flex";
            if (pageInfo) {
                pageInfo.textContent = `${t("mkt_page_lbl", "Page")} ${pag.page} ${t("mkt_of_lbl", "of")} ${pag.total_pages} (${pag.total_items} ${t("mkt_records_lbl", "records")})`;
            }
            if (prevBtn) prevBtn.disabled = !pag.has_prev;
            if (nextBtn) nextBtn.disabled = !pag.has_next;
        } else if (pagBar) {
            pagBar.style.display = "none";
        }
    }

    async function loadDropdownContexts() {
        const token = getAuthToken();
        if (!token) return;

        const stateVal = document.getElementById("marketFilterState")?.value || "";
        const distVal = document.getElementById("marketFilterDistrict")?.value || "";
        const qsLoc = new URLSearchParams();
        if (stateVal) qsLoc.set("state", stateVal);
        if (distVal) qsLoc.set("district", distVal);

        const qsComm = new URLSearchParams();
        if (stateVal) qsComm.set("state", stateVal);
        if (distVal) qsComm.set("district", distVal);

        try {
            const [locRes, commRes] = await Promise.all([
                fetch(`/api/market/locations?${qsLoc.toString()}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                }),
                fetch(`/api/market/commodities?${qsComm.toString()}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                })
            ]);

            const locData = await parseJsonSafe(locRes);
            if (locRes.ok && locData.status === "success") {
                cachedLocations = locData;
            }
            const commData = await parseJsonSafe(commRes);
            if (commRes.ok && commData.status === "success") {
                cachedCommodities = commData;
            }
            populateFilterSelects();
        } catch (err) {
            console.warn("Could not load market filter options:", err);
        }
    }

    async function loadMarketSummary() {
        const token = getAuthToken();
        if (!token) return;
        try {
            const res = await fetch("/api/market/summary", {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data.status === "success") {
                renderSummaryKpis(data);
            }
        } catch (err) {
            console.warn("Could not load market summary:", err);
        }
    }

    async function loadMarketPrices(page = 1) {
        const token = getAuthToken();
        if (!token) return;

        currentPage = Math.max(1, page);
        showError("");
        setLoading(true);

        const qs = new URLSearchParams({
            page: String(currentPage),
            per_page: String(perPage)
        });
        const qVal = document.getElementById("marketSearchInput")?.value.trim() || "";
        const commVal = document.getElementById("marketFilterCommodity")?.value || "";
        const stateVal = document.getElementById("marketFilterState")?.value || "";
        const distVal = document.getElementById("marketFilterDistrict")?.value || "";
        const mktVal = document.getElementById("marketFilterMarket")?.value || "";
        const dateVal = document.getElementById("marketFilterDate")?.value || "";

        if (qVal) qs.set("q", qVal);
        if (commVal) qs.set("commodity", commVal);
        if (stateVal) qs.set("state", stateVal);
        if (distVal) qs.set("district", distVal);
        if (mktVal) qs.set("market", mktVal);
        if (dateVal) qs.set("date", dateVal);

        try {
            const res = await fetch(`/api/market/prices?${qs.toString()}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            setLoading(false);

            if (!res.ok || data.status !== "success") {
                showError(data.message || t("mkt_load_error", "Unable to load market prices right now."));
                return;
            }
            renderPricesTable(data);
        } catch (err) {
            setLoading(false);
            showError(t("mkt_load_error", "Unable to load market prices right now."));
        }
    }

    async function triggerLiveSync() {
        const token = getAuthToken();
        const btn = document.getElementById("btnSyncMarketPrices");
        if (!token) return;

        if (btn) btn.disabled = true;
        showSyncNotice(t("mkt_syncing_msg", "Checking official Agmarknet market price feed..."), false);

        const payload = {
            commodity: document.getElementById("marketFilterCommodity")?.value || undefined,
            state: document.getElementById("marketFilterState")?.value || undefined,
            district: document.getElementById("marketFilterDistrict")?.value || undefined,
            market: document.getElementById("marketFilterMarket")?.value || undefined,
            limit: 50
        };

        try {
            const res = await fetch("/api/market/sync", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${token}`
                },
                body: JSON.stringify(payload)
            });
            const data = await parseJsonSafe(res);

            if (!res.ok || data.status !== "success") {
                showSyncNotice(data.message || t("mkt_sync_unavailable", "Official market price sync is currently unavailable."), true);
            } else {
                showSyncNotice(
                    data.message || `${t("mkt_sync_success", "Market feed synchronized")}: ${Number(data.fetched_count || 0)}`,
                    false
                );
                await Promise.all([loadMarketSummary(), loadDropdownContexts(), loadMarketPrices(1)]);
            }
        } catch (err) {
            showSyncNotice(t("mkt_sync_unavailable", "Official market price sync is currently unavailable."), true);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function openPriceDetailModal(priceId) {
        const token = getAuthToken();
        const modal = document.getElementById("marketPriceDetailModal");
        const body = document.getElementById("marketPriceDetailBody");
        if (!token || !modal || !body) return;

        body.innerHTML = `<p style="color:#64748b;">${escapeHtml(t("mkt_loading_prices", "Loading market price records..."))}</p>`;
        modal.style.display = "flex";
        modal.setAttribute("aria-hidden", "false");

        try {
            const res = await fetch(`/api/market/prices/${priceId}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (!res.ok || !data.price) {
                body.innerHTML = `<p style="color:#dc2626;">${escapeHtml(data.message || t("mkt_load_error", "Unable to load record."))}</p>`;
                return;
            }
            const p = data.price;
            const freshness = p.is_stale
                ? `<span class="mkt-freshness-pill pill-stale">🕒 ${escapeHtml(t("mkt_status_stale", "Cached (Stale — Not Live)"))}</span>`
                : `<span class="mkt-freshness-pill pill-fresh">🟢 ${escapeHtml(t("mkt_status_fresh", "Fresh / Updated"))}</span>`;

            body.innerHTML = `
                <div class="mkt-detail-grid">
                    <div><small>${escapeHtml(t("th_mkt_commodity", "Commodity"))}</small><strong>${escapeHtml(p.commodity_name)} (${escapeHtml(p.variety || "Standard")})</strong></div>
                    <div><small>${escapeHtml(t("lbl_mkt_category", "Category"))}</small><strong>${escapeHtml(p.commodity_category || "Other")}</strong></div>
                    <div><small>${escapeHtml(t("th_mkt_market", "Market / APMC"))}</small><strong>${escapeHtml(p.market_name)}</strong></div>
                    <div><small>${escapeHtml(t("lbl_mkt_location", "District / State"))}</small><strong>${escapeHtml(p.district)}, ${escapeHtml(p.state)}</strong></div>
                    <div><small>${escapeHtml(t("th_mkt_min", "Min Price"))}</small><strong>${escapeHtml(formatInrPrice(p.minimum_price))}</strong></div>
                    <div><small>${escapeHtml(t("th_mkt_modal", "Modal Price"))}</small><strong style="color:#15803d;">${escapeHtml(formatInrPrice(p.modal_price))}</strong></div>
                    <div><small>${escapeHtml(t("th_mkt_max", "Max Price"))}</small><strong>${escapeHtml(formatInrPrice(p.maximum_price))}</strong></div>
                    <div><small>${escapeHtml(t("lbl_mkt_unit", "Price Unit"))}</small><strong>${escapeHtml(p.price_unit || "INR/Quintal")}</strong></div>
                    <div><small>${escapeHtml(t("th_mkt_date", "Arrival Date"))}</small><strong>${escapeHtml(p.arrival_date || "—")}</strong></div>
                    <div><small>${escapeHtml(t("lbl_mkt_grade", "Grade"))}</small><strong>${escapeHtml(p.grade || "FAQ")}</strong></div>
                    <div><small>${escapeHtml(t("mkt_source_lbl", "Data Source"))}</small><strong>${escapeHtml(p.source || "—")}</strong></div>
                    <div><small>${escapeHtml(t("mkt_last_updated_lbl", "Last Updated"))}</small><strong>${escapeHtml(p.fetched_at || "—")}</strong> ${freshness}</div>
                </div>
            `;
        } catch {
            body.innerHTML = `<p style="color:#dc2626;">${escapeHtml(t("mkt_load_error", "Unable to load record."))}</p>`;
        }
    }

    function bindEvents() {
        document.getElementById("btnApplyMarketFilters")?.addEventListener("click", () => loadMarketPrices(1));
        document.getElementById("marketSearchInput")?.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                loadMarketPrices(1);
            }
        });

        document.getElementById("btnClearMarketFilters")?.addEventListener("click", async () => {
            const ids = ["marketSearchInput", "marketFilterCommodity", "marketFilterState", "marketFilterDistrict", "marketFilterMarket", "marketFilterDate"];
            ids.forEach((id) => {
                const el = document.getElementById(id);
                if (el) el.value = "";
            });
            showSyncNotice("");
            await loadDropdownContexts();
            await loadMarketPrices(1);
        });

        document.getElementById("marketFilterState")?.addEventListener("change", async () => {
            const distEl = document.getElementById("marketFilterDistrict");
            const mktEl = document.getElementById("marketFilterMarket");
            if (distEl) distEl.value = "";
            if (mktEl) mktEl.value = "";
            await loadDropdownContexts();
            await loadMarketPrices(1);
        });

        document.getElementById("marketFilterDistrict")?.addEventListener("change", async () => {
            const mktEl = document.getElementById("marketFilterMarket");
            if (mktEl) mktEl.value = "";
            await loadDropdownContexts();
            await loadMarketPrices(1);
        });

        ["marketFilterCommodity", "marketFilterMarket", "marketFilterDate"].forEach((id) => {
            document.getElementById(id)?.addEventListener("change", () => loadMarketPrices(1));
        });

        document.getElementById("btnSyncMarketPrices")?.addEventListener("click", triggerLiveSync);

        document.getElementById("marketPrevPageBtn")?.addEventListener("click", () => {
            if (currentPage > 1) loadMarketPrices(currentPage - 1);
        });
        document.getElementById("marketNextPageBtn")?.addEventListener("click", () => {
            if (lastPricesPayload?.pagination?.has_next) loadMarketPrices(currentPage + 1);
        });

        document.getElementById("marketPricesTableBody")?.addEventListener("click", (e) => {
            const btn = e.target.closest(".btn-market-detail");
            if (btn) {
                const pid = btn.getAttribute("data-price-id");
                if (pid) openPriceDetailModal(pid);
            }
        });

        const closeModal = () => {
            const modal = document.getElementById("marketPriceDetailModal");
            if (modal) {
                modal.style.display = "none";
                modal.setAttribute("aria-hidden", "true");
            }
        };
        document.getElementById("btnCloseMarketDetail")?.addEventListener("click", closeModal);
        document.getElementById("btnDismissMarketDetail")?.addEventListener("click", closeModal);

        const refreshOnLang = () => {
            populateFilterSelects();
            if (lastSummaryPayload) renderSummaryKpis(lastSummaryPayload);
            if (lastPricesPayload) renderPricesTable(lastPricesPayload);
        };
        document.getElementById("lang-select")?.addEventListener("change", () => setTimeout(refreshOnLang, 60));
        window.addEventListener("languageChanged", refreshOnLang);
    }

    async function init() {
        if (!document.getElementById("marketPricesSection")) return;
        bindEvents();
        if (!getAuthToken()) return;
        await Promise.all([loadMarketSummary(), loadDropdownContexts(), loadMarketPrices(1)]);
    }

    document.addEventListener("DOMContentLoaded", init);
    window.MarketPrices = {
        reload: async () => {
            await Promise.all([loadMarketSummary(), loadDropdownContexts(), loadMarketPrices(currentPage)]);
            window.dispatchEvent(new CustomEvent("marketPricesUpdated"));
        },
        sync: triggerLiveSync
    };
})();
