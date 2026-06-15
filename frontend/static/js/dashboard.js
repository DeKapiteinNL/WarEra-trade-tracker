// ===== Formatters =====
const fmt = (n) => n == null ? '—' : n.toLocaleString('nl-NL', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
const fmtQty = (n) => n == null ? '—' : n.toLocaleString('nl-NL', { maximumFractionDigits: 1 });

function colorClass(val) {
    if (val == null) return 'neu';
    if (val > 0) return 'pos';
    if (val < 0) return 'neg';
    return 'neu';
}

function pnlCell(val) {
    const c = colorClass(val);
    return `<td class="right ${c}">${val != null ? fmt(val) : '—'}</td>`;
}

// ===== State =====
const PERIOD_LABELS = { 1: 'Vandaag', 7: '7 dagen', 30: '30 dagen' };
let activePeriodDays = 7;
let activeGranularity = 'day';

// Cache voor lazy-loaded tabs
let cachedPositions = null;
let cachedOrders = null;
let cachedMutations = null;   // per item: herkomst-uitsplitsing (markt/fabriek)
let ordersTabLoaded = false;
let productionTabLoaded = false;
let inventoryTabLoaded = false;
let craftingTabLoaded = false;

// Tabel sortering
let sortCol = 'total_pnl';
let sortDir = -1; // -1 = desc, 1 = asc

// Drift state
let driftStep = 1;
let driftInputData = []; // [{item_code, system_qty, counted_qty}]

// ===== Tab systeem =====
function initTabs() {
    document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('tab-panel--active'));
            btn.classList.add('active');
            const panelId = 'tab-' + btn.dataset.tab;
            document.getElementById(panelId).classList.add('tab-panel--active');

            if (btn.dataset.tab === 'inventory' && !inventoryTabLoaded) loadInventoryTab();
            if (btn.dataset.tab === 'crafting' && !craftingTabLoaded) loadCraftingTab();
        });
    });
}

// ===== KPI + samenvatting =====
const periodLabel = (days) => days != null ? (PERIOD_LABELS[days] ?? `${days} d`) : 'All-time';

async function loadSummary(days) {
    // De KPI's komen sinds het buy-lot model uit loadTrading (trading/fabriek/
    // inkoopvoorraad) en loadFlow (geïnvesteerd/omzet). Hier alleen 'laatste sync'.
    try {
        const d = await fetch('/api/pnl/summary').then(r => r.json());
        document.getElementById('last-sync').textContent = d.last_sync
            ? `Laatste sync: ${new Date(d.last_sync).toLocaleString('nl-NL')}`
            : 'Nog niet gesynchroniseerd';
        return d;
    } catch { return null; }
}

// ===== Sync-status badge =====
function fmtAge(sec) {
    if (sec == null) return '';
    if (sec < 90) return `${Math.round(sec)}s geleden`;
    if (sec < 5400) return `${Math.round(sec / 60)} min geleden`;
    if (sec < 172800) return `${Math.round(sec / 3600)} u geleden`;
    return `${Math.round(sec / 86400)} d geleden`;
}

async function loadSyncStatus() {
    const el = document.getElementById('sync-badge');
    if (!el) return;
    let s;
    try {
        s = await fetch('/api/sync/status').then(r => r.json());
    } catch {
        el.textContent = '?'; el.className = 'sync-badge'; return;
    }
    if (!s.last_run) {
        el.textContent = 'Nog niet gesynct'; el.className = 'sync-badge'; return;
    }
    const age = s.age_seconds;
    const hasErrors = s.errors && Object.keys(s.errors).length > 0;
    let cls, txt;
    if (!s.ok) {
        cls = 'bad'; txt = `✗ API down · ${fmtAge(age)}`;
    } else if (age != null && age > 3600) {
        cls = 'warn'; txt = `⚠ Verouderd · ${fmtAge(age)}`;
    } else if (hasErrors) {
        cls = 'warn'; txt = `✓ met waarschuwingen · ${fmtAge(age)}`;
    } else {
        cls = 'ok'; txt = `✓ Gesynct · ${fmtAge(age)}`;
    }
    el.textContent = txt;
    el.className = `sync-badge ${cls}`;
    el.title = hasErrors
        ? `Sync ${fmtAge(age)}. Waarschuwingen: ${Object.keys(s.errors).join(', ')}`
        : `Sync ${fmtAge(age)} (${s.source ?? '—'}), ${s.trades_saved ?? 0} trades, ${s.orders_found ?? 0} orders`;
}

async function loadMutationsMap() {
    try {
        const rows = await fetch('/api/positions/mutations').then(r => r.json());
        const map = {};
        for (const m of rows) map[m.item_code] = m;
        cachedMutations = map;
    } catch {
        cachedMutations = {};
    }
    return cachedMutations;
}

async function loadPositions() {
    const [res] = await Promise.all([
        fetch('/api/positions'),
        loadMutationsMap(),
    ]);
    const rows = await res.json();
    cachedPositions = rows;
    // Unrealized & boekwaarde-KPI's komen nu uit /api/pnl/summary (loadSummary),
    // zodat ze één consistente bron hebben. Hier alleen de tabel renderen.
    renderPositionsTable(rows);
    return rows;
}

