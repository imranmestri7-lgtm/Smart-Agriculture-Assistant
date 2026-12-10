import { spawn, execSync } from 'child_process';
import http from 'http';
import fs from 'fs';
import path from 'path';

const ARTIFACTS_DIR = '/Users/imranmestri/.gemini/antigravity/brain/16087c1b-f5ee-4ca1-b144-2c69f54cc795';
const SCREENSHOTS_DIR = path.join(ARTIFACTS_DIR, 'smart_weather_advisory_screenshots');
const LOCAL_SCREENSHOTS_DIR = path.join(process.cwd(), 'smart_weather_advisory_screenshots');

if (!fs.existsSync(SCREENSHOTS_DIR)) {
  fs.mkdirSync(SCREENSHOTS_DIR, { recursive: true });
}
if (!fs.existsSync(LOCAL_SCREENSHOTS_DIR)) {
  fs.mkdirSync(LOCAL_SCREENSHOTS_DIR, { recursive: true });
}

// Generate valid JWT token for test user 1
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
    req.setTimeout(1000, () => {
      req.destroy();
      resolve(false);
    });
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

const DEBUG_PORT = 9292;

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

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id && this.callbacks.has(msg.id)) {
        const { resolve, reject } = this.callbacks.get(msg.id);
        this.callbacks.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    };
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
    if (res.exceptionDetails) {
      throw new Error(JSON.stringify(res.exceptionDetails));
    }
    return res.result ? res.result.value : undefined;
  }

  async setViewport(width, height, isMobile = false) {
    await this.send('Emulation.setDeviceMetricsOverride', {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: isMobile
    });
  }

  async captureScreenshot(filename) {
    const res = await this.send('Page.captureScreenshot', { format: 'png' });
    const buffer = Buffer.from(res.data, 'base64');
    const localPath = path.join(LOCAL_SCREENSHOTS_DIR, filename);
    const artifactPath = path.join(SCREENSHOTS_DIR, filename);
    fs.writeFileSync(localPath, buffer);
    fs.writeFileSync(artifactPath, buffer);
    console.log(`Saved screenshot: ${filename} (${buffer.length} bytes)`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error('ASSERTION FAILED: ' + msg);
}

async function runTests() {
  console.log('=== Starting Smart Weather Advisory Phase 1 E2E Browser Tests ===');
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
        `--user-data-dir=/tmp/chrome_weather_adv_e2e_${Date.now()}`,
        'about:blank'
      ],
      { stdio: 'ignore' }
    );

    await sleep(1500);
    const wsUrl = await getPageWsUrl();
    const ws = new WebSocket(wsUrl);

    await new Promise((resolve, reject) => {
      ws.onopen = resolve;
      ws.onerror = reject;
    });

    const client = new CDPClient(ws);
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.method === 'Runtime.consoleAPICalled') {
        const txt = (msg.params.args || []).map((a) => a.value || a.description || '').join(' ');
        if (msg.params.type === 'error') console.log('[BROWSER CONSOLE ERR]', txt);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        console.log('[BROWSER EXCEPTION]', JSON.stringify(msg.params.exceptionDetails));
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
        } catch (e) {}
      `
    });

    await client.setViewport(1440, 900, false);

    console.log('Navigating to http://127.0.0.1:5000/farmer.html...');
    await client.send('Page.navigate', { url: 'http://127.0.0.1:5000/farmer.html' });

    // Wait up to 15s for Farm Weather Summary to finish loading
    let loadedReady = false;
    for (let w = 0; w < 30; w++) {
      await sleep(500);
      loadedReady = await client.evaluate(`
        !!(document.querySelector('#farmWeatherContent .wc-temp') || document.querySelector('#farmWeatherContent .weather-unavailable-card'))
      `);
      if (loadedReady) break;
    }

    if (!loadedReady) {
      const debugHtml = await client.evaluate(`document.getElementById('farmWeatherContent')?.innerText || 'NO ELEMENT'`);
      console.log('Weather did not finish loading in time. Current text:', debugHtml);
    }

    // 1. Verify live farm weather summary loaded
    const state1 = await client.evaluate(`
      (() => {
        const sec = document.getElementById('farmWeatherDashboardSection');
        const temp = sec ? sec.querySelector('.wc-temp')?.textContent : null;
        const loc = document.getElementById('weatherDashLocationLabel')?.textContent;
        const updated = document.getElementById('weatherDashLastUpdated')?.textContent;
        const forecastCount = sec ? sec.querySelectorAll('.dash-forecast-item').length : 0;
        const farmSelect = document.getElementById('weatherFarmSelect');
        const optionsCount = farmSelect ? farmSelect.options.length : 0;
        const disclaimer = sec ? sec.querySelector('.weather-risk-disclaimer')?.textContent : '';
        return { temp, loc, updated, forecastCount, optionsCount, disclaimer };
      })()
    `);
    console.log('Dashboard weather state:', state1);
    assert(state1.temp && state1.temp !== '--', 'Temperature should be loaded from WeatherAPI');
    assert(state1.updated && state1.updated.includes('202'), 'Last updated timestamp should be shown');
    assert(state1.forecastCount >= 3, 'Multi-day forecast items should be displayed');
    assert(state1.optionsCount >= 2, 'Registered farms should populate selector');
    assert(state1.disclaimer.toLowerCase().includes('not confirmed'), 'Disclaimer distinguishing risk vs damage must be visible');

    await client.evaluate(`
      document.getElementById('farmWeatherDashboardSection')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(600);
    await client.captureScreenshot('01_farm_weather_dashboard_live.png');

    // 2. Test Farm Selection change
    await client.evaluate(`
      (() => {
        const sel = document.getElementById('weatherFarmSelect');
        if (sel && sel.options.length > 1) {
          sel.selectedIndex = 1;
          sel.dispatchEvent(new Event('change'));
        }
      })()
    `);
    await sleep(2200);
    const selectedFarmAfter = await client.evaluate(`
      document.getElementById('weatherFarmSelect')?.value
    `);
    console.log('Selected farm ID after switch:', selectedFarmAfter);
    await client.captureScreenshot('02_farm_weather_farm_selected.png');

    // 3. Test Risk Detection rendering using lower configurable threshold query to trigger real alert cards
    const riskRendered = await client.evaluate(`
      (async () => {
        const token = localStorage.getItem('agriSmartToken');
        const res = await fetch('/api/weather/farm-advisory?temp_moderate_c=22&wind_moderate_kph=6&days=5', {
          headers: { 'Authorization': 'Bearer ' + token }
        });
        const data = await res.json();
        return { risksCount: data.risk_assessment?.risks?.length || 0, overall: data.risk_assessment?.overall_level, payload: data };
      })()
    `);
    console.log('Configurable threshold risk check:', riskRendered.risksCount, riskRendered.overall);
    assert(riskRendered.risksCount >= 1, 'Configurable threshold check should detect at least 1 risk');

    // Render those threshold-triggered risks in the live UI briefly by intercepting window.fetch for a refresh
    await client.evaluate(`
      (() => {
        const origFetch = window.fetch;
        window.fetch = async (url, opts) => {
          if (String(url).includes('/api/weather/farm-advisory')) {
            return origFetch('/api/weather/farm-advisory?temp_moderate_c=22&wind_moderate_kph=6&days=5', opts);
          }
          return origFetch(url, opts);
        };
        document.getElementById('btnRefreshFarmWeather')?.click();
        setTimeout(() => { window.fetch = origFetch; }, 1500);
      })()
    `);
    await sleep(2200);
    const riskCardCount = await client.evaluate(`document.querySelectorAll('.weather-risk-item').length`);
    console.log('Visible risk cards count:', riskCardCount);
    assert(riskCardCount >= 1, 'Risk alert cards must render in UI');
    await client.captureScreenshot('03_farm_weather_risks_detected.png');

    // 4. Test Unavailable Weather State handling cleanly
    await client.evaluate(`
      (() => {
        const origFetch = window.fetch;
        window.fetch = async (url, opts) => {
          if (String(url).includes('/api/weather/farm-advisory')) {
            return new Response(JSON.stringify({
              status: 'error',
              weather_available: false,
              error_code: 'RATE_LIMIT_EXCEEDED',
              message: 'Weather provider rate limit reached. Please wait a moment and try again.',
              farms: [{ id: 2, farm_name: 'Green Valley Farm', location: 'Nashik, Maharashtra' }],
              selected_farm: { id: 2, farm_name: 'Green Valley Farm', location: 'Nashik, Maharashtra' }
            }), { status: 429, headers: { 'Content-Type': 'application/json' } });
          }
          return origFetch(url, opts);
        };
        document.getElementById('btnRefreshFarmWeather')?.click();
        setTimeout(() => { window.fetch = origFetch; }, 1000);
      })()
    `);
    await sleep(1200);
    const unavailVisible = await client.evaluate(`!!document.querySelector('.weather-unavailable-card')`);
    assert(unavailVisible, 'Graceful unavailable card should render on 429 error');
    await client.captureScreenshot('04_farm_weather_unavailable_state.png');

    // Restore live weather data
    await client.evaluate(`document.getElementById('btnRefreshFarmWeather')?.click();`);
    await sleep(2500);

    // 5. Marathi Translation Verification
    await client.evaluate(`
      if (window.i18n) window.i18n.setLang('mr');
      document.getElementById('farmWeatherDashboardSection')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(1000);
    const mrTitle = await client.evaluate(`document.querySelector('#farmWeatherDashboardSection h3')?.textContent`);
    console.log('Marathi title:', mrTitle);
    assert(mrTitle && mrTitle.includes('शेत हवामान'), 'Marathi heading should render');
    await client.captureScreenshot('05_farm_weather_marathi.png');

    // 6. Hindi Translation Verification
    await client.evaluate(`
      if (window.i18n) window.i18n.setLang('hi');
      document.getElementById('farmWeatherDashboardSection')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(1000);
    const hiTitle = await client.evaluate(`document.querySelector('#farmWeatherDashboardSection h3')?.textContent`);
    console.log('Hindi title:', hiTitle);
    assert(hiTitle && hiTitle.includes('खेत मौसम'), 'Hindi heading should render');
    await client.captureScreenshot('06_farm_weather_hindi.png');

    // 7. Mobile Responsive Check (390x844)
    await client.evaluate(`
      if (window.i18n) window.i18n.setLang('en');
    `);
    await client.setViewport(390, 844, true);
    await sleep(800);
    await client.evaluate(`
      document.getElementById('farmWeatherDashboardSection')?.scrollIntoView({ behavior: 'instant', block: 'start' });
    `);
    await sleep(600);
    const mobileOverflow = await client.evaluate(`
      document.documentElement.scrollWidth > window.innerWidth + 2
    `);
    console.log('Mobile horizontal overflow detected:', mobileOverflow);
    await client.captureScreenshot('07_farm_weather_mobile_responsive.png');

    // 8. Existing weather.html functional check
    await client.setViewport(1440, 900, false);
    console.log('Navigating to http://127.0.0.1:5000/weather.html...');
    await client.send('Page.navigate', { url: 'http://127.0.0.1:5000/weather.html' });
    await sleep(1500);
    await client.evaluate(`
      (() => {
        const inp = document.getElementById('location');
        if (inp) inp.value = 'Pune';
        document.getElementById('searchWeather')?.click();
      })()
    `);
    await sleep(2500);
    const weatherPageState = await client.evaluate(`
      (() => {
        const heading = document.querySelector('.weather-heading p')?.textContent || '';
        const temp = document.querySelector('.current-main h2')?.textContent || '';
        const updated = document.getElementById('weatherLastUpdated')?.textContent || '';
        return { heading, temp, updated };
      })()
    `);
    console.log('Existing weather.html state:', weatherPageState);
    assert(weatherPageState.heading.includes('Pune'), 'Existing weather.html search should resolve Pune');
    assert(weatherPageState.updated.length > 0, 'Existing weather.html should show last updated timestamp');
    await client.captureScreenshot('08_weather_page_functional.png');

    console.log('=== ALL WEATHER ADVISORY E2E TESTS & 8 SCREENSHOTS PASSED! ===');
  } catch (err) {
    console.error('E2E Test Error:', err);
    process.exitCode = 1;
  } finally {
    if (chromeProcess) chromeProcess.kill('SIGKILL');
    if (serverProcess) serverProcess.kill('SIGTERM');
  }
}

runTests();
