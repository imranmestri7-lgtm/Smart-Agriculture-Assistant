/**
 * AgriSmart - Feature Upgrade 12, Phase 2: Market Comparison, History & Visual Analytics Controller
 * Features:
 * - Multi-mandi price comparison with strict unit/variety compatibility & arrival-date mismatch notices
 * - Historical price tracking across 7d, 30d, 90d, All, and Custom date ranges
 * - Descriptive statistical cards (High, Low, Avg, Latest, Previous Change %)
 * - Interactive responsive SVG trend chart (Modal/Min/Max) and Market-wise comparison bar chart
 */

(function () {
    "use strict";

    let activePeriod = "30d";
    let histPage = 1;
    const histPerPage = 10;
    let lastCompareData = null;
    let lastAnalyticsData = null;
    let lastHistoryData = null;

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
            return { status: "error", message: `HTTP ${res.status}` };
        }
    }

    function formatInr(val) {
        if (val === null || val === undefined || Number.isNaN(Number(val))) {
            return t("mkt_not_reported", "Not reported");
        }
        return `₹${Number(val).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
    }

    async function populatePhase2Selectors() {
        const token = getAuthToken();
        if (!token) return;

        try {
            const [commRes, locRes] = await Promise.all([
                fetch("/api/market/commodities", { cache: "no-store", headers: { "Authorization": `Bearer ${token}` } }),
                fetch("/api/market/locations", { cache: "no-store", headers: { "Authorization": `Bearer ${token}` } })
            ]);
            const commData = await parseJsonSafe(commRes);
            const locData = await parseJsonSafe(locRes);

            const commodities = (commData.commodities || []).map((c) => c.commodity_name);
            const states = locData.states || [];
            const markets = locData.markets || [];

            const cmpCommSel = document.getElementById("mktCompareCommodity");
            const histCommSel = document.getElementById("mktHistoryCommodity");
            [cmpCommSel, histCommSel].forEach((sel) => {
                if (!sel) return;
                const prev = sel.value;
                const opts = commodities.length
                    ? commodities.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")
                    : `<option value="">${escapeHtml(t("mkt_opt_all_commodities", "All Commodities"))}</option>`;
                sel.innerHTML = opts;
                if (prev && commodities.includes(prev)) {
                    sel.value = prev;
                } else if (commodities.length) {
                    sel.value = commodities[0];
                }
            });

            const cmpStateSel = document.getElementById("mktCompareState");
            if (cmpStateSel) {
                const prevS = cmpStateSel.value || "";
                cmpStateSel.innerHTML = `<option value="">${escapeHtml(t("mkt_opt_all_states", "All States"))}</option>`
                    + states.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
                if (prevS) cmpStateSel.value = prevS;
            }

            const histMktSel = document.getElementById("mktHistoryMarket");
            if (histMktSel) {
                const prevM = histMktSel.value || "";
                histMktSel.innerHTML = `<option value="">${escapeHtml(t("mkt_opt_all_markets", "All Mandis / Markets"))}</option>`
                    + markets.map((m) => `<option value="${escapeHtml(m.market_name)}">${escapeHtml(m.market_name)}</option>`).join("");
                if (prevM) histMktSel.value = prevM;
            }
        } catch (err) {
            console.warn("Could not load phase 2 market options:", err);
        }
    }

    function syncDynamicVariantUnitSelect(selectId, items, allLabel) {
        const sel = document.getElementById(selectId);
        if (!sel) return;
        const prev = sel.value || "";
        const list = Array.isArray(items) ? items : [];
        sel.innerHTML = `<option value="">${escapeHtml(allLabel)}</option>`
            + list.map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join("");
        if (prev && list.includes(prev)) {
            sel.value = prev;
        }
    }

    function renderComparisonSection(data) {
        lastCompareData = data;
        const noticeEl = document.getElementById("mktCompareNotice");
        const cardsEl = document.getElementById("mktCompareCards");
        const tableWrap = document.getElementById("mktCompareTableWrap");
        const tbody = document.getElementById("mktCompareTableBody");
        const emptyEl = document.getElementById("mktCompareEmpty");
        const discEl = document.getElementById("mktCompareDisclaimer");

        if (!data || !data.has_data) {
            if (noticeEl) noticeEl.style.display = "none";
            if (cardsEl) cardsEl.style.display = "none";
            if (tableWrap) tableWrap.style.display = "none";
            if (discEl) discEl.style.display = "none";
            if (emptyEl) emptyEl.style.display = "flex";
            return;
        }

        syncDynamicVariantUnitSelect("mktCompareVariety", data.available_varieties, t("mkt_opt_all_varieties", "All Varieties"));
        syncDynamicVariantUnitSelect("mktCompareUnit", data.available_units, t("mkt_opt_all_units", "All Units"));

        if (emptyEl) emptyEl.style.display = "none";

        const notices = [];
        if (data.incompatibility_message) {
            notices.push(`⚠️ ${data.incompatibility_message}`);
        }
        if (data.has_date_mismatch) {
            notices.push(
                `📅 ${t("mkt_date_mismatch_warn", "Arrival dates differ across markets")} (${(data.arrival_dates || []).join(" · ")}).`
            );
        }
        if (noticeEl) {
            if (notices.length) {
                noticeEl.innerHTML = notices.map((n) => `<div>${escapeHtml(n)}</div>`).join("");
                noticeEl.style.display = "block";
            } else {
                noticeEl.style.display = "none";
            }
        }

        const sum = data.comparison_summary;
        if (cardsEl) {
            if (sum && data.comparable) {
                const pctStr = sum.percentage_difference !== null && sum.percentage_difference !== undefined
                    ? `${sum.percentage_difference}%`
                    : "—";
                cardsEl.innerHTML = `
                    <div class="mkt-an-card card-high">
                        <small>${escapeHtml(t("mkt_cmp_highest", "Highest Modal Mandi"))}</small>
                        <strong>${escapeHtml(formatInr(sum.highest_market.modal_price))}</strong>
                        <span>${escapeHtml(sum.highest_market.market_name)} (${escapeHtml(sum.highest_market.arrival_date || "—")})</span>
                    </div>
                    <div class="mkt-an-card card-low">
                        <small>${escapeHtml(t("mkt_cmp_lowest", "Lowest Modal Mandi"))}</small>
                        <strong>${escapeHtml(formatInr(sum.lowest_market.modal_price))}</strong>
                        <span>${escapeHtml(sum.lowest_market.market_name)} (${escapeHtml(sum.lowest_market.arrival_date || "—")})</span>
                    </div>
                    <div class="mkt-an-card card-diff">
                        <small>${escapeHtml(t("mkt_cmp_spread", "Price Difference"))}</small>
                        <strong>${escapeHtml(formatInr(sum.price_difference))}</strong>
                        <span>${escapeHtml(sum.price_unit)} · ${escapeHtml(sum.variety)}</span>
                    </div>
                    <div class="mkt-an-card card-pct">
                        <small>${escapeHtml(t("mkt_cmp_pct_diff", "Percentage Spread"))}</small>
                        <strong>${escapeHtml(pctStr)}</strong>
                        <span>${Number(sum.compared_markets_count || 0)} ${escapeHtml(t("mkt_mandis_lbl", "mandis"))}</span>
                    </div>
                `;
                cardsEl.style.display = "grid";
            } else {
                cardsEl.style.display = "none";
            }
        }

        const rows = Array.isArray(data.markets) ? data.markets : [];
        if (tableWrap && tbody) {
            tbody.innerHTML = rows.map((m) => `
                <tr>
                    <td>
                        <div class="mkt-loc-name">${escapeHtml(m.market_name)}</div>
                        <div class="mkt-loc-sub">${escapeHtml(m.district)}, ${escapeHtml(m.state)}</div>
                    </td>
                    <td>${escapeHtml(m.variety || "Standard")}</td>
                    <td>${escapeHtml(formatInr(m.minimum_price))}</td>
                    <td class="mkt-modal-price"><strong>${escapeHtml(formatInr(m.modal_price))}</strong></td>
                    <td>${escapeHtml(formatInr(m.maximum_price))}</td>
                    <td>${escapeHtml(m.price_unit || "INR/Quintal")}</td>
                    <td>${escapeHtml(m.arrival_date || "—")}</td>
                    <td><span class="mkt-source-pill">${escapeHtml(m.source || "—")}</span></td>
                </tr>
            `).join("");
            tableWrap.style.display = rows.length ? "block" : "none";
        }

        if (discEl && data.disclaimer) {
            discEl.textContent = `ℹ️ ${data.disclaimer}`;
            discEl.style.display = "block";
        }
    }

    async function loadMarketComparison() {
        const token = getAuthToken();
        const comm = document.getElementById("mktCompareCommodity")?.value || "";
        if (!token || !comm) {
            renderComparisonSection({ has_data: false });
            return;
        }

        const qs = new URLSearchParams({ commodity: comm });
        const v = document.getElementById("mktCompareVariety")?.value || "";
        const u = document.getElementById("mktCompareUnit")?.value || "";
        const s = document.getElementById("mktCompareState")?.value || "";
        if (v) qs.set("variety", v);
        if (u) qs.set("unit", u);
        if (s) qs.set("state", s);

        try {
            const res = await fetch(`/api/market/compare?${qs.toString()}`, {
                cache: "no-store",
                headers: { "Authorization": `Bearer ${token}` }
            });
            const data = await parseJsonSafe(res);
            if (res.ok && data.status === "success") {
                renderComparisonSection(data);
            } else {
                renderComparisonSection({ has_data: false });
            }
        } catch (err) {
            console.warn("Could not load market comparison:", err);
        }
    }

    function renderAnalyticsCards(anData) {
        const cardsEl = document.getElementById("mktAnalyticsCards");
        const noticeEl = document.getElementById("mktAnalyticsNotice");
        const discEl = document.getElementById("mktHistoryDisclaimer");
        if (!cardsEl) return;

        if (!anData || !anData.has_data) {
            cardsEl.style.display = "none";
            if (noticeEl) noticeEl.style.display = "none";
            if (discEl) discEl.style.display = "none";
            return;
        }

        syncDynamicVariantUnitSelect("mktHistoryVariety", anData.available_varieties, t("mkt_opt_all_varieties", "All Varieties"));
        syncDynamicVariantUnitSelect("mktHistoryUnit", anData.available_units, t("mkt_opt_all_units", "All Units"));

        if (!anData.unit_compatible) {
            if (noticeEl) {
                noticeEl.textContent = `⚠️ ${anData.incompatibility_message}`;
                noticeEl.style.display = "block";
            }
            cardsEl.style.display = "none";
            if (discEl) discEl.style.display = "none";
            return;
        }

        if (noticeEl) noticeEl.style.display = "none";
        const an = anData.analytics;
        if (!an) {
            cardsEl.style.display = "none";
            return;
        }

        const hasDiff = an.price_change !== null && an.price_change !== undefined;
        const diffSign = hasDiff && an.price_change > 0 ? "+" : "";
        const pctPart = an.percentage_change !== null && an.percentage_change !== undefined
            ? ` (${an.percentage_change > 0 ? "+" : ""}${an.percentage_change}%)`
            : "";
        const changeCls = !hasDiff ? "" : (an.price_change > 0 ? "is-up" : (an.price_change < 0 ? "is-down" : ""));

        cardsEl.innerHTML = `
            <div class="mkt-an-card card-high">
                <small>${escapeHtml(t("mkt_an_highest", "Highest Modal Price"))}</small>
                <strong>${escapeHtml(formatInr(an.highest_modal_price))}</strong>
                <span>${escapeHtml(an.highest_modal_market || "")} · ${escapeHtml(an.highest_modal_date || "")}</span>
            </div>
            <div class="mkt-an-card card-low">
                <small>${escapeHtml(t("mkt_an_lowest", "Lowest Modal Price"))}</small>
                <strong>${escapeHtml(formatInr(an.lowest_modal_price))}</strong>
                <span>${escapeHtml(an.lowest_modal_market || "")} · ${escapeHtml(an.lowest_modal_date || "")}</span>
            </div>
            <div class="mkt-an-card card-avg">
                <small>${escapeHtml(t("mkt_an_avg", "Average Modal Price"))}</small>
                <strong>${escapeHtml(formatInr(an.average_modal_price))}</strong>
                <span>${Number(an.records_analyzed || 0)} ${escapeHtml(t("mkt_records_lbl", "records"))} (${escapeHtml(an.price_unit)})</span>
            </div>
            <div class="mkt-an-card card-latest">
                <small>${escapeHtml(t("mkt_an_latest", "Latest Modal Price"))}</small>
                <strong>${escapeHtml(formatInr(an.latest_modal_price))}</strong>
                <span>${escapeHtml(an.latest_modal_date || "—")} · ${escapeHtml(an.price_unit)}</span>
            </div>
            <div class="mkt-an-card card-change ${changeCls}">
                <small>${escapeHtml(t("mkt_an_change", "Change vs Previous"))}</small>
                <strong>${hasDiff ? `${diffSign}${escapeHtml(formatInr(an.price_change))}${escapeHtml(pctPart)}` : "—"}</strong>
                <span>${escapeHtml(an.comparison_period_note || "")}</span>
            </div>
        `;
        cardsEl.style.display = "grid";

        if (discEl && anData.disclaimer) {
            discEl.textContent = `ℹ️ ${anData.disclaimer}`;
            discEl.style.display = "block";
        }
    }

    function renderSvgPriceTrendChart(points, unitCompatible) {
        const box = document.getElementById("mktTrendChartBox");
        const readout = document.getElementById("mktTrendHoverReadout");
        if (!box) return;
        if (readout) readout.textContent = "";

        if (!unitCompatible) {
            box.innerHTML = `<div class="rep-empty-chart-notice"><span>⚠️</span><span>${escapeHtml(t("mkt_chart_incompat_unit", "Select a single price unit to render trend chart."))}</span></div>`;
            return;
        }
        if (!Array.isArray(points) || !points.length) {
            box.innerHTML = `<div class="rep-empty-chart-notice"><span>📈</span><span>${escapeHtml(t("mkt_chart_no_trend", "No recorded date points available for this selection."))}</span></div>`;
            return;
        }

        const vals = [];
        points.forEach((p) => {
            if (p.min_price !== null && p.min_price !== undefined) vals.push(Number(p.min_price));
            if (p.max_price !== null && p.max_price !== undefined) vals.push(Number(p.max_price));
            if (p.avg_modal_price !== null && p.avg_modal_price !== undefined) vals.push(Number(p.avg_modal_price));
        });
        const minVal = vals.length ? Math.min(...vals) * 0.92 : 0;
        const maxVal = vals.length ? Math.max(...vals) * 1.06 : 100;
        const span = Math.max(maxVal - minVal, 10);

        const width = Math.max(360, points.length * 64 + 80);
        const height = 210;
        const padLeft = 56;
        const padRight = 24;
        const topY = 20;
        const baseY = 165;
        const chartH = baseY - topY;
        const stepX = points.length > 1 ? (width - padLeft - padRight) / (points.length - 1) : 0;

        const mapY = (v) => baseY - ((Number(v) - minVal) / span) * chartH;

        let svg = `<svg class="rep-trend-svg mkt-svg" viewBox="0 0 ${width} ${height}">`;
        [0, 0.5, 1].forEach((f) => {
            const y = topY + f * chartH;
            const labelVal = Math.round(maxVal - f * span);
            svg += `<line x1="${padLeft}" y1="${y.toFixed(1)}" x2="${width - padRight}" y2="${y.toFixed(1)}" stroke="#e2e8f0" stroke-dasharray="3" />`;
            svg += `<text x="${padLeft - 6}" y="${(y + 4).toFixed(1)}" font-size="10" fill="#64748b" text-anchor="end">₹${labelVal}</text>`;
        });

        let modalPath = "";
        let minPath = "";
        let maxPath = "";

        points.forEach((p, idx) => {
            const x = points.length === 1 ? (width / 2) : (padLeft + idx * stepX);
            if (p.avg_modal_price !== null) {
                const ym = mapY(p.avg_modal_price);
                modalPath += `${modalPath ? "L" : "M"} ${x.toFixed(1)} ${ym.toFixed(1)} `;
            }
            if (p.min_price !== null) {
                const ymn = mapY(p.min_price);
                minPath += `${minPath ? "L" : "M"} ${x.toFixed(1)} ${ymn.toFixed(1)} `;
            }
            if (p.max_price !== null) {
                const ymx = mapY(p.max_price);
                maxPath += `${maxPath ? "L" : "M"} ${x.toFixed(1)} ${ymx.toFixed(1)} `;
            }
        });

        if (maxPath) svg += `<path d="${maxPath}" fill="none" stroke="#f59e0b" stroke-width="1.8" stroke-dasharray="4 3" />`;
        if (minPath) svg += `<path d="${minPath}" fill="none" stroke="#64748b" stroke-width="1.8" stroke-dasharray="4 3" />`;
        if (modalPath) svg += `<path d="${modalPath}" fill="none" stroke="#15803d" stroke-width="3" />`;

        points.forEach((p, idx) => {
            const x = points.length === 1 ? (width / 2) : (padLeft + idx * stepX);
            const ym = mapY(p.avg_modal_price ?? p.max_price ?? p.min_price ?? minVal);
            const tip = `${p.date}: Modal ${formatInr(p.avg_modal_price)} | Min ${formatInr(p.min_price)} | Max ${formatInr(p.max_price)} (${p.price_unit})`;
            svg += `
                <circle class="mkt-chart-dot" cx="${x.toFixed(1)}" cy="${ym.toFixed(1)}" r="5" fill="#15803d" stroke="#fff" stroke-width="1.5"
                        data-tip="${escapeHtml(tip)}" tabindex="0">
                    <title>${escapeHtml(tip)}</title>
                </circle>
            `;
            const lbl = p.date.length >= 10 ? p.date.slice(5) : p.date;
            svg += `<text x="${x.toFixed(1)}" y="186" font-size="10" fill="#475569" text-anchor="middle">${escapeHtml(lbl)}</text>`;
        });

        svg += `</svg>`;
        const legend = `
            <div class="rep-chart-legend">
                <div class="rep-legend-item"><span class="rep-legend-dot" style="background:#15803d;"></span> ${escapeHtml(t("th_mkt_modal", "Modal Price"))}</div>
                <div class="rep-legend-item"><span class="rep-legend-dot" style="background:#f59e0b;"></span> ${escapeHtml(t("th_mkt_max", "Max Price"))}</div>
                <div class="rep-legend-item"><span class="rep-legend-dot" style="background:#64748b;"></span> ${escapeHtml(t("th_mkt_min", "Min Price"))}</div>
                <div class="rep-legend-item"><small>(${escapeHtml(points[0].price_unit || "INR/Quintal")})</small></div>
            </div>
        `;
        box.innerHTML = svg + legend;

        box.querySelectorAll(".mkt-chart-dot").forEach((dot) => {
            const showTip = () => {
                if (readout) readout.textContent = dot.getAttribute("data-tip") || "";
            };
            dot.addEventListener("mouseenter", showTip);
            dot.addEventListener("focus", showTip);
            dot.addEventListener("click", showTip);
        });
    }

    function renderSvgMarketBarChart(summaries, unitCompatible) {
        const box = document.getElementById("mktMarketBarChartBox");
        const readout = document.getElementById("mktBarHoverReadout");
        if (!box) return;
        if (readout) readout.textContent = "";

        if (!unitCompatible) {
            box.innerHTML = `<div class="rep-empty-chart-notice"><span>⚠️</span><span>${escapeHtml(t("mkt_chart_incompat_unit", "Select a single price unit to compare mandis."))}</span></div>`;
            return;
        }
        const valid = (Array.isArray(summaries) ? summaries : []).filter((m) => m.latest_modal_price !== null);
        if (!valid.length) {
            box.innerHTML = `<div class="rep-empty-chart-notice"><span>🏪</span><span>${escapeHtml(t("mkt_chart_no_bars", "No mandi price summary entries to plot."))}</span></div>`;
            return;
        }

        const topBars = valid.slice(0, 7);
        const maxVal = Math.max(...topBars.map((m) => Math.max(m.latest_modal_price || 0, m.avg_modal_price || 0)), 10);
        const groupW = 68;
        const barW = 18;
        const width = Math.max(340, topBars.length * groupW + 50);
        const height = 210;
        const baseline = 158;
        const chartH = 125;

        let svg = `<svg class="rep-bar-svg mkt-svg" viewBox="0 0 ${width} ${height}">`;
        svg += `<line x1="20" y1="${baseline}" x2="${width - 20}" y2="${baseline}" stroke="#cbd5e1" stroke-dasharray="2" />`;

        topBars.forEach((m, idx) => {
            const gx = idx * groupW + 32;
            const latestV = Number(m.latest_modal_price || 0);
            const avgV = Number(m.avg_modal_price || 0);
            const hLatest = Math.max(4, Math.round((latestV / maxVal) * chartH));
            const hAvg = Math.max(4, Math.round((avgV / maxVal) * chartH));
            const tip = `${m.market_name}: Latest ${formatInr(latestV)}, Avg ${formatInr(avgV)} (${m.price_unit})`;

            svg += `
                <rect class="mkt-chart-bar" x="${gx}" y="${baseline - hLatest}" width="${barW}" height="${hLatest}" rx="3" fill="#15803d" data-tip="${escapeHtml(tip)}">
                    <title>${escapeHtml(tip)}</title>
                </rect>
                <rect class="mkt-chart-bar" x="${gx + barW + 4}" y="${baseline - hAvg}" width="${barW}" height="${hAvg}" rx="3" fill="#0284c7" data-tip="${escapeHtml(tip)}">
                    <title>${escapeHtml(tip)}</title>
                </rect>
            `;
            const shortMkt = m.market_name.length > 10 ? `${m.market_name.slice(0, 9)}…` : m.market_name;
            svg += `<text x="${gx + barW + 2}" y="176" font-size="10" fill="#475569" text-anchor="middle">${escapeHtml(shortMkt)}</text>`;
        });

        svg += `</svg>`;
        const legend = `
            <div class="rep-chart-legend">
                <div class="rep-legend-item"><span class="rep-legend-dot" style="background:#15803d;"></span> ${escapeHtml(t("mkt_an_latest", "Latest Modal Price"))}</div>
                <div class="rep-legend-item"><span class="rep-legend-dot" style="background:#0284c7;"></span> ${escapeHtml(t("mkt_an_avg", "Average Modal Price"))}</div>
                <div class="rep-legend-item"><small>(${escapeHtml(topBars[0].price_unit || "INR/Quintal")})</small></div>
            </div>
        `;
        box.innerHTML = svg + legend;

        box.querySelectorAll(".mkt-chart-bar").forEach((bar) => {
            const showTip = () => {
                if (readout) readout.textContent = bar.getAttribute("data-tip") || "";
            };
            bar.addEventListener("mouseenter", showTip);
            bar.addEventListener("click", showTip);
        });
    }

    function renderHistoryTable(data) {
        lastHistoryData = data;
        const wrap = document.getElementById("mktHistoryTableWrap");
        const tbody = document.getElementById("mktHistoryTableBody");
        const emptyEl = document.getElementById("mktHistoryEmpty");
        const pagBar = document.getElementById("mktHistPaginationBar");
        const pageInfo = document.getElementById("mktHistPageInfo");
        const prevBtn = document.getElementById("mktHistPrevBtn");
        const nextBtn = document.getElementById("mktHistNextBtn");

        const rows = Array.isArray(data && data.history) ? data.history : [];
        const pag = (data && data.pagination) || {};

        if (!rows.length) {
            if (wrap) wrap.style.display = "none";
            if (pagBar) pagBar.style.display = "none";
            if (emptyEl) emptyEl.style.display = "flex";
            return;
        }

        if (emptyEl) emptyEl.style.display = "none";
        if (wrap) wrap.style.display = "block";
        if (tbody) {
            tbody.innerHTML = rows.map((r) => `
                <tr>
                    <td>${escapeHtml(r.arrival_date || "—")}</td>
                    <td>
                        <div class="mkt-loc-name">${escapeHtml(r.market_name)}</div>
                        <div class="mkt-loc-sub">${escapeHtml(r.district)}, ${escapeHtml(r.state)}</div>
                    </td>
                    <td>${escapeHtml(r.variety || "Standard")}</td>
                    <td>${escapeHtml(formatInr(r.minimum_price))}</td>
                    <td class="mkt-modal-price"><strong>${escapeHtml(formatInr(r.modal_price))}</strong></td>
                    <td>${escapeHtml(formatInr(r.maximum_price))}</td>
                    <td>${escapeHtml(r.price_unit || "INR/Quintal")}</td>
                    <td><span class="mkt-source-pill">${escapeHtml(r.source || "—")}</span></td>
                </tr>
            `).join("");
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

    async function loadAnalyticsAndHistory(page = 1) {
        const token = getAuthToken();
        if (!token) return;

        histPage = Math.max(1, page);
        const comm = document.getElementById("mktHistoryCommodity")?.value || "";
        const mkt = document.getElementById("mktHistoryMarket")?.value || "";
        const v = document.getElementById("mktHistoryVariety")?.value || "";
        const u = document.getElementById("mktHistoryUnit")?.value || "";

        const baseQs = new URLSearchParams({ period: activePeriod });
        if (comm) baseQs.set("commodity", comm);
        if (mkt) baseQs.set("market", mkt);
        if (v) baseQs.set("variety", v);
        if (u) baseQs.set("unit", u);

        if (activePeriod === "custom") {
            const s = document.getElementById("mktHistStartDate")?.value || "";
            const e = document.getElementById("mktHistEndDate")?.value || "";
            if (!s || !e) return;
            baseQs.set("start_date", s);
            baseQs.set("end_date", e);
        }

        const histQs = new URLSearchParams(baseQs);
        histQs.set("page", String(histPage));
        histQs.set("per_page", String(histPerPage));

        try {
            const [anRes, histRes] = await Promise.all([
                fetch(`/api/market/analytics?${baseQs.toString()}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                }),
                fetch(`/api/market/history?${histQs.toString()}`, {
                    cache: "no-store",
                    headers: { "Authorization": `Bearer ${token}` }
                })
            ]);

            const anData = await parseJsonSafe(anRes);
            const histData = await parseJsonSafe(histRes);

            if (anRes.ok && anData.status === "success") {
                lastAnalyticsData = anData;
                renderAnalyticsCards(anData);
                renderSvgPriceTrendChart(anData.trend_series || [], anData.unit_compatible);
                renderSvgMarketBarChart(anData.market_summaries || [], anData.unit_compatible);
            } else {
                renderAnalyticsCards({ has_data: false });
                renderSvgPriceTrendChart([], true);
                renderSvgMarketBarChart([], true);
            }

            if (histRes.ok && histData.status === "success") {
                renderHistoryTable(histData);
            } else {
                renderHistoryTable({ history: [], pagination: {} });
            }
        } catch (err) {
            console.warn("Could not load market analytics & history:", err);
        }
    }

    function bindEvents() {
        document.getElementById("btnRunMarketCompare")?.addEventListener("click", loadMarketComparison);
        ["mktCompareCommodity", "mktCompareState"].forEach((id) => {
            document.getElementById(id)?.addEventListener("change", () => {
                const v = document.getElementById("mktCompareVariety");
                const u = document.getElementById("mktCompareUnit");
                if (v) v.value = "";
                if (u) u.value = "";
                loadMarketComparison();
            });
        });
        ["mktCompareVariety", "mktCompareUnit"].forEach((id) => {
            document.getElementById(id)?.addEventListener("change", loadMarketComparison);
        });

        ["mktHistoryCommodity", "mktHistoryMarket"].forEach((id) => {
            document.getElementById(id)?.addEventListener("change", () => {
                const v = document.getElementById("mktHistoryVariety");
                const u = document.getElementById("mktHistoryUnit");
                if (v) v.value = "";
                if (u) u.value = "";
                loadAnalyticsAndHistory(1);
            });
        });
        ["mktHistoryVariety", "mktHistoryUnit"].forEach((id) => {
            document.getElementById(id)?.addEventListener("change", () => loadAnalyticsAndHistory(1));
        });

        document.getElementById("mktPeriodPills")?.addEventListener("click", (e) => {
            const btn = e.target.closest(".cwr-filter-btn");
            if (!btn) return;
            document.querySelectorAll("#mktPeriodPills .cwr-filter-btn").forEach((b) => b.classList.remove("active"));
            btn.classList.add("active");
            activePeriod = btn.getAttribute("data-period") || "30d";
            const customWrap = document.getElementById("mktCustomDateRangeWrap");
            if (customWrap) {
                customWrap.style.display = activePeriod === "custom" ? "flex" : "none";
            }
            if (activePeriod !== "custom") {
                loadAnalyticsAndHistory(1);
            }
        });

        document.getElementById("btnApplyHistCustomDates")?.addEventListener("click", () => {
            loadAnalyticsAndHistory(1);
        });

        document.getElementById("mktHistPrevBtn")?.addEventListener("click", () => {
            if (histPage > 1) loadAnalyticsAndHistory(histPage - 1);
        });
        document.getElementById("mktHistNextBtn")?.addEventListener("click", () => {
            if (lastHistoryData?.pagination?.has_next) loadAnalyticsAndHistory(histPage + 1);
        });

        const reloadAllPhase2 = async () => {
            await populatePhase2Selectors();
            await Promise.all([loadMarketComparison(), loadAnalyticsAndHistory(1)]);
        };

        window.addEventListener("marketPricesUpdated", reloadAllPhase2);

        const refreshLabelsOnLang = () => {
            if (lastCompareData) renderComparisonSection(lastCompareData);
            if (lastAnalyticsData) {
                renderAnalyticsCards(lastAnalyticsData);
                renderSvgPriceTrendChart(lastAnalyticsData.trend_series || [], lastAnalyticsData.unit_compatible);
                renderSvgMarketBarChart(lastAnalyticsData.market_summaries || [], lastAnalyticsData.unit_compatible);
            }
            if (lastHistoryData) renderHistoryTable(lastHistoryData);
        };
        document.getElementById("lang-select")?.addEventListener("change", () => setTimeout(refreshLabelsOnLang, 70));
        window.addEventListener("languageChanged", refreshLabelsOnLang);
    }

    async function init() {
        if (!document.getElementById("marketComparisonPanel")) return;
        bindEvents();
        if (!getAuthToken()) return;
        await populatePhase2Selectors();
        await Promise.all([loadMarketComparison(), loadAnalyticsAndHistory(1)]);
    }

    document.addEventListener("DOMContentLoaded", init);
    window.MarketAnalytics = {
        reload: async () => {
            await populatePhase2Selectors();
            await Promise.all([loadMarketComparison(), loadAnalyticsAndHistory(1)]);
        }
    };
})();