function renderPositionsTable(rows) {
    const tbody = document.getElementById('positions-body');
    if (!tbody) return;   // Portfolio-tabel niet meer in Overzicht (vervangen door Inkoopvoorraad)
    if (!rows || rows.length === 0) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Geen posities. Sync eerst.</td></tr>`;
        return;
    }

    // Voeg total_pnl + book_value toe voor sortering
    const data = rows.map(r => ({
        ...r,
        total_pnl: (r.realized_pnl ?? 0) + (r.unrealized_pnl ?? 0),
        book_value: (r.qty ?? 0) * (r.avg_cost ?? 0),
    }));

    data.sort((a, b) => {
        let av = a[sortCol], bv = b[sortCol];
        if (av == null) av = sortDir === 1 ? Infinity : -Infinity;
        if (bv == null) bv = sortDir === 1 ? Infinity : -Infinity;
        if (typeof av === 'string') return sortDir * av.localeCompare(bv);
        return sortDir * (av - bv);
    });

    tbody.innerHTML = data.map(r => {
        const alertClass = r.total_pnl < -500 ? 'row--loss-alert' : '';
        // Herkomst-tooltip op de gemengde kostprijs (markt vs fabriek)
        const m = cachedMutations ? cachedMutations[r.item_code] : null;
        let costTitle = '';
        if (m) {
            costTitle = ` title="Herkomst sinds snapshot — markt-in: ${fmtQty(m.buy_in)} · fabriek-in: ${fmtQty(m.production_in + m.craft_in)}"`;
        }
        return `<tr class="${alertClass}">
            <td>${r.item_code}</td>
            <td class="right">${fmtQty(r.qty)}</td>
            <td class="right"${costTitle} style="cursor:help">${fmt(r.avg_cost)}</td>
            <td class="right">${r.market_price != null ? fmt(r.market_price) : '<span class="neu">—</span>'}</td>
            <td class="right">${fmt(r.book_value)}</td>
            ${pnlCell(r.unrealized_pnl)}
            ${pnlCell(r.realized_pnl)}
            ${pnlCell(r.total_pnl)}
        </tr>`;
    }).join('');
}

// ===== Tabel A: Trading (geflipt, FIFO) =====
async function loadTrading(days) {
    const label = periodLabel(days);
    document.getElementById('pnl-trading-label').textContent = `Trading-winst (${label})`;
    document.getElementById('pnl-factory-label').textContent = `Inkomen fabrieken (${label})`;
    document.getElementById('pnl-avg-label').textContent = `Gem. winst/dag (${label})`;

    const url = days != null ? `/api/pnl/trading?days=${days}` : '/api/pnl/trading';
    let data;
    try {
        data = await fetch(url).then(r => r.json());
    } catch {
        document.getElementById('trading-body').innerHTML =
            `<tr><td colspan="6" class="empty-cell">Niet beschikbaar.</td></tr>`;
        const heroErr = document.getElementById('pnl-trading');
        if (heroErr) { heroErr.textContent = '—'; heroErr.className = 'value neu'; }
        return;
    }

    // KPI's: trading-winst (geflipt), fabrieksinkomen, gem/dag, inkoopvoorraad-waarde
    const heroEl = document.getElementById('pnl-trading');
    heroEl.textContent = fmt(data.total_trading_pnl);
    heroEl.className = `value ${colorClass(data.total_trading_pnl)}`;

    const facEl = document.getElementById('pnl-factory');
    facEl.textContent = fmt(data.total_factory_revenue);
    facEl.className = 'value neu';

    const inkEl = document.getElementById('pnl-inkoop');
    inkEl.textContent = fmt(data.inkoop_total_value);
    inkEl.className = 'value neu';

    const avgEl = document.getElementById('pnl-avg');
    const avg = days != null ? data.total_trading_pnl / days : null;
    avgEl.textContent = avg != null ? fmt(avg) : '—';
    avgEl.className = `value ${colorClass(avg)}`;

    const totalEl = document.getElementById('trading-total');
    totalEl.textContent = `(${label})` + (data.items.length ? ` · winst ${fmt(data.total_trading_pnl)} · fabriek ${fmt(data.total_factory_revenue)}` : '');
    totalEl.className = `meta ${colorClass(data.total_trading_pnl)}`;

    // Inkoopvoorraad-tabel (altijd 'nu', los van periode)
    renderInkoop(data.inkoop, data.inkoop_total_value);

    const tbody = document.getElementById('trading-body');
    const flips = data.items.filter(t => t.matched_qty > 0 || t.factory_sold_qty > 0);
    if (!flips.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">Nog geen markt buy↔sell matches in deze periode.</td></tr>`;
        return;
    }
    tbody.innerHTML = flips.map(t => `<tr>
        <td>${t.item_code}</td>
        <td class="right">${fmtQty(t.matched_qty)}${t.factory_sold_qty > 0 ? ` <span class="neu" title="daarnaast ${fmtQty(t.factory_sold_qty)} fabrieks-/basisverkoop, opbrengst ${fmt(t.factory_revenue)} (geen flip)">+f</span>` : ''}</td>
        <td class="right">${t.matched_buy_avg != null ? fmt(t.matched_buy_avg) : '<span class="neu">—</span>'}</td>
        <td class="right">${t.matched_sell_avg != null ? fmt(t.matched_sell_avg) : '<span class="neu">—</span>'}</td>
        ${pnlCell(t.trading_pnl)}
    </tr>`).join('');
}

function renderInkoop(inkoop, totalValue) {
    const totalEl = document.getElementById('inkoop-total');
    if (totalEl) {
        totalEl.textContent = inkoop && inkoop.length ? `· waarde ${fmt(totalValue)}` : '';
    }
    const tbody = document.getElementById('inkoop-body');
    if (!tbody) return;
    if (!inkoop || !inkoop.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">Geen openstaande inkoop — alle ingekochte goederen zijn verkocht/verbruikt.</td></tr>`;
        return;
    }
    tbody.innerHTML = inkoop.map(r => `<tr>
        <td>${r.item_code}</td>
        <td class="right">${fmtQty(r.qty)}</td>
        <td class="right">${r.avg_cost != null ? fmt(r.avg_cost) : '<span class="neu">—</span>'}</td>
        <td class="right">${r.market_price != null ? fmt(r.market_price) : '<span class="neu">—</span>'}</td>
        <td class="right">${fmt(r.value)}</td>
        ${pnlCell(r.unrealized)}
    </tr>`).join('');
}

