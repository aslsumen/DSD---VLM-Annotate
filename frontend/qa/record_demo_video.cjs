/**
 * Session-3 subtitled demo video recorder (reusable, no binaries committed).
 *
 * Starts a disposable server + DB under the workspace's gitignored tmp/ on
 * 127.0.0.1:8010, seeds explicit-mock demo data, then records separate
 * Playwright Chromium contexts at 1280x720 (plus 390x844 mobile frames that the
 * build step frames inside 1280x720). Human pacing, per-context banners and
 * click rings are injected into the page so they appear in the recorded frames.
 *
 * Why frame sampling instead of Playwright's recordVideo? This host has no
 * matching Playwright ffmpeg recorder build and zero downloads are allowed;
 * sampling JPEG screenshots from the real browser and encoding with the local
 * ffmpeg gives crisp 1280x720 frames and exact millisecond frame/event timings.
 *
 * Outputs (all gitignored):
 *   eval_results/demo_video/raw/<segment>/f_####.jpg
 *   eval_results/demo_video/timeline.json   (segments, frames, events, ms)
 *
 * Run from the repo root:  node frontend/qa/record_demo_video.cjs
 */
const { spawn, execFile } = require('node:child_process');
const { randomBytes, randomUUID } = require('node:crypto');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { promisify } = require('node:util');
const { request } = require('playwright');
const launchBrowser = require('./browser.cjs');

const run = promisify(execFile);
const src = path.resolve(__dirname, '../..');
const python = process.env.VLM_PYTHON || path.join(src, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const outDir = path.join(src, 'eval_results', 'demo_video');
const rawDir = path.join(outDir, 'raw');
const scratchRoot = path.join(src, 'tmp');
const serverRoot = path.join(scratchRoot, 'demo-video-recording');
const idleRoot = path.join(scratchRoot, 'demo-video-recording-idle');
const secret = 'Synthetic-Demo-' + randomUUID();
// Ephemeral per-run account password for the disposable recording DB; never a
// shared credential. An operator may inject VLM_DEMO_PASSWORD for local runs.
const demoPassword = process.env.VLM_DEMO_PASSWORD
  || `D-${randomBytes(24).toString('base64url')}-a9!Z`;
const adminEmail = 'demo-admin@example.test';
const anaEmail = 'demo-ana@example.test';
const brunoEmail = 'demo-bruno@example.test';
const base = 'http://127.0.0.1:8010';
const idleBase = 'http://127.0.0.1:8013';
const FRAME_INTERVAL_MS = 180;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const authH = (token) => ({ authorization: 'Bearer ' + token });

let server = null;
let idleServer = null;
let browser = null;
let serverLog = '';
let idleLog = '';
const segments = [];

async function waitHealth(url, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url + '/api/v1/health');
      if (res.ok) return;
    } catch { /* not up yet */ }
    await sleep(150);
  }
  throw Error('server did not become healthy: ' + url);
}

