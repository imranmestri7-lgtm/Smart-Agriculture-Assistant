import { spawn, execSync } from 'child_process';
import http from 'http';
import fs from 'fs';
import path from 'path';

const ARTIFACTS_DIR = '/Users/imranmestri/.gemini/antigravity/brain/16087c1b-f5ee-4ca1-b144-2c69f54cc795';
const SCREENSHOTS_DIR = path.join(ARTIFACTS_DIR, 'smart_crop_notifications_screenshots');
const LOCAL_SCREENSHOTS_DIR = path.join(process.cwd(), 'smart_crop_notifications_screenshots');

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

// Check if port 5000 is running, otherwise start Flask server
async function ensureServerRunning() {
  const isRunning = await new Promise((resolve) => {
    const req = http.get('http://127.0.0.1:5000/api/health', (res) => resolve(true));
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
      const req = http.get('http://127.0.0.1:5000/api/health', (res) => resolve(true));
      req.on('error', () => resolve(false));
    });
    if (ready) {
      console.log('Backend server is ready.');
      return server;
    }
  }
  throw new Error('Flask server failed to start within 15 seconds.');
}

const DEBUG_PORT = 9290;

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

async function runE2ETests() {
  console.log('=== Starting Smart Crop Notifications & Calendar E2E Tests ===');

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
        '--user-data-dir=/tmp/chrome_crop_notifs_cdp_run',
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
    await client.send('Page.enable');
    await client.send('Runtime.enable');
    await client.send('DOM.enable');

    // Pre-populate localStorage on any document navigation
    await client.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `
        try {
          localStorage.setItem('agriSmartToken', '${jwtToken}');
          localStorage.setItem('token', '${jwtToken}');
          localStorage.setItem('agriSmartUser', '${testUser}');
          localStorage.setItem('user', '${testUser}');
          localStorage.setItem('lang', 'en');
        } catch(e) {}
      `
    });

    await client.setViewport(1440, 900, false);

    console.log('Navigating to http://127.0.0.1:5000/farmer.html...');
    await client.send('Page.navigate', { url: 'http://127.0.0.1:5000/farmer.html' });
    await sleep(2500);

    // Verify current URL and load plans, reminders, calendar
    const pageUrl = await client.evaluate('window.location.href');
    console.log('Current page URL:', pageUrl);

    await client.evaluate(`
      (() => {
        if (window.CropPlanning) {
          window.CropPlanning.loadCropPlans();
          window.CropPlanning.loadCropReminders();
          window.CropPlanning.loadCalendarData();
        }
        if (window.Notifications && window.Notifications.loadNotifications) {
          window.Notifications.loadNotifications();
        }
      })()
    `);
    await sleep(2000);

    // 1. Dashboard Banner Strip
    console.log('Capturing 01_dashboard_upcoming_reminders_strip.png...');
    await client.evaluate(`
      (() => {
        window.scrollTo({ top: 0, behavior: 'instant' });
        const banner = document.getElementById('upcomingCropPlansBanner');
        if (banner) banner.scrollIntoView({ behavior: 'instant', block: 'center' });
      })()
    `);
    await sleep(600);
    await client.captureScreenshot('01_dashboard_upcoming_reminders_strip.png');

    // 2. Crop Reminders Overview
    console.log('Capturing 02_crop_reminders_overview.png...');
    await client.evaluate(`
      (() => {
        const remContainer = document.getElementById('cropRemindersContainer');
        if (remContainer) remContainer.scrollIntoView({ behavior: 'instant', block: 'start' });
      })()
    `);
    await sleep(800);
    await client.captureScreenshot('02_crop_reminders_overview.png');

    // 3. Filter by Upcoming Status
    console.log('Capturing 03_crop_reminders_filter_upcoming.png...');
    await client.evaluate(`
      (() => {
        const sel = document.getElementById('remFilterStatus');
        if (sel) {
          sel.value = 'upcoming';
          sel.dispatchEvent(new Event('change'));
        }
      })()
    `);
    await sleep(600);
    await client.captureScreenshot('03_crop_reminders_filter_upcoming.png');

    // 4. Filter by Growth Stage Type
    console.log('Capturing 04_crop_reminders_filter_growth_stage.png...');
    await client.evaluate(`
      (() => {
        const selStatus = document.getElementById('remFilterStatus');
        if (selStatus) {
          selStatus.value = 'all';
          selStatus.dispatchEvent(new Event('change'));
        }
        const selType = document.getElementById('remFilterType');
        if (selType) {
          selType.value = 'growth_stage';
          selType.dispatchEvent(new Event('change'));
        }
      })()
    `);
    await sleep(600);
    await client.captureScreenshot('04_crop_reminders_filter_growth_stage.png');

    // 5. Crop Reminder Settings Modal
    console.log('Capturing 05_crop_reminder_settings_modal.png...');
    await client.evaluate(`
      (() => {
        const selType = document.getElementById('remFilterType');
        if (selType) {
          selType.value = 'all';
          selType.dispatchEvent(new Event('change'));
        }
        const btnSettings = document.getElementById('btnReminderSettings');
        if (btnSettings) btnSettings.click();
      })()
    `);
    await sleep(600);
    await client.captureScreenshot('05_crop_reminder_settings_modal.png');

    // 6. Complete one reminder and show completed state
    console.log('Capturing 06_crop_reminders_completed_state.png...');
    await client.evaluate(`
      (() => {
        const btnCancel = document.getElementById('btnCancelReminderSettings');
        if (btnCancel) btnCancel.click();
        const completeBtn = document.querySelector('.crop-reminder-card .btn-rem-complete');
        if (completeBtn) completeBtn.click();
      })()
    `);
    await sleep(1500);
    await client.captureScreenshot('06_crop_reminders_completed_state.png');

    // 7. Crop Calendar Synced with Reminders
    console.log('Capturing 07_crop_calendar_reminders_synced.png...');
    await client.evaluate(`
      (() => {
        const calSec = document.getElementById('cropCalendarContainer');
        if (calSec) calSec.scrollIntoView({ behavior: 'instant', block: 'start' });
      })()
    `);
    await sleep(800);
    await client.captureScreenshot('07_crop_calendar_reminders_synced.png');

    // 8. Day Agenda Drawer with Reminders
    console.log('Capturing 08_crop_calendar_day_reminders_drawer.png...');
    await client.evaluate(`
      (() => {
        const todayCell = document.querySelector('.cal-day-cell.is-today') || document.querySelector('.cal-day-cell:not(.other-month)');
        if (todayCell) todayCell.click();
      })()
    `);
    await sleep(800);
    await client.captureScreenshot('08_crop_calendar_day_reminders_drawer.png');

    // 9. Marathi Localization
    console.log('Capturing 09_crop_reminders_marathi.png...');
    await client.evaluate(`
      (() => {
        if (window.i18n) {
          window.i18n.setLang('mr');
        }
        const remContainer = document.getElementById('cropRemindersContainer');
        if (remContainer) remContainer.scrollIntoView({ behavior: 'instant', block: 'start' });
      })()
    `);
    await sleep(1000);
    await client.captureScreenshot('09_crop_reminders_marathi.png');

    // 10. Hindi Localization
    console.log('Capturing 10_crop_reminders_hindi.png...');
    await client.evaluate(`
      (() => {
        if (window.i18n) {
          window.i18n.setLang('hi');
        }
        const remContainer = document.getElementById('cropRemindersContainer');
        if (remContainer) remContainer.scrollIntoView({ behavior: 'instant', block: 'start' });
      })()
    `);
    await sleep(1000);
    await client.captureScreenshot('10_crop_reminders_hindi.png');

    // 11. Mobile Viewport (390x844)
    console.log('Capturing 11_crop_reminders_mobile_responsive.png...');
    await client.evaluate(`
      (() => {
        if (window.i18n) {
          window.i18n.setLang('en');
        }
      })()
    `);
    await client.setViewport(390, 844, true);
    await sleep(800);
    await client.evaluate(`
      (() => {
        const remContainer = document.getElementById('cropRemindersContainer');
        if (remContainer) remContainer.scrollIntoView({ behavior: 'instant', block: 'start' });
      })()
    `);
    await sleep(600);
    await client.captureScreenshot('11_crop_reminders_mobile_responsive.png');

    console.log('=== All 11 Screenshots Successfully Captured! ===');
  } catch (err) {
    console.error('Test execution failed:', err);
    process.exitCode = 1;
  } finally {
    if (chromeProcess) {
      chromeProcess.kill('SIGKILL');
    }
    if (serverProcess) {
      serverProcess.kill('SIGTERM');
    }
  }
}

runE2ETests();