// ===== Tabel C: Gekocht / verkocht deze periode =====
async function loadFlow(days) {
    const label = periodLabel(days);
    document.getElementById('flow-period-label').textContent = `(${label})`;
    document.getElementById('pnl-invested-label').textContent = `Geïnvesteerd (${label})`;
    document.getElementById('pnl-revenue-label').textContent = `Omzet (${label})`;

    const url = days != null ? `/api/trades/flow?days=${days}` : '/api/trades/flow';
    let rows;
    try {
        rows = await fetch(url).then(r => r.json());
    } catch {
        document.getElementById('flow-body').innerHTML =
            `<tr><td colspan="6" class="empty-cell">Niet beschikbaar.</td></tr>`;
        return;
    }

    // KPI's Geïnvesteerd / Omzet = som van markt-buys/-sells in de periode
    const invested = rows.reduce((s, r) => s + (r.buy_total || 0), 0);
    const revenue = rows.reduce((s, r) => s + (r.sell_total || 0), 0);
    const invEl = document.getElementById('pnl-invested');
    invEl.textContent = fmt(invested); invEl.className = 'value neu';
    const revEl = document.getElementById('pnl-revenue');
    revEl.textContent = fmt(revenue); revEl.className = 'value neu';

    const tbody = document.getElementById('flow-body');
    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">Geen markt-trades in deze periode.</td></tr>`;
        return;
    }
    tbody.innerHTML = rows.map(r => {
        const geldverschil = (r.sell_total || 0) - (r.buy_total || 0);
        return `<tr>
        <td>${r.item_code}</td>
        <td class="right">${fmtQty(r.buy_qty)}</td>
        <td class="right">${r.buy_avg_price != null ? fmt(r.buy_avg_price) : '<span class="neu">—</span>'}</td>
        <td class="right">${fmtQty(r.sell_qty)}</td>
        <td class="right">${r.sell_avg_price != null ? fmt(r.sell_avg_price) : '<span class="neu">—</span>'}</td>
        ${pnlCell(geldverschil)}
    </tr>`; }).join('');
}

// ===== Crafting / Equipment tab =====
const RARITY_NL = { common:'common', uncommon:'uncommon', rare:'rare', epic:'epic', legendary:'legendary', mythic:'mythic' };

async function loadCraftingTab() {
    craftingTabLoaded = true;
    const days = activePeriodDays;
    const q = days != null ? `?days=${days}` : '';
    const label = periodLabel(days);
    document.getElementById('eq-period-label').textContent = `(${label})`;
    try {
        const [summary, pnl, recipes] = await Promise.all([
            fetch(`/api/equipment/summary${q}`).then(r => r.json()),
            fetch(`/api/equipment/pnl${q}`).then(r => r.json()),
            fetch('/api/equipment/recipes').then(r => r.json()),
        ]);
        renderEquipmentSummary(summary);
        renderEquipmentTable(pnl);
        renderRecipeTable(recipes, summary.tax_rate);
    } catch (e) {
        document.getElementById('eq-body').innerHTML =
            `<tr><td colspan="9" class="empty-cell">Nog niet beschikbaar — draai een sync of stel marktprijzen in.</td></tr>`;
    }
    loadHeld();            // bezit-boom (epic+ rarity → type → stats) + telling — altijd 'nu'
    loadDismantles(days);  // breken-/dismantle-overzicht (scraps-recovery vs durability)
    loadProductionRoi();   // ROI/arbitrage-scanner (prijs-gebaseerd, los van periode)
}

// ===== Breken & dismantle =====
async function loadDismantles(days = activePeriodDays) {
    const tbody = document.getElementById('dismantle-body');
    const q = days != null ? `?days=${days}` : '';
    let d;
    try {
        d = await fetch(`/api/equipment/dismantles${q}`).then(r => r.json());
    } catch (e) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Nog niet beschikbaar.</td></tr>`;
        return;
    }
    const t = d.totals;
    document.getElementById('dis-n').textContent = fmtQty(t.n);
    document.getElementById('dis-broken').textContent =
        `${t.broken} (${t.n ? Math.round(t.broken / t.n * 100) : 0}%)`;
    document.getElementById('dis-recov').textContent =
        t.recovery_pct != null ? `${t.recovery_pct.toFixed(0)}%` : '—';
    document.getElementById('dis-lost-val').textContent =
        t.lost_value != null ? fmt(t.lost_value) : `${fmtQty(t.scraps_lost)} scraps`;
    document.getElementById('dismantle-note').textContent =
        `min. recovery bij state 0 ≈ ${Math.round(d.recovery_base_pct)}%` +
        (d.scraps_price != null ? ` · scraps ${fmt(d.scraps_price)}` : '');

    if (!d.rows.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Nog geen dismantle-data.</td></tr>`;
        return;
    }
    let html = d.rows.map(r => `<tr>
        <td><span class="neu">${RARITY_NL[r.rarity] || r.rarity}</span></td>
        <td class="right">${fmtQty(r.n)}</td>
        <td class="right">${r.broken > 0 ? `<span class="neg">${r.broken}</span>` : '—'}</td>
        <td class="right">${r.avg_state != null ? r.avg_state.toFixed(0) : '—'}</td>
        <td class="right">${fmtQty(r.scraps_recovered)}</td>
        <td class="right">${r.recovery_pct != null ? r.recovery_pct.toFixed(0) + '%' : '—'}</td>
        <td class="right">${r.scraps_lost > 0 ? `<span class="neg">${fmtQty(r.scraps_lost)}</span>` : '—'}</td>
        <td class="right">${r.lost_value != null ? fmt(r.lost_value) : '—'}</td>
    </tr>`).join('');
    html += `<tr style="border-top:2px solid #334155;font-weight:600">
        <td>Totaal</td>
        <td class="right">${fmtQty(t.n)}</td>
        <td class="right">${t.broken || '—'}</td>
        <td class="right">${t.avg_state != null ? t.avg_state.toFixed(0) : '—'}</td>
        <td class="right">${fmtQty(t.scraps_recovered)}</td>
        <td class="right">${t.recovery_pct != null ? t.recovery_pct.toFixed(0) + '%' : '—'}</td>
        <td class="right">${t.scraps_lost > 0 ? `<span class="neg">${fmtQty(t.scraps_lost)}</span>` : '—'}</td>
        <td class="right">${t.lost_value != null ? fmt(t.lost_value) : '—'}</td>
    </tr>`;
    tbody.innerHTML = html;
}

