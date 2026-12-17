import { spawn, execSync } from 'child_process';
import http from 'http';
import fs from 'fs';
import path from 'path';

const ARTIFACTS_DIR = '/Users/imranmestri/.gemini/antigravity/brain/16087c1b-f5ee-4ca1-b144-2c69f54cc795';
const SCREENSHOTS_DIR = path.join(ARTIFACTS_DIR, 'smart_crop_weather_risks_screenshots');
const LOCAL_SCREENSHOTS_DIR = path.join(process.cwd(), 'smart_crop_weather_risks_screenshots');

if (!fs.existsSync(SCREENSHOTS_DIR)) fs.mkdirSync(SCREENSHOTS_DIR, { recursive: true });
if (!fs.existsSync(LOCAL_SCREENSHOTS_DIR)) fs.mkdirSync(LOCAL_SCREENSHOTS_DIR, { recursive: true });

const jwtToken = execSync(
  "PYTHONPATH=. backend/venv/bin/python3 -c 'import os; os.environ[\"FLASK_DEBUG\"]=\"false\"; from utils.auth_tokens import create_access_token; print(create_access_token(1))'",
  { encoding: 'utf-8' }
).trim();

const testUser = JSON.stringify({
  id: 1,
  full_name: 'Test Farmer',
  email: 'testfarmer@example.com',
  mobile_number: '9876543210',
  preferred_language: 'en'
});

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function ensureServerRunning() {
  const isRunning = await new Promise((resolve) => {
    const req = http.get('http://127.0.0.1:5000/api/health', () => resolve(true));
    req.on('error', () => resolve(false));
    req.setTimeout(1000, () => { req.destroy(); resolve(false); });
  });

  if (isRunning) {
    console.log('Backend server already running on port 5000.');
    return null;
  }

  console.log('Starting Flask backend server on port 5000...');
  const server = spawn('backend/venv/bin/python3', ['backend/app.py'], {
    env: { ...process.env, PORT: '5000', FLASK_DEBUG: 'false' },
    stdio: 'ignore'
  });

  for (let i = 0; i < 30; i++) {
    await sleep(500);
    const ready = await new Promise((resolve) => {
      const req = http.get('http://127.0.0.1:5000/api/health', () => resolve(true));
      req.on('error', () => resolve(false));
    });
    if (ready) {
      console.log('Backend server is ready.');
      return server;
    }
  }
  throw new Error('Flask server failed to start within 15 seconds.');
}

const DEBUG_PORT = 9294;

async function getPageWsUrl() {
  for (let i = 0; i < 30; i++) {
    try {
      const data = await new Promise((resolve, reject) => {
        http.get(`http://127.0.0.1:${DEBUG_PORT}/json/list`, (res) => {
          let body = '';
          res.on('data', (c) => (body += c));
          res.on('end', () => resolve(JSON.parse(body)));
        }).on('error', reject);
      });
      const pageTab = data.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (pageTab) return pageTab.webSocketDebuggerUrl;
    } catch (e) {}
    await sleep(200);
  }
  throw new Error('Failed to connect to Chrome DevTools port ' + DEBUG_PORT);
}

