/** Session 2 zero-trust browser audit: desktop 1440x900 + mobile 390x844.
 * Exercises Phase 1-4 surfaces against a disposable authenticated server:
 * mock/Qwen notices, Improve prompt (stubbed Gemini response), canceled search badge,
 * progressive review while active, independent annotations, mobile touch targets,
 * ActivityNet/THUMOS format selector, inactivity notice and password reset UI.
 * No external network, no real model, no API calls to Gemini.
 */
const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { promisify } = require('node:util');
const { request } = require('playwright');
const launchBrowser = require('./browser.cjs');
const run = promisify(execFile);
const src = path.resolve(__dirname, '../..');
const python = process.env.VLM_PYTHON || path.join(src, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const secret = 'Synthetic-S2-' + randomUUID();
const adminEmail = 's2-admin@example.test';
const anaEmail = 's2-ana@example.test';
const beaEmail = 's2-bea@example.test';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const auth = t => ({ authorization: 'Bearer ' + t });

async function main() {
  const scratch = await fs.mkdtemp(path.join(os.tmpdir(), 'vlm-session2-'));
  const db = path.join(scratch, 'audit.db');
  const backend = path.join(src, 'backend');
  const env = { ...process.env, TMPDIR: scratch, VLM_DATABASE_URL: 'sqlite:///' + db, VLM_DATA_DIR: path.join(scratch, 'data'),
    VLM_AUTH_REQUIRED: 'true', VLM_API_TOKEN: '', VLM_AUTO_CREATE_SCHEMA: 'false', VLM_VLM_ADAPTER: 'mock',
    VLM_RATE_LIMIT_ENABLED: 'false',
    VLM_BOOTSTRAP_TOKEN: secret, PYTHONDONTWRITEBYTECODE: '1' };
  await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env });
  const child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '0', '--no-access-log'], { cwd: backend, env });
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += String(chunk); });
  let browser;
  try {
    for (let tries = 0; tries < 250 && !stderr.includes('Uvicorn running') && child.exitCode === null; tries++) await sleep(60);
    const base = stderr.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
    if (!base) throw Error('server failed: ' + stderr);
    const http = await request.newContext({ baseURL: base });
    const worker = mode => run(python, ['-m', 'app.worker', mode], { cwd: backend, env, timeout: 240_000 });
    const call = async (method, api, token, data, expected, extra = {}) => {
      const headers = { ...(token ? auth(token) : {}), ...(data !== undefined ? { 'content-type': 'application/json' } : {}), ...extra };
      const res = await http.fetch('/api/v1' + api, { method, headers, ...(data !== undefined ? { data } : {}) });
      assert.equal(res.status(), expected, `${method} ${api} -> ${res.status()} ${await res.text()}`);
      return res;
    };
    const json = async (...a) => (await call(...a)).json();
    // Accounts
    await call('post', '/auth/bootstrap', null, { email: adminEmail, full_name: 'Audit Admin', password: secret }, 201, { 'X-Bootstrap-Token': secret });
    const login = async (email, password = secret) => (await json('post', '/auth/login', null, { email, password }, 200));
    const admin = await login(adminEmail);
    const invite = async (email, name) => {
      const inv = await json('post', '/auth/invitations', admin.access_token, { email, role: 'annotator' }, 201);
      return json('post', '/auth/accept-invitation', null, { token: inv.token, full_name: name, password: secret }, 201);
    };
    const ana = await invite(anaEmail, 'Ana Auditor');
    const bea = await invite(beaEmail, 'Bea Auditor');
    const ds = await json('post', '/datasets', admin.access_token, { name: 'Session 2 audit DS', description: 'browser audit' }, 201);
    for (const email of [anaEmail, beaEmail]) await call('post', `/datasets/${ds.id}/members`, admin.access_token, { email }, 201);
    // Real 40 s clip JPEG/MP4 upload through the real API (mock detector only).
    const demo = await fs.readFile(path.join(src, 'eval_datasets', 'demo_short', 'video.mp4'));
    const upload = async name => {
      const res = await http.post(`/api/v1/datasets/${ds.id}/videos`, {
        headers: auth(admin.access_token),
        multipart: { file: { name, mimeType: 'video/mp4', buffer: demo } },
      });
      assert.equal(res.status(), 201, await res.text());
      return res.json();
    };
    const v1 = await upload('audit_a.mp4');
    const v2 = await upload('audit_b.mp4');
    const prompt = 'add salt rice wine soy sauce and corn starch to a bowl and mix';
    const makeSearch = async (title, videoIds) => json('post', `/datasets/${ds.id}/searches`, admin.access_token,
      { prompt, title, adapter_name: 'mock', ...(videoIds ? { video_ids: videoIds } : {}) }, 202);
    const mainSearch = await makeSearch('Audit main');
    await worker('--drain');
    const mainCandidates = await json('get', `/searches/${mainSearch.id}/candidates`, admin.access_token, undefined, 200);
    assert.ok(mainCandidates.length >= 2, 'mock search needs candidates');
    const cand = mainCandidates[0];
    // Independent verdicts (Ana accepts, Bea rejects) on the same candidate.
    const anaSave = await json('put', `/candidates/${cand.id}/annotation`, ana.access_token,
      { verdict: 'true_positive', note: 'Ana private verdict' }, 200, { 'If-None-Match': '*' });
    const beaSave = await json('put', `/candidates/${cand.id}/annotation`, bea.access_token,
      { verdict: 'false_positive', note: 'Bea private verdict' }, 200, { 'If-None-Match': '*' });
    assert.notEqual(anaSave.annotation.reviewer_user_id, beaSave.annotation.reviewer_user_id);
    // Canceled search for badge/history/retry checks.
    const canceled = await makeSearch('Audit canceled');
    await call('post', `/datasets/${ds.id}/searches/${canceled.id}/cancel`, admin.access_token, undefined, 200);
    const canceledDetail = await json('get', `/searches/${canceled.id}`, admin.access_token, undefined, 200);
    assert.equal(canceledDetail.status, 'failed');
    assert.equal(canceledDetail.canceled_videos, 2);
    // Adapter audit
    const adapters = (await json('get', '/adapters', admin.access_token, undefined, 200)).adapters;
    assert.equal(adapters.some(a => /qwen/i.test(a.name)), false);
    assert.deepEqual(adapters.map(a => a.name).sort(), ['gemini', 'mock', 'videojev']);

    browser = await launchBrowser();
    const results = [];
    let lastProgressive = null;
    const ok = (name, detail) => { results.push({ name, status: 'PASS', detail }); console.log('PASS', name); };
    const ctxFor = async (viewport, token) => {
      const context = await browser.newContext({ viewport, acceptDownloads: true, serviceWorkers: 'block' });
      const errors = [];
      context.on('page', p => {
        p.setDefaultTimeout(15_000);
        p.on('pageerror', e => errors.push(e.message));
        // Resource failures (blocked external fonts/favicon) are not application exceptions;
        // functional assertions below cover any failed API response.
        p.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
      });
      if (token) await context.addInitScript(t => {
        try { if (/^https?:$/.test(location.protocol)) localStorage.setItem('vlm-annotate.api-token', t); } catch {}
      }, token);
      const page = await context.newPage();
      await page.route(url => new URL(url).origin !== base, r => r.abort());
      return { context, page, errors };
    };
    const open = async (page, hash) => { await page.goto(base + '/#/' + hash); await page.waitForLoadState('domcontentloaded'); };
    const overflow = async (page, label) => {
      const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, bw: document.body.scrollWidth }));
      assert.ok(m.sw <= m.cw + 1 && m.bw <= m.cw + 1, `${label} horizontal overflow ${JSON.stringify(m)}`);
    };
    const tab = (page, name) => page.getByRole('tab', { name: new RegExp('^' + name) });

    for (const viewport of [{ label: 'desktop', width: 1440, height: 900 }, { label: 'mobile', width: 390, height: 844 }]) {
      const mobile = viewport.label === 'mobile';
      // --- NewSearch: labelled mock option, no Qwen option, Improve prompt with custom instruction ---
      {
        const { context, page, errors } = await ctxFor({ width: viewport.width, height: viewport.height }, admin.access_token);
        await open(page, `workspace/datasets/${ds.id}/searches/new`);
        await page.locator('#search-prompt').waitFor();
        await overflow(page, `${viewport.label} new search`);
        const options = await page.locator('#search-model option').allTextContents();
        assert.equal(options.some(t => /qwen/i.test(t)), false);
        assert.ok(options.some(t => /mock/i.test(t)), JSON.stringify(options));
        assert.ok(options.some((v) => /mock \(test\)/i.test(v)), 'the mock adapter is labelled as a test option');
        assert.doesNotMatch(await page.locator('body').innerText(), /random synthetic placeholders/i);
        assert.match(await page.locator('body').innerText(), /without analysing video/i);
        let refineBody = null;
        await page.route('**/api/v1/prompts/refine', async route => {
          refineBody = route.request().postDataJSON();
          await route.fulfill({ status: 200, json: { refined_prompt: 'A person adds salt, rice wine, soy sauce and corn starch to a bowl and mixes them.', improvements: ['More visual and atomic'], suggestions: [], model: 'stub-refiner' } });
        });
        await page.locator('#search-prompt').fill('add salt rice wine soy sauce and corn starch to a bowl and mix');
        await page.locator('summary', { hasText: 'Custom rewrite instruction' }).click();
        await page.locator('#search-instructions').fill('Keep the same language and do not add details.');
        await page.getByRole('button', { name: 'Improve prompt', exact: true }).click();
        await page.getByLabel('Improved prompt').waitFor();
        assert.equal(refineBody.prompt, 'add salt rice wine soy sauce and corn starch to a bowl and mix');
        assert.equal(refineBody.instructions, 'Keep the same language and do not add details.');
        assert.equal(await page.getByLabel('Improved prompt').inputValue(), 'A person adds salt, rice wine, soy sauce and corn starch to a bowl and mixes them.');
        await page.getByRole('button', { name: 'Apply to prompt', exact: true }).click();
        assert.equal(await page.locator('#search-prompt').inputValue(), 'A person adds salt, rice wine, soy sauce and corn starch to a bowl and mixes them.');
        assert.deepEqual(errors, []);
        ok(`${viewport.label}: NewSearch labels the mock option as a test, no Qwen option, Improve prompt + optional instruction`);
        await context.close();
      }
      // --- Canceled search: Dataset history and Search page show Canceled + Retry canceled ---
      {
        const { context, page, errors } = await ctxFor({ width: viewport.width, height: viewport.height }, admin.access_token);
        await open(page, `workspace/datasets/${ds.id}`);
        await page.getByRole('heading', { name: ds.name, exact: true }).waitFor();
        const row = page.locator('.search-row', { hasText: 'Audit canceled' });
        await row.waitFor();
        assert.match(await row.innerText(), /Canceled/);
        assert.match(await row.innerText(), /2 canceled/);
        assert.doesNotMatch(await row.innerText(), /did not complete/);
        await overflow(page, `${viewport.label} dataset history`);
        await open(page, `workspace/datasets/${ds.id}/searches/${canceled.id}`);
        await page.getByText('Search canceled', { exact: true }).waitFor();
        assert.equal(await page.locator('.chip--canceled').count(), 1);
        assert.equal(await page.getByText('The search failed', { exact: true }).count(), 0);
        await page.getByRole('button', { name: 'Retry canceled', exact: true }).waitFor();
        await overflow(page, `${viewport.label} canceled search`);
        assert.deepEqual(errors, []);
        ok(`${viewport.label}: canceled search clearly shows Canceled in history and search, remains restartable`);
        await context.close();
      }
      // --- Progressive review while batch active ---
      {
        const progressive = await makeSearch('Audit progressive ' + viewport.label);
        await worker('--once');
        const progDetail = await json('get', `/searches/${progressive.id}`, admin.access_token, undefined, 200);
        assert.equal(progDetail.status, 'running');
        assert.equal(progDetail.done_videos, 1);
        const progReady = await json('get', `/searches/${progressive.id}/candidates`, admin.access_token, undefined, 200);
        assert.ok(progReady.length > 0, 'completed video candidates are already visible');
        lastProgressive = progressive;
        const { context, page, errors } = await ctxFor({ width: viewport.width, height: viewport.height }, admin.access_token);
        await open(page, `workspace/datasets/${ds.id}/searches/${progressive.id}`);
        await page.getByText('Partial results ready while the search runs', { exact: true }).waitFor();
        await page.getByText('Review ready candidates', { exact: true }).waitFor();
        assert.match(await page.locator('body').innerText(), /1 of 2 videos processed/);
        await overflow(page, `${viewport.label} progressive search`);
        await page.getByRole('link', { name: 'Review ready candidates', exact: true }).click();
        await page.getByText('More candidates are still processing', { exact: true }).waitFor();
        await page.locator('#review-note').waitFor();
        await overflow(page, `${viewport.label} progressive review`);
        assert.deepEqual(errors, []);
        ok(`${viewport.label}: progressive candidates are reviewable while the batch is still running`);
        await context.close();
      }
      // --- Independent annotations + Review controls (desktop and mobile touch targets) ---
      {
        const anaCtx = await ctxFor({ width: viewport.width, height: viewport.height }, ana.access_token);
        await open(anaCtx.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
        await anaCtx.page.locator('#review-note').waitFor();
        await tab(anaCtx.page, 'Accepted').click();
        await anaCtx.page.locator('ol.cand-list button').first().click();
        await anaCtx.page.waitForFunction(() => document.querySelector('#review-note')?.value === 'Ana private verdict');
        const anaText = await anaCtx.page.locator('body').innerText();
        assert.doesNotMatch(anaText, /Bea private verdict/);
        assert.doesNotMatch(anaText, /read-only for your account/);
        await overflow(anaCtx.page, `${viewport.label} review Ana`);
        if (mobile) {
          const controls = ['Previous Frame', 'Next Frame', 'Set Start = Current Frame', 'Set End = Current Frame', 'Play selected interval', 'Play full context'];
          const heights = {};
          for (const name of controls) {
            const box = await anaCtx.page.getByRole('button', { name, exact: true }).boundingBox();
            assert.ok(box && box.height >= 43.5, `${name} touch target ${box?.height}`);
            heights[name] = Math.round(box.height);
          }
          for (const name of ['Accept candidate (A)', 'Reject candidate (R)']) {
            const box = await anaCtx.page.getByRole('button', { name, exact: true }).boundingBox();
            assert.ok(box && box.height >= 43.5, `${name} touch target ${box?.height}`);
            heights[name] = Math.round(box.height);
          }
          // Real frame stepping + Set Start = Current Frame on the 40 s real clip.
          const before = await anaCtx.page.locator('#bound-start').inputValue();
          await anaCtx.page.getByRole('button', { name: 'Next Frame', exact: true }).click();
          await anaCtx.page.getByRole('button', { name: 'Set Start = Current Frame', exact: true }).click();
          const after = await anaCtx.page.locator('#bound-start').inputValue();
          assert.notEqual(after, before, 'Next Frame + Set Start changes the start bound');
          assert.equal(await anaCtx.page.getByRole('group', { name: 'Bounds unit' }).getByRole('button', { name: 'Frames', exact: true }).count(), 1);
          await anaCtx.page.getByRole('group', { name: 'Bounds unit' }).getByRole('button', { name: 'Seconds', exact: true }).click();
          await anaCtx.page.waitForFunction(() => document.querySelector('#unit-seconds')?.getAttribute('aria-pressed') === 'true');
          await anaCtx.page.getByRole('group', { name: 'Bounds unit' }).getByRole('button', { name: 'Frames', exact: true }).click();
          await anaCtx.page.waitForFunction(() => document.querySelector('#unit-frames')?.getAttribute('aria-pressed') === 'true');
          ok('mobile review: frame stepping/Set Start, Frames|Seconds toggle, all touch targets >=44px, no overflow', heights);
        } else {
          for (const name of ['Previous Frame', 'Next Frame', 'Set Start = Current Frame', 'Set End = Current Frame', 'Play selected interval', 'Play full context']) {
            assert.ok(await anaCtx.page.getByRole('button', { name, exact: true }).isVisible(), name);
          }
          ok('desktop review: Frames controls and Play selected interval/full context visible');
        }
        assert.deepEqual(anaCtx.errors, []);
        await anaCtx.context.close();

        const beaCtx = await ctxFor({ width: viewport.width, height: viewport.height }, bea.access_token);
        await open(beaCtx.page, `workspace/datasets/${ds.id}/searches/${mainSearch.id}/review`);
        await beaCtx.page.locator('#review-note').waitFor();
        await tab(beaCtx.page, 'Rejected').click();
        await beaCtx.page.locator('ol.cand-list button').first().click();
        await beaCtx.page.waitForFunction(() => document.querySelector('#review-note')?.value === 'Bea private verdict');
        assert.doesNotMatch(await beaCtx.page.locator('body').innerText(), /Ana private verdict/);
        assert.deepEqual(beaCtx.errors, []);
        await beaCtx.context.close();
        ok(`${viewport.label}: Ana and Bea only see their own independent verdicts and notes in review UI`);
      }
      // --- Export format selector + mock notice (create real THUMOS export) ---
      {
        const { context, page, errors } = await ctxFor({ width: viewport.width, height: viewport.height }, admin.access_token);
        await open(page, 'export');
        await page.getByText('Export format', { exact: true }).waitFor();
        await overflow(page, `${viewport.label} export page`);
        assert.match(await page.locator('body').innerText(), /Mock items in exports/i);
        assert.match(await page.locator('body').innerText(), /MOCK items: random synthetic intervals for UI\/workflow testing/);
        await page.getByRole('radio', { name: /THUMOS-style CSV/ }).click();
        const rejected = page.getByRole('checkbox', { name: 'Include rejected candidates as negatives' });
        assert.equal(await rejected.isChecked(), false, 'EXP-2: accepted only by default');
        await rejected.check();
        const reqP = page.waitForRequest(r => r.method() === 'POST' && /\/datasets\/\d+\/exports$/.test(new URL(r.url()).pathname));
        await page.getByRole('button', { name: 'Create export', exact: true }).click();
        const req = await reqP;
        assert.deepEqual(req.postDataJSON(), { include_unreviewed: false, include_rejected: true, format: 'thumos' });
        const res = await req.response(); assert.equal(res.status(), 202);
        await worker('--drain');
        await page.reload();
        await page.getByText(/THUMOS CSV/).first().waitFor({ timeout: 20_000 });
        await page.getByText('Ready', { exact: true }).first().waitFor({ timeout: 20_000 });
        await page.getByText('· with rejected as negatives').first().waitFor();
        await overflow(page, `${viewport.label} export list`);
        assert.deepEqual(errors, []);
        ok(`${viewport.label}: Export format selector sends thumos with rejected negatives, export list shows THUMOS CSV + mock notice`);
        await context.close();
      }
    }
    // --- Inactivity notice (real UI + 401 code path) and password reset UI ---
    {
      const { context, page, errors } = await ctxFor({ width: 1440, height: 900 }, ana.access_token);
      let tripped = false;
      await page.route(/\/api\/v1\/datasets(\?.*)?$/, async route => {
        if (!tripped) { tripped = true; await route.fulfill({ status: 401, json: { code: 'SESSION_INACTIVITY_EXPIRED', message: 'You were signed out after 2 hours of inactivity.' } }); }
        else await route.continue();
      });
      await open(page, '');
      await page.getByRole('heading', { name: 'Sign in', exact: true }).waitFor();
      await page.getByText(/signed out after 2 hours of inactivity/i).waitFor();
      assert.equal(await page.locator('#reset-password').count(), 0);
      assert.deepEqual(errors, []);
      await context.close();
      ok('inactivity 401 code shows readable sign-out notice on Sign in');
    }
    {
      const link = await json('post', '/auth/password-reset/links', admin.access_token, { user_id: bea.user.id }, 201);
      assert.ok(link.token.length >= 32);
      const { context, page, errors } = await ctxFor({ width: 390, height: 844 }, null);
      await open(page, `reset-password/${link.token}`);
      await page.getByRole('heading', { name: 'Choose a new password', exact: true }).waitFor();
      await overflow(page, 'mobile reset password');
      await page.locator('#reset-password').fill('short');
      await page.locator('#reset-confirm').fill('short');
      await page.getByRole('button', { name: 'Set new password', exact: true }).click();
      await page.getByText(/at least 8 characters/i).waitFor();
      await page.locator('#reset-password').fill('audit-password-2');
      await page.locator('#reset-confirm').fill('audit-password-2');
      await page.getByRole('button', { name: 'Set new password', exact: true }).click();
      await page.getByRole('heading', { name: 'Password updated', exact: true }).waitFor();
      const oldMe = await call('get', '/auth/me', bea.access_token, undefined, 401);
      const newLogin = await login(beaEmail, 'audit-password-2');
      assert.ok(newLogin.access_token);
      const oldLogin = await call('post', '/auth/login', null, { email: beaEmail, password: secret }, 401);
      assert.equal((await oldMe.json()).code, 'INVALID_SESSION');
      assert.equal((await oldLogin.json()).code, 'INVALID_CREDENTIALS');
      await page.reload();
      await page.locator('#reset-password').fill('another-password-3');
      await page.locator('#reset-confirm').fill('another-password-3');
      await page.getByRole('button', { name: 'Set new password', exact: true }).click();
      await page.getByRole('heading', { name: 'This reset link is not valid', exact: true }).waitFor();
      assert.deepEqual(errors, []);
      await context.close();
      ok('admin reset link UI (mobile 390x844): validation, update, revokes prior sessions, single-use');
    }
    // Complete progressive job and verify polling/reload reflects done (no leak).
    await worker('--drain');
    {
      const { context, page, errors } = await ctxFor({ width: 390, height: 844 }, admin.access_token);
      await open(page, `workspace/datasets/${ds.id}/searches/${lastProgressive.id}`);
      await page.reload();
      await page.getByText('audit_a.mp4', { exact: true }).waitFor({ timeout: 20_000 });
      await page.getByText('audit_b.mp4', { exact: true }).waitFor({ timeout: 20_000 });
      const finalText = await page.locator('body').innerText();
      assert.ok((finalText.match(/\bDone\b/g) || []).length >= 2, finalText);
      assert.doesNotMatch(finalText, /Partial results ready while the search runs/);
      assert.deepEqual(errors, []);
      await context.close();
      ok('progressive search completes and mobile page reflects 2/2 processed');
    }
    const summary = { base, searches: { main: mainSearch.id, canceled: canceled.id, progressive: lastProgressive.id }, results };
    await fs.writeFile(path.join(scratch, 'qa-summary.json'), JSON.stringify(summary, null, 2));
    console.log('SESSION2_QA', JSON.stringify({ checks: results.length, passed: results.filter(r => r.status === 'PASS').length, searches: summary.searches }));
    await http.dispose();
  } finally {
    if (browser) await browser.close();
    if (child.exitCode === null && child.signalCode === null) { const exited = new Promise(resolve => child.once('exit', resolve)); child.kill('SIGTERM'); await exited; }
    await fs.rm(scratch, { recursive: true, force: true, maxRetries: 10, retryDelay: 150 }).catch(() => {});
  }
}
main().catch(error => { console.error('SESSION2 QA FAILED:', error.stack || error); process.exitCode = 1; });
