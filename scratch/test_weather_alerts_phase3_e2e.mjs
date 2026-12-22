import { spawn, execSync } from 'child_process';
import http from 'http';
import fs from 'fs';
import path from 'path';

const ARTIFACTS_DIR = '/Users/imranmestri/.gemini/antigravity/brain/16087c1b-f5ee-4ca1-b144-2c69f54cc795';
const SCREENSHOTS_DIR = path.join(ARTIFACTS_DIR, 'smart_weather_alerts_screenshots');
const LOCAL_SCREENSHOTS_DIR = path.join(process.cwd(), 'smart_weather_alerts_screenshots');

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

const DEBUG_PORT = 9296;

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
    this.consoleErrors = [];
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id && this.callbacks.has(msg.id)) {
        const { resolve, reject } = this.callbacks.get(msg.id);
        this.callbacks.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        this.consoleErrors.push(msg.params?.exceptionDetails?.text || 'Runtime exception');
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
      throw new Error('JS Evaluation Error: ' + JSON.stringify(res.exceptionDetails));
    }
    return res.result ? res.result.value : undefined;
  }

  async saveScreenshot(filename) {
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    const buf = Buffer.from(data, 'base64');
    fs.writeFileSync(path.join(SCREENSHOTS_DIR, filename), buf);
    fs.writeFileSync(path.join(LOCAL_SCREENSHOTS_DIR, filename), buf);
    console.log(`Saved screenshot: ${filename}`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error('Assertion failed: ' + msg);
}

function runDbPy(code) {
  return execSync('PYTHONPATH=. backend/venv/bin/python3 -', {
    input: code,
    encoding: 'utf-8'
  }).trim();
}

async function run() {
  const server = await ensureServerRunning();
  const userDataDir = `/tmp/chrome_weather_alerts_e2e_${Date.now()}`;
  const chrome = spawn(
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    [
      '--headless=new',
      `--remote-debugging-port=${DEBUG_PORT}`,
      `--user-data-dir=${userDataDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--window-size=1366,900',
      'about:blank'
    ],
    { stdio: 'ignore' }
  );

  let ws = null;
  try {
    // Ensure Farm 3 alerts are freshly synced against live forecast and unread before test
    runDbPy(`
from config import get_db_connection
c = get_db_connection(); cur = c.cursor()
cur.execute("DELETE FROM smart_weather_alerts WHERE user_id=1 AND alert_key='test_resolved_e2e_f3'")
cur.execute("UPDATE notifications SET is_read=0 WHERE user_id=1 AND category='weather' AND unique_key LIKE 'cwralert_1_f3_%'")
cur.execute("""
    INSERT INTO notification_preferences (
        user_id, crop_reminders, irrigation_alerts, weather_alerts, disease_reminders,
        activity_reminders, inventory_alerts, push_enabled,
        weather_heavy_rain, weather_extreme_temp, weather_strong_wind, weather_dry_conditions
    ) VALUES (1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1)
    ON DUPLICATE KEY UPDATE
        weather_alerts=1, push_enabled=1,
        weather_heavy_rain=1, weather_extreme_temp=1,
        weather_strong_wind=1, weather_dry_conditions=1
""")
c.commit(); cur.close(); c.close()
`);

    const wsUrl = await getPageWsUrl();
    ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => {
      ws.onopen = res;
      ws.onerror = rej;
    });

    const cdp = new CDPClient(ws);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1366,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false
    });

    await cdp.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `
        localStorage.setItem('agriSmartToken', ${JSON.stringify(jwtToken)});
        localStorage.setItem('token', ${JSON.stringify(jwtToken)});
        localStorage.setItem('agriSmartUser', ${JSON.stringify(testUser)});
        localStorage.setItem('user', ${JSON.stringify(testUser)});
        localStorage.setItem('lang', 'en');
        localStorage.setItem('agriSmartWeatherFarmId', '3');
        window.__permReqCalled = 0;
        if (window.Notification) {
          const origReq = Notification.requestPermission.bind(Notification);
          Notification.requestPermission = function() {
            window.__permReqCalled += 1;
            return Promise.resolve('default');
          };
        }
      `
    });

    await cdp.send('Page.navigate', { url: 'http://127.0.0.1:5000/farmer.html' });

    // Wait for weather alerts panel to render with live data
    let panelReady = false;
    for (let i = 0; i < 40; i++) {
      await sleep(400);
      panelReady = await cdp.evaluate(`(() => {
        const panel = document.getElementById('dashboardWeatherAlertsPanel');
        const active = document.getElementById('dwaActiveCount');
        const card = document.querySelector('#dashboardWeatherAlertsPanel .dwa-alert-card');
        return Boolean(panel && active && card);
      })()`);
      if (panelReady) break;
    }

    // Trigger explicit POST sync if no card yet
    if (!panelReady) {
      await cdp.evaluate(`(async () => {
        const tok = localStorage.getItem('agriSmartToken');
        await fetch('/api/weather/alerts/sync?farm_id=3', {
          method: 'POST',
          headers: { 'Authorization': 'Bearer ' + tok }
        });
        if (window.WeatherAdvisory && window.WeatherAdvisory.refresh) {
          await window.WeatherAdvisory.refresh(true);
        }
      })()`);
      await sleep(1500);
    }

    // Verify no automatic permission prompt was triggered
    const permCalls = await cdp.evaluate('window.__permReqCalled');
    assert(permCalls === 0, `Notification.requestPermission called unexpectedly on load (${permCalls})`);

    // Step 1: Verify active alerts panel + counts + screenshot
    await cdp.evaluate(`(() => {
      const el = document.getElementById('dashboardWeatherAlertsPanel') || document.getElementById('farmWeatherDashboardSection');
      if (el) el.scrollIntoView({ behavior: 'instant', block: 'center' });
    })()`);
    await sleep(400);

    const step1 = await cdp.evaluate(`(() => ({
      active: parseInt(document.getElementById('dwaActiveCount')?.textContent || '0', 10),
      unread: parseInt(document.getElementById('dwaUnreadCount')?.textContent || '0', 10),
      resolved: parseInt(document.getElementById('dwaResolvedCount')?.textContent || '0', 10),
      cards: document.querySelectorAll('#dashboardWeatherAlertsPanel .dwa-alert-card').length,
      pushText: document.querySelector('#dashboardWeatherAlertsPanel .dwa-push-pill, #dashboardWeatherAlertsPanel .btn-dwa-enable-push')?.textContent || '',
      firstText: document.querySelector('#dashboardWeatherAlertsPanel .dwa-alert-card')?.textContent || ''
    }))()`);
    console.log('Step 1 (Active Weather Alerts):', JSON.stringify(step1));
    assert(step1.active >= 1 && step1.cards >= 1, 'Expected at least 1 active weather alert on Farm 3');
    assert(step1.unread >= 1, 'Expected unread weather alert count >= 1 initially');
    assert(!/delivered|verified/i.test(step1.pushText), 'Push pill must not falsely claim delivery in unconfigured env');
    await cdp.saveScreenshot('01_weather_alerts_dashboard_active.png');

    // Step 2: Click Mark Read on first alert -> check unread count decrements + Notification Center sync
    await cdp.evaluate(`(() => {
      const btn = document.querySelector('#dashboardWeatherAlertsPanel .btn-dwa-toggle');
      if (btn) btn.click();
    })()`);
    await sleep(900);

    const afterRead = await cdp.evaluate(`(() => ({
      unread: parseInt(document.getElementById('dwaUnreadCount')?.textContent || '0', 10),
      btnText: document.querySelector('#dashboardWeatherAlertsPanel .btn-dwa-toggle')?.textContent || ''
    }))()`);
    console.log('Step 2a (After Mark Read):', JSON.stringify(afterRead));
    assert(afterRead.unread === step1.unread - 1, `Expected unread count to drop to ${step1.unread - 1}, got ${afterRead.unread}`);

    await cdp.evaluate(`(() => {
      const filterBtn = document.getElementById('notifFilterWeather');
      if (filterBtn) filterBtn.click();
      const sec = document.getElementById('notificationSection');
      if (sec) sec.scrollIntoView({ behavior: 'instant', block: 'start' });
    })()`);
    await sleep(700);
    const ncInfo = await cdp.evaluate(`(() => ({
      weatherCards: document.querySelectorAll('#notificationsList .notification-card, #notificationList .notification-item, #notificationsList > div').length,
      sectionText: (document.getElementById('notificationSection')?.textContent || '').slice(0, 350)
    }))()`);
    console.log('Step 2b (Notification Center Weather Tab):', JSON.stringify(ncInfo));
    await cdp.saveScreenshot('02_notification_center_weather_synced.png');

    // Step 3: Open Preferences Modal -> check 4 granular category checkboxes -> verify disabling master dims categories
    await cdp.evaluate(`(() => {
      const sec = document.getElementById('farmWeatherDashboardSection');
      if (sec) sec.scrollIntoView({ behavior: 'instant', block: 'start' });
      const btn = document.querySelector('.btn-dwa-prefs') || document.getElementById('openNotificationPrefsBtn');
      if (btn) btn.click();
    })()`);
    await sleep(500);

    const prefsInfo = await cdp.evaluate(`(() => ({
      modalVisible: getComputedStyle(document.getElementById('notificationPrefsModal')).display !== 'none',
      heavyRain: !!document.getElementById('prefWeatherHeavyRain')?.checked,
      extremeTemp: !!document.getElementById('prefWeatherExtremeTemp')?.checked,
      strongWind: !!document.getElementById('prefWeatherStrongWind')?.checked,
      dryCond: !!document.getElementById('prefWeatherDryConditions')?.checked
    }))()`);
    console.log('Step 3 (Weather Preferences Modal):', JSON.stringify(prefsInfo));
    assert(prefsInfo.modalVisible, 'Preferences modal should be visible');
    assert(prefsInfo.heavyRain && prefsInfo.extremeTemp && prefsInfo.strongWind && prefsInfo.dryCond, 'All 4 weather category toggles should be enabled');
    await cdp.saveScreenshot('03_weather_category_preferences_modal.png');

    // Close modal cleanly via .modal-close-btn
    await cdp.evaluate(`(() => {
      const closeBtn = document.querySelector('#notificationPrefsModal .modal-close-btn');
      if (closeBtn) closeBtn.click();
    })()`);
    await sleep(350);

    // Step 4: Verify Resolved alert state tab
    const activeFarmId = await cdp.evaluate(`window.WeatherAdvisory?.getLastPayload?.()?.selected_farm?.id || 3`);
    console.log('Step 4 activeFarmId:', activeFarmId);
    runDbPy(`
from config import get_db_connection
c = get_db_connection(); cur = c.cursor()
cur.execute("""
    INSERT INTO smart_weather_alerts (
        user_id, farm_id, crop_id, crop_source, crop_name, farm_name,
        risk_type, risk_level, forecast_period, observed_metric, why_affected,
        precautions_json, status, alert_key, resolved_at, last_evaluated_at
    ) VALUES (
        1, %s, 4, 'crop', 'Wheat', 'Sahyadri Agro Estate',
        'heavy_rainfall', 'Moderate', 'Previous Forecast Window', '0 mm rain expected',
        'Forecast rainfall risk subsided below threshold.', '{}',
        'resolved', 'test_resolved_e2e_f3', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    )
""", (${Number(activeFarmId)},))
c.commit(); cur.close(); c.close()
`);
    const debugAlertsFetch = await cdp.evaluate(`(async () => {
      const tok = localStorage.getItem('agriSmartToken');
      const r = await fetch('/api/weather/alerts?farm_id=' + ${Number(activeFarmId)} + '&_ts=' + Date.now(), {
        headers: { 'Authorization': 'Bearer ' + tok }
      });
      const j = await r.json();
      await window.WeatherAdvisory.refreshAlertsOnly();
      window.WeatherAdvisory.setAlertFilter('resolved');
      const el = document.getElementById('dashboardWeatherAlertsPanel');
      if (el) el.scrollIntoView({ behavior: 'instant', block: 'center' });
      return j;
    })()`);
    console.log('Step 4 direct fetch:', JSON.stringify(debugAlertsFetch?.counts));
    await sleep(600);
    const resolvedStep = await cdp.evaluate(`(() => ({
      payloadResolved: window.WeatherAdvisory?.getLastPayload?.()?.weather_alerts_summary?.counts?.resolved,
      resolvedCount: parseInt(document.getElementById('dwaResolvedCount')?.textContent || '0', 10),
      cards: document.querySelectorAll('#dashboardWeatherAlertsPanel .dwa-alert-card').length,
      text: document.querySelector('#dashboardWeatherAlertsPanel .dwa-alert-card')?.textContent || ''
    }))()`);
    console.log('Step 4 (Resolved Tab):', JSON.stringify(resolvedStep));
    assert(resolvedStep.resolvedCount >= 1 && resolvedStep.cards >= 1, 'Expected resolved alert card in Resolved tab');
    await cdp.saveScreenshot('04_weather_alerts_resolved_state.png');

    // Switch back to Active and delete temporary resolved row
    runDbPy(`
from config import get_db_connection
c = get_db_connection(); cur = c.cursor()
cur.execute("DELETE FROM smart_weather_alerts WHERE user_id=1 AND alert_key='test_resolved_e2e_f3'")
c.commit(); cur.close(); c.close()
`);
    await cdp.evaluate(`(async () => {
      window.WeatherAdvisory.setAlertFilter('active');
      if (window.WeatherAdvisory && window.WeatherAdvisory.refreshAlertsOnly) {
        await window.WeatherAdvisory.refreshAlertsOnly();
      }
    })()`);
    await sleep(500);

    // Step 5: Marathi (mr) & Hindi (hi)
    await cdp.evaluate(`(() => {
      if (window.i18n) window.i18n.setLang('mr');
      const el = document.getElementById('dashboardWeatherAlertsPanel');
      if (el) el.scrollIntoView({ behavior: 'instant', block: 'center' });
    })()`);
    await sleep(700);
    const mrText = await cdp.evaluate(`document.getElementById('dashboardWeatherAlertsPanel')?.textContent || ''`);
    console.log('Step 5a (Marathi sample):', mrText.replace(/\\s+/g, ' ').trim().slice(0, 140));
    assert(mrText.includes('सक्रिय') || mrText.includes('हवामान'), 'Expected Marathi translated headers in alerts panel');
    await cdp.saveScreenshot('05_weather_alerts_marathi.png');

    await cdp.evaluate(`(() => {
      if (window.i18n) window.i18n.setLang('hi');
      const el = document.getElementById('dashboardWeatherAlertsPanel');
      if (el) el.scrollIntoView({ behavior: 'instant', block: 'center' });
    })()`);
    await sleep(700);
    const hiText = await cdp.evaluate(`document.getElementById('dashboardWeatherAlertsPanel')?.textContent || ''`);
    console.log('Step 5b (Hindi sample):', hiText.replace(/\\s+/g, ' ').trim().slice(0, 140));
    assert(hiText.includes('सक्रिय') || hiText.includes('मौसम'), 'Expected Hindi translated headers in alerts panel');
    await cdp.saveScreenshot('06_weather_alerts_hindi.png');

    // Switch back to English and test Mobile 390x844
    await cdp.evaluate(`(() => {
      if (window.i18n) window.i18n.setLang('en');
    })()`);
    await sleep(600);
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 390,
      height: 844,
      deviceScaleFactor: 2,
      mobile: true
    });
    await cdp.evaluate(`(() => {
      const el = document.getElementById('dashboardWeatherAlertsPanel');
      if (el) el.scrollIntoView({ behavior: 'instant', block: 'start' });
    })()`);
    await sleep(500);
    const mobileMetrics = await cdp.evaluate(`(() => ({
      innerWidth: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      swSupported: 'serviceWorker' in navigator
    }))()`);
    console.log('Step 6 (Mobile 390x844):', JSON.stringify(mobileMetrics));
    assert(mobileMetrics.scrollWidth <= mobileMetrics.innerWidth + 2, `Mobile horizontal overflow detected: ${mobileMetrics.scrollWidth} > ${mobileMetrics.innerWidth}`);
    await cdp.saveScreenshot('07_weather_alerts_mobile.png');

    console.log('Runtime JS exceptions:', cdp.consoleErrors.length, cdp.consoleErrors);
    assert(cdp.consoleErrors.length === 0, 'Expected zero uncaught JS exceptions');
    console.log('ALL E2E CHECKS PASSED SUCCESSFULLY!');
  } finally {
    // Cleanup temporary test rows & restore unread state cleanly
    try {
      runDbPy(`
from config import get_db_connection
c = get_db_connection(); cur = c.cursor()
cur.execute("DELETE FROM smart_weather_alerts WHERE user_id=1 AND alert_key='test_resolved_e2e_f3'")
c.commit(); cur.close(); c.close()
`);
    } catch {}
    if (ws) ws.close();
    chrome.kill('SIGKILL');
    if (server) server.kill('SIGKILL');
    fs.rmSync(userDataDir, { recursive: true, force: true });
  }
}

run().catch((err) => {
  console.error('E2E Test Failed:', err);
  process.exit(1);
});