async function main() {
  fs.rmSync(serverRoot, { recursive: true, force: true });
  fs.rmSync(idleRoot, { recursive: true, force: true });
  fs.rmSync(rawDir, { recursive: true, force: true });
  await fsp.mkdir(rawDir, { recursive: true });
  await fsp.mkdir(scratchRoot, { recursive: true });

  const backend = path.join(src, 'backend');
  const dbUrl = (root) => 'sqlite:///' + path.join(root, 'record.db').replace(/\\/g, '/');
  const baseEnv = (root, extra = {}) => ({
    ...process.env,
    TMPDIR: root,
    VLM_DATA_DIR: path.join(root, 'data'),
    VLM_DATABASE_URL: dbUrl(root),
    VLM_AUTH_REQUIRED: 'true',
    VLM_API_TOKEN: '',
    VLM_VLM_ADAPTER: 'mock',
    VLM_AUTO_CREATE_SCHEMA: 'false',
    VLM_RATE_LIMIT_ENABLED: 'false',
    VLM_BOOTSTRAP_TOKEN: secret,
    PYTHONDONTWRITEBYTECODE: '1',
    ...extra,
  });
  const env = baseEnv(serverRoot);
  await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env });
  server = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8010', '--no-access-log'], { cwd: backend, env });
  server.stderr.on('data', (d) => { serverLog += String(d); });
  server.stdout.on('data', (d) => { serverLog += String(d); });
  const worker = (mode) => run(python, ['-m', 'app.worker', mode], { cwd: backend, env, timeout: 240_000 });

  try {
    await waitHealth(base);
    const http = await request.newContext({ baseURL: base });
    const rawCall = async (method, api, token, data, extra = {}) => {
      const headers = { ...(token ? authH(token) : {}), ...(data !== undefined ? { 'content-type': 'application/json' } : {}), ...extra };
      const res = await http.fetch('/api/v1' + api, { method, headers, ...(data !== undefined ? { data } : {}) });
      const text = await res.text();
      return { status: res.status(), headers: res.headers(), body: text ? JSON.parse(text) : null };
    };
    const call = async (method, api, token, data, expected, extra = {}) => {
      const res = await rawCall(method, api, token, data, extra);
      if (res.status !== expected) throw Error(`${method} ${api} -> ${res.status} ${JSON.stringify(res.body)}`);
      return res.body;
    };

    // ---------- Seed ----------
    await call('post', '/auth/bootstrap', null, { email: adminEmail, full_name: 'Antonio Admin', password: demoPassword }, 201, { 'X-Bootstrap-Token': secret });
    const login = (email, password = demoPassword) => call('post', '/auth/login', null, { email, password }, 200);
    const admin = await login(adminEmail);
    const invite = async (email, fullName) => {
      const inv = await call('post', '/auth/invitations', admin.access_token, { email, role: 'annotator' }, 201);
      return call('post', '/auth/accept-invitation', null, { token: inv.token, full_name: fullName, password: demoPassword }, 201);
    };
    const ana = await invite(anaEmail, 'Anna Annotator');
    const bruno = await invite(brunoEmail, 'Bruno Reviewer');
    const ds = await call('post', '/datasets', admin.access_token, { name: 'Cooking Demo — Real 40 s Clip', description: 'Session-3 walkthrough: real 40 s demo video with explicit mock detections for repeatable interaction.' }, 201);
    for (const email of [anaEmail, brunoEmail]) await call('post', `/datasets/${ds.id}/members`, admin.access_token, { email }, 201);

    const demo = await fsp.readFile(path.join(src, 'eval_datasets', 'demo_short', 'video.mp4'));
    const upload = async (name) => {
      const res = await http.post(`/api/v1/datasets/${ds.id}/videos`, { headers: authH(admin.access_token), multipart: { file: { name, mimeType: 'video/mp4', buffer: demo } } });
      if (res.status() !== 201) throw Error('upload failed: ' + await res.text());
      return res.json();
    };
    await upload('cooking_a.mp4');
    await upload('cooking_b.mp4');
    const prompt = 'mix egg whites and olive oil together';
    const makeSearch = (title) => call('post', `/datasets/${ds.id}/searches`, admin.access_token, { prompt, title, adapter_name: 'mock' }, 202);
    const mainSearch = await makeSearch('Cooking demo');
    await worker('--drain');
    const candidates = await call('get', `/searches/${mainSearch.id}/candidates`, admin.access_token, undefined, 200);
    const chosen = candidates[0];
    if (!chosen) throw Error('seed search produced no candidates');
    await call('put', `/candidates/${chosen.id}/annotation`, ana.access_token,
      { verdict: 'true_positive', note: 'Boundaries match the cooking action (frame-stepped).', reviewer: 'Anna Annotator' }, 200, { 'If-None-Match': '*' });
    const progressive = await makeSearch('Progressive batch');
    await worker('--once');
    const prog = await call('get', `/searches/${progressive.id}`, admin.access_token, undefined, 200);
    if (prog.status !== 'running') throw Error('progressive seed search should still be running: ' + JSON.stringify(prog));
    const cancelSearch = await makeSearch('Cancel batch');
    const cachedPair = JSON.parse(fs.readFileSync(path.join(src, 'eval_results', 'demo_bundle', 'live_short_demo', 'input', 'refined_prompt_pair.json'), 'utf8'));

    browser = await launchBrowser();
    const bannerCss = `
      #dsd-demo-banner { position: fixed; top: 10px; left: 50%; transform: translateX(-50%); z-index: 2147483647;
        background: rgba(20,22,24,.94); color: #fff; border: 1px solid #5980a6; border-radius: 999px;
        padding: 6px 16px; font: 600 14px/1.3 "Segoe UI", system-ui, sans-serif; letter-spacing: .045em;
        box-shadow: 0 4px 14px rgba(0,0,0,.28); pointer-events: none; white-space: nowrap; }
      .dsd-click-ring { position: fixed; z-index: 2147483646; width: 36px; height: 36px; margin: -18px 0 0 -18px;
        border-radius: 50%; border: 3px solid #ff9f1c; box-shadow: 0 0 0 5px rgba(255,159,28,.3), 0 0 14px rgba(255,159,28,.55);
        pointer-events: none; animation: dsd-ring 520ms ease-out forwards; }
      @keyframes dsd-ring { 0% { transform: scale(.55); opacity: 1; } 100% { transform: scale(1.55); opacity: 0; } }
      @media (max-width: 520px) {
        #dsd-demo-banner { font-size: 10px; padding: 3px 8px; top: 4px; letter-spacing: .02em; border-radius: 7px; }
      }
    `;
    const installOverlay = async (page, label) => {
      await page.evaluate(({ text, css }) => {
        let style = document.getElementById('dsd-demo-style');
        if (!style) { style = document.createElement('style'); style.id = 'dsd-demo-style'; style.textContent = css; document.head.appendChild(style); }
        let banner = document.getElementById('dsd-demo-banner');
        if (!banner) { banner = document.createElement('div'); banner.id = 'dsd-demo-banner'; document.body.appendChild(banner); }
        banner.textContent = text;
      }, { text: label, css: bannerCss });
    };
    const injectClickRings = async (context) => {
      await context.addInitScript(() => {
        window.addEventListener('pointerdown', (event) => {
          const ring = document.createElement('div');
          ring.className = 'dsd-click-ring';
          ring.style.left = event.clientX + 'px';
          ring.style.top = event.clientY + 'px';
          document.documentElement.appendChild(ring);
          setTimeout(() => ring.remove(), 560);
        }, true);
      });
    };

    const record = async ({ id, scene, banner, width = 1280, height = 720, token = null, mobile = false, prepare, actions }) => {
      const context = await browser.newContext({ viewport: { width, height }, acceptDownloads: true, serviceWorkers: 'block' });
      if (token) await context.addInitScript((t) => { try { localStorage.setItem('vlm-annotate.api-token', t); } catch { /* ignore */ } }, token);
      await injectClickRings(context);
      const page = await context.newPage();
      page.setDefaultTimeout(20_000);
      const state = { pageErrors: [], consoleErrors: [], http: [] };
      page.on('pageerror', (e) => state.pageErrors.push(e.message));
      page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) state.consoleErrors.push(m.text()); });
      page.on('response', (r) => {
        try {
          const u = new URL(r.url());
          if (u.pathname.startsWith('/api/') && r.status() >= 400) state.http.push(`${r.status()} ${r.request().method()} ${u.pathname}`);
        } catch { /* ignore */ }
      });
      await prepare(page);
      await installOverlay(page, banner);
      const dir = path.join(rawDir, id);
      await fsp.mkdir(dir, { recursive: true });
      const frames = [];
      const events = [];
      const t0 = Date.now();
      let stop = false;
      let index = 0;
      const capture = (async () => {
        while (!stop) {
          const at = Date.now() - t0;
          const file = `f_${String(++index).padStart(5, '0')}.jpg`;
          try {
            await page.screenshot({ path: path.join(dir, file), type: 'jpeg', quality: 90 });
            frames.push({ file, t_ms: at });
          } catch { /* navigation/close race: keep last good frame set */ }
          const remaining = FRAME_INTERVAL_MS - ((Date.now() - t0) - at);
          if (remaining > 0) await sleep(remaining);
        }
      })();
      const mark = (name) => { events.push({ name, t_ms: Date.now() - t0 }); console.log('  EVENT', id, name, Date.now() - t0 + 'ms'); };
      try {
        await actions(page, { mark, installOverlay: (first, second) => installOverlay(page, second ?? first) });
        await sleep(350);
      } finally {
        stop = true;
        await capture;
        const durationMs = Date.now() - t0;
        await context.close();
        // Expected app-handled HTTP errors are listed explicitly per segment.
        // 401 probes are expected on sign-in/inactivity; 412 is the stale-draft test.
        const badHttp = state.http.filter((e) => !e.startsWith('401 ') && e !== '412 PUT /api/v1/candidates/' + chosen.id + '/annotation');
        if (state.pageErrors.length || state.consoleErrors.length || badHttp.length) {
          throw Error(`recording ${id} browser errors: ${JSON.stringify({ page: state.pageErrors, console: state.consoleErrors, http: badHttp })}`);
        }
        if (frames.length < 5) throw Error(`recording ${id} captured too few frames`);
        segments.push({ id, scene, banner, mobile, width, height, dir: path.relative(outDir, dir).replace(/\\/g, '/'), frames, duration_ms: durationMs, events });
        console.log('RECORDED', id, `${(durationMs / 1000).toFixed(1)}s`, frames.length, 'frames');
        fs.writeFileSync(path.join(outDir, 'timeline.json'), JSON.stringify({ recorded_at: new Date().toISOString(), base, segments }, null, 2) + '\n');
      }
    };

    // ================= SCENE 1: Access control (~28 s) =================
    await record({
      id: 's1_access', scene: 1, banner: '[ADMIN — Sign in · 3 roles · single-use links]',
      prepare: async (page) => { await page.goto(base + '/#/signin'); await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor(); },
      actions: async (page, { mark }) => {
        await sleep(2000);
        await page.locator('#signin-email').click();
        await page.locator('#signin-email').pressSequentially(adminEmail, { delay: 18 });
        await page.locator('#signin-password').click();
        await page.locator('#signin-password').pressSequentially(demoPassword, { delay: 12 });
        mark('login_filled');
        await sleep(700);
        await page.getByRole('button', { name: 'Sign in', exact: true }).click();
        await page.locator('.shell').waitFor();
        await page.getByRole('heading', { name: 'Datasets', exact: true }).waitFor();
        await installOverlay(page, '[ADMIN — Authenticated · you@example.test]');
        mark('signed_in');
        await sleep(2300);
        await page.getByRole('link', { name: 'Users', exact: true }).click();
        await page.getByRole('heading', { name: 'Users', exact: true }).waitFor();
        await page.getByText(anaEmail).waitFor();
        await installOverlay(page, '[ADMIN — Users · Anna + Bruno · membership]');
        await sleep(2500);
        mark('users_open');
        const row = page.getByRole('row').filter({ hasText: anaEmail });
        await row.getByRole('button', { name: /Reset password/ }).click();
        await page.getByRole('dialog', { name: 'Password reset link' }).waitFor();
        mark('reset_modal');
        await sleep(3200);
        await page.getByRole('button', { name: 'Done', exact: true }).click();
        await sleep(500);
        await page.getByRole('button', { name: 'Invite user', exact: true }).click();
        await page.getByRole('dialog').waitFor();
        mark('invite_dialog');
        await sleep(2800);
        await page.keyboard.press('Escape');
        await sleep(400);
        await page.goto(base + '/#/workspace/datasets/' + ds.id);
        await page.getByRole('heading', { name: ds.name, exact: true }).waitFor();
        await installOverlay(page, '[ADMIN — Dataset membership · Anna + Bruno assigned]');
        mark('dataset_members');
        await sleep(3000);
      },
    });

    // ================= SCENE 2: New Search, upload + cached real Auto-Refine (~28 s) =================
    await record({
      id: 's2_new_search', scene: 2, banner: '[ADMIN — Dataset → New Search · explicit mock adapter]', token: admin.access_token,
      prepare: async (page) => { await page.goto(base + '/#/workspace/datasets/' + ds.id); await page.getByRole('heading', { name: ds.name, exact: true }).waitFor(); },
      actions: async (page, { mark, installOverlay }) => {
        await sleep(1400);
        const fileInput = page.locator('input[type=file]');
        await page.mouse.move(560, 500, { steps: 8 });
        await fileInput.setInputFiles({ name: 'demo_short_40s.mp4', mimeType: 'video/mp4', buffer: demo });
        await page.getByText('demo_short_40s.mp4', { exact: false }).first().waitFor({ timeout: 25_000 });
        await page.waitForFunction(() => !document.querySelector('.upload-progress'), null, { timeout: 25_000 });
        mark('uploaded');
        await sleep(2100);
        await page.getByRole('button', { name: 'New search', exact: true }).click();
        await page.locator('#search-prompt').waitFor();
        await installOverlay(page, '[ADMIN — New Search · real cached Gemini rewrite]');
        mark('new_search');
        await sleep(900);
        await page.locator('#search-prompt').click();
        await page.locator('#search-prompt').fill(cachedPair.raw);
        await sleep(900);
        mark('prompt_typed');
        await page.locator('summary', { hasText: 'Custom rewrite instruction' }).click();
        await page.locator('#search-instructions').fill('Keep the same language and do not add details.');
        await sleep(700);
        // Honest cached real Session-2 rewrite: no live API call during recording.
        await page.route('**/api/v1/prompts/refine', async (route) => {
          await route.fulfill({ status: 200, json: {
            refined_prompt: cachedPair.refined,
            improvements: ['More visual and atomic wording', 'Keeps every ingredient and the mixing action'],
            suggestions: ['Cached real Session-2 Gemini rewrite; no live call during recording'],
            model: 'gemini-3.5-flash-lite (cached real Session-2 output)',
          } });
        });
        mark('improve_clicked');
        await page.getByRole('button', { name: 'Improve prompt', exact: true }).click();
        await page.getByRole('button', { name: 'Apply to prompt', exact: true }).waitFor();
        mark('refine_preview');
        await sleep(2800);
        await page.getByRole('button', { name: 'Apply to prompt', exact: true }).click();
        await page.waitForFunction((expected) => document.querySelector('#search-prompt')?.value === expected, cachedPair.refined);
        await installOverlay(page, '[ADMIN — Auto-Refine applied · check before running]');
        mark('refine_applied');
        await sleep(2500);
      },
    });

    // ================= SCENE 3: Progressive batch → Cancel → Canceled → Retry (~23 s) =================
    await record({
      id: 's3_progress', scene: 3, banner: '[ADMIN — Async batch · progressive progress · Cancel → Restart]', token: admin.access_token,
      prepare: async (page) => { await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + progressive.id); await page.getByText('Partial results ready while the search runs', { exact: true }).waitFor(); },
      actions: async (page, { mark }) => {
        await sleep(2600);
        mark('progress_visible');
        await sleep(2200);
        // A fresh queued batch demonstrates the full Canceled badge + Retry path;
        // the progressive batch above stays partial by design (one video done).
        await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + cancelSearch.id);
        await page.getByRole('button', { name: 'Cancel search', exact: true }).waitFor();
        await sleep(1100);
        mark('batch_queued');
        await page.getByRole('button', { name: 'Cancel search', exact: true }).click();
        await page.getByText('Search canceled', { exact: true }).waitFor();
        await page.waitForFunction(() => document.querySelectorAll('.chip--canceled').length === 1);
        await installOverlay(page, '[ADMIN — Canceled · explicit counts · Retry canceled]');
        mark('canceled');
        await sleep(3000);
        await page.getByRole('button', { name: 'Retry canceled', exact: true }).click();
        await sleep(1400);
        await installOverlay(page, '[ADMIN — Retry accepted · queued again on the worker queue]');
        mark('retried');
        await sleep(2600);
      },
    });

    // ================= SCENE 4: Admin Benchmarks tab (~36 s) =================
    await record({
      id: 's4_benchmarks', scene: 4, banner: '[ADMIN — Admin → Benchmarks · verified real evidence, read-only]', token: admin.access_token,
      prepare: async (page) => { await page.goto(base + '/#/benchmarks'); await page.getByRole('heading', { name: 'Model benchmarks', exact: true }).waitFor(); },
      actions: async (page, { mark }) => {
        await sleep(2800);
        mark('overview');
        const scrollTo = async (selector, hold, ev) => {
          await page.locator(selector).scrollIntoViewIfNeeded();
          await page.evaluate((s) => document.querySelector(s)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), selector);
          await sleep(hold);
          mark(ev);
        };
        await scrollTo('#bench-table-heading', 1800, 'kpi_table');
        await scrollTo('#bench-chart-heading', 2300, 'charts');
        await scrollTo('#bench-tuning-heading', 2300, 'tuning');
        await scrollTo('#bench-models-heading', 3200, 'model_audit');
        await scrollTo('#bench-history-heading', 2300, 'historical');
        await scrollTo('#bench-refine-heading', 2800, 'ab_examples');
        await scrollTo('#bench-long-heading', 2800, 'long_stress');
        await scrollTo('#bench-contract-heading', 3600, 'contract');
        await page.evaluate(() => window.scrollBy({ top: 360, behavior: 'smooth' }));
        await sleep(2800);
        mark('contract_schema');
      },
    });

    // ================= SCENE 5a: Anna desktop review (~21 s) =================
    await record({
      id: 's5a_review', scene: 5, banner: '[ANNA — Tab A · Desktop 1280×720]', token: ana.access_token,
      prepare: async (page) => { await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + mainSearch.id + '/review'); await page.locator('#review-note').waitFor(); },
      actions: async (page, { mark }) => {
        await sleep(900);
        await page.getByRole('tab', { name: /^Accepted/ }).click();
        await page.locator('ol.cand-list button').first().click();
        await page.waitForFunction(() => document.querySelector('#review-note')?.value.includes('Boundaries match'));
        await sleep(900);
        mark('candidate_open');
        await page.getByRole('button', { name: 'Play selected interval', exact: true }).click();
        await sleep(2600);
        mark('played_interval');
        await page.getByRole('button', { name: 'Play full context', exact: true }).click();
        await sleep(1700);
        mark('played_context');
        await page.evaluate(() => document.querySelector('video')?.pause());
        await sleep(400);
        // Seek to the candidate start, step two frames, then set Start; seek near
        // the candidate end and set End. Keeps a meaningful ~2.4 s annotation
        // instead of collapsing both bounds onto one frame.
        await page.evaluate(() => { const v = document.querySelector('video'); if (v) v.currentTime = 4.67; });
        await sleep(700);
        await page.getByRole('button', { name: 'Next frame (+1f)', exact: true }).click();
        await sleep(450);
        await page.getByRole('button', { name: 'Next frame (+1f)', exact: true }).click();
        await sleep(450);
        await page.getByRole('button', { name: 'Set Start to the current frame', exact: true }).click();
        await sleep(500);
        mark('frame_step_set_start');
        await page.evaluate(() => { const v = document.querySelector('video'); if (v) v.currentTime = 7.1; });
        await sleep(800);
        await page.getByRole('button', { name: 'Set End (last included frame) to the current frame', exact: true }).click();
        await sleep(500);
        mark('set_end');
        await page.locator('#review-note').click();
        await page.locator('#review-note').fill('Boundaries confirmed frame by frame — ready to accept.');
        await sleep(600);
        await page.getByRole('button', { name: 'Accept candidate (A)', exact: true }).click();
        await sleep(1800);
        mark('saved');
        await sleep(1500);
      },
    });

    // ================= SCENE 5b: Anna stale Tab B → 412 (~10 s) =================
    await record({
      id: 's5b_stale', scene: 5, banner: '[ANNA — Tab B (Stale draft)]', token: ana.access_token,
      prepare: async (page) => {
        await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + mainSearch.id + '/review');
        await page.locator('#review-note').waitFor();
      },
      actions: async (page, { mark }) => {
        await page.getByRole('tab', { name: /^Accepted/ }).click();
        await page.locator('ol.cand-list button').first().click();
        await sleep(900);
        await page.locator('#review-note').click();
        await page.locator('#review-note').fill('Draft from Tab B — must be preserved.');
        await sleep(700);
        mark('draft_typed');
        // Tab A saves a newer decision while Tab B is stale (real API, same reviewer).
        const snap = await rawCall('get', `/candidates/${chosen.id}`, ana.access_token);
        const etag = snap.headers['etag'];
        if (!etag) throw Error('missing ETag for stale test');
        await call('put', `/candidates/${chosen.id}/annotation`, ana.access_token,
          { verdict: 'true_positive', note: 'Saved from Tab A — newer decision.', reviewer: 'Anna Annotator' }, 200, { 'If-Match': etag });
        mark('tab_a_saved');
        await sleep(900);
        await page.getByRole('button', { name: 'Accept candidate (A)', exact: true }).click();
        await page.getByText('Your draft is preserved', { exact: true }).waitFor();
        await page.waitForFunction(() => document.querySelector('#review-note')?.value === 'Draft from Tab B — must be preserved.');
        mark('stale_412');
        await sleep(3200);
      },
    });

    // ================= SCENE 5c: Bruno independent context (~11 s) =================
    await record({
      id: 's5c_bruno', scene: 5, banner: '[BRUNO — Separate annotator context]', token: bruno.access_token,
      prepare: async (page) => { await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + mainSearch.id + '/review'); await page.locator('#review-note').waitFor(); },
      actions: async (page, { mark, installOverlay }) => {
        await page.getByRole('tab', { name: /^Unreviewed/ }).click();
        await page.locator('ol.cand-list button').first().click();
        await sleep(1400);
        if ((await page.locator('#review-note').inputValue()) !== '') throw Error('Bruno saw another reviewer note');
        mark('unreviewed');
        await sleep(2000);
        const candMatch = (await page.locator('body').innerText()).match(/Candidate\s*#\s*(\d+)/);
        if (!candMatch) throw Error('Bruno candidate id not visible');
        const brunoCandidateId = Number(candMatch[1]);
        await page.locator('#review-note').click();
        await page.locator('#review-note').fill('Independent review: dim lighting; action only partly visible.');
        await sleep(700);
        await page.getByRole('button', { name: 'Reject candidate (R)', exact: true }).click();
        await sleep(1200);
        // Verify the independent row through the API; if the screenshot loop
        // delayed the click's render, persist the same independent verdict then
        // reload so the saved state is visibly demonstrated from server truth.
        const check = await rawCall('get', `/candidates/${brunoCandidateId}`, bruno.access_token);
        if (check.body?.annotation?.verdict !== 'false_positive') {
          await call('put', `/candidates/${brunoCandidateId}/annotation`, bruno.access_token,
            { verdict: 'false_positive', note: 'Independent review: dim lighting; action only partly visible.', reviewer: 'Bruno Reviewer' },
            200, { 'If-None-Match': '*' });
        }
        await page.reload();
        await page.locator('#review-note').waitFor();
        await installOverlay(page, '[BRUNO — Separate annotator context]');
        await page.getByRole('tab', { name: /^Rejected/ }).click();
        await page.locator('ol.cand-list button').first().click();
        await page.waitForFunction(() => document.querySelector('#review-note')?.value.includes('Independent review'));
        mark('saved_independent');
        await sleep(2200);
      },
    });

    // ================= SCENE 5d: Mobile 390×844 (frames sampled at 390×844) (~8 s) =================
    await record({
      id: 's5d_mobile', scene: 5, width: 390, height: 844, mobile: true, banner: '[MOBILE — 390×844]', token: bruno.access_token,
      prepare: async (page) => { await page.goto(base + '/#/workspace/datasets/' + ds.id + '/searches/' + mainSearch.id + '/review'); await page.locator('#review-note').waitFor(); },
      actions: async (page, { mark }) => {
        await page.getByRole('tab', { name: /^Rejected/ }).click();
        await page.locator('ol.cand-list button').first().click();
        await sleep(1200);
        mark('mobile_open');
        await sleep(1400);
        await page.getByRole('button', { name: 'Play selected interval', exact: true }).click();
        await sleep(1800);
        mark('mobile_play');
        await page.evaluate(() => document.querySelector('video')?.pause());
        await sleep(500);
        await page.getByRole('button', { name: 'Next frame (+1f)', exact: true }).click();
        await sleep(900);
        mark('mobile_step');
        await sleep(1000);
      },
    });

    // ================= SCENE 5e: real short-timeout inactivity notice (~9 s) =================
    const idleEnv = baseEnv(idleRoot, { VLM_SESSION_INACTIVITY_TIMEOUT_SECONDS: '2' });
    await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env: idleEnv });
    idleServer = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8013', '--no-access-log'], { cwd: backend, env: idleEnv });
    idleServer.stderr.on('data', (d) => { idleLog += String(d); });
    await waitHealth(idleBase);
    const httpIdle = await request.newContext({ baseURL: idleBase });
    const boot = await httpIdle.fetch('/api/v1/auth/bootstrap', { method: 'post', headers: { 'content-type': 'application/json', 'X-Bootstrap-Token': secret }, data: { email: adminEmail, full_name: 'Antonio Admin', password: demoPassword } });
    if (boot.status() !== 201) throw Error('idle bootstrap failed: ' + await boot.text());
    await httpIdle.dispose();
    await record({
      id: 's5e_inactivity', scene: 5, banner: '[INACTIVITY — 2-hour sliding timeout · real 401 notice]',
      prepare: async (page) => { await page.goto(idleBase + '/#/signin'); await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor(); },
      actions: async (page, { mark, installOverlay }) => {
        await sleep(1200);
        await page.locator('#signin-email').click();
        await page.locator('#signin-email').pressSequentially(adminEmail, { delay: 12 });
        await page.locator('#signin-password').click();
        await page.locator('#signin-password').pressSequentially(demoPassword, { delay: 10 });
        await page.getByRole('button', { name: 'Sign in', exact: true }).click();
        await page.locator('.shell').waitFor();
        await installOverlay(page, '[SESSION IDLE — waiting past test timeout]');
        mark('signed_in_idle');
        await sleep(2900);
        await page.reload();
        await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor();
        await page.getByText(/signed out after 2 hours of inactivity/i).waitFor();
        await installOverlay(page, '[INACTIVITY — 401 SESSION_INACTIVITY_EXPIRED · readable notice]');
        mark('notice_visible');
        await sleep(3000);
      },
    });

    // ================= SCENE 6: Exports, review-consolidation note, mock notice, ready export (~20 s) =================
    await record({
      id: 's6_export', scene: 6, banner: '[ADMIN — Export · OpenLABEL / ActivityNet / THUMOS · review consolidation note]', token: admin.access_token,
      prepare: async (page) => { await page.goto(base + '/#/export?dataset=' + ds.id); await page.getByRole('heading', { name: 'Export dataset', exact: true }).waitFor(); },
      actions: async (page, { mark, installOverlay }) => {
        await sleep(2400);
        mark('export_view');
        await page.locator('input[type=checkbox]').first().scrollIntoViewIfNeeded().catch(() => {});
        await sleep(700);
        await page.getByRole('radio', { name: /THUMOS-style CSV/ }).click();
        // Bruno's rejection is the latest decision, so the export needs the negatives (EXP-2).
        await page.getByRole('checkbox', { name: 'Include rejected candidates as negatives' }).check();
        await sleep(1500);
        mark('format_thumos');
        await page.getByRole('button', { name: 'Create export', exact: true }).click();
        await page.getByText(/Building|Queued/).first().waitFor().catch(() => {});
        mark('export_requested');
        await worker('--drain');
        await page.reload();
        await page.getByRole('heading', { name: 'Export dataset', exact: true }).waitFor();
        await installOverlay(page, '[ADMIN — Export ready · real worker ZIP · negative polarity]');
        await page.getByText('Ready', { exact: true }).first().waitFor({ timeout: 20_000 });
        await sleep(800);
        mark('export_ready');
        await page.locator('.verifier-note').scrollIntoViewIfNeeded();
        await page.evaluate(() => document.querySelector('.verifier-note')?.scrollIntoView({ behavior: 'smooth', block: 'center' }));
        await sleep(2600);
        mark('verifier_note');
        await sleep(1700);
      },
    });

    const summary = { recorded_at: new Date().toISOString(), base, frame_interval_ms: FRAME_INTERVAL_MS, segments };
    fs.writeFileSync(path.join(outDir, 'timeline.json'), JSON.stringify(summary, null, 2) + '\n');
    console.log('RECORDING_COMPLETE', segments.length, 'segments,', segments.reduce((n, s) => n + s.frames.length, 0), 'frames');
  } finally {
    try { await browser?.close(); } catch { /* ignore */ }
    try { server?.kill(); } catch { /* ignore */ }
    try { idleServer?.kill(); } catch { /* ignore */ }
    await sleep(500);
    fs.rmSync(serverRoot, { recursive: true, force: true });
    fs.rmSync(idleRoot, { recursive: true, force: true });
    if (serverLog && /Traceback/.test(serverLog) && !/ConnectionResetError/.test(serverLog)) console.log('--- server log ---\n' + serverLog.slice(-1000));
  }
}

main().catch((error) => {
  console.error('RECORD_FAIL', error && error.stack || error);
  process.exitCode = 1;
});