// ===== Bezit-boom (gear) + telling-reconciliatie =====
async function loadHeld() {
    const tree = document.getElementById('held-tree');
    let d;
    try {
        d = await fetch('/api/equipment/held').then(r => r.json());
    } catch (e) {
        tree.textContent = 'Niet beschikbaar.'; return;
    }
    document.getElementById('held-total').textContent =
        d.items.length ? `· kostprijs-waarde ${fmt(d.total_value)}` : '';
    const warn = document.getElementById('held-warn');
    if (d.has_count) {
        warn.textContent = '✓ Gereconcilieerd met je telling.';
        warn.style.color = '#34d399';
    } else {
        warn.textContent = `⚠ Schatting (engine telt ${d.engine_total_qty} stuks) — kan overschat zijn door stats-mismatch. Corrigeer hieronder en sla op.`;
        warn.style.color = '#fbbf24';
    }
    if (!d.items.length) {
        tree.innerHTML = '<p class="meta">Geen epic+ gear in bezit.</p>'; return;
    }
    // Groepeer rarity → type
    const byRarity = {};
    for (const it of d.items) {
        const rk = it.rarity || 'onbekend';
        (byRarity[rk] = byRarity[rk] || []).push(it);
    }
    const order = ['mythic', 'legendary', 'epic', 'rare', 'uncommon', 'common', 'onbekend'];
    let html = '';
    for (const rar of order) {
        const items = byRarity[rar];
        if (!items) continue;
        const totalQ = items.reduce((s, i) => s + i.qty, 0);
        html += `<details ${['mythic','legendary','epic'].includes(rar) ? 'open' : ''} style="margin-bottom:8px">
            <summary style="cursor:pointer;font-weight:600;color:#e2e8f0">${rar} <span class="meta">(${fmtQty(totalQ)} st)</span></summary>
            <div style="margin:8px 0 8px 14px;display:grid;gap:4px">`;
        for (const it of items) {
            html += `<div style="display:flex;align-items:center;gap:8px;font-size:.85rem">
                <span style="min-width:70px;color:#94a3b8">${it.type}</span>
                <span style="flex:1">${it.stats_label}</span>
                <input type="number" step="1" min="0" value="${Math.round(it.qty * 10) / 10}"
                    data-code="${it.code}" data-stats-id="${encodeURIComponent(it.stats_id)}"
                    class="drift-input held-input" style="width:70px"/>
            </div>`;
        }
        html += `</div></details>`;
    }
    tree.innerHTML = html;
}

document.getElementById('held-save-btn').addEventListener('click', async () => {
    const status = document.getElementById('held-status');
    const items = [...document.querySelectorAll('.held-input')].map(inp => ({
        code: inp.dataset.code,
        stats_id: decodeURIComponent(inp.dataset.statsId),
        actual_qty: parseFloat(inp.value) || 0,
    }));
    status.textContent = 'Opslaan…';
    try {
        const res = await fetch('/api/equipment/count', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ items }),
        });
        const d = await res.json();
        if (!res.ok) { status.textContent = `Fout: ${d.detail || 'onbekend'}`; return; }
        status.textContent = `Telling opgeslagen (${d.items_saved}).`;
        loadHeld();
    } catch (e) {
        status.textContent = `Fout: ${e.message}`;
    }
});

function renderEquipmentSummary(s) {
    const set = (id, val) => {
        const el = document.getElementById(id);
        el.textContent = fmt(val);
        el.className = `value ${colorClass(val)}`;
    };
    set('eq-craft', s.craft_realized);
    set('eq-flip', s.flip_realized);
    set('eq-total', s.total_realized);
    document.getElementById('eq-external').textContent =
        `${s.units_sold_external} st · ${fmt(s.external_revenue_net)}`;
    document.getElementById('eq-external').className = 'value neu';
    document.getElementById('eq-held').textContent =
        `${s.held_craft_qty + s.held_buy_qty} st · ${fmt(s.held_total_value)}`;
    document.getElementById('eq-held').className = 'value neu';
    document.getElementById('eq-note').textContent =
        `${s.units_sold_matched} verkopen gematcht · ${s.units_sold_external} extern`;
}

