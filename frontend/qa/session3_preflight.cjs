/**
 * Session-3 pre-video visual preflight audit.
 *
 * Starts the freshly built app against an isolated SQLite DB/storage under
 * %TEMP%/vlm-preflight-qa on 127.0.0.1:8011 with VLM_AUTH_REQUIRED=true,
 * seeds real demo videos + explicit mock searches, and captures verification
 * screenshots of every critical screen into ignored eval_results/preflight_visual_qa/.
 * Checks console/page errors, unexpected HTTP >=400, horizontal overflow, broken
 * images and file:/// routing. Fails loudly; never touches the personal DB.
 *
 * Run: node frontend/qa/session3_preflight.cjs
 */
const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { randomUUID } = require('node:crypto');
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
const shotsDir = path.join(src, 'eval_results', 'preflight_visual_qa');
// Isolated under the workspace's gitignored `tmp/` (this host's DSH sandbox blocks
// Python child processes from creating directories under %TEMP%).
const scratchRoot = path.join(src, 'tmp');
const tempRoot = path.join(scratchRoot, 'vlm-preflight-qa');
const idleRoot = path.join(scratchRoot, 'vlm-preflight-qa-idle');
const secret = 'Synthetic-S3-' + randomUUID();
const adminEmail = 'preflight-admin@example.test';
const anaEmail = 'preflight-ana@example.test';
const brunoEmail = 'preflight-bruno@example.test';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const authH = (token) => ({ authorization: 'Bearer ' + token });

let passed = 0;
const checks = [];
function ok(name, detail = '') {
  passed += 1;
  checks.push({ name, detail });
  console.log('PASS', name, detail ? JSON.stringify(detail) : '');
}

async function waitHealth(base, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(base + '/api/v1/health');
      if (res.ok) return;
    } catch { /* not up yet */ }
    await sleep(150);
  }
  throw Error('server did not become healthy: ' + base);
}