class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.id = 1;
    this.callbacks = new Map();
  }

  send(method, params = {}) {
    const id = this.id++;
    return new Promise((resolve, reject) => {
      this.callbacks.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const res = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true
    });
    if (res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails));
    return res.result ? res.result.value : undefined;
  }

  async setViewport(width, height, isMobile = false) {
    await this.send('Emulation.setDeviceMetricsOverride', {
      width, height, deviceScaleFactor: 1, mobile: isMobile
    });
  }

  async captureScreenshot(filename) {
    const res = await this.send('Page.captureScreenshot', { format: 'png' });
    const buffer = Buffer.from(res.data, 'base64');
    fs.writeFileSync(path.join(LOCAL_SCREENSHOTS_DIR, filename), buffer);
    fs.writeFileSync(path.join(SCREENSHOTS_DIR, filename), buffer);
    console.log(`Saved screenshot: ${filename} (${buffer.length} bytes)`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error('ASSERTION FAILED: ' + msg);
}

async function runTests() {
  console.log('=== Starting Smart Weather Advisory Phase 2 (Crop Risks) E2E Tests ===');
  let serverProcess = null;
  let chromeProcess = null;

  try {
    serverProcess = await ensureServerRunning();

    chromeProcess = spawn(
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      [
        '--headless=new',
        `--remote-debugging-port=${DEBUG_PORT}`,
        '--disable-gpu',
        '--no-first-run',
        '--no-default-browser-check',
        `--user-data-dir=/tmp/chrome_crop_weather_e2e_${Date.now()}`,
        'about:blank'
      ],
      { stdio: 'ignore' }
    );

    await sleep(1500);
    const wsUrl = await getPageWsUrl();
    const ws = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });

    const client = new CDPClient(ws);
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        const txt = (msg.params.args || []).map((a) => a.value || a.description || '').join(' ');
        console.log('[BROWSER CONSOLE ERR]', txt);
      } else if (msg.id && client.callbacks.has(msg.id)) {
        const { resolve, reject } = client.callbacks.get(msg.id);
        client.callbacks.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    };

    await client.send('Page.enable');
    await client.send('Runtime.enable');
    await client.send('DOM.enable');

    await client.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `
        try {
          localStorage.setItem('agriSmartToken', '${jwtToken}');
          localStorage.setItem('token', '${jwtToken}');
          localStorage.setItem('agriSmartUser', '${testUser}');
          localStorage.setItem('user', '${testUser}');
          localStorage.setItem('lang', 'en');
          localStorage.setItem('agriSmartWeatherFarmId', '2');
        } catch (e) {}
      `
    });

    await client.setViewport(1440, 900, false);

    console.log('Navigating to http://127.0.0.1:5000/farmer.html...');
    await client.send('Page.navigate', { url: 'http://127.0.0.1:5000/farmer.html' });

    // Wait up to 15s for #cropWeatherRisksPanel to render
    let loaded = false;
    for (let i = 0; i < 30; i++) {
      await sleep(500);
      loaded = await client.evaluate(`!!document.querySelector('#cropWeatherRisksPanel')`);
      if (loaded) break;
    }
    assert(loaded, 'Crop Weather Risks Panel must render');

    const liveState = await client.evaluate(`
      (() => {
        const panel = document.getElementById('cropWeatherRisksPanel');
        const cards = panel ? panel.querySelectorAll('.crop-risk-card').length : 0;
        const safeChips = panel ? panel.querySelectorAll('.cwr-safe-chip').length : 0;
        const heading = panel ? panel.querySelector('h4')?.textContent : '';
        const sub = panel ? panel.querySelector('.cwr-sub')?.textContent : '';
        return { heading, sub, cards, safeChips };
      })()
    `);
    console.log('Live Crop Risk Panel State:', liveState);
    assert(liveState.cards >= 1, 'Expected at least 1 crop-specific risk card for Farm 2 Wheat');

    await client.evaluate(`
      document.getElementById('cropWeatherRisksPanel')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(600);
    await client.captureScreenshot('01_crop_weather_risks_live.png');

    // 2. Switch to Farm 3 (Sahyadri Agro Estate: Flowering Wheat + Ready for Harvest Tomato)
    await client.evaluate(`
      (() => {
        const sel = document.getElementById('weatherFarmSelect');
        if (sel) {
          sel.value = '3';
          sel.dispatchEvent(new Event('change'));
        }
      })()
    `);
    await sleep(2000);
    const farm3State = await client.evaluate(`
      (() => {
        const updated = document.getElementById('weatherDashLastUpdated')?.textContent || '';
        const cards = document.querySelectorAll('#cropWeatherRisksPanel .crop-risk-card').length;
        const titles = [...document.querySelectorAll('#cropWeatherRisksPanel .crc-crop-title strong')].map(el => el.textContent);
        return { updated, cards, titles };
      })()
    `);
    console.log('Farm 3 switched state:', farm3State);
    assert(farm3State.cards >= 1, 'Expected crop risk cards for Farm 3 Flowering Wheat');
    assert(farm3State.updated.includes('Cached'), 'Second farm in same Nasik location should hit WeatherAPI cache!');

    await client.evaluate(`
      document.getElementById('cropWeatherRisksPanel')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(500);
    await client.captureScreenshot('02_crop_weather_risks_farm_switch.png');

    // 3. Open Crop Risk Details Modal
    await client.evaluate(`
      document.querySelector('.btn-crop-risk-detail')?.click();
    `);
    await sleep(600);
    const modalOpen = await client.evaluate(`
      (() => {
        const m = document.getElementById('cropRiskDetailModal');
        const pillars = document.querySelectorAll('#cropRiskModalBody .crd-rec-card').length;
        return { open: m?.classList.contains('open'), pillars };
      })()
    `);
    console.log('Detail Modal State:', modalOpen);
    assert(modalOpen.open && modalOpen.pillars === 4, 'Detail modal must open with all 4 smart agricultural pillars');
    await client.captureScreenshot('03_crop_risk_detail_modal.png');

    await client.evaluate(`document.getElementById('btnDismissCropRiskDetail')?.click();`);
    await sleep(400);

    // 4. Test Empty Crops state gracefully
    await client.evaluate(`
      (() => {
        const origFetch = window.fetch;
        window.fetch = async (url, opts) => {
          if (String(url).includes('/api/weather/farm-advisory')) {
            const realRes = await origFetch(url, opts);
            const data = await realRes.json();
            data.crop_risk_analysis = {
              analysis_available: true,
              reason_code: 'NO_CROPS_REGISTERED',
              crops_count: 0,
              overall_level: 'No Crops',
              is_advisory_only: true,
              disclaimer: data.crop_risk_analysis.disclaimer,
              crops_analyzed: [],
              risks: [],
              summary_counts: { Critical: 0, High: 0, Moderate: 0, Low: 0, Safe: 0 }
            };
            return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } });
          }
          return origFetch(url, opts);
        };
        document.getElementById('btnRefreshFarmWeather')?.click();
        setTimeout(() => { window.fetch = origFetch; }, 1200);
      })()
    `);
    await sleep(1800);
    const emptyVisible = await client.evaluate(`!!document.querySelector('#cropWeatherRisksPanel .cwr-empty-state')`);
    assert(emptyVisible, 'Empty crops state must render cleanly');
    await client.captureScreenshot('04_crop_weather_no_crops_empty.png');

    // Restore live farm crops
    await client.evaluate(`document.getElementById('btnRefreshFarmWeather')?.click();`);
    await sleep(2200);

    // 5. Marathi Localization
    await client.evaluate(`
      if (window.i18n) window.i18n.setLang('mr');
      document.getElementById('cropWeatherRisksPanel')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(800);
    const mrHeading = await client.evaluate(`document.querySelector('#cropWeatherRisksPanel h4')?.textContent`);
    console.log('Marathi Heading:', mrHeading);
    assert(mrHeading && mrHeading.includes('पीक-विशिष्ट हवामान'), 'Marathi crop risk heading should display');
    await client.captureScreenshot('05_crop_weather_risks_marathi.png');

    // 6. Hindi Localization
    await client.evaluate(`
      if (window.i18n) window.i18n.setLang('hi');
      document.getElementById('cropWeatherRisksPanel')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(800);
    const hiHeading = await client.evaluate(`document.querySelector('#cropWeatherRisksPanel h4')?.textContent`);
    console.log('Hindi Heading:', hiHeading);
    assert(hiHeading && hiHeading.includes('फसल-विशिष्ट मौसम'), 'Hindi crop risk heading should display');
    await client.captureScreenshot('06_crop_weather_risks_hindi.png');

    // 7. Mobile Responsive Check (390x844)
    await client.evaluate(`if (window.i18n) window.i18n.setLang('en');`);
    await client.setViewport(390, 844, true);
    await sleep(700);
    await client.evaluate(`
      document.getElementById('cropWeatherRisksPanel')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(600);
    const mobileOverflow = await client.evaluate(`document.documentElement.scrollWidth > window.innerWidth + 2`);
    console.log('Mobile horizontal overflow:', mobileOverflow);
    assert(!mobileOverflow, 'No horizontal overflow expected on 390px mobile viewport');
    await client.captureScreenshot('07_crop_weather_risks_mobile.png');

    console.log('=== ALL PHASE 2 CROP WEATHER E2E TESTS & 7 SCREENSHOTS PASSED! ===');
  } catch (err) {
    console.error('E2E Test Error:', err);
    process.exitCode = 1;
  } finally {
    if (chromeProcess) chromeProcess.kill('SIGKILL');
    if (serverProcess) serverProcess.kill('SIGTERM');
  }
}

runTests();