function renderEquipmentTable(rows) {
    const tbody = document.getElementById('eq-body');
    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Nog geen equipment-data.</td></tr>`;
        return;
    }
    tbody.innerHTML = rows.map(r => `<tr>
        <td>${r.type}</td>
        <td><span class="neu">${r.rarity ? RARITY_NL[r.rarity] : '—'}</span></td>
        ${pnlCell(r.craft_realized)}
        ${pnlCell(r.flip_realized)}
        ${pnlCell(r.total_realized)}
        <td class="right">${r.units_sold_matched}</td>
        <td class="right">${r.units_sold_external > 0 ? `<span class="neu">${r.units_sold_external}</span>` : '—'}</td>
        <td class="right">${r.held_qty || '—'}</td>
        <td class="right">${r.held_value > 0 ? fmt(r.held_value) : '—'}</td>
    </tr>`).join('');
}

function renderRecipeTable(rows, taxRate) {
    document.getElementById('eq-tax-note').textContent =
        `market-tax ${(taxRate * 100).toLocaleString('nl-NL', { maximumFractionDigits: 2 })}%`;
    const tbody = document.getElementById('recipe-body');
    tbody.innerHTML = rows.map(r => `<tr>
        <td>${RARITY_NL[r.rarity] || r.rarity}</td>
        <td class="right">${r.scraps}</td>
        <td class="right">${r.steel_random}</td>
        <td class="right">${r.steel_targeted}</td>
        <td class="right">${r.cost_random != null ? fmt(r.cost_random) : '<span class="neu">—</span>'}</td>
        <td class="right">${r.cost_targeted != null ? fmt(r.cost_targeted) : '<span class="neu">—</span>'}</td>
    </tr>`).join('');
}

// Klikbare kolomkoppen voor sortering
function initTableSort() {
    document.querySelectorAll('#positions-table th[data-sort]').forEach(th => {
        th.addEventListener('click', () => {
            const col = th.dataset.sort;
            if (sortCol === col) sortDir *= -1;
            else { sortCol = col; sortDir = -1; }

            document.querySelectorAll('#positions-table th').forEach(h => {
                h.classList.remove('sortable-active');
                h.textContent = h.textContent.replace(/ [↑↓]$/, '');
            });
            th.classList.add('sortable-active');
            th.textContent = th.textContent + (sortDir === -1 ? ' ↓' : ' ↑');

            if (cachedPositions) renderPositionsTable(cachedPositions);
        });
    });
}

// ===== P&L Chart =====
let pnlChart = null;

async function loadChart(granularity = activeGranularity) {
    const res = await fetch(`/api/pnl/timeline?granularity=${granularity}`);
    const rows = await res.json();

    const byDate = {};
    for (const r of rows) {
        byDate[r.date] = (byDate[r.date] ?? 0) + r.realized_pnl;
    }

    const labels = Object.keys(byDate).sort();
    const values = labels.map(d => byDate[d]);
    const colors = values.map(v => v >= 0 ? 'rgba(34,197,94,0.75)' : 'rgba(239,68,68,0.75)');
    const borders = values.map(v => v >= 0 ? '#16a34a' : '#dc2626');

    const ctx = document.getElementById('pnl-chart').getContext('2d');

    if (pnlChart) {
        pnlChart.data.labels = labels;
        pnlChart.data.datasets[0].data = values;
        pnlChart.data.datasets[0].backgroundColor = colors;
        pnlChart.data.datasets[0].borderColor = borders;
        pnlChart.update();
        return;
    }

    pnlChart = new Chart(ctx, {
        type: 'bar',
        data: {
            labels,
            datasets: [{
                label: 'Realized P&L',
                data: values,
                backgroundColor: colors,
                borderColor: borders,
                borderWidth: 1,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: { callbacks: { label: (c) => ` ${fmt(c.parsed.y)}` } },
            },
            scales: {
                x: { ticks: { color: '#94a3b8', maxTicksLimit: 14 }, grid: { color: 'rgba(255,255,255,0.05)' } },
                y: { ticks: { color: '#94a3b8', callback: (v) => fmt(v) }, grid: { color: 'rgba(255,255,255,0.07)' } },
            },
        },
    });
}

document.querySelectorAll('.chart-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.chart-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        activeGranularity = btn.dataset.granularity;
        loadChart(activeGranularity);
    });
});

// ===== Periode filter =====
function applyPeriod(days) {
    activePeriodDays = days;
    loadSummary(activePeriodDays);
    loadFlow(activePeriodDays);
    loadTrading(activePeriodDays);
    // Crafting & rendement volgt de periode mee (alleen als de tab al geladen is)
    if (craftingTabLoaded) loadCraftingTab();
}

// Preset-knoppen (hebben data-days; de custom-knop heeft géén data-days en wordt apart afgehandeld)
document.querySelectorAll('.period-btn:not(#period-custom-btn)').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.period-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        document.getElementById('period-custom-input').value = '';
        applyPeriod(btn.dataset.days ? parseInt(btn.dataset.days) : null);
    });
});

// Eigen aantal dagen
function applyCustomPeriod() {
    const inp = document.getElementById('period-custom-input');
    const n = parseInt(inp.value);
    if (!n || n < 1) { inp.focus(); return; }
    document.querySelectorAll('.period-btn').forEach(b => b.classList.remove('active'));
    document.getElementById('period-custom-btn').classList.add('active');
    applyPeriod(n);
}
document.getElementById('period-custom-btn').addEventListener('click', applyCustomPeriod);
document.getElementById('period-custom-input').addEventListener('keydown', e => {
    if (e.key === 'Enter') applyCustomPeriod();
});

// ===== Sync knop =====
async function triggerSync() {
    const btn = document.getElementById('sync-btn');
    const status = document.getElementById('sync-status');
    btn.disabled = true;
    btn.textContent = 'Bezig…';
    status.textContent = '';

    try {
        const res = await fetch('/api/sync', { method: 'POST' });
        const d = await res.json();
        if (!res.ok) {
            status.textContent = `Fout: ${d.detail || 'onbekende fout'}`;
            status.style.color = '#f87171';
        } else {
            status.textContent = d.message;
            status.style.color = '#34d399';
            cachedPositions = null;
            cachedOrders = null;
            ordersTabLoaded = false;
            productionTabLoaded = false;
            craftingTabLoaded = false;
            await Promise.all([
                loadSummary(activePeriodDays), loadPositions(), loadChart(),
                loadTrading(activePeriodDays), loadFlow(activePeriodDays),
            ]);
        }
    } catch (e) {
        status.textContent = `Netwerkfout: ${e.message}`;
        status.style.color = '#f87171';
    } finally {
        btn.disabled = false;
        btn.textContent = 'Sync nu';
        loadSyncStatus();
    }
}

document.getElementById('sync-btn').addEventListener('click', triggerSync);

// ===== Orders tab =====
async function loadOrdersTab() {
    ordersTabLoaded = true;
    const [positions, ordersData] = await Promise.all([
        cachedPositions ? Promise.resolve(cachedPositions) : fetch('/api/positions').then(r => r.json()),
        fetch('/api/orders').then(r => r.json()),
    ]);
    cachedPositions = positions;
    cachedOrders = ordersData;

    // Exposure KPI's
    let totalCapital = 0;
    for (const p of positions) totalCapital += (p.qty ?? 0) * (p.avg_cost ?? 0);
    document.getElementById('orders-capital').textContent = fmt(totalCapital);
    document.getElementById('orders-buy-exposure').textContent = fmt(ordersData.total_buy_value);
    document.getElementById('orders-sell-exposure').textContent = fmt(ordersData.total_sell_value);

    // Groepeer orders per item
    const buyByItem = {};
    const sellByItem = {};
    for (const o of ordersData.buy_orders) {
        if (!buyByItem[o.item_code]) buyByItem[o.item_code] = [];
        buyByItem[o.item_code].push(o);
    }
    for (const o of ordersData.sell_orders) {
        if (!sellByItem[o.item_code]) sellByItem[o.item_code] = [];
        sellByItem[o.item_code].push(o);
    }

    // Alle items (posities + items met orders)
    const allItems = new Set([
        ...positions.map(p => p.item_code),
        ...ordersData.buy_orders.map(o => o.item_code),
        ...ordersData.sell_orders.map(o => o.item_code),
    ]);

    const posMap = {};
    for (const p of positions) posMap[p.item_code] = p;

    const rows = [...allItems].sort().map(item => {
        const p = posMap[item] ?? { qty: 0, avg_cost: 0, market_price: null, unrealized_pnl: null };
        const bookValue = (p.qty ?? 0) * (p.avg_cost ?? 0);

        const orderStr = (o) => {
            const tag = o.source === 'manual'
                ? ' <span class="neu" title="handmatig ingevoerd" style="font-size:.7rem">✎</span>'
                : '';
            return `${fmtQty(o.qty)} @ ${fmt(o.price)}${tag}`;
        };
        const buys = (buyByItem[item] ?? []).map(orderStr).join('<br>');
        const sells = (sellByItem[item] ?? []).map(orderStr).join('<br>');

        return `<tr>
            <td>${item}</td>
            <td class="right">${fmtQty(p.qty)}</td>
            <td class="right">${p.market_price != null ? fmt(p.market_price) : '<span class="neu">—</span>'}</td>
            <td class="right">${fmt(bookValue)}</td>
            ${pnlCell(p.unrealized_pnl)}
            <td class="right" style="color:#34d399;font-size:.8rem">${buys || '<span class="neu">—</span>'}</td>
            <td class="right" style="color:#f87171;font-size:.8rem">${sells || '<span class="neu">—</span>'}</td>
        </tr>`;
    });

    document.getElementById('orders-body').innerHTML = rows.join('') ||
        `<tr><td colspan="7" class="empty-cell">Geen data.</td></tr>`;
}

// ===== Productie tab =====
async function loadProductionTab() {
    productionTabLoaded = true;
    let data;
    try {
        const res = await fetch('/api/companies?days=7');
        data = await res.json();
        if (!res.ok) throw new Error(data.detail ?? 'API fout');
    } catch (e) {
        const msg = `Productiedata niet beschikbaar: ${e.message}`;
        document.getElementById('net-output-badges').textContent = msg;
        document.getElementById('business-grid').textContent = msg;
        document.getElementById('production-stream-body').innerHTML =
            `<tr><td colspan="7" class="empty-cell">${msg}</td></tr>`;
        return;
    }

    // Netto output badges
    const badgeRow = document.getElementById('net-output-badges');
    const netItems = Object.entries(data.net_output_by_item ?? {}).sort((a, b) => b[1] - a[1]);
    if (netItems.length === 0) {
        badgeRow.textContent = 'Geen productiedata beschikbaar.';
    } else {
        badgeRow.innerHTML = netItems.map(([item, qty]) => {
            const cls = qty >= 0 ? 'pos' : 'neg';
            const sign = qty >= 0 ? '+' : '';
            return `<div class="net-badge ${cls}">
                <span class="nb-item">${item}</span>
                <span class="nb-val">${sign}${fmtQty(qty)} stuks/dag</span>
            </div>`;
        }).join('');
    }

    // Bedrijfskaarten
    const grid = document.getElementById('business-grid');
    if (!data.companies || data.companies.length === 0) {
        grid.textContent = 'Geen bedrijven gevonden.';
    } else {
        const prodMap = {};
        for (const p of (data.production ?? [])) prodMap[p.company_id] = p;

        grid.innerHTML = data.companies.map(c => {
            const prod = prodMap[c.id] ?? {};
            return `
            <div class="business-card">
                <div class="bc-name">${c.name}</div>
                <div class="bc-item">${c.item_code} · AE${c.ae_level}</div>
                <div class="bc-stat">AE output/dag <span>${fmtQty(prod.ae_output_qty ?? 0)}</span></div>
                <div class="bc-stat">Werknemers output/dag <span>${fmtQty(prod.worker_output_qty ?? 0)}</span></div>
                <div class="bc-stat">Productie bonus <span>+${fmtQty(c.production_bonus_pct)}%</span></div>
                <div class="bc-stat">Werknemers <span>${c.worker_count}</span></div>
            </div>`;
        }).join('');
    }

    // Productiestroom tabel
    const stream = data.production ?? [];
    const tbody = document.getElementById('production-stream-body');
    if (stream.length === 0) {
        tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Geen productiedata.</td></tr>`;
    } else {
        tbody.innerHTML = stream.map(s => `<tr>
            <td>${s.company_name}</td>
            <td><strong>${s.item_code}</strong></td>
            <td class="right pos">${fmtQty(s.ae_output_qty ?? 0)}</td>
            <td class="right pos">${s.worker_output_qty > 0 ? fmtQty(s.worker_output_qty) : '<span class="neu">—</span>'}</td>
            <td class="right pos">${fmtQty(s.output_qty)}</td>
            <td>${s.input_code ?? '<span class="neu">—</span>'}</td>
            <td class="right neg">${s.input_consumed > 0 ? fmtQty(s.input_consumed) : '<span class="neu">—</span>'}</td>
        </tr>`).join('');
    }

    loadProductionRoi();
}