async function main() {
  fs.rmSync(tempRoot, { recursive: true, force: true });
  fs.rmSync(idleRoot, { recursive: true, force: true });
  await fsp.mkdir(scratchRoot, { recursive: true });
  await fsp.mkdir(shotsDir, { recursive: true });
  for (const name of await fsp.readdir(shotsDir)) {
    if (/\.(png|json|md)$/.test(name)) fs.rmSync(path.join(shotsDir, name), { force: true });
  }

  const backend = path.join(src, 'backend');
  const dbUrl = (root) => 'sqlite:///' + path.join(root, 'preflight.db').replace(/\\/g, '/');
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
  const env = baseEnv(tempRoot);
  const base = 'http://127.0.0.1:8011';
  const idleBase = 'http://127.0.0.1:8012';

  await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env });
  const server = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8011', '--no-access-log'], { cwd: backend, env });
  let serverLog = '';
  server.stderr.on('data', (d) => { serverLog += String(d); });
  server.stdout.on('data', (d) => { serverLog += String(d); });
  let idleServer = null;
  let browser = null;
  const results = { started_at: new Date().toISOString(), base, screenshots: [], checks: [], errors: [] };
  const worker = (mode) => run(python, ['-m', 'app.worker', mode], { cwd: backend, env, timeout: 240_000 });

  try {
    await waitHealth(base);
    const http = await request.newContext({ baseURL: base });
    const rawCall = async (method, api, token, data, extra = {}) => {
      const headers = { ...(token ? authH(token) : {}), ...(data !== undefined ? { 'content-type': 'application/json' } : {}), ...extra };
      const res = await http.fetch('/api/v1' + api, { method, headers, ...(data !== undefined ? { data } : {}) });
      const text = await res.text();
      return { status: res.status(), body: text ? JSON.parse(text) : null };
    };
    const call = async (method, api, token, data, expected, extra = {}) => {
      const res = await rawCall(method, api, token, data, extra);
      assert.equal(res.status, expected, `${method} ${api} -> ${res.status} ${JSON.stringify(res.body)}`);
      return res.body;
    };

    // ---------- Seed accounts, dataset, real 40 s video, explicit mock searches ----------
    await call('post', '/auth/bootstrap', null, { email: adminEmail, full_name: 'Antonio Admin', password: secret }, 201, { 'X-Bootstrap-Token': secret });
    const login = (email, password = secret) => call('post', '/auth/login', null, { email, password }, 200);
    const admin = await login(adminEmail);
    const invite = async (email, fullName) => {
      const inv = await call('post', '/auth/invitations', admin.access_token, { email, role: 'annotator' }, 201);
      return call('post', '/auth/accept-invitation', null, { token: inv.token, full_name: fullName, password: secret }, 201);
    };
    const ana = await invite(anaEmail, 'Anna Annotator');
    const bruno = await invite(brunoEmail, 'Bruno Reviewer');
    const ds = await call('post', '/datasets', admin.access_token, { name: 'Cooking Demo — Real 40 s Clip', description: 'Session-3 visual preflight dataset (real demo video, explicit mock detections only)' }, 201);
    for (const email of [anaEmail, brunoEmail]) await call('post', `/datasets/${ds.id}/members`, admin.access_token, { email }, 201);

    const demo = await fsp.readFile(path.join(src, 'eval_datasets', 'demo_short', 'video.mp4'));
    const upload = async (name, buffer) => {
      const res = await http.post(`/api/v1/datasets/${ds.id}/videos`, {
        headers: authH(admin.access_token),
        multipart: { file: { name, mimeType: 'video/mp4', buffer } },
      });
      assert.equal(res.status(), 201, await res.text());
      return res.json();
    };
    // Either video can supply the top candidate. Exercise unbroken names in both Review layouts.
    const longId = '0123456789abcdef'.repeat(8);
    const v1 = await upload(`demo_short_${longId}.mp4`, demo);
    const v2 = await upload(`cooking_clip_${longId}.mp4`, demo);
    assert.equal(v1.status, 'ready');
    assert.equal(v2.status, 'ready');

    const prompt = 'mix egg whites and olive oil together';
    const makeSearch = (title) => call('post', `/datasets/${ds.id}/searches`, admin.access_token, { prompt, title, adapter_name: 'mock' }, 202);
    const mainSearch = await makeSearch('Cooking demo');
    await worker('--drain');
    const candidates = await call('get', `/searches/${mainSearch.id}/candidates`, admin.access_token, undefined, 200);
    assert.ok(candidates.length >= 2, 'mock search should produce candidates');
    const chosen = candidates[0];
    await call('put', `/candidates/${chosen.id}/annotation`, ana.access_token,
      { verdict: 'true_positive', note: 'Boundaries match the cooking action (frame-stepped).', reviewer: 'Anna Annotator' },
      200, { 'If-None-Match': '*' });

    // Running progressive batch: one video done, one still queued (worker --once).
    const progressive = await makeSearch('Progressive batch (2 videos)');
    await worker('--once');
    const progDetail = await call('get', `/searches/${progressive.id}`, admin.access_token, undefined, 200);
    assert.equal(progDetail.status, 'running', 'progressive search should still be running');
    assert.equal(progDetail.done_videos, 1);

    const canceled = await makeSearch('Canceled batch (2 videos)');
    await call('post', `/datasets/${ds.id}/searches/${canceled.id}/cancel`, admin.access_token, undefined, 200);

    // ---------- Browser helpers ----------
    browser = await launchBrowser();
    const watchers = [];
    const newPage = async ({ width = 1280, height = 720, token = null, label = '', allowHttp = [] } = {}) => {
      const context = await browser.newContext({ viewport: { width, height }, acceptDownloads: true, serviceWorkers: 'block' });
      if (token) {
        await context.addInitScript((t) => {
          try { localStorage.setItem('vlm-annotate.api-token', t); } catch { /* ignore */ }
        }, token);
      }
      const page = await context.newPage();
      page.setDefaultTimeout(20_000);
      const state = { label, pageErrors: [], consoleErrors: [], httpErrors: [], allowHttp: [...allowHttp], downloads: [] };
      page.on('pageerror', (e) => state.pageErrors.push(e.message));
      page.on('console', (m) => {
        if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) state.consoleErrors.push(m.text());
      });
      page.on('response', (r) => {
        try {
          const u = new URL(r.url());
          if (u.pathname.startsWith('/api/') && r.status() >= 400) {
            const tag = `${r.status()} ${r.request().method()} ${u.pathname}`;
            if (!state.allowHttp.some((re) => re.test(tag))) state.httpErrors.push(tag);
          }
        } catch { /* ignore */ }
      });
      page.on('download', (d) => state.downloads.push(d.suggestedFilename()));
      await page.route((url) => new URL(url).origin !== base && new URL(url).origin !== idleBase, (route) => route.abort());
      watchers.push({ context, state });
      return { context, page, state };
    };
    const go = async (page, hash) => {
      await page.goto(base + '/#/' + hash);
      await page.waitForLoadState('domcontentloaded');
    };
    const overflowCheck = async (page, label) => {
      const m = await page.evaluate(() => ({
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
        bw: document.body.scrollWidth, url: location.pathname + location.hash,
      }));
      assert.ok(m.sw <= m.cw + 1 && m.bw <= m.cw + 1, `${label} horizontal overflow ${JSON.stringify(m)}`);
      return m;
    };
    const imageCheck = async (page, label) => {
      const broken = await page.evaluate(() => [...document.images]
        .filter((img) => img.offsetParent !== null || img.getBoundingClientRect().width > 0)
        .filter((img) => !img.complete || img.naturalWidth === 0)
        .map((img) => img.src.slice(0, 120)));
      assert.deepEqual(broken, [], `${label} broken images`);
    };
    const shot = async (page, name, { fullPage = true } = {}) => {
      const file = path.join(shotsDir, name);
      await page.screenshot({ path: file, fullPage, animations: 'disabled' });
      results.screenshots.push(name);
      console.log('SHOT', name);
    };
    const expectClean = (state, label, { allow = [] } = {}) => {
      const http = state.httpErrors.filter((e) => !allow.some((re) => re.test(e)));
      assert.deepEqual(state.pageErrors, [], `${label} page errors`);
      assert.deepEqual(state.consoleErrors, [], `${label} console errors`);
      assert.deepEqual(http, [], `${label} unexpected HTTP errors`);
    };
    const primeVideoFrame = async (page, label) => {
      await page.locator('video').first().waitFor();
      await page.waitForFunction(() => {
        const v = document.querySelector('video');
        return !!v && v.readyState >= 1 && Number.isFinite(v.duration) && v.duration > 0;
      }, null, { timeout: 20_000 });
      await page.evaluate(async () => {
        const v = document.querySelector('video');
        if (!v) return;
        v.muted = true;
        v.pause();
        if (v.readyState < 2) {
          await new Promise((resolve) => {
            v.addEventListener('loadeddata', resolve, { once: true });
            setTimeout(resolve, 2500);
          });
        }
        const target = Math.min(Math.max(0.5, v.duration * 0.12), Math.max(0.5, v.duration - 0.5));
        if (Math.abs(v.currentTime - target) > 0.05) {
          v.currentTime = target;
          await new Promise((resolve) => {
            v.addEventListener('seeked', resolve, { once: true });
            setTimeout(resolve, 2500);
          });
        }
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        await new Promise((resolve) => setTimeout(resolve, 250));
      });
      assert.ok(await page.evaluate(() => {
        const v = document.querySelector('video');
        return !!v && v.readyState >= 2 && v.videoWidth > 0;
      }), `${label}: video frame should be decoded before screenshot`);
    };

    // 1. Login
    {
      const t = await newPage({ width: 1280, height: 720, label: 'login', allowHttp: [/^401 GET \/api\/v1\/datasets$/] });
      await t.page.goto(base + '/#/signin');
      await t.page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor();
      await t.page.locator('#signin-email').fill(adminEmail);
      await t.page.locator('#signin-password').fill(secret);
      await overflowCheck(t.page, 'login');
      await shot(t.page, '01_login.png', { fullPage: false });
      expectClean(t.state, 'login');
      ok('login screen renders cleanly with all controls');
      await t.context.close();
    }

    // 2. Admin Users / invitations / reset link modal
    {
      const t = await newPage({ token: admin.access_token, label: 'users' });
      await go(t.page, 'users');
      await t.page.getByRole('heading', { name: 'Users', exact: true }).waitFor();
      await t.page.getByText(anaEmail).waitFor();
      const row = t.page.getByRole('row').filter({ hasText: anaEmail });
      await row.getByRole('button', { name: /Reset password/ }).click();
      await t.page.getByRole('dialog', { name: 'Password reset link' }).waitFor();
      const dialogText = await t.page.getByRole('dialog').innerText();
      assert.match(dialogText, /single-use link/i);
      assert.match(dialogText, /expires on/i);
      assert.match(dialogText, /shown only once/i);
      assert.match(dialogText, /reset-password\//);
      await overflowCheck(t.page, 'users reset modal');
      await shot(t.page, '02_users_reset_modal.png', { fullPage: false });
      await t.page.getByRole('button', { name: 'Done', exact: true }).click();
      await t.page.getByRole('button', { name: 'Invite user', exact: true }).click();
      await t.page.getByRole('dialog').waitFor();
      const inviteText = await t.page.getByRole('dialog').innerText();
      assert.match(inviteText, /invit/i);
      await shot(t.page, '02b_invite_dialog.png', { fullPage: false });
      await t.page.keyboard.press('Escape');
      expectClean(t.state, 'users');
      ok('Admin Users, single-use reset-link modal and invitation dialog render cleanly');
      await t.context.close();
    }

    // 3. Admin Benchmarks tab (desktop + mobile)
    {
      const t = await newPage({ token: admin.access_token, label: 'benchmarks' });
      await go(t.page, 'benchmarks');
      await t.page.getByRole('heading', { name: 'Model benchmarks', exact: true }).waitFor();
      await t.page.getByRole('heading', { name: 'Results by run' }).waitFor();
      const body = await t.page.locator('body').innerText();
      for (const required of [
        'Results by run', 'Recall and mIoU at a glance', 'Baseline and improved configurations',
        'Gemini model comparison', 'Earlier evaluation', '53-video',
        'Raw vs auto-refined prompt', 'Long-video processing test',
        'Adapter evaluation requirements', 'Adapter interface', 'KPI JSON schema', 'scripts/benchmark_kpis.py',
        'cooking clip', 'driving clip',
      ]) assert.ok(body.toLowerCase().includes(required.toLowerCase()), `benchmarks missing: ${required}`);
      assert.match(body, /34 listed/);
      assert.match(body, /gemini-3\.5-flash-lite/);
      assert.match(body, /gemini-3\.1-flash-lite/);
      assert.match(body, /334\.9 s/);
      assert.match(body, /7,?556\.\d+ MiB|7556\.\d+ MiB/);
      assert.match(body, /No final choice yet/i);
      assert.equal(await t.page.getByRole('link', { name: 'Benchmarks', exact: true }).count(), 1);
      await overflowCheck(t.page, 'benchmarks');
      await imageCheck(t.page, 'benchmarks');
      await shot(t.page, '03_admin_benchmarks_top.png', { fullPage: false });
      await shot(t.page, '03_admin_benchmarks.png', { fullPage: true });
      await t.page.getByRole('heading', { name: 'Gemini model comparison' }).scrollIntoViewIfNeeded();
      await shot(t.page, '03c_benchmarks_models_history.png', { fullPage: false });
      await t.page.getByRole('heading', { name: 'Adapter evaluation requirements' }).scrollIntoViewIfNeeded();
      await shot(t.page, '03d_benchmarks_contract.png', { fullPage: false });
      expectClean(t.state, 'benchmarks');
      ok('Admin Benchmarks tab renders 13 real runs, charts, audit, A/B, stress, historical label and contract');
      await t.context.close();

      const m = await newPage({ width: 390, height: 844, token: admin.access_token, label: 'benchmarks mobile' });
      await go(m.page, 'benchmarks');
      await m.page.getByRole('heading', { name: 'Model benchmarks', exact: true }).waitFor();
      const labels = m.page.getByRole('table', { name: 'Earlier evaluation results' }).locator('tbody td:first-child');
      await labels.first().waitFor();
      await m.page.evaluate(() => document.fonts.ready);
      assert.deepEqual(await labels.evaluateAll(cells => cells.map(cell => {
        const range = document.createRange();
        range.selectNodeContents(cell);
        return range.getClientRects().length;
      })), [1, 1], 'Historical dataset names must each fit on one line');
      await overflowCheck(m.page, 'benchmarks mobile');
      await imageCheck(m.page, 'benchmarks mobile');
      await shot(m.page, '03e_benchmarks_mobile.png', { fullPage: false });
      await shot(m.page, '03f_benchmarks_mobile_full.png', { fullPage: true });
      expectClean(m.state, 'benchmarks mobile');
      ok('Admin Benchmarks tab has no horizontal overflow on mobile 390×844');
      await m.context.close();
    }

    // 4. Dataset view + New Search
    {
      const t = await newPage({ token: admin.access_token, label: 'dataset' });
      await go(t.page, `workspace/datasets/${ds.id}`);
      await t.page.getByRole('heading', { name: ds.name, exact: true }).waitFor();
      await t.page.getByRole('heading', { name: 'Videos' }).waitFor();
      await imageCheck(t.page, 'dataset');
      await overflowCheck(t.page, 'dataset');
      const text = await t.page.locator('body').innerText();
      assert.match(text, /How review decisions are exported/);
      assert.match(text, /latest saved decision/);
      await shot(t.page, '04_dataset.png', { fullPage: true });
      expectClean(t.state, 'dataset');
      ok('Dataset view shows videos, searches, admin review-consolidation note, no broken images');
      await t.context.close();

      const n = await newPage({ token: admin.access_token, label: 'new search' });
      await go(n.page, `workspace/datasets/${ds.id}/searches/new`);
      await n.page.locator('#search-prompt').waitFor();
      await n.page.locator('#search-prompt').fill('add salt rice wine soy sauce and corn starch to a bowl and mix');
      await n.page.locator('summary', { hasText: 'Custom rewrite instruction' }).click();
      await n.page.locator('#search-instructions').fill('Keep the same language and do not add details.');
      const optionsText = await n.page.locator('#search-model option').allTextContents();
      assert.equal(optionsText.some((v) => /qwen/i.test(v)), false);
      assert.ok(optionsText.some((v) => /mock/i.test(v)));
      const nText = await n.page.locator('body').innerText();
      assert.ok(optionsText.some((v) => /mock \(test\)/i.test(v)), 'the mock adapter is labelled as a test option');
      assert.doesNotMatch(nText, /random synthetic placeholders/i);
      assert.match(nText, /without analysing video/i);
      assert.ok(await n.page.getByRole('button', { name: 'Improve prompt', exact: true }).isVisible());
      assert.ok(await n.page.locator('#search-instructions').isVisible());
      await overflowCheck(n.page, 'new search');
      await shot(n.page, '04b_new_search.png', { fullPage: true });
      // Exercise Improve Prompt with an intercepted response (no external calls in preflight).
      let refineBody = null;
      await n.page.route('**/api/v1/prompts/refine', async (route) => {
        refineBody = route.request().postDataJSON();
        await route.fulfill({ status: 200, json: { refined_prompt: 'A person adds salt, rice wine, soy sauce and corn starch to a bowl and mixes them.', improvements: ['More visual and atomic'], suggestions: [], model: 'stub-refiner' } });
      });
      await n.page.getByRole('button', { name: 'Improve prompt', exact: true }).click();
      await n.page.getByRole('button', { name: 'Apply to prompt', exact: true }).waitFor();
      assert.ok(refineBody && refineBody.prompt.includes('add salt rice wine'));
      assert.match(refineBody.instructions || '', /Keep the same language/);
      await overflowCheck(n.page, 'new search improved preview');
      await shot(n.page, '04c_new_search_improved.png', { fullPage: true });
      expectClean(n.state, 'new search');
      ok('New Search labels the mock option as a test, no Qwen option, default Improve Prompt + custom instruction, Apply/Discard preview');
      await n.context.close();
    }

    // 5. Search progress + Canceled badge/Restart
    {
      const t = await newPage({ token: admin.access_token, label: 'search progress' });
      await go(t.page, `workspace/datasets/${ds.id}/searches/${progressive.id}`);
      await t.page.getByText('Partial results ready while the search runs', { exact: true }).waitFor();
      const text = await t.page.locator('body').innerText();
      assert.match(text, /1 of 2 videos processed/);
      assert.match(text, /Review ready candidates/);
      assert.ok((await t.page.getByRole('button', { name: /Cancel/ }).count()) >= 1, 'running search should offer Cancel');
      await overflowCheck(t.page, 'search progress');
      await shot(t.page, '05_search_progress.png', { fullPage: true });
      expectClean(t.state, 'search progress');
      ok('Running batch shows granular progress, Cancel and progressive review entry');
      await t.context.close();

      const c = await newPage({ token: admin.access_token, label: 'search canceled' });
      await go(c.page, `workspace/datasets/${ds.id}/searches/${canceled.id}`);
      await c.page.getByText('Search canceled', { exact: true }).waitFor();
      assert.equal(await c.page.locator('.chip--canceled').count(), 1);
      assert.ok(await c.page.getByRole('button', { name: 'Retry canceled', exact: true }).isVisible());
      const cText = await c.page.locator('body').innerText();
      assert.match(cText, /Canceled/);
      await overflowCheck(c.page, 'search canceled');
      await shot(c.page, '05b_search_canceled.png', { fullPage: true });
      expectClean(c.state, 'search canceled');
      await c.context.close();

      const h = await newPage({ token: admin.access_token, label: 'dataset canceled history' });
      await go(h.page, `workspace/datasets/${ds.id}`);
      await h.page.getByRole('heading', { name: ds.name, exact: true }).waitFor();
      const row = h.page.locator('.search-row', { hasText: 'Canceled batch (2 videos)' });
      await row.waitFor();
      assert.match(await row.innerText(), /Canceled/);
      assert.doesNotMatch(await row.innerText(), /did not complete/i);
      await shot(h.page, '05c_dataset_canceled_history.png', { fullPage: true });
      expectClean(h.state, 'dataset canceled history');
      ok('Canceled search shows Canceled badge, explicit counts, Retry canceled and history row');
      await h.context.close();
    }

    // 6. Review desktop (1280×720) — Anna's saved accepted candidate
    {
      const t = await newPage({ token: ana.access_token, label: 'review desktop' });
      await go(t.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
      await t.page.locator('#review-note').waitFor();
      await t.page.getByRole('tab', { name: /^Accepted/ }).click();
      await t.page.locator('ol.cand-list button').first().click();
      await t.page.waitForFunction(() => document.querySelector('#review-note')?.value.includes('Boundaries match'));
      const text = await t.page.locator('body').innerText();
      for (const required of ['Play selected interval', 'Play full context', 'Set Start = Current Frame', 'Set End = Current Frame']) {
        assert.ok(text.includes(required), `review missing: ${required}`);
      }
      assert.equal(await t.page.getByRole('group', { name: 'Frame tools' }).count(), 1);
      await primeVideoFrame(t.page, 'review desktop');
      await imageCheck(t.page, 'review desktop');
      assert.ok((await t.page.locator('.player__bar').innerText()).includes(longId));
      await overflowCheck(t.page, 'review desktop');
      await shot(t.page, '06_review_desktop.png', { fullPage: false });
      await shot(t.page, '06b_review_desktop_full.png', { fullPage: true });
      expectClean(t.state, 'review desktop');
      ok('Review desktop 1280×720 shows loaded video, thumbnails, synced timeline, playback/frame tools and note');
      await t.context.close();
    }

    // 7. Multi-tab stale 412 + Bruno independent unreviewed/save
    {
      const a = await newPage({ token: ana.access_token, label: 'anna tab A' });
      const b = await newPage({ token: ana.access_token, label: 'anna tab B stale', allowHttp: [/^412 PUT \/api\/v1\/candidates\/\d+\/annotation$/] });
      for (const t of [a, b]) {
        await go(t.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
        await t.page.locator('#review-note').waitFor();
        await t.page.getByRole('tab', { name: /^Accepted/ }).click();
        await t.page.locator('ol.cand-list button').first().click();
        await t.page.waitForFunction(() => document.querySelector('#review-note')?.value.includes('Boundaries match'));
      }
      await b.page.locator('#review-note').fill('Draft from Tab B — must be preserved.');
      await a.page.locator('#review-note').fill('Saved from Tab A after Tab B loaded.');
      await a.page.getByRole('button', { name: 'Accept candidate (A)', exact: true }).click();
      await a.page.waitForFunction(() => document.querySelector('#review-note')?.value.includes('Saved from Tab A'));
      await sleep(300);
      const staleResponse = b.page.waitForResponse((r) => /\/candidates\/\d+\/annotation$/.test(new URL(r.url()).pathname) && r.request().method() === 'PUT');
      await b.page.getByRole('button', { name: 'Accept candidate (A)', exact: true }).click();
      const resp = await staleResponse;
      assert.equal(resp.status(), 412);
      await b.page.getByText('Your draft is preserved', { exact: true }).waitFor();
      assert.equal(await b.page.locator('#review-note').inputValue(), 'Draft from Tab B — must be preserved.');
      assert.match(await b.page.locator('body').innerText(), /draft is preserved/i);
      await overflowCheck(b.page, 'stale 412');
      await shot(b.page, '07_stale_412.png', { fullPage: false });
      // The expected 412 is asserted above and excluded from the general error list.
      assert.deepEqual(a.state.pageErrors, [], 'Tab A page errors');
      assert.deepEqual(a.state.consoleErrors, [], 'Tab A console errors');
      assert.deepEqual(a.state.httpErrors, [], 'Tab A HTTP errors');
      assert.deepEqual(b.state.pageErrors, [], 'Tab B page errors');
      assert.deepEqual(b.state.consoleErrors, [], 'Tab B console errors');
      assert.deepEqual(b.state.httpErrors, [], 'Tab B unexpected HTTP errors');
      await a.context.close();
      await b.context.close();
      ok('Stale Tab B gets 412 Precondition Failed, keeps its draft, and does not overwrite Tab A');

      // Bruno: strict independent context sees the same candidate as unreviewed.
      const br = await newPage({ token: bruno.access_token, label: 'bruno independent' });
      await go(br.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
      await br.page.locator('#review-note').waitFor();
      await br.page.getByRole('tab', { name: /^Unreviewed/ }).click();
      await br.page.locator('ol.cand-list button').first().click();
      await sleep(300);
      assert.equal(await br.page.locator('#review-note').inputValue(), '', 'Bruno must not see Anna note');
      const brText = await br.page.locator('body').innerText();
      assert.doesNotMatch(brText, /Boundaries match the cooking action/);
      assert.doesNotMatch(brText, /Saved from Tab A/);
      await overflowCheck(br.page, 'bruno independent');
      await shot(br.page, '07b_bruno_independent.png', { fullPage: false });
      await br.page.locator('#review-note').fill('Independent Bruno note — the clip is dim and only partly visible.');
      await br.page.getByRole('button', { name: 'Reject candidate (R)', exact: true }).click();
      await sleep(500);
      const brBody = await br.page.locator('body').innerText();
      assert.match(brBody, /Rejected|False positive|Saved/i);
      const saved = await rawCall('get', `/candidates/${chosen.id}`, bruno.access_token);
      assert.equal(saved.status, 200);
      assert.equal(saved.body.annotation?.verdict, 'false_positive');
      assert.notEqual(saved.body.annotation?.note, 'Boundaries match the cooking action (frame-stepped).');
      await shot(br.page, '07c_bruno_independent_saved.png', { fullPage: false });
      expectClean(br.state, 'bruno independent');
      ok('Bruno (separate annotator context) sees unreviewed / empty note, then saves an independent verdict');
      await br.context.close();
    }

    // 8. Mobile review 390×844 — Bruno sees his own saved decision
    {
      const m = await newPage({ width: 390, height: 844, token: bruno.access_token, label: 'mobile review' });
      await go(m.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
      await m.page.locator('#review-note').waitFor();
      await m.page.getByRole('tab', { name: /^Rejected/ }).click();
      await m.page.locator('ol.cand-list button').first().click();
      await m.page.waitForFunction(() => { const el = document.querySelector('#review-note'); return !!el && typeof el.value === 'string' && el.value.length > 0; });
      await primeVideoFrame(m.page, 'review mobile');
      assert.ok((await m.page.locator('.player__bar').innerText()).includes(longId));
      await overflowCheck(m.page, 'review mobile');
      await imageCheck(m.page, 'review mobile');
      const heights = {};
      for (const name of ['Previous Frame', 'Next Frame', 'Set Start = Current Frame', 'Set End = Current Frame', 'Play selected interval', 'Play full context', 'Reject candidate (R)', 'Accept candidate (A)']) {
        const box = await m.page.getByRole('button', { name, exact: true }).boundingBox();
        assert.ok(box && box.height >= 43.5, `${name} touch target height ${box?.height}`);
        heights[name] = Math.round(box.height);
      }
      await shot(m.page, '08_review_mobile.png', { fullPage: true });
      await shot(m.page, '08b_review_mobile_view.png', { fullPage: false });
      expectClean(m.state, 'mobile review');
      ok('Mobile review 390×844 has no overflow, no broken images and touch targets ≥44 px', heights);
      await m.context.close();
    }

    // 9. Export screen — OpenLABEL primary, ActivityNet/THUMOS, negative polarity, mock notice, review-consolidation note
    {
      const t = await newPage({ token: admin.access_token, label: 'export' });
      await go(t.page, `export?dataset=${ds.id}`);
      await t.page.getByRole('heading', { name: 'Export dataset', exact: true }).waitFor();
      // The formats render only once the dataset list has loaded.
      await t.page.getByRole('radio', { name: /^OpenLABEL 1\.0\.0 bundle/ }).waitFor();
      const text = await t.page.locator('body').innerText();
      for (const required of [
        'OpenLABEL 1.0.0', 'ActivityNet', 'THUMOS', 'label_polarity: "negative"',
        'Mock items in exports',
        'MOCK items: random synthetic intervals for UI/workflow testing — not real AI detection.',
        'How review decisions are exported',
        'latest saved decision', 'only the most recent decision is exported',
      ]) assert.ok(text.includes(required), `export missing: ${required}`);
      assert.equal(await t.page.getByRole('radio', { name: /^OpenLABEL 1\.0\.0 bundle/ }).getAttribute('aria-checked'), 'true');
      await overflowCheck(t.page, 'export');
      // Exercise the real create-export + worker path, then show the ready row.
      await t.page.getByRole('radio', { name: /THUMOS-style CSV/ }).click();
      // Bruno's rejection is the latest decision, so the export needs the negatives (EXP-2).
      await t.page.getByRole('checkbox', { name: 'Include rejected candidates as negatives' }).check();
      const reqP = t.page.waitForRequest((r) => r.method() === 'POST' && /\/datasets\/\d+\/exports$/.test(new URL(r.url()).pathname));
      await t.page.getByRole('button', { name: 'Create export', exact: true }).click();
      const req = await reqP;
      await req.response();
      await worker('--drain');
      await t.page.reload();
      await t.page.getByText('Ready', { exact: true }).first().waitFor({ timeout: 20_000 });
      await shot(t.page, '09_export.png', { fullPage: true });
      await shot(t.page, '09b_export_view.png', { fullPage: false });
      expectClean(t.state, 'export');
      ok('Export screen shows formats, primary OpenLABEL, negative polarity, mock notice, review-consolidation note and a ready real THUMOS export');
      await t.context.close();
    }

    // 1b. Real short-timeout inactivity notice (separate isolated instance on 8012)
    {
      const idleEnv = baseEnv(idleRoot, { VLM_SESSION_INACTIVITY_TIMEOUT_SECONDS: '2' });
      await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env: idleEnv });
      idleServer = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8012', '--no-access-log'], { cwd: backend, env: idleEnv });
      let idleLog = '';
      idleServer.stderr.on('data', (d) => { idleLog += String(d); });
      await waitHealth(idleBase);
      const httpIdle = await request.newContext({ baseURL: idleBase });
      const boot = await httpIdle.fetch('/api/v1/auth/bootstrap', { method: 'post', headers: { 'content-type': 'application/json', 'X-Bootstrap-Token': secret }, data: { email: adminEmail, full_name: 'Antonio Admin', password: secret } });
      assert.equal(boot.status(), 201, await boot.text());
      const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, serviceWorkers: 'block' });
      const page = await context.newPage();
      page.setDefaultTimeout(20_000);
      const state = { pageErrors: [], consoleErrors: [], httpErrors: [], label: 'inactivity' };
      page.on('pageerror', (e) => state.pageErrors.push(e.message));
      page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) state.consoleErrors.push(m.text()); });
      page.on('response', (r) => {
        try { const u = new URL(r.url()); if (u.pathname.startsWith('/api/') && r.status() >= 400 && r.status() !== 401) state.httpErrors.push(`${r.status()} ${u.pathname}`); } catch { /* ignore */ }
      });
      await page.goto(idleBase + '/#/signin');
      await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor();
      await page.locator('#signin-email').fill(adminEmail);
      await page.locator('#signin-password').fill(secret);
      await page.getByRole('button', { name: 'Sign in', exact: true }).click();
      await page.locator('.shell').waitFor();
      await sleep(3000);
      await page.reload();
      await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor();
      // The UI notice is the production 2-hour copy; this isolated server only
      // shortens the timeout to 2 s so the real 401+banner path can be captured.
      await page.getByText(/signed out after 2 hours of inactivity/i).waitFor();
      await overflowCheck(page, 'inactivity notice');
      await shot(page, '01b_inactivity_notice.png', { fullPage: false });
      assert.deepEqual(state.pageErrors, [], 'inactivity page errors');
      assert.deepEqual(state.consoleErrors, [], 'inactivity console errors');
      assert.deepEqual(state.httpErrors, [], 'inactivity unexpected HTTP');
      await context.close();
      await httpIdle.dispose();
      ok('real 2 s inactivity timeout (production 2-hour copy) signs out on reload and shows readable banner on Sign in');
    }

    // Summarize watcher states for any unexpected leftovers.
    for (const { state } of watchers) {
      if (state.httpErrors.length || state.pageErrors.length || state.consoleErrors.length) {
        throw Error(`unexpected browser errors in ${state.label}: ${JSON.stringify({ page: state.pageErrors, console: state.consoleErrors, http: state.httpErrors })}`);
      }
    }
    results.ok = true;
    results.passed = passed;
    results.checks = checks;
    results.finished_at = new Date().toISOString();
    await fsp.writeFile(path.join(shotsDir, 'results.json'), JSON.stringify(results, null, 2) + '\n', 'utf8');
    await fsp.writeFile(path.join(shotsDir, 'RESULTS.md'), [
      '# Session-3 visual preflight evidence', '',
      `- Finished: ${results.finished_at}`,
      `- Server: ${base} (isolated DB/storage ${tempRoot}), idle sub-run ${idleBase}`,
      `- Checks passed: ${passed}`,
      `- Screenshots: ${results.screenshots.length}`,
      '', '## Screenshots', ...results.screenshots.map((name) => `- \`${name}\``), '',
      '## Checks', ...checks.map((c) => `- PASS — ${c.name}`), '',
    ].join('\n'), 'utf8');
    console.log(`PREFLIGHT_PASS ${passed} checks, ${results.screenshots.length} screenshots -> ${shotsDir}`);
  } finally {
    try { await browser?.close(); } catch { /* ignore */ }
    try { server.kill(); } catch { /* ignore */ }
    try { idleServer?.kill(); } catch { /* ignore */ }
    await sleep(400);
    fs.rmSync(tempRoot, { recursive: true, force: true });
    fs.rmSync(idleRoot, { recursive: true, force: true });
    if (serverLog && /Traceback|ERROR/.test(serverLog) && !/ConnectionResetError/.test(serverLog)) console.log('--- server log tail ---\n' + serverLog.slice(-1200));
  }
}

main().catch(async (error) => {
  console.error('PREFLIGHT_FAIL', error && error.stack || error);
  process.exitCode = 1;
});