async function loadProductionRoi() {
    let d;
    try {
        d = await fetch('/api/production/roi').then(r => r.json());
    } catch {
        document.getElementById('roi-body').innerHTML =
            `<tr><td colspan="8" class="empty-cell">Niet beschikbaar.</td></tr>`;
        return;
    }
    document.getElementById('roi-note').textContent = '· winst per productiepunt';
    const tbody = document.getElementById('roi-body');
    const rows = d.items.filter(r => r.output_price != null);
    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Geen marktprijzen beschikbaar — sync eerst.</td></tr>`;
        return;
    }
    const pct = (v) => v == null ? '<span class="neu">—</span>' :
        `<span class="${colorClass(v)}">${(v * 100).toLocaleString('nl-NL', { maximumFractionDigits: 0 })}%</span>`;
    const proc = (b) => b == null ? '<span class="neu">n.v.t.</span>'
        : (b ? '<span class="pos">ja</span>' : '<span class="neg">nee</span>');
    tbody.innerHTML = rows.map(r => `<tr>
        <td><strong>${r.item_code}</strong></td>
        <td class="right">${fmtQty(r.pp_per_unit)}</td>
        <td class="right">${fmt(r.output_price)}</td>
        <td class="right">${r.input_code ? fmt(r.input_cost) : '<span class="neu">—</span>'}</td>
        ${pnlCell(r.margin_per_unit)}
        <td class="right">${pct(r.margin_pct)}</td>
        <td class="right ${colorClass(r.value_per_pp)}"><strong>${r.value_per_pp != null ? fmt(r.value_per_pp) : '—'}</strong></td>
        <td class="right">${proc(r.worth_processing)}</td>
    </tr>`).join('');
}

// ===== Voorraadtelling tab =====
let driftSnapshotTs = null;

async function loadInventoryTab() {
    inventoryTabLoaded = true;
    const [positions] = await Promise.all([
        cachedPositions ? Promise.resolve(cachedPositions) : fetch('/api/positions').then(r => r.json()),
        loadMutationsMap(),
        fetch('/api/snapshot').then(r => r.json()).then(s => { driftSnapshotTs = s[0]?.timestamp ?? null; }).catch(() => {}),
    ]);
    cachedPositions = positions;

    driftInputData = positions.map(p => ({
        item_code: p.item_code,
        system_qty: p.qty ?? 0,
        counted_qty: p.qty ?? 0,
    }));

    renderDriftStep1();
    initDriftButtons();
}

function renderDriftStep1() {
    driftStep = 1;
    document.getElementById('drift-step-1').style.display = '';
    document.getElementById('drift-step-2').style.display = 'none';
    document.getElementById('drift-step-3').style.display = 'none';

    const tbody = document.getElementById('drift-input-body');
    tbody.innerHTML = driftInputData.map(d => `
        <tr>
            <td>${d.item_code}</td>
            <td class="right">${fmtQty(d.system_qty)}</td>
            <td class="right">
                <input type="number" class="drift-input" data-item="${d.item_code}"
                    value="${d.system_qty}" step="1" min="0" />
            </td>
        </tr>
    `).join('');
}

async function driftCompare() {
    // Lees ingevoerde waarden
    document.querySelectorAll('.drift-input').forEach(input => {
        const item = input.dataset.item;
        const entry = driftInputData.find(d => d.item_code === item);
        if (entry) entry.counted_qty = parseFloat(input.value) || 0;
    });

    // POST naar drift endpoint
    try {
        const res = await fetch('/api/positions/drift', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(driftInputData.map(d => ({
                item_code: d.item_code,
                actual_qty: d.counted_qty,
            }))),
        });
        const results = await res.json();
        renderDriftStep2(results);
    } catch (e) {
        alert(`Fout: ${e.message}`);
    }
}

function renderDriftStep2(results) {
    driftStep = 2;
    document.getElementById('drift-step-1').style.display = 'none';
    document.getElementById('drift-step-2').style.display = '';
    document.getElementById('drift-step-3').style.display = 'none';

    document.getElementById('drift-snapshot-info').textContent = driftSnapshotTs
        ? `Mutaties geteld sinds snapshot: ${new Date(driftSnapshotTs).toLocaleString('nl-NL')}`
        : 'Geen openingsbalans ingesteld — mutaties geteld over alle trades.';

    const tbody = document.getElementById('drift-result-body');
    tbody.innerHTML = results.map((r, i) => {
        const driftCls = r.drift > 0 ? 'neg' : r.drift < 0 ? 'pos' : 'neu';
        const pct = r.calculated_qty !== 0 ? (r.drift / r.calculated_qty * 100).toFixed(1) : '—';
        const sign = r.drift > 0 ? '+' : '';
        const driftTitle = r.drift > 0
            ? 'We denken méér te hebben dan geteld — ongetrackt verbruik/verlies'
            : r.drift < 0 ? 'We denken minder te hebben dan geteld — ongeboekte ontvangst' : 'Klopt precies';
        const m = cachedMutations ? cachedMutations[r.item_code] : null;
        const hasBreakdown = !!m;
        const mainRow = `<tr class="${r.drift > 0 ? 'row--loss-alert' : ''}">
            <td class="right">${hasBreakdown ? `<button class="btn-secondary drift-toggle" data-row="${i}" style="padding:2px 8px">+</button>` : ''}</td>
            <td>${r.item_code}</td>
            <td class="right">${fmtQty(r.calculated_qty)}</td>
            <td class="right">${fmtQty(r.actual_qty)}</td>
            <td class="right ${driftCls}" title="${driftTitle}" style="cursor:help">${sign}${fmtQty(r.drift)}</td>
            <td class="right ${driftCls}">${typeof pct === 'string' ? pct : sign + pct}%</td>
        </tr>`;
        let detailRow = '';
        if (hasBreakdown) {
            detailRow = `<tr class="drift-detail" id="drift-detail-${i}" style="display:none">
                <td></td>
                <td colspan="5" style="font-size:.8rem;color:#94a3b8">
                    Snapshot ${fmtQty(m.snapshot_qty)}
                    <span class="pos">+ buy ${fmtQty(m.buy_in)}</span>
                    <span class="pos">+ fabriek ${fmtQty(m.production_in)}</span>
                    ${m.craft_in ? `<span class="pos">+ craft ${fmtQty(m.craft_in)}</span>` : ''}
                    <span class="neg">− sell ${fmtQty(m.sell_out)}</span>
                    ${m.craft_consume_out ? `<span class="neg">− craft-verbr. ${fmtQty(m.craft_consume_out)}</span>` : ''}
                    <span class="neg">− fabr.verbr. ${fmtQty(m.production_consume_out)}</span>
                    ${m.other_out ? `<span class="neg">− overig ${fmtQty(m.other_out)}</span>` : ''}
                    = <strong>${fmtQty(m.expected_qty)}</strong> verwacht
                </td>
            </tr>`;
        }
        return mainRow + detailRow;
    }).join('');

    document.querySelectorAll('.drift-toggle').forEach(btn => {
        btn.addEventListener('click', () => {
            const row = document.getElementById(`drift-detail-${btn.dataset.row}`);
            const open = row.style.display !== 'none';
            row.style.display = open ? 'none' : '';
            btn.textContent = open ? '+' : '−';
        });
    });
}

async function driftCorrectAll() {
    const drifters = driftInputData.filter(d => d.counted_qty !== d.system_qty && d.counted_qty < d.system_qty);
    if (drifters.length === 0) {
        document.getElementById('drift-confirm-msg').textContent = 'Geen correcties nodig — alles klopt.';
        showDriftStep3();
        return;
    }

    // Bevestiging vóór deze data-muterende bulk-actie (boekt verbruik-events).
    const preview = drifters.map(d => `${d.item_code} −${fmtQty(d.system_qty - d.counted_qty)}`).join(', ');
    if (!confirm(`Dit boekt verbruik voor ${drifters.length} item(s):\n\n${preview}\n\nDoorgaan? (alleen tekorten worden gecorrigeerd; overschotten niet)`)) {
        return;
    }

    // Stuur voor elk item met positieve drift (berekend > geteld) een consume-event
    const corrected = [];
    const failed = [];
    for (const d of drifters) {
        const diff = d.system_qty - d.counted_qty;
        if (diff > 0) {
            try {
                const res = await fetch('/api/consume', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ item_code: d.item_code, qty: diff, reason: 'other', note: 'drift-correctie' }),
                });
                if (res.ok) corrected.push(`${d.item_code} -${fmtQty(diff)}`);
                else failed.push(d.item_code);
            } catch { failed.push(d.item_code); }
        }
    }

    let msg = corrected.length > 0
        ? `${corrected.length} item(s) gecorrigeerd: ${corrected.join(', ')}`
        : 'Geen correcties uitgevoerd.';
    if (failed.length) msg += ` · MISLUKT: ${failed.join(', ')}`;
    document.getElementById('drift-confirm-msg').textContent = msg;

    showDriftStep3();
    // Herlaad posities na correctie
    cachedPositions = null;
    await loadPositions();
}

function showDriftStep3() {
    driftStep = 3;
    document.getElementById('drift-step-1').style.display = 'none';
    document.getElementById('drift-step-2').style.display = 'none';
    document.getElementById('drift-step-3').style.display = '';
}

function initDriftButtons() {
    document.getElementById('drift-compare-btn').addEventListener('click', driftCompare);
    document.getElementById('drift-correct-btn').addEventListener('click', driftCorrectAll);
    document.getElementById('drift-reset-btn').addEventListener('click', () => {
        inventoryTabLoaded = false;
        loadInventoryTab();
    });
    document.getElementById('drift-again-btn').addEventListener('click', () => {
        inventoryTabLoaded = false;
        loadInventoryTab();
    });
}

// ===== Openingsbalans formulier =====
document.getElementById('snapshot-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const status = document.getElementById('snap-status');
    const cash = parseFloat(document.getElementById('snap-cash').value) || 0;
    const lines = document.getElementById('snap-items').value.trim().split('\n').filter(Boolean);
    const items = [];

    for (const line of lines) {
        const parts = line.trim().split(/\s+/);
        if (parts.length < 3) { status.textContent = `Ongeldige regel: "${line}"`; return; }
        items.push({ item_code: parts[0], qty: parseFloat(parts[1]), open_avg_cost: parseFloat(parts[2]) });
    }

    status.textContent = 'Opslaan…';
    try {
        const res = await fetch('/api/snapshot', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ cash, items }),
        });
        const d = await res.json();
        if (!res.ok) { status.textContent = `Fout: ${d.detail}`; return; }
        status.textContent = `Opgeslagen (${d.items_count} items). Dit is nu 'dag nul': oudere data is gewist; P&L telt vanaf hier. Klik 'Sync nu' om de laatste transacties op te halen.`;
        // Grote reset: alle caches leeg en het hele overzicht herladen.
        cachedPositions = null; cachedOrders = null;
        ordersTabLoaded = false; productionTabLoaded = false; craftingTabLoaded = false;
        await Promise.all([
            loadSummary(activePeriodDays), loadPositions(), loadChart(),
            loadTrading(activePeriodDays), loadFlow(activePeriodDays),
        ]);
        loadSyncStatus();
    } catch (err) {
        status.textContent = `Fout: ${err.message}`;
    }
});

// ===== Handmatige orders formulier =====
document.getElementById('manual-orders-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const status = document.getElementById('manual-orders-status');
    const lines = document.getElementById('manual-orders-input').value.trim().split('\n').filter(Boolean);
    const orders = [];

    for (const line of lines) {
        const parts = line.trim().split(/\s+/);
        if (parts.length < 4) { status.textContent = `Ongeldige regel: "${line}"`; return; }
        const side = parts[0].toLowerCase();
        if (side !== 'buy' && side !== 'sell') { status.textContent = `Side moet buy/sell zijn: "${line}"`; return; }
        orders.push({
            side,
            item_code: parts[1],
            qty: parseFloat(parts[2]),
            price: parseFloat(parts[3]),
        });
    }

    status.textContent = 'Opslaan…';
    try {
        const res = await fetch('/api/orders/manual', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(orders),
        });
        const d = await res.json();
        if (!res.ok) { status.textContent = `Fout: ${d.detail}`; return; }
        status.textContent = d.message;
        ordersTabLoaded = false;
        cachedOrders = null;
        loadOrdersTab();
    } catch (err) {
        status.textContent = `Fout: ${err.message}`;
    }
});

// ===== Voorraadtelling — inkoopvoorraad reconciliatie =====
document.getElementById('count-prefill-btn').addEventListener('click', async () => {
    const ta = document.getElementById('count-items');
    try {
        const d = await fetch('/api/pnl/trading').then(r => r.json());
        ta.value = (d.inkoop || [])
            .map(r => `${r.item_code} ${Math.round(r.qty * 10) / 10}`)
            .join('\n');
    } catch {
        document.getElementById('count-status').textContent = 'Kon huidige inkoopvoorraad niet laden.';
    }
});

document.getElementById('count-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const status = document.getElementById('count-status');
    const lines = document.getElementById('count-items').value.trim().split('\n').filter(Boolean);
    const items = [];
    for (const line of lines) {
        const parts = line.trim().split(/\s+/);
        if (parts.length < 2 || isNaN(parseFloat(parts[1]))) {
            status.textContent = `Ongeldige regel: "${line}"`; return;
        }
        items.push({ item_code: parts[0], actual_qty: parseFloat(parts[1]) });
    }
    status.textContent = 'Opslaan…';
    try {
        const res = await fetch('/api/inventory/count', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ items }),
        });
        const d = await res.json();
        if (!res.ok) { status.textContent = `Fout: ${d.detail || 'onbekend'}`; return; }
        status.textContent = `Telling opgeslagen (${d.items_saved} items). Inkoopvoorraad gereconcilieerd.`;
        loadTrading(activePeriodDays);   // inkoopvoorraad herberekenen
    } catch (err) {
        status.textContent = `Fout: ${err.message}`;
    }
});

// ===== Init =====
initTabs();
initTableSort();
Promise.all([
    loadSummary(activePeriodDays), loadPositions(), loadChart(),
    loadTrading(activePeriodDays), loadFlow(activePeriodDays),
]);
loadSyncStatus();
