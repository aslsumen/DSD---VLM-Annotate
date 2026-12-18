const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { randomUUID, createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { promisify } = require('node:util');
const { request } = require('playwright');
const launchBrowser = require('./browser.cjs');
let browser, scratch, ffmpeg;

const run = promisify(execFile);

const src = path.resolve(__dirname, '../..');

const python = process.env.VLM_PYTHON || path.join(src, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const secret = 'Synthetic-QA-' + randomUUID();
const emailA = 'phase3b-admin@example.test';
const emailB = 'phase3b-annotator@example.test';
const key = 'vlm-annotate.api-token';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const defer = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const auth = t => ({ authorization: 'Bearer ' + t });
const head = (p, n) => p.getByRole('heading', { name: n, exact: true });
const signIn = p => head(p, 'Sign in');
const signOut = p => p.getByRole('button', { name: 'Sign out', exact: true });
async function dbEdit(server, sql, ...params) {
  await run(python, ['-c', 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); r=c.execute(sys.argv[2],sys.argv[3:]); assert r.rowcount==1; c.commit()', server.db, sql, ...params]);
}
async function start(label) {
  const runtime = await fs.mkdtemp(path.join(scratch, label + '-'));
  const db = path.join(runtime, 'browser.db');
  const backend = path.join(src, 'backend');
  const env = { ...process.env, TMPDIR: runtime, VLM_DATABASE_URL: 'sqlite:///' + db, VLM_DATA_DIR: path.join(runtime, 'data'),
    VLM_AUTH_REQUIRED: 'true', VLM_API_TOKEN: '', VLM_AUTO_CREATE_SCHEMA: 'false',
    VLM_VLM_ADAPTER: 'mock', VLM_BOOTSTRAP_TOKEN: secret, PYTHONDONTWRITEBYTECODE: '1' };
  await run(python, ['-m', 'alembic', 'upgrade', 'head'], { cwd: backend, env });
  let child;
  async function boot(port) {
    child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(port), '--no-access-log'], { cwd: backend, env });
    let stderr = '';
    child.stderr.on('data', chunk => { stderr += String(chunk); });
    for (let tries = 0; tries < 200 && !stderr.includes('Uvicorn running') && child.exitCode === null; tries++) await sleep(60);
    const address = stderr.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
    if (!address) {
      await stop();
      throw Error('Test server failed to start: ' + stderr);
    }
    return address;
  }
  async function stop() {
    if (child.exitCode !== null || child.signalCode !== null) return;
    const exited = new Promise(resolve => child.once('exit',resolve));
    child.kill('SIGTERM');
    await exited;
  }
  const base = await boot(0);
  const http = await request.newContext({ baseURL: base });
  const api = id => '/api/v1' + id;
  async function call(method, id, expected, opts = {}) {
    const response = await http[method](api(id), opts);
    assert.equal(response.status(), expected, method + ' ' + id + ' HTTP ' + response.status());
    return response;
  }
  async function json(...args) { return (await call(...args)).json(); }
  return { db, base, runtime, api, call, json,
    restart: async () => { await stop(); assert.equal(await boot(new URL(base).port), base); },
    worker: (mode = '--drain') => run(python, ['-m', 'app.worker', mode], { cwd: backend, env, timeout: 240_000 }),
    close: async () => { await http.dispose(); await stop(); } };
}
async function withServer(label, use) {
  const app = await start(label);
  try { await use(app); } finally { await app.close(); }
}
async function accounts(s) {
  await s.call('post', '/auth/bootstrap', 201, { headers: { 'X-Bootstrap-Token': secret }, data: { email: emailA, full_name: 'Synthetic Administrator', password: secret } });
  const admin = await login(s);
  const invite = await s.json('post', '/auth/invitations', 201, { headers: auth(admin), data: { email: emailB, role: 'annotator' } });
  await s.call('post', '/auth/accept-invitation', 201, { data: { token: invite.token, full_name: 'Synthetic Annotator', password: secret } });
  return admin;
}
async function login(s, email = emailA) {
  return (await s.json('post', '/auth/login', 200, { data: { email, password: secret } })).access_token;
}
async function uiLogin(p, email = emailA) {
  await p.locator('#signin-email').fill(email);
  await p.locator('#signin-password').fill(secret);
  await p.getByRole('button', { name: 'Sign in', exact: true }).click();
}
async function storage(p, token) {
  await p.evaluate(({ key, token }) => localStorage.setItem(key, token), { key, token });
}
const tokenIn = p => p.evaluate(key => localStorage.getItem(key), key);
async function context(s, use, viewport) {
  const ctx = await browser.newContext({viewport, acceptDownloads: true, serviceWorkers: 'block' });
  await ctx.route(url => url.origin !== s.base, route => route.abort());
  const errors = [];
  ctx.on('request', req => {
    if (/\/api\/v1\/(projects|actions)(\/|$)/.test(new URL(req.url()).pathname)) errors.push('Legacy API request in native workspace');
  });
  ctx.on('page', p => { p.setDefaultTimeout(6_500); p.on('pageerror', err => errors.push(err.message)); });
  // QA_TRACE=<folder> keeps a Playwright trace of each failing context (open it with `npx playwright show-trace`).
  const traces = process.env.QA_TRACE;
  if (traces) await ctx.tracing.start({ screenshots: true, snapshots: true });
  let failed = true;
  try { await use(ctx, await ctx.newPage()); assert.deepEqual(errors, []); failed = false; } finally {
    if (traces) await ctx.tracing.stop(failed ? { path: path.join(traces, `failure-${Date.now()}.zip`) } : undefined);
    await ctx.close();
  }
}
async function open(s, p, hash = '#/', token) {
  if (token) {
    await p.addInitScript(({key, token}) => {
      if (!sessionStorage.getItem('qa-seeded')) {
        sessionStorage.setItem('qa-seeded', '1');
        localStorage.setItem(key, token);
      }
    }, {key, token});
  }
  await p.goto(s.base + '/' + hash);
}
/**
 * Confirms a dialog while holding the request it starts, and checks that nothing can close the
 * dialog meanwhile: Cancel is disabled, Escape and a click outside do nothing, and focus is on the
 * dialog. When the dialog has a field, Enter in it must not send the request again. Returns a
 * function that lets the request through and removes the route.
 */
async function holdDialogRequest(p, method, path, confirm) {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  const matches = url => url.pathname.startsWith('/api/v1' + path);
  // The page may be closing when a failed check releases the request: ignore that late error.
  let sent = 0;
  const handler = async route => {
    if (route.request().method() === method) {
      sent += 1;
      await held;
    }
    await route.continue().catch(() => undefined);
  };
  await p.route(matches, handler);
  const done = async () => { release(); await p.unroute(matches, handler); };
  try {
    const dialog = p.getByRole('dialog');
    await dialog.getByRole('button', {name: confirm, exact: true}).click();
    await dialog.locator('button:disabled', {hasText: 'Cancel'}).waitFor();
    await p.keyboard.press('Escape');
    await p.mouse.click(4, 4);
    await turns(p);
    assert.equal(await dialog.count(), 1, 'the dialog stays open while its request runs');
    assert.equal(await p.evaluate(() => document.activeElement?.getAttribute('role')), 'dialog');
    // A form with one field submits on Enter even while its button is disabled.
    const field = dialog.locator('input:not([type=hidden])').first();
    if (await field.count()) {
      await field.focus();
      await p.keyboard.press('Enter');
      await turns(p);
    }
    assert.equal(sent, 1, 'the dialog sends its request once');
  } catch (error) {
    // A failed check still lets the request go, so the context closes cleanly and keeps its trace.
    await done();
    throw error;
  }
  return done;
}
function hold(p, url, method = 'GET', forward = true) {
  const started = defer(), release = defer(), failed = defer(), done = defer();
  p.on('requestfailed', q => { if (q.url() === url && q.method() === method) failed.resolve(q.failure()?.errorText); });
  const ready = p.route(url, async route => {
    if (route.request().method() !== method) return route.continue();
    try {
      const result = typeof forward === 'function' ? await forward(route) : forward ? await route.fetch() : null;
      started.resolve(result?.status());
      await release.promise;
      if (result) await route.fulfill({ response: result });
      else await route.abort();
    } catch { started.resolve(null); }
    finally { done.resolve(); }
  }, { times: 1 });
  return { ready, started: started.promise, failed: failed.promise, done: done.promise, release: release.resolve };
}
function within(promise, ms = 5_000) {
  return Promise.race([promise, sleep(ms).then(() => { throw Error('Deadline waiting for browser event'); })]);
}
async function makeFixtures(s) {
  const mp4 = path.join(s.runtime, 'synthetic-720p.mp4');
  await run(ffmpeg, ['-y', '-v','error','-f','lavfi','-i','testsrc2=size=1280x720:rate=25','-t','12','-c:v','libx264','-pix_fmt','yuv420p',mp4]);
  const input = await fs.readFile(mp4);
  const name = 'QA dataset';
  const headers = auth(await login(s));
  const dataset = await s.json('post', '/datasets', 201, {headers, data: {name}});
  const base = '/datasets/' + dataset.id;
  await s.call('post', base + '/members', 201, {headers, data: {email: emailB}});
  await s.call('post', base + '/videos', 201, {
    headers, multipart: {file: {name: 'synthetic-a.mp4', mimeType:'video/mp4', buffer:input}},
  });
  const result = await s.json('post', base + '/searches', 202, {
    headers, data: {prompt:'A person stretches.', adapter_name:'mock'},
  });
  await s.worker();
  const search = '#/workspace' + base + '/searches/' + result.id;
  return { id:dataset.id, hash:'#/workspace' + base, search, name, searchId:result.id, review:search+'/review', mp4 };

}
async function clock(p) { await p.clock.install(); }
async function advance(p, ms = 30_150) { await p.clock.fastForward(ms); }
const waitNote = (p, expected) => p.waitForFunction(value => document.querySelector('#review-note')?.value === value, expected);
const showReview = p => p.locator('#review-note').waitFor();
async function expire(s, token) {
  const hash = createHash('sha256').update(token).digest('hex');
  await dbEdit(s, 'UPDATE user_sessions SET expires_at=? WHERE token_hash=?', '2000-01-01 00:00:00', hash);
  await s.call('get','/auth/me',401,{headers:auth(token)});
}
const accept = p => p.getByRole('button',{name:'Accept candidate (A)',exact:true});
const annotation = q => q.method() === 'PUT' && q.url().endsWith('/annotation');
const field = (p, name) => p.locator('#bound-' + name);
const note = p => p.locator('#review-note');
const unavailable = p => head(p,'Authentication unavailable');
const reviewRows = p => p.locator('ol.cand-list button');
const turns = p => p.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
/** Expired one hour ago: inside the server's 24 h refresh grace period. */
async function expireWithinGrace(s, token) {
  const hash = createHash('sha256').update(token).digest('hex');
  const stamp = new Date(Date.now() - 3_600_000).toISOString().replace('T',' ').slice(0,19);
  await dbEdit(s, 'UPDATE user_sessions SET expires_at=? WHERE token_hash=?', stamp, hash);
  await s.call('get','/auth/me',401,{headers:auth(token)});
}
const storedToken = p => p.evaluate(key => localStorage.getItem(key), key);
async function rotatedFrom(s, p, token) {
  await p.waitForFunction(([key, old]) => { const t = localStorage.getItem(key); return t && t !== old; }, [key, token]);
  const fresh = await storedToken(p);
  await s.call('get','/auth/me',401,{headers:auth(token)});
  await s.call('get','/auth/me',200,{headers:auth(fresh)});
  return fresh;
}
const markShell = p => p.evaluate(() => { document.querySelector('.shell').qaMark = 'kept'; });
const sameShell = p => p.evaluate(() => document.querySelector('.shell')?.qaMark === 'kept');

async function sessionRefresh(s, fixture) {
  // A refused request inside the grace period rotates the token in place and is sent again.
  await context(s, async (_,p) => {
    const token = await login(s);
    await review(s,p,fixture,token);
    await note(p).fill('kept across refresh');
    await markShell(p);
    const refreshes = [];
    p.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes.push(r.method()); });
    await expireWithinGrace(s, token);
    await reviewRows(p).nth(1).click();
    await rotatedFrom(s, p, token);
    await p.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);
    assert.ok(await sameShell(p), 'workspace was not remounted');
    assert.equal(await signIn(p).count(), 0);
    assert.equal(await p.getByText('Could not reload the saved decision').count(), 0);
    assert.deepEqual(refreshes, ['POST']);
    await reviewRows(p).first().click();
    await waitNote(p, 'kept across refresh');
  });
  console.log('PASS refused request refreshes the session in place');

  // The heartbeat sees the expiry first.
  await context(s, async (_,p) => {
    const token = await login(s);
    await clock(p);
    await review(s,p,fixture,token);
    await markShell(p);
    await expireWithinGrace(s, token);
    await advance(p);
    const fresh = await rotatedFrom(s, p, token);
    assert.ok(await sameShell(p), 'workspace was not remounted');
    await advance(p);
    await turns(p);
    assert.equal(await storedToken(p), fresh);
    assert.equal(await signIn(p).count(), 0);
  });
  console.log('PASS heartbeat refreshes an expired session');

  // Coming back after expiry (no tab open meanwhile) resumes through the grace period.
  await context(s, async (ctx,first) => {
    const token = await login(s);
    await review(s,first,fixture,token);
    await first.close();
    await expireWithinGrace(s, token);
    const p = await ctx.newPage();
    await p.goto(s.base + '/' + fixture.review);
    await showReview(p);
    await rotatedFrom(s, p, token);
    assert.equal(await signIn(p).count(), 0);
  });
  console.log('PASS reload resumes a session within the grace period');

  // A revoked session cannot be refreshed: the user signs in again, as before.
  await context(s, async (_,p) => {
    const token = await login(s);
    await review(s,p,fixture,token);
    await s.call('post','/auth/logout',204,{headers:auth(token)});
    // Background reads (thumbnails) may end the session before the click does.
    await Promise.race([reviewRows(p).nth(1).click().catch(() => undefined), signIn(p).waitFor()]);
    await signIn(p).waitFor();
    await p.getByText('Your session ended. Sign in again to continue.').waitFor();
    assert.equal(await storedToken(p), null);
  });
  console.log('PASS revoked session still requires sign-in');

  // Two tabs refused together: one refresh under the browser lock (or, on plain HTTP
  // where Web Locks do not exist, under the storage lease); the other tab adopts it.
  for (const webLocks of [true, false]) {
    await context(s, async (ctx,p1) => {
      if (!webLocks) await ctx.addInitScript(() => Object.defineProperty(Navigator.prototype, 'locks', { get: () => undefined }));
      const token = await login(s);
      await review(s,p1,fixture,token);
      assert.equal(await p1.evaluate(() => Boolean(navigator.locks)), webLocks);
      const p2 = await ctx.newPage();
      await p2.goto(s.base + '/' + fixture.review);
      await showReview(p2);
      await p2.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);
      await markShell(p1);
      await markShell(p2);
      const refreshes = [];
      ctx.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes.push(r.method()); });
      await expireWithinGrace(s, token);
      await Promise.all([reviewRows(p1).nth(1).click(), reviewRows(p2).nth(1).click()]);
      const fresh = await rotatedFrom(s, p1, token);
      for (const p of [p1,p2]) {
        await p.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);
        await turns(p);
        assert.ok(await sameShell(p), 'workspace was not remounted');
        assert.equal(await signIn(p).count(), 0);
      }
      assert.equal(await storedToken(p2), fresh);
      assert.deepEqual(refreshes, ['POST']);
    });
    console.log('PASS concurrent tabs share one refresh' + (webLocks ? '' : ' (no Web Locks)'));
  }

  // A refresh that gets no answer is not a refusal: keep the session and offer a retry.
  await context(s, async (_,p) => {
    const token = await login(s);
    await review(s,p,fixture,token);
    await p.route('**/auth/refresh', r => r.fulfill({status: 503, json: {code: 'SERVICE_UNAVAILABLE', message: 'Try later.'}}));
    await expireWithinGrace(s, token);
    await Promise.race([reviewRows(p).nth(1).click().catch(() => undefined), unavailable(p).waitFor()]);
    await unavailable(p).waitFor();
    assert.equal(await storedToken(p), token);
    assert.equal(await signIn(p).count(), 0);
    await p.unroute('**/auth/refresh');
    await p.getByRole('button', {name: 'Try again'}).click();
    await rotatedFrom(s, p, token);
    await showReview(p);
  });
  console.log('PASS unanswered refresh keeps the session and offers a retry');

  // The same on opening the app: an expired session whose refresh gets no answer is kept.
  await context(s, async (ctx,first) => {
    const token = await login(s);
    await review(s,first,fixture,token);
    await first.close();
    await expireWithinGrace(s, token);
    const p = await ctx.newPage();
    await p.route('**/auth/refresh', r => r.fulfill({status: 503, json: {code: 'SERVICE_UNAVAILABLE', message: 'Try later.'}}));
    await p.goto(s.base + '/' + fixture.review);
    await unavailable(p).waitFor();
    assert.equal(await storedToken(p), token);
    await p.unroute('**/auth/refresh');
    await p.getByRole('button', {name: 'Try again'}).click();
    await rotatedFrom(s, p, token);
    await showReview(p);
  });
  console.log('PASS unanswered refresh on opening keeps the session');

  // Any other refusal cannot be fixed by a retry (here a backend without the route, or a proxy): sign out.
  for (const [status, opening] of [[404, false], [403, true]]) {
    await context(s, async (ctx,first) => {
      const token = await login(s);
      await review(s,first,fixture,token);
      const p = opening ? (await first.close(), await ctx.newPage()) : first;
      await p.route('**/auth/refresh', r => r.fulfill({status, json: {code: 'HTTP_' + status, message: 'Refused.'}}));
      await expireWithinGrace(s, token);
      if (opening) await p.goto(s.base + '/' + fixture.review);
      else await Promise.race([reviewRows(p).nth(1).click().catch(() => undefined), signIn(p).waitFor()]);
      await signIn(p).waitFor();
      assert.equal(await unavailable(p).count(), 0);
      assert.equal(await storedToken(p), null);
    });
  }
  console.log('PASS refused refresh (404 in use, 403 on opening) signs out instead of offering a retry');

  const expiresIn = (p, minutes) => p.evaluate(ms => localStorage.setItem('vlm-annotate.session-expires-at',
    new Date(Date.now() + ms).toISOString()), minutes * 60_000);
  const nearExpiry = p => expiresIn(p, 10);

  // An active user is refreshed shortly before expiry, without any refused request.
  await context(s, async (_,p) => {
    const token = await login(s);
    await clock(p);
    await review(s,p,fixture,token);
    await markShell(p);
    const refreshes = [];
    p.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes.push(r.method()); });
    await nearExpiry(p);
    // Wait for the answer before moving the page clock: a jump would time the refresh out.
    await Promise.all([p.waitForResponse(r => r.url().endsWith('/auth/refresh')), p.keyboard.press('Shift')]);
    await rotatedFrom(s, p, token);
    assert.ok(await sameShell(p), 'workspace was not remounted');
    await advance(p, 61_000);
    await turns(p);
    assert.deepEqual(refreshes, ['POST']);
  });
  console.log('PASS active session refreshed before expiry');

  // An idle tab is not kept alive: the session may expire (the grace period covers a return).
  await context(s, async (_,p) => {
    const token = await login(s);
    await clock(p);
    await review(s,p,fixture,token);
    const refreshes = [];
    p.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes.push(r.method()); });
    await advance(p, 16 * 60_000);
    await nearExpiry(p);
    await markShell(p);
    // Short steps, so each heartbeat is answered before its own 10 s timeout comes due.
    for (let elapsed = 0; elapsed < 61_000; elapsed += 5_000) {
      await advance(p, 5_000);
      await p.waitForTimeout(150);
    }
    await turns(p);
    // Still the same open workspace: the check ran against a live session and chose not to refresh.
    assert.ok(await sameShell(p), 'workspace closed during the idle wait');
    assert.deepEqual(refreshes, []);
    assert.equal(await storedToken(p), token);
    await expireWithinGrace(s, token);
    await p.evaluate(() => document.dispatchEvent(new Event('resume')));
    await unavailable(p).waitFor();
    assert.deepEqual(refreshes, []);
    await p.getByRole('button', {name:'Try again'}).click();
    await rotatedFrom(s, p, token);

  });
  console.log('PASS idle session not refreshed');

  // An upload is authenticated only after its body: the proactive refresh waits for it.
  await context(s, async (_,p) => {
    const token = await login(s);
    await clock(p);
    await open(s,p,fixture.hash,token);
    await head(p,'Videos').waitFor();
    const refreshes = [];
    p.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes.push(r.method()); });
    const upload = s.base + s.api('/datasets/' + fixture.id + '/videos');
    const sent = defer(), gate = defer();
    // The body is still on its way: the server sees the token only when the gate opens.
    await p.route(upload, async route => {
      if (route.request().method() !== 'POST') return route.continue();
      sent.resolve();
      await gate.promise;
      await route.continue();
    });
    await p.locator('input[type=file]').setInputFiles(fixture.mp4);
    await within(sent.promise);
    await nearExpiry(p);
    await p.keyboard.press('Shift');
    for (let elapsed = 0; elapsed < 61_000; elapsed += 5_000) {
      await advance(p, 5_000);
      await p.waitForTimeout(150);
    }
    await turns(p);
    assert.deepEqual(refreshes, [], 'refreshed during the upload');
    const uploaded = p.waitForResponse(r => r.url() === upload && r.request().method() === 'POST');
    gate.resolve();
    assert.equal((await uploaded).status(), 201);
    // The deferred refresh happens at the next check.
    await Promise.all([p.waitForResponse(r => r.url().endsWith('/auth/refresh')), p.keyboard.press('Shift')]);
    await rotatedFrom(s, p, token);
  });
  console.log('PASS proactive refresh waits for an upload in flight');

  // A session ending during a long upload would refuse it after the whole file: an upload
  // starting within the hour before expiry refreshes first (no other activity needed).
  await context(s, async (_,p) => {
    const token = await login(s);
    await open(s,p,fixture.hash,token);
    await head(p,'Videos').waitFor();
    const upload = s.base + s.api('/datasets/' + fixture.id + '/videos');
    const sent = [];
    p.on('request', r => {
      if (r.url().endsWith('/auth/refresh')) sent.push('refresh');
      if (r.url() === upload && r.method() === 'POST') sent.push('upload ' + r.headers().authorization);
    });
    const uploadFile = async () => {
      const done = p.waitForResponse(r => r.url() === upload && r.request().method() === 'POST');
      await p.locator('input[type=file]').setInputFiles(fixture.mp4);
      assert.equal((await done).status(), 201);
    };
    await expiresIn(p, 120);
    await uploadFile();
    assert.deepEqual(sent, ['upload Bearer ' + token], 'refreshed long before expiry');
    sent.length = 0;
    await expiresIn(p, 30);
    await uploadFile();
    const fresh = await rotatedFrom(s, p, token);
    assert.deepEqual(sent, ['refresh', 'upload Bearer ' + fresh]);
  });
  console.log('PASS upload close to expiry refreshes the session first');

  await context(s, async (_,p) => {
    const token = await login(s);
    await open(s,p,fixture.hash,token);
    await head(p,'Videos').waitFor();
    await expiresIn(p, 30);
    let uploads = 0;
    p.on('request', r => { if (r.method() === 'POST' && r.url().endsWith('/videos')) uploads++; });
    await p.route('**/auth/refresh', route => route.fulfill({status:503, json:{}}), {times:1});
    await p.locator('input[type=file]').setInputFiles(fixture.mp4);
    await p.getByText(/Could not renew your session/).first().waitFor();
    assert.equal(uploads, 0);
    assert.equal(await storedToken(p), token);
    const uploaded = p.waitForResponse(r => r.url().endsWith('/videos') && r.request().method() === 'POST');
    await p.locator('input[type=file]').setInputFiles(fixture.mp4);
    assert.equal((await uploaded).status(), 201);
  });
  console.log('PASS failed pre-upload renewal keeps the session and allows retry');

  // A workspace that closes while an upload is being prepared cancels it, even once Try again
  // reopens a workspace with the same session: the upload's page and progress are gone.
  // The refresh before the upload answers either after Try again (a 503), or while the workspace is
  // closed (a real rotation, which must survive for Try again instead of being revoked).
  for (const refreshAnswers of ['after reopening (503)', 'while closed (rotated)', 'during retry (rotated)']) {
    await context(s, async (_,p) => {
      const duringRetry = refreshAnswers.startsWith('during');
      const rotatedWhileClosed = refreshAnswers.endsWith('(rotated)');
      const retryStarted = defer(), releaseRetry = defer();
      const token = await login(s);
      await open(s,p,fixture.hash,token);
      await head(p,'Videos').waitFor();
      const videos = '/datasets/' + fixture.id + '/videos';
      const upload = s.base + s.api(videos);
      const before = (await s.json('get',videos,200,{headers:auth(token)})).length;
      const sends = [];
      p.on('request', r => { if (r.url() === upload && r.method() === 'POST') sends.push(r); });
      // Routes stay registered (no `times`): removing one lets a held request through.
      const preparing = defer(), gate = defer();
      let refreshes = 0, checks = 0;
      await p.route('**/auth/refresh', async route => {
        if (++refreshes > 1) return route.continue();
        preparing.resolve();
        await gate.promise;
        if (rotatedWhileClosed) await route.continue();
        else await route.fulfill({status: 503, json: {code: 'SERVICE_UNAVAILABLE', message: 'Try later.'}});
      });
      // A temporary failure of the session check closes the workspace; Try again reopens it.
      let failCheck = false;
      await p.route('**/auth/me', async route => {
        checks += 1;
        if (duringRetry && checks === 2) {
          const response = await route.fetch();
          retryStarted.resolve();
          await releaseRetry.promise;
          return route.fulfill({response});
        }
        if (!failCheck) return route.continue();
        failCheck = false;
        return route.fulfill({status: 503, json: {}});
      });
      await expiresIn(p, 30);
      await p.locator('input[type=file]').setInputFiles(fixture.mp4);
      await within(preparing.promise);
      failCheck = true;
      await p.evaluate(() => document.dispatchEvent(new Event('resume')));
      await unavailable(p).waitFor();
      let fresh = token;
      if (rotatedWhileClosed && !duringRetry) {
        gate.resolve();
        fresh = await rotatedFrom(s, p, token);
      }
      await p.getByRole('button', {name: 'Try again'}).click();
      if (duringRetry) {
        await within(retryStarted.promise);
        gate.resolve();
        fresh = await rotatedFrom(s, p, token);
        releaseRetry.resolve();
      }
      await head(p,'Videos').waitFor();
      assert.equal(await storedToken(p), fresh);
      if (!rotatedWhileClosed) {
        gate.resolve();
        await p.waitForResponse(r => r.url().endsWith('/auth/refresh'));
      }
      await p.waitForTimeout(1_000);
      await turns(p);
      assert.equal(sends.length, 0, 'the cancelled upload was sent after the workspace reopened');
      assert.equal(await p.getByText(/^Uploading /).count(), 0);
      assert.equal((await s.json('get',videos,200,{headers:auth(fresh)})).length, before);
      assert.ok(checks >= 2);
      // A fresh selection still uploads (refreshing first only while the expiry is still close).
      const done = p.waitForResponse(r => r.url() === upload && r.request().method() === 'POST');
      await p.locator('input[type=file]').setInputFiles(fixture.mp4);
      assert.equal((await done).status(), 201);
      if (!rotatedWhileClosed) fresh = await rotatedFrom(s, p, token);
      assert.equal(sends.length, 1);
      assert.equal(sends[0].headers().authorization, 'Bearer ' + fresh);
      assert.equal((await s.json('get',videos,200,{headers:auth(fresh)})).length, before + 1);
    });
    console.log('PASS upload prepared while the workspace closed is cancelled; refresh answered ' + refreshAnswers);
  }
}

async function passwordReset(s) {
  const admin = await login(s);
  const email = 'reset-user@example.test';
  const invite = await s.json('post','/auth/invitations',201,{headers:auth(admin),data:{email,role:'annotator'}});
  await s.call('post','/auth/accept-invitation',201,{data:{token:invite.token,full_name:'Reset User',password:secret}});
  const stamp = offset => new Date(Date.now() + offset).toISOString().replace('T',' ').slice(0,19);
  const resetRows = async () => Number((await run(python, ['-c',
    'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute("SELECT COUNT(*) FROM password_reset_tokens t JOIN users u ON u.id=t.user_id WHERE u.email=?",(sys.argv[2],)).fetchone()[0])',
    s.db, email])).stdout);
  // The server only logs reset tokens (no mail service yet): issue one the way it does, hash only.
  async function issue(lifetime = 30 * 60_000) {
    const token = randomUUID().replace(/-/g,'') + '_QA-reset';
    await dbEdit(s, 'INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, created_at) SELECT id, ?, ?, ? FROM users WHERE email=?',
      createHash('sha256').update(token).digest('hex'), stamp(lifetime), stamp(0), email);
    return token;
  }
  // 200 characters as the API counts them (code points), 201 UTF-16 units: the client must accept it too.
  const newPassword = ('Changed-' + randomUUID()).padEnd(199, 'x') + '😀';
  const fill = async (p, password, confirm = password) => {
    await p.locator('#reset-password').fill(password);
    await p.locator('#reset-confirm').fill(confirm);
    await p.getByRole('button',{name:'Set new password'}).click();
  };

  // The request page answers the same way for any address, and only a real account gets a link.
  await context(s, async (_,p) => {
    await open(s,p,'#/signin');
    await p.getByRole('link',{name:'Forgot password?'}).click();
    await head(p,'Reset your password').waitFor();
    const before = await resetRows();
    const confirmation = async address => {
      await p.locator('#forgot-email').fill(address);
      await p.getByRole('button',{name:'Request reset link'}).click();
      await head(p,'Reset link requested').waitFor();
      const text = (await p.locator('.stack > p[role=status]').textContent()).replace(address,'<address>');
      await p.getByRole('button',{name:'Use another email'}).click();
      await head(p,'Reset your password').waitFor();
      return text;
    };
    const known = await confirmation(email);
    assert.equal(await resetRows(), before + 1);
    assert.equal(await confirmation('nobody-' + randomUUID() + '@example.test'), known);
    assert.equal(await resetRows(), before + 1);
  });
  console.log('PASS reset request is neutral');

  // A signed-in tab of the same account opens the link, sets a password, and is signed out with every session.
  await context(s, async (_,p) => {
    const session = await login(s, email);
    const token = await issue();
    const confirms = [];
    p.on('request', r => { if (r.url().endsWith('/password-reset/confirm')) confirms.push(r.method()); });
    await open(s,p,'#/reset-password/' + token, session);
    await head(p,'Choose a new password').waitFor();
    await fill(p, 'short');
    await p.getByRole('alert').getByText('The password must have at least 8 characters.').waitFor();
    // Four emoji are 8 UTF-16 units but 4 characters; 201 characters are too many.
    await fill(p, '😀😀😀😀');
    await p.getByRole('alert').getByText('The password must have at least 8 characters.').waitFor();
    await fill(p, newPassword + 'y');
    await p.getByRole('alert').getByText('The password must have at most 200 characters.').waitFor();
    await fill(p, newPassword, newPassword + 'x');
    await p.getByRole('alert').getByText('The two passwords are different.').waitFor();
    assert.deepEqual(confirms, []);
    await p.route('**/password-reset/confirm', route => route.fulfill({
      status:422, json:{code:'PASSWORD_TOO_SHORT', message:'password must be at least 12 characters'},
    }), {times:1});
    await fill(p, 'abcdefghij');
    await p.getByRole('alert').getByText('password must be at least 12 characters').waitFor();
    await fill(p, newPassword);
    await head(p,'Password changed').waitFor();
    assert.deepEqual(confirms, ['POST', 'POST']);
    await s.call('get','/auth/me',401,{headers:auth(session)});
    await s.call('post','/auth/login',401,{data:{email,password:secret}});
    await s.call('post','/auth/login',200,{data:{email,password:newPassword}});
    // This tab held the reset account's session: it signs out at once, and the confirmation stays.
    await p.waitForFunction(k => localStorage.getItem(k) === null, key);
    await p.getByText('Your session ended. Sign in again to continue.').waitFor();
    await head(p,'Password changed').waitFor();
    await p.getByRole('link',{name:'Sign in',exact:true}).click();
    await signIn(p).waitFor();
    // The link works once.
    await p.goto(s.base + '/#/reset-password/' + token);
    await fill(p, 'Another-' + randomUUID());
    await head(p,'This reset link is not valid').waitFor();
    await p.getByRole('link',{name:'Ask for a new link'}).click();
    await head(p,'Reset your password').waitFor();
  });
  console.log('PASS reset link sets the password once and signs the account out');

  // Another account's tab keeps its session; an expired link is refused.
  await context(s, async (_,p) => {
    const token = await issue();
    await open(s,p,'#/reset-password/' + token, admin);
    await fill(p, 'Third-' + randomUUID());
    await head(p,'Password changed').waitFor();
    await p.getByRole('link',{name:'Sign in',exact:true}).click();
    await head(p,'Datasets').waitFor();
    assert.equal(await storedToken(p), admin);
    await p.goto(s.base + '/#/reset-password/' + await issue(-60_000));
    await head(p,'Choose a new password').waitFor();
    await fill(p, 'Fourth-' + randomUUID());
    await head(p,'This reset link is not valid').waitFor();
    // Still signed in, the way out of an expired link leads to the request form (no redirect to Datasets).
    await p.getByRole('link',{name:'Ask for a new link'}).click();
    await head(p,'Reset your password').waitFor();
    await p.waitForTimeout(500);
    await turns(p);
    assert.equal(new URL(p.url()).hash, '#/forgot-password');
    assert.ok(await p.locator('#forgot-email').isVisible());
    assert.equal(await storedToken(p), admin);
  });
  console.log('PASS reset leaves another account signed in, refuses an expired link and offers a new one');
}

async function review(s,p,project,token) {
  await open(s,p,project.review,token);
  await showReview(p);
  await p.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);
}

async function checkTimestamp(s,p,project) {
  const token = await login(s);
  await clock(p);
  await review(s,p,project,token);
  let requests = 0;
  p.on('request',q => { if (annotation(q)) requests++; });
  for (const [start,end] of [['','1.2'],['1',''],['junk','1.2'],['-0.001','1.3'],['0','12.001'],['1.222','1.221'],['1','1'],['0','1.2345']]) {
    await field(p,'start').fill(start);
    await field(p,'end').fill(end);
    await p.locator('.field-error[role=alert]').waitFor();
    assert.ok(await accept(p).isDisabled());
    assert.ok(await p.getByRole('button',{name:'Reject candidate (R)',exact:true}).isDisabled());
    await field(p,'end').blur();
    for (const key of ['a','r','j','f']) await p.keyboard.press(key);
    await turns(p);
    assert.equal(await field(p,'start').inputValue(),start);
    assert.equal(await field(p,'end').inputValue(),end);
    assert.equal(requests,0);
  }
  await note(p).fill('Final note from the focus recovery check');
  await field(p,'start').fill('0,137');
  await field(p,'end').fill('1.843');
  assert.ok(await accept(p).isEnabled());
  assert.equal(await p.locator('.field-error[role=alert]').count(),0);
  assert.equal(await p.evaluate(() => document.activeElement.id),'bound-end');
  await expire(s, token);
  await advance(p);
  await signIn(p).waitFor();
  await uiLogin(p);
  await waitNote(p,'Final note from the focus recovery check');
  assert.equal(await field(p,'start').inputValue(),'0,137');
  assert.equal(await field(p,'end').inputValue(),'1.843');
  const sent = p.waitForRequest(annotation);
  const committed = defer(), deliver = defer(), complete = defer();
  await p.route('**/annotation',async route => {
    try { const res = await route.fetch(); committed.resolve(res); await deliver.promise; await route.fulfill({response:res}); }
    finally { complete.resolve(); }
  },{times:1});
  await accept(p).click();
  const body = (await sent).postDataJSON();
  assert.deepEqual([body.corrected_start_seconds,body.corrected_end_seconds],[0.137,1.843]);
  const response = await within(committed.promise);
  assert.equal(response.status(),200);
  const candidate = await response.json();
  try {
    assert(await note(p).isDisabled());
    assert(await field(p,'end').isDisabled());
    await reviewRows(p).nth(1).click();
    await note(p).fill('Unsaved note for a different candidate');
    assert(await accept(p).isDisabled());
    await note(p).evaluate(element=>element.blur());
    await p.keyboard.press('a');
    assert.equal(await note(p).inputValue(),'Unsaved note for a different candidate');
    assert.equal(requests,1);
  } finally { deliver.resolve(); await complete.promise; }
  await p.getByText('Candidate accepted.',{exact:true}).waitFor({state:'attached'});
  await waitNote(p,'Unsaved note for a different candidate');
  await reviewRows(p).first().click();
  assert.equal(await note(p).inputValue(),body.note);
  assert.equal(await field(p,'start').inputValue(),'0.137');
  assert.equal(await field(p,'end').inputValue(),'1.843');
  await p.reload();
  await showReview(p);
  await reviewRows(p).first().click();
  assert.equal(await note(p).inputValue(),body.note);
  assert.equal(await field(p,'end').inputValue(),'1.843');
  const {stdout:row} = await run(python,['-c',
    'import sqlite3,json,sys; print(json.dumps(sqlite3.connect(sys.argv[1]).execute("select corrected_start_seconds,corrected_end_seconds,note from annotations where candidate_id=?",(sys.argv[2],)).fetchone()))',s.db,String(candidate.id)]);
  assert.deepEqual(JSON.parse(row),[0.137,1.843,body.note]);
  await p.goto(s.base + '/#/export?dataset=' + project.id);
  const exportRow = p.locator('tbody tr').first();
  await p.getByRole('button', {name:'Create export', exact:true}).waitFor();
  await p.getByRole('button', {name:'Create export', exact:true}).click();
  await exportRow.getByText('Queued', {exact:true}).waitFor();
  await s.worker();
  await exportRow.getByText('Ready', {exact:true}).waitFor();
  const [download] = await Promise.all([p.waitForEvent('download'), exportRow.getByRole('button', {name:'Download', exact:true}).click()]);
  assert.match(download.suggestedFilename(), /^dataset-\d+-export-\d+\.zip$/);
  const datasetZip = path.join(s.runtime,'dataset-export.zip');
  await download.saveAs(datasetZip);
  const datasetVerified = await run(python, [path.join(__dirname, 'verify-openlabel.py'), datasetZip, String(candidate.id)]);
  assert.deepEqual(JSON.parse(datasetVerified.stdout).final,{start_seconds:0.137,end_seconds:1.843});
  const {stdout:datasetCheck} = await run(python,['-c',
    'import sys,zipfile,json,csv,io; z=zipfile.ZipFile(sys.argv[1]); m=json.loads(z.read("manifest.json")); r=list(csv.DictReader(io.StringIO(z.read("labels.csv").decode()))); print(json.dumps([m["dataset"],m["items"][0]["search"]["prompt"],"project" in m,r[0]["prompt"]]))',datasetZip]);
  assert.deepEqual(JSON.parse(datasetCheck),[{id:project.id,name:project.name},'A person stretches.',false,'A person stretches.']);
  await exportRow.getByRole('button', {name:'Delete', exact:true}).click();
  await p.getByText('No export has been created for this dataset.', {exact:true}).waitFor();
  // Retain the OpenLABEL regression for the supported legacy contract using its own IDs.
  const credentials = {headers: auth(await login(s))};
  const legacy = await s.json('post','/projects',201,{...credentials,data:{name:'Legacy export fixture'}});
  const base = '/projects/' + legacy.id;
  await s.call('post',base+'/videos',201,{...credentials,multipart:{file:{name:'legacy.mp4',mimeType:'video/mp4',buffer:await fs.readFile(project.mp4)}}});
  const action = await s.json('post',base+'/actions',201,{...credentials,data:{name:'Wave',description:'A person waves.'}});
  await s.call('post',base+'/actions/'+action.id+'/jobs',202,{...credentials,data:{adapter:'mock'}});
  await s.worker();
  const [legacyCandidate] = await s.json('get',base+'/candidates',200,credentials);
  await s.call('put','/candidates/'+legacyCandidate.id+'/annotation',200,{...credentials,data:body});
  const exportJob = await s.json('post',base+'/exports',202,{...credentials,data:{include_unreviewed:false}});
  await s.worker();
  const zip = await s.call('get','/exports/'+exportJob.export.id+'/download',200,credentials);
  const zipPath = path.join(s.runtime,'review.zip');
  await fs.writeFile(zipPath,await zip.body());
  const {stdout:json} = await run(python,['-c',
    'import sys,zipfile; print(zipfile.ZipFile(sys.argv[1]).read("manifest.json").decode())',zipPath]);
  const item = JSON.parse(json).items.find(x=>x.candidate_id === legacyCandidate.id);
  assert.deepEqual(item.final,{start_seconds:0.137,end_seconds:1.843});
  assert.equal(item.note,body.note);
  const verified = await run(python, [path.join(__dirname, 'verify-openlabel.py'), zipPath, String(legacyCandidate.id)]);
  const {archived_clip_sha256, ...fields} = JSON.parse(verified.stdout);
  const clip = await s.call('get','/candidates/'+legacyCandidate.id+'/clip',200,credentials);
  const previewHash = createHash('sha256').update(await clip.body()).digest('hex');
  console.log('Legacy ZIP observation', JSON.stringify({...fields, archiveUsesProposalPreview:previewHash===archived_clip_sha256}));

}
// Exercise the two-entry cache against real protected media and disposable accounts.
async function reviewCache(s, ctx, p, project) {
  await p.addInitScript(() => {
    const live = window.liveReviewUrls = new Set();
    const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = blob => { const url = create(blob); live.add(url); return url; };
    URL.revokeObjectURL = url => { live.delete(url); revoke(url); };
  });
  const streams = [];
  p.on('request', req => { if (req.url().endsWith('/stream')) streams.push(req); });
  await clock(p);
  const admin = await login(s);
  await review(s,p,project,admin);
  const ready = () => p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  const source = p.getByRole('button',{name:'Full video',exact:true});
  const clip = p.getByRole('button',{name:'Proposal preview',exact:true});
  await ready();
  const firstUrl = await p.locator('video').getAttribute('src');
  await clip.click();
  await ready();
  await source.click();
  await ready();
  assert.equal(await p.locator('video').getAttribute('src'),firstUrl);
  assert.equal(streams.length,1);
  await reviewRows(p).nth(1).click();
  await p.evaluate(() => {
    const send = window.fetch;
    window.fetch = (input, options) => {
      if (!String(input).endsWith('/clip')) return send(input, options);
      window.fetch = send;
      window.heldClipSignal = options.signal;
      return new Promise((_, reject) => options.signal.addEventListener('abort',
        () => reject(options.signal.reason), { once:true }));
    };
  });
  await clip.click();
  await p.waitForFunction(() => Boolean(window.heldClipSignal));
  await source.click();
  await p.waitForFunction(() => window.heldClipSignal.aborted);
  await clip.click();
  await ready();
  // Thumbnail decoding holds its own short-lived URL; measure the player cache once rows have settled.
  await p.waitForFunction(() => !document.querySelector('.cand__thumb[data-thumb="loading"]'));
  assert.equal(await p.evaluate(() => liveReviewUrls.size),2);
  await note(p).fill('Cache expiry draft');
  await expire(s,admin);
  await advance(p);
  await signIn(p).waitFor();
  assert.equal(await p.evaluate(() => liveReviewUrls.size),0);
  await uiLogin(p);
  await waitNote(p,'Cache expiry draft');
  await ready();
  assert.notEqual(await p.locator('video').getAttribute('src'),firstUrl);
  await p.getByRole('tab',{name:/^Unreviewed/}).click();
  await reviewRows(p).nth(1).click();
  const successor = await reviewRows(p).nth(2).innerText();
  await p.getByRole('checkbox',{name:'Go to the next unreviewed after a decision'}).uncheck();
  await accept(p).click();
  await p.waitForFunction(expected => document.querySelector('.cand.is-current')?.innerText === expected,successor);
  const other = await ctx.newPage();
  await open(s,other,'#/');
  const replacement = await login(s,emailB);
  await storage(other,replacement);
  await head(p,'Datasets').waitFor();
  assert.equal(await p.evaluate(() => liveReviewUrls.size),0);
  await p.goto(s.base+'/'+project.review);
  await ready();
  assert.equal(streams.at(-1).headers().authorization,'Bearer '+replacement);
  console.log('PASS cache reuse, canceled fetch, eviction, expiry, draft recovery, filtered successor and fresh account media');
}

async function tabDrafts(s,ctx,p,project) {
  await clock(p);
  await review(s,p,project,await login(s));
  await note(p).fill('Same-user unsent tab draft');
  const url=s.base+s.api('/auth/me');
  await p.route(url,r=>r.fulfill({status:503,json:{}}),{times:1});
  await advance(p);
  await unavailable(p).waitFor();
  await advance(p);
  await waitNote(p,'Same-user unsent tab draft');
  const other=await ctx.newPage();
  await open(s,other,'#/users');
  await head(other,'Users').waitFor();
  await p.getByLabel('Video timeline legend').waitFor();
  await other.getByText(/Open a dataset to add members/).waitFor();
  const replacementToken = await login(s);
  await Promise.all([
    p.waitForResponse(r => r.url() === url && r.request().headers().authorization === 'Bearer ' + replacementToken),
    storage(other,replacementToken),
  ]);
  await waitNote(p,'Same-user unsent tab draft');
  assert.equal(new URL(p.url()).hash, project.review);
  // The writer tab receives no storage event for its own synthetic token change.
  await other.reload();
  await head(other,'Users').waitFor();
  const logout=p.waitForFunction(key=>localStorage.getItem(key)===null,'vlm-annotate.api-token');
  await signOut(other).click();
  await logout;
  await signIn(other).waitFor();
  await uiLogin(other);
  await head(p,'Datasets').waitFor();
  assert.equal(new URL(p.url()).hash,'#/');
  await p.goto(s.base + '/' + project.review);
  await waitNote(p,'');
  assert.equal(await note(p).inputValue(),'');
  await note(p).fill('Private to first identity');
  await storage(other,await login(s,emailB));
  await p.getByText('Synthetic Annotator',{exact:true}).waitFor();
  await head(p,'Datasets').waitFor();
  await p.goto(s.base + '/' + project.review);
  await waitNote(p,'');
  await storage(other,await login(s));
  await p.getByText('Synthetic Administrator',{exact:true}).waitFor();
  await head(p,'Datasets').waitFor();
  await p.goto(s.base + '/' + project.review);
  await waitNote(p,'');
  console.log('PASS draft recovered after 503; cross-tab logout and account replacement discarded prior drafts');
}


async function boundary(s, p, project) {
  // Fix the mock detector output at the boundary. The file, upload, duration
  // probe, review requests and database writes all use the production paths.
  const headers = auth(await login(s));
  const [video] = await s.json('get', '/datasets/'+project.id+'/videos', 200, {headers});
  const candidates = await s.json('get', '/searches/'+project.searchId+'/candidates', 200, {headers});
  for (const c of candidates) {
    await dbEdit(s, 'UPDATE candidates SET end_seconds=? WHERE id=?', video.duration_seconds, c.id);
  }
  await review(s, p, project, await login(s));
  for (const [label, verdict] of [['Accept candidate (A)', 'true_positive'], ['Reject candidate (R)', 'false_positive']]) {
    assert.equal(Number(await field(p,'end').inputValue()), video.duration_seconds);
    // Awaited together, so a timeout of either is caught here and QA_TRACE can still save the trace.
    const [response] = await Promise.all([
      p.waitForResponse(r => annotation(r.request())),
      p.getByRole('button',{name:label,exact:true}).click(),
    ]);
    assert.equal(response.status(),200);
    const record = await response.json();
    assert.equal(record.annotation.verdict, verdict);
    assert.equal(record.annotation.corrected_end_seconds, null);
    assert.equal(record.annotation.corrected_start_seconds, null);
    assert.equal(record.end_seconds, video.duration_seconds);
  }
}

async function pendingUpload(s, p, project) {
  await clock(p);
  await open(s,p,project.hash,await login(s));
  await head(p,'Videos').waitFor();
  const paused = hold(p,s.base+s.api('/datasets/'+project.id+'/videos'),'POST',false);
  await paused.ready;
  try {
    await p.locator('input[type=file]').setInputFiles(project.mp4);
    await within(paused.started);
    assert.ok(await p.getByRole('button',{name:'New search'}).isDisabled());
    await p.route('**/auth/me',r=>r.fulfill({status:503,json:{}}),{times:1});
    await advance(p);
    await unavailable(p).waitFor();
    assert.match(await within(paused.failed), /abort|cancel|fail/i);
    assert(await tokenIn(p));
  } finally { paused.release(); await paused.done; }
}

async function datasetLifecycle(s, p, fixture) {
  const email = 'dataset-manager@example.test';
  const admin = auth(await login(s));
  const invite = await s.json('post', '/auth/invitations', 201, {headers: admin, data: {email, role:'dataset_admin'}});
  const manager = await s.json('post', '/auth/accept-invitation', 201, {data:{token:invite.token, full_name:'Dataset Manager', password:secret}});
  await open(s, p, '#/', manager.access_token);
  const title = 'Manager dataset';
  await p.getByRole('button', {name:'New dataset'}).click();
  assert.equal(await p.getByText(fixture.name, {exact:true}).count(), 0);
  await p.getByLabel('Name', {exact:true}).fill(title);
  const created = await holdDialogRequest(p, 'POST', '/datasets', 'Create dataset');
  await created();
  await head(p,title).waitFor();
  await p.getByText(/MP4 files only.*Tested profile/).waitFor();
  const datasetId = Number(p.url().split('/').pop());
  const base = '/datasets/' + datasetId;
  await s.call('get', base, 404, {headers:auth(await login(s,emailB))});
  const empty = await s.json('post',base+'/searches',202,{headers:admin,data:{prompt:'Before upload',adapter_name:'mock'}});
  await p.goto(s.base + '/#/workspace' + base + '/searches/' + empty.id);
  await p.getByText('No videos were queued',{exact:true}).waitFor();
  await p.goto(s.base + '/#/workspace' + base);
  await head(p,title).waitFor();
  const paths = ['first.mp4', 'second.mp4'].map(name => path.join(s.runtime,name));
  for (const destination of paths) await fs.copyFile(fixture.mp4,destination);
  await p.locator('input[type=file]').setInputFiles(paths);
  // Both multipart uploads include a real media probe before the list refresh.
  await p.getByText('second.mp4', {exact:true}).waitFor({timeout:30_000}).catch(async failure => {
    const alerts = await p.getByRole('alert').allTextContents();
    throw new Error('Second upload did not appear. ' + alerts.join(' '), {cause:failure});
  });
  const checksum = createHash('sha256').update(await fs.readFile(fixture.mp4)).digest('hex');
  const stored = await s.json('get',base+'/videos',200,{headers:admin});
  assert.deepEqual(stored.map(video => video.checksum_sha256),[checksum, checksum]);
  await p.getByRole('button',{name:'New search'}).click();
  await p.getByLabel('Describe the action').fill('A person waves.');
  await p.getByLabel('Short name').fill('Two videos');
  const keys = [];
  await p.route('**'+base+'/searches', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    keys.push(route.request().headers()['idempotency-key']);
    const response = await route.fetch();
    assert.equal(response.status(),202);
    await route.abort('failed');
  }, {times:1});
  await p.getByRole('button',{name:'Run search'}).click();
  await p.getByText('Search launch could not be confirmed',{exact:true}).waitFor();
  const [replay] = await Promise.all([
    p.waitForResponse(r => r.url().endsWith(base+'/searches') && r.request().method()==='POST'),
    p.getByRole('button',{name:'Retry starting search'}).click(),
  ]);
  assert.ok(keys[0]);
  assert.equal(replay.request().headers()['idempotency-key'],keys[0]);
  const history = await s.json('get',base+'/searches',200,{headers:admin});
  assert.equal(history.filter(search => search.title === 'Two videos').length,1);
  const result = await replay.json();
  assert.equal(result.total_videos,2);
  await head(p,'Waiting in the queue').waitFor();
  assert.equal(await p.locator('tbody tr').count(),2);
  await p.getByRole('button',{name:'Cancel search'}).click();
  await p.getByText('Canceled',{exact:true}).first().waitFor();
  await p.getByText('Search canceled',{exact:true}).waitFor();
  await p.getByText('2 canceled',{exact:true}).waitFor();
  assert.equal(await p.getByRole('button',{name:'Retry failed videos'}).count(),0);
  await p.goto(s.base + '/#/workspace' + base);
  await p.getByText('2 did not complete',{exact:true}).waitFor();
  await p.route(s.base+s.api('/searches/'+result.id),async route => {
    const response = await route.fetch();
    const detail = await response.json();
    detail.videos.forEach(row => { row.job_id = null; });
    detail.videos[1].error_message = null;
    await route.fulfill({ json: detail });
  },{times:1});
  await p.goto(s.base + '/#/workspace' + base + '/searches/' + result.id);
  await p.getByText('1 canceled · 1 did not complete',{exact:true}).waitFor();
  // Deterministic failed worker attempt beside a canceled row. Native retry only replaces failed jobs.
  const failed = result.videos[0].job_id;
  await dbEdit(s, "UPDATE processing_jobs SET status='failed', error_message='Synthetic worker failure' WHERE id=? AND status='canceled'",String(failed));
  await p.reload();
  await p.getByText('1 canceled · 1 failed · Synthetic worker failure',{exact:true}).waitFor();
  const [retried] = await Promise.all([
    p.waitForResponse(r => r.url().endsWith('/retry')),
    p.getByRole('button',{name:'Retry failed videos'}).click(),
  ]);
  const updated = await retried.json();
  assert.equal(updated.queued_videos,1);
  assert.notEqual(updated.videos[0].job_id,failed);
  assert.equal(updated.videos[1].job_id,result.videos[1].job_id);
  await s.worker();
  await p.getByText('Partial results',{exact:true}).waitFor();
  await p.getByText(/1 canceled\. Results from completed videos/).waitFor();
  await p.getByRole('link',{name:'Review candidates'}).click();
  await showReview(p);
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  assert.match(await p.locator('video').getAttribute('src'), /^blob:/);
  await p.waitForFunction(() => Math.abs(document.querySelector('video').currentTime - Number(document.querySelector('#bound-start').value)) < 0.1);
  const legend = p.getByRole('list',{name:'Video timeline legend'});
  const themeToggle = p.getByRole('button',{name:/Switch to .* theme/});
  for (let theme = 0; theme < 2; theme++) {
    for (const label of ['Selected','Accepted','Rejected','Unreviewed','Playback position']) {
      assert.ok(await legend.getByText(label,{exact:true}).isVisible());
    }
    assert.ok(await p.getByLabel('Bounds legend').getByText(/Model proposal/).isVisible());
    await themeToggle.click();
  }
  const previewButton = p.getByRole('button',{name:'Proposal preview',exact:true});
  await previewButton.click();
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  assert.match(await p.locator('video').getAttribute('src'), /^blob:/);
  const preview = await p.getByText(/ · Stored preview /).innerText();
  const currentStart = Number(await field(p,'start').inputValue());
  const candidates = await s.json('get','/searches/'+result.id+'/candidates',200,{headers:admin});
  const selected = candidates.find(row => row.start_seconds === currentStart);
  await p.waitForFunction(offset => {
    const clock = document.querySelector('.player__meta .tabular').textContent.split(':').map(Number);
    const seconds = clock.reduce((s, part) => s * 60 + part, 0);
    return Math.abs(seconds - (offset + document.querySelector('video').currentTime)) < .05;
  },selected.preview_start_seconds);
  const start = selected.preview_start_seconds >= 1 ? 0 : 11;
  assert.ok(start + 1 <= selected.preview_start_seconds || start >= selected.preview_end_seconds);
  await p.getByRole('checkbox',{name:'Go to the next unreviewed after a decision'}).uncheck();
  await field(p,'start').fill(String(start));
  await field(p,'end').fill(String(start + 1));
  await accept(p).click();
  await p.getByText(/Saved annotation · /).waitFor();
  const savedNote = await note(p).inputValue();
  await note(p).fill(savedNote + ' draft');
  await p.getByText(/Unsaved annotation · /).waitFor();
  await note(p).fill(savedNote);
  await p.getByText(/Saved annotation · /).waitFor();
  assert.equal(await p.getByText(/ · Stored preview /).innerText(),preview);
  await p.getByRole('button',{name:'Full video',exact:true}).click();
  await p.waitForFunction(t => Math.abs(document.querySelector('video').currentTime - t) < .1 &&
    document.querySelector('video').readyState >= 1,start);
  const all = await s.json('post',base+'/searches',202,{headers:admin,data:{prompt:'Both sources',adapter_name:'mock'}});
  await s.worker();
  await p.goto(s.base + '/#/workspace' + base + '/searches/' + all.id + '/review');
  await p.locator('.cand-list').getByText('first.mp4',{exact:true}).first().waitFor();
  await p.locator('.cand-list').getByText('second.mp4',{exact:true}).first().click();
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  assert.equal(await p.getByRole('combobox').count(),0);
  await p.goto(s.base + '/#/workspace' + base);
  await p.getByRole('link',{name:/Two videos/}).waitFor();
  await p.getByRole('button',{name:'Delete second.mp4'}).click();
  // Escape, a click outside or Cancel during the DELETE must not look like a canceled deletion.
  const deleted = await holdDialogRequest(p, 'DELETE', '/videos/', 'Delete video');
  await deleted();
  await p.getByText('second.mp4',{exact:true}).waitFor({state:'detached'});
  // The deleted row took its Delete button: focus goes to the Videos heading, not to the page.
  assert.equal(await p.evaluate(() => document.activeElement?.id), 'videos-heading');
  assert.equal((await s.json('get',base+'/videos',200,{headers:admin})).length,1);
  await p.goto(s.base + '/#/workspace/datasets/' + fixture.id);
  await p.getByRole('alert').waitFor();
  assert.equal(await p.locator('input[type=file]').count(),0);
  await p.goto(s.base + '/#/workspace' + base);
  await head(p,title).waitFor();
  await signOut(p).click();
  await signIn(p).waitFor();
  const privateReads = [];
  p.on('request',req => { if (new URL(req.url()).pathname === s.api(base)) privateReads.push(req.url()); });
  await uiLogin(p,emailB);
  await head(p,'Datasets').waitFor();
  await p.getByRole('link',{name:new RegExp(fixture.name)}).first().waitFor();
  assert.equal(new URL(p.url()).hash,'#/');
  assert.deepEqual(privateReads,[]);
  console.log('PASS dataset administrator membership, two uploads, native search history, cancel/retry, protected source/clip and deletion');
}

async function queueIsolation(s,fixture) {
  const token=await login(s);
  const search=await s.json('post','/datasets/'+fixture.id+'/searches',202,{
    headers:auth(token),data:{prompt:'Another search',adapter_name:'mock'}
  });
  await s.worker();
  const dataset=await makeFixtures(s);
  for (const hash of [fixture.hash+'/searches/'+search.id+'/review',dataset.review]) {
    await context(s,async(_,p)=>{
      await open(s,p,fixture.review,token);
      await reviewRows(p).first().click();
      await accept(p).click({trial:true});
      await note(p).fill('from other queue');
      const sent=defer(), release=defer(), done=defer();
      await p.route('**/annotation',async route=>{
        const reply=await route.fetch();
        sent.resolve(reply);
        await release.promise;
        try { await route.fulfill({response:reply}); } finally { done.resolve(); }
      },{times:1});
      await accept(p).click();
      try {
        assert.equal((await within(sent.promise)).status(),200);
        await p.evaluate(hash=>{location.hash=hash;},hash);
        await p.waitForFunction(()=>document.querySelector('#review-note')?.value==='');
        await accept(p).click({trial:true});
        await note(p).fill('other queue local edit');
      } finally {release.resolve();}
      await within(done.promise);
      await turns(p);
      assert.equal(await note(p).inputValue(),'other queue local edit');
      assert.equal(await p.getByRole('button',{name:/Clear decision/}).count(),0);
      assert.equal(await accept(p).isEnabled(),true);
      const [created]=await Promise.all([p.waitForResponse(r=>annotation(r.request())), accept(p).click()]);
      assert.equal(created.status(),200);
      assert.equal(created.request().headers()['if-none-match'],'*');
      assert.equal((await created.json()).annotation.note,'other queue local edit');
    });
    console.log('PASS other queue',hash);
  }
}

async function reviewRaces(s, fixture) {
  const token = await login(s);
  const credentials = {headers:auth(token)};
  const failures = [];
  const settlements = ['after commit','before commit','stale read','later override','failed save','overlap','failed replacement','confirmed clear'];
  for (const scenario of [...settlements,'clear','reapply','discard','loading']) {
    try {
      await context(s, async (_,p) => {
        const ready = () => p.waitForFunction(() => document.querySelector('.decide__btn--accept:enabled'));
        async function reopen() {
          await p.evaluate(() => { location.hash = '#/'; });
          await note(p).waitFor({state:'detached'});
          await p.evaluate(hash => { location.hash = hash; },fixture.review);
          await reviewRows(p).first().click();
        }
        const arrived = defer(), release = defer(), delivered = defer();
        if (scenario==='loading') {
          const writes = [];
          p.on('request',req=>{ if (annotation(req)) writes.push(req.postDataJSON()); });
          await p.route(url=>/\/candidates\/\d+$/.test(url.pathname),async route=>{
            arrived.resolve();
            await release.promise;
            await route.continue();
          },{times:1});
          try {
            await open(s,p,fixture.review,token);
            await within(arrived.promise);
            assert.ok(await note(p).isEnabled(),'Unreviewed note accepts input during detail read');
            await note(p).fill('typed before readiness');
            await note(p).blur();
            await p.keyboard.press('a');
            await p.keyboard.press('r');
            assert.ok(await p.getByText('Loading saved decision…',{exact:true}).isVisible());
            assert.equal(writes.length,0);
          } finally { release.resolve(); }
          await ready();
          const [response] = await Promise.all([p.waitForResponse(r=>annotation(r.request())),p.keyboard.press('r')]);
          assert.equal(response.status(),200);
          assert.deepEqual(writes.map(x=>[x.note,x.verdict]),[['typed before readiness','false_positive']]);
          return;
        }
        await open(s,p,fixture.review,token);
        await reviewRows(p).first().click();
        await ready();
        const id = (await p.locator('.facts dt').filter({hasText:'Candidate'}).locator('+ dd').innerText()).slice(1);
        const path = '/candidates/'+id+'/annotation';
        await s.call('delete',path,204,credentials);
        if (settlements.includes(scenario)) {
          const detail = path.replace('/annotation','');
          const before = ['before commit','stale read','failed save','confirmed clear'].includes(scenario);
          const clear = p.getByRole('button',{name:/Clear decision/});
          const clearing = scenario==='confirmed clear';
          const stale = scenario==='stale read';
          const draft = 'save across navigation';
          if (clearing || scenario==='later override') {
            await s.call('put',path,200,{...credentials,data:{verdict:'false_positive',note:'existing'}});
          }
          await reopen();
          await ready();
          await note(p).fill(draft);
          const writes = [];
          p.on('request',req=>{ if (req.url().endsWith(path)) writes.push(req.method()); });
          if (scenario==='failed replacement') {
            await p.evaluate(path=>{
              const send = window.fetch;
              window.fetch = async (url,options)=>{
                if (!url.endsWith(path)) return send(url,options);
                if (window.releaseFirst) {
                  window.fetch = send;
                  return Response.json({code:'UNAVAILABLE',message:'Second save unavailable'},{status:503});
                }
                await new Promise(resolve=>{ window.releaseFirst = resolve; });
                return send(url,options);
              };
            },path);
            await accept(p).click();
            await p.waitForFunction(()=>window.releaseFirst !== undefined);
            await reopen();
            await note(p).fill('newer unsaved edit');
            await accept(p).click();
            await p.getByRole('alert').getByText('Second save unavailable').waitFor();
            const [first] = await Promise.all([
              p.waitForResponse(r=>annotation(r.request())), p.evaluate(()=>window.releaseFirst()),
            ]);
            assert.equal(first.status(),200);
            await p.getByText('Your draft is preserved').waitFor();
            assert.equal(await note(p).inputValue(),'newer unsaved edit');
            assert.equal((await s.json('get',detail,200,credentials)).annotation.note,draft);
            assert.deepEqual(writes,['PUT']);
            return;
          }
          await p.route('**'+path,async route=>{
            if (before) {
              arrived.resolve();
              await release.promise;
            }
            if (scenario==='failed save') {
              await route.fulfill({status:503,json:{code:'UNAVAILABLE',message:'Save unavailable'}});
              delivered.resolve();
              return;
            }
            const result = await route.fetch();
            if (!before) {
              arrived.resolve();
              await release.promise;
            }
            await route.fulfill({response:result});
            delivered.resolve(result);
          },{times:1});
          let latest;
          try {
            await (clearing ? clear : accept(p)).click();
            await within(arrived.promise);
            if (scenario==='later override') {
              latest = await s.call('put',path,200,{...credentials,data:{verdict:'false_positive',note:'latest saved'}});
            }
            if (stale) {
              // Delay decoding a real detail response even if the request is subsequently aborted.
              await p.evaluate(path=>{
                const text = Response.prototype.text;
                Response.prototype.text = async function () {
                  const body = await text.call(this);
                  if (this.url.endsWith(path)) {
                    Response.prototype.text = text;
                    window.oldDecision = JSON.parse(body);
                    await new Promise(resolve=>{ window.releaseRead = resolve; });
                  }
                  return body;
                };
              },detail);
              await reopen();
              await p.waitForFunction(()=>window.releaseRead !== undefined);
              assert.equal(await p.evaluate(()=>window.oldDecision.annotation),null);
            } else {
              const [read] = await Promise.all([p.waitForResponse(r=>r.url().endsWith(detail)),reopen()]);
              const expected = latest ? 'latest saved' : clearing ? 'existing' : before ? null : draft;
              assert.equal((await read.json()).annotation?.note ?? null,expected);
              await p.getByText('Loading saved decision…',{exact:true}).waitFor({state:'hidden'});
              await p.keyboard.press('a');
              await p.keyboard.press('r');
              assert.equal(writes.length,1);
              if (scenario==='overlap') {
                await p.getByRole('button',{name:'Use my draft with this version'}).click();
                await note(p).fill('second generation');
                await p.getByRole('checkbox',{name:/Go to the next/}).uncheck();
                const [second] = await Promise.all([p.waitForResponse(r=>annotation(r.request())),accept(p).click()]);
                assert.equal(second.status(),200);
                latest = second;
                await ready();
              }
            }
          } finally {
            release.resolve();
            await within(delivered.promise);
          }
          const result = await delivered.promise;
          if (scenario==='failed save') {
            await p.getByRole('alert').getByText('Save unavailable').waitFor();
            await ready();
            assert.equal(await note(p).inputValue(),draft);
            assert.equal((await s.json('get',detail,200,credentials)).annotation,null);
            assert.deepEqual(writes,['PUT']);
            return;
          }
          assert.equal(result.status(),clearing ? 204 : 200);
          try {
            if (!clearing) await clear.waitFor();
            await ready();
          } finally { if (stale) await p.evaluate(()=>window.releaseRead()); }
          await turns(p);
          assert.equal(await p.getByText('Your draft is preserved').count(),0);
          assert.equal(await clear.count(),clearing ? 0 : 1);
          const expected = latest ? (await latest.json()).annotation.note : clearing ? '' : draft;
          assert.equal(await note(p).inputValue(),expected);
          await note(p).fill('confirmed edit');
          const [edit] = await Promise.all([p.waitForResponse(r=>annotation(r.request())),accept(p).click()]);
          const headers = edit.request().headers();
          if (clearing) assert.equal(headers['if-none-match'],'*');
          else assert.equal(headers['if-match'],(latest || result).headers().etag);
          assert.equal(edit.status(),200);
          assert.equal((await edit.json()).annotation.note,'confirmed edit');
          return;
        }
        await s.call('put',path,200,{...credentials,data:{verdict:'true_positive',note:'saved original'}});
        await reopen();
        await ready();
        await note(p).fill('original draft');
        if (scenario!=='clear') {
          await s.call('put',path,200,{...credentials,data:{verdict:'false_positive',note:'winning note'}});
        }
        await p.route('**'+path,async route=>{
          const response = await route.fetch();
          arrived.resolve(response.status());
          await release.promise;
          try { await route.fulfill({response}); } finally { delivered.resolve(); }
        },{times:1});
        try {
          await (scenario==='clear' ? p.getByRole('button',{name:/Clear decision/}) : accept(p)).click();
          assert.equal(await within(arrived.promise),scenario==='clear' ? 204 : 412);
          await reopen();
          if (scenario==='clear') {
            // The cleared row may expose the pre-clear draft on this visit.
            const discard = p.getByRole('button',{name:'Discard local draft'});
            await p.waitForFunction(()=>document.querySelector('.decide__btn--accept:enabled') ||
              [...document.querySelectorAll('button')].some(b=>b.textContent==='Discard local draft'));
            if (await discard.isVisible()) await discard.click();
          } else {
            await p.getByRole('button',{name:scenario==='discard' ? 'Discard local draft' : 'Use my draft with this version'}).click();
          }
          if (scenario!=='discard') await note(p).fill('newer local note');
        } finally { release.resolve(); }
        await within(delivered.promise);
        await turns(p);
        await reopen();
        await p.waitForFunction(()=>document.querySelector('#review-note') !== null);
        assert.equal(await note(p).inputValue(),scenario==='discard' ? 'winning note' : 'newer local note');
        assert.equal(await p.getByRole('button',{name:'Discard local draft'}).count(),0);
        if (scenario!=='discard') {
          const [response] = await Promise.all([
            p.waitForResponse(r=>annotation(r.request())), accept(p).click(),
          ]);
          assert.equal(response.status(),200);
          assert.equal(response.request().postDataJSON().note,'newer local note');
          assert.equal((await response.json()).annotation.note,'newer local note');
        }
        await s.call('delete',path,204,credentials);
      });
      console.log('PASS review race',scenario);
    } catch (error) {
      failures.push(scenario+': '+error.message);
      console.error('FAIL review race',scenario,error.message);
    }
  }
  // Suspend a real response across sign-out and a different account opening the same queue.
  await context(s, async (_,p)=>{
    await open(s,p,fixture.review,token);
    await reviewRows(p).first().click();
    await accept(p).click({trial:true});
    await note(p).fill('pending at logout');
    await p.evaluate(()=>{
      const text = Response.prototype.text;
      Response.prototype.text = async function () {
        const body = await text.call(this);
        if (this.url.endsWith('/annotation')) {
          Response.prototype.text = text;
          await new Promise(resolve=>{ window.finishOldSession = resolve; });
        }
        return body;
      };
    });
    const [saved] = await Promise.all([p.waitForResponse(r=>annotation(r.request())),accept(p).click()]);
    assert.equal(saved.status(),200);
    await p.waitForFunction(()=>window.finishOldSession !== undefined);
    await signOut(p).click();
    await signIn(p).waitFor();
    await uiLogin(p,emailB);
    await head(p,'Datasets').waitFor();
    await p.goto(s.base+'/'+fixture.review);
    await reviewRows(p).first().click();
    await p.getByText('This decision is read-only for your account.').waitFor();
    await p.evaluate(()=>window.finishOldSession());
    await turns(p);
    assert.equal(await p.getByText('Your draft is preserved').count(),0);
    assert.equal(await accept(p).count(),0);
    assert.equal(await p.getByRole('button',{name:/Clear decision/}).count(),0);
  });
  console.log('PASS pending write isolated across logout and account switch');
  assert.deepEqual(failures,[]);
  await queueIsolation(s,fixture);
}

async function reviewIntegrity(s, fixture) {
  const admin = await login(s);
  const member = await login(s,emailB);
  const peerEmail = 'review-peer@example.test';
  const invitation = await s.json('post','/auth/invitations',201,{
    headers:auth(admin),data:{email:peerEmail,role:'annotator'},
  });
  const peer = await s.json('post','/auth/accept-invitation',201,{
    data:{token:invitation.token,full_name:'Peer reviewer',password:secret},
  });
  await s.call('post','/datasets/'+fixture.id+'/members',201,{headers:auth(admin),data:{email:peerEmail}});

  // The browser holds an unreviewed draft. Deliver its PUT after the other member commits.
  for (const [actor,status] of [[admin,412],[peer.access_token,403]]) {
    await context(s, async (_,p) => {
      await open(s,p,fixture.review,actor);
      await note(p).fill('losing first draft');
      await p.getByRole('checkbox',{name:/Go to the next/}).uncheck();
      let winner, tag, candidatePath;
      await p.route('**/annotation',async route=>{
        const req = route.request();
        assert.equal(req.headers()['if-none-match'],'*');
        assert.equal(req.headers()['if-match'],undefined);
        candidatePath = new URL(req.url()).pathname.replace('/api/v1','').replace('/annotation','');
        const result = await s.call('put',candidatePath+'/annotation',200,{
          headers:{...auth(member),'If-None-Match':'*'},data:{verdict:'false_positive',note:'first winner'},
        });
        tag = result.headers().etag;
        assert.match(tag,/^"\d+"$/);
        winner = (await result.json()).annotation;
        await route.continue();
      },{times:1});
      let writes = 0;
      p.on('request',req=>{ if (req.method()==='PUT' && req.url().endsWith('/annotation')) writes++; });
      const [rejected] = await Promise.all([
        p.waitForResponse(r=>r.request().method()==='PUT' && r.url().endsWith('/annotation')), accept(p).click(),
      ]);
      assert.equal(rejected.status(),status);
      assert.equal(rejected.request().postDataJSON().note,'losing first draft');
      const error = await rejected.json();
      const recover = p.getByRole('button',{name:'Use my draft with this version'});
      if (status===403) {
        assert.equal(error.code,'REVIEW_FORBIDDEN');
        assert.equal(error.details.owner,winner.reviewer);
        await p.getByText('This decision is read-only for your account.').waitFor();
        assert.equal(await recover.count(),0);
      } else {
        assert.equal(error.code,'REVIEW_STALE_WRITE');
        assert.deepEqual(error.details.current,winner);
        await recover.click();
      }
      assert.equal(await note(p).inputValue(),'losing first draft');
      assert.equal(writes,1);
      const current = await s.call('get',candidatePath,200,{headers:auth(admin)});
      // The quoted review_version and the complete annotation (including ownership) must survive.
      assert.equal(current.headers().etag,tag);
      assert.deepEqual((await current.json()).annotation,winner);
      await s.call('delete',candidatePath+'/annotation',204,{headers:{...auth(admin),'If-Match':tag}});
    });
  }
  const [candidate] = await s.json('get','/searches/'+fixture.searchId+'/candidates',200,{headers:auth(admin)});
  const detail = '/candidates/'+candidate.id;
  const path = detail+'/annotation';
  const racers = [member,peer.access_token];
  const identities = await Promise.all(racers.map(token=>s.json('get','/auth/me',200,{headers:auth(token)})));
  const replies = await Promise.all(racers.map((token,i)=>fetch(s.base+s.api(path),{
    method:'PUT',headers:{...auth(token),'content-type':'application/json','If-None-Match':'*'},
    body:JSON.stringify({verdict:'true_positive',note:'parallel reviewer '+i}),
  })));
  assert.deepEqual(replies.map(r=>r.status).sort(),[200,403]);
  const index = replies.findIndex(r=>r.ok);
  const created = await replies[index].json();
  const denied = await replies[1-index].json();
  assert.equal(denied.code,'REVIEW_FORBIDDEN');
  assert.equal(denied.details.owner,identities[index].full_name);
  assert.equal(created.annotation.reviewer_user_id,identities[index].id);
  assert.equal(created.annotation.note,'parallel reviewer '+index);
  const confirmed = await s.call('get',detail,200,{headers:auth(admin)});
  const version = confirmed.headers().etag;
  assert.equal(version,replies[index].headers.get('etag'));
  assert.deepEqual((await confirmed.json()).annotation,created.annotation);
  await s.call('delete',path,204,{headers:{...auth(admin),'If-Match':version}});
  console.log('PASS parallel annotator creates: 200/403, winner identity and review version preserved');
  const save = (token, note, tag) => s.call('put',path,200,{
    headers:{...auth(token), ...(tag ? {'If-Match':tag} : {})},data:{verdict:'true_positive',note},
  });
  await context(s, async (_,p) => {
    const first = await save(member,'original owner');
    await p.route('**'+detail,async route=>{
      const response = await route.fetch();
      const headers = {...response.headers()};
      delete headers.etag;
      await route.fulfill({response,headers});
    },{times:1});
    await open(s,p,fixture.review,admin);
    await p.getByRole('tab',{name:/^Accepted/}).click();
    const reload = p.getByRole('button',{name:'Reload decision'});
    await reload.waitFor();
    assert.ok(await accept(p).isDisabled());
    await reload.click();
    await note(p).fill('my unsaved draft');
    await p.getByRole('checkbox',{name:/Go to the next/}).uncheck();
    await save(member,'newer saved note',first.headers().etag);
    const [stale] = await Promise.all([
      p.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(p).click(),
    ]);
    assert.equal(stale.status(),412);
    const recover = p.getByRole('button',{name:'Use my draft with this version'});
    await recover.waitFor();
    assert.equal(await note(p).inputValue(),'my unsaved draft');
    assert.ok(await accept(p).isDisabled());
    await recover.click();
    assert.equal((await s.json('get',detail,200,{headers:auth(admin)})).annotation.note,'newer saved note');
    await context(s, async (_,other) => {
      await open(s,other,fixture.review,member);
      await other.getByRole('tab',{name:/^Accepted/}).click();
      await note(other).fill('former owner draft');
      const [success] = await Promise.all([
        p.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(p).click(),
      ]);
      assert.equal(success.status(),200);
      const saved = await s.json('get',detail,200,{headers:auth(admin)});
      assert.equal(saved.annotation.note,'my unsaved draft');
      assert.equal(saved.annotation.reviewer,'Synthetic Administrator');
      const [denied] = await Promise.all([
        other.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(other).click(),
      ]);
      assert.equal(denied.status(),403);
      await other.getByText('This decision is read-only for your account.').waitFor();
      assert.equal(await note(other).inputValue(),'former owner draft');
      assert.equal(await other.getByRole('button',{name:'Use my draft with this version'}).count(),0);
      await other.getByRole('tab',{name:/^Unreviewed/}).click();
      await note(other).fill('sibling on the same video');
      await accept(other).click({trial:true});
    });
    for (const method of ['put','delete']) {
      const denied = await s.call(method,path,403,{headers:auth(member),
        ...(method==='put' ? {data:{verdict:'false_positive'}} : {})});
      assert.equal((await denied.json()).code,'REVIEW_FORBIDDEN');
    }
    await note(p).fill('draft after external clear');
    const beforeClear = await s.call('get',detail,200,{headers:auth(admin)});
    await s.call('delete',path,204,{headers:{...auth(admin),'If-Match':beforeClear.headers().etag}});
    const [removed] = await Promise.all([
      p.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(p).click(),
    ]);
    assert.equal((await removed.json()).details.current,null);
    await recover.click();
    assert.equal(await note(p).inputValue(),'draft after external clear');
    assert.equal((await s.json('get',detail,200,{headers:auth(admin)})).annotation,null);
    const [recreated] = await Promise.all([
      p.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(p).click(),
    ]);
    assert.equal(recreated.status(),200);
    assert.equal(recreated.request().headers()['if-match'],undefined);
    assert.equal(recreated.request().headers()['if-none-match'],'*');
    await p.getByRole('button',{name:/Clear decision/}).click();
    await p.getByText('Decision cleared. Candidate is unreviewed again.').waitFor({state:'attached'});
    assert.equal((await s.json('get',detail,200,{headers:auth(admin)})).annotation,null);
    await p.getByRole('tab',{name:/^All/}).click();
    await note(p).fill('first review draft');
    await p.route(url=>/\/candidates\/\d+$/.test(url.pathname),route=>route.fulfill({
      status:503,json:{code:'UNAVAILABLE',message:'Temporary read failure'},
    }),{times:1});
    await p.route('**/annotation',route=>route.fulfill({status:409,json:{
      code:'REVIEW_CONFLICT',message:'Concurrent first review',details:{current:null},
    }}),{times:1});
    await accept(p).click();
    const failedRead = p.getByRole('alert').filter({hasText:'Could not reload the saved decision'});
    await failedRead.waitFor();
    assert.equal(await note(p).inputValue(),'first review draft');
    assert.equal(await recover.count(),0);
    await failedRead.getByRole('button').click();
    await recover.waitFor();
    assert.equal(await note(p).inputValue(),'first review draft');
    await p.getByRole('button',{name:'Discard local draft'}).click();
    assert.equal(await note(p).inputValue(),'');
    await note(p).fill('ordinary access denial');
    await p.route('**/annotation',route=>route.fulfill({status:403,json:{
      code:'FORBIDDEN',message:'Dataset access denied',
    }}),{times:1});
    await accept(p).click();
    await p.getByRole('alert').getByText('Dataset access denied',{exact:false}).waitFor();
    assert.equal(await p.getByRole('button',{name:'Discard local draft'}).count(),0);
    assert.equal(await note(p).inputValue(),'ordinary access denial');
  });
  console.log('PASS candidate ownership, conditional conflict recovery, explicit override and clear');
  await reviewRaces(s, await makeFixtures(s));
}

async function annotatorAccess(s,p,fixture) {
  await open(s,p,fixture.hash,await login(s,emailB));
  await head(p,fixture.name).waitFor();
  assert.equal(await p.locator('input[type=file]').count(),0);
  assert.equal(await p.getByRole('button',{name:'New search'}).count(),0);
  await p.goto(s.base+'/'+fixture.review);
  await showReview(p);
  await p.getByRole('button',{name:'Reject candidate (R)',exact:true}).click();
  await p.getByText('Candidate rejected.',{exact:true}).waitFor({state:'attached'});
  await p.goto(s.base+'/#/export');
  await head(p,'You don’t have access to this page').waitFor();
  console.log('PASS annotator can review assigned candidates and cannot manage or export');
}

(async () => {
  scratch = await fs.mkdtemp(path.join(os.tmpdir(),'vlm-review-'));
  try {
    ffmpeg = (await run(python,['-c','import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'])).stdout.trim();
    const native = process.argv.includes("--webdriver");
    if (!native) browser = await launchBrowser();
    await withServer('auth', async s => {
      await accounts(s);
      const project = await makeFixtures(s);
      if (native) {
        const management = process.argv.includes('--management');
        const email = management ? 'native-manager@example.test' : emailB;
        if (management) {
          const invite = await s.json('post','/auth/invitations',201,{headers:auth(await login(s)),data:{email,role:'dataset_admin'}});
          await s.call('post','/auth/accept-invitation',201,{data:{token:invite.token,password:secret,full_name:'Native Manager'}});
        }
        return require('./webdriver.cjs')(s, project, email, secret, token => expire(s, token), management, {adminEmail:emailA, failJob:id => dbEdit(s, "UPDATE processing_jobs SET status='failed', error_message='Synthetic worker failure' WHERE id=? AND status='canceled'", String(id))});
      }
      if (process.argv.includes('--review-ux')) {
        const exportFixture = await makeFixtures(s);
        await context(s, (_,p)=>checkTimestamp(s,p,exportFixture));
        console.log('PASS authenticated dataset export ZIP and timestamp recovery');
        await context(s, (ctx,p)=>reviewCache(s,ctx,p,project));
        await context(s, (ctx,p)=>tabDrafts(s,ctx,p,project));
        await context(s, (_,p)=>pendingUpload(s,p,project));
        console.log('PASS new search blocked during upload and pending upload canceled on session interruption');
        await context(s, (_,p)=>datasetLifecycle(s,p,project));
        return;
      }
      const datasetUi = () => require('./dataset-ui.cjs').runDatasetUi({server:s, context:use => context(s,use),
        freshFixture:() => makeFixtures(s), open, login, uiLogin, auth, head, run, python, password:secret, emailA, emailB,
        holdDialogRequest});
      if (process.argv.includes('--dataset-ui')) return datasetUi();
      if (process.argv.includes('--session-refresh')) return sessionRefresh(s, project);
      if (process.argv.includes('--password-reset')) return passwordReset(s);
      if (process.argv.includes('--review-queues')) return queueIsolation(s, project);
      if (process.argv.includes('--review-races')) return reviewRaces(s, project);
      if (process.argv.includes('--review-integrity')) return reviewIntegrity(s, project);
      if (process.argv.includes('--beta')) {
        const { runBeta } = require('./beta.cjs');
        await runBeta({server:s, fixture:project, admin:await login(s), secondAdminSession:await login(s), annotator:await login(s,emailB),
          context:use => context(s,use), freshFixture:() => makeFixtures(s), open, ffmpeg, run, hold});
        return;
      }
      await reviewIntegrity(s,await makeFixtures(s));
      await context(s, (_,p)=>checkTimestamp(s,p,project));
      console.log('PASS reauthentication, pending save, SQLite and OpenLABEL');
      await context(s, (ctx,p)=>tabDrafts(s,ctx,p,project));
      await sessionRefresh(s, await makeFixtures(s));
      await passwordReset(s);
      await context(s, (_,p)=>pendingUpload(s,p,project));
      console.log('PASS pending upload canceled on heartbeat 503');
      await context(s, (_,p)=>datasetLifecycle(s,p,project));
      const fresh = await makeFixtures(s);
      await context(s, (_,p)=>boundary(s,p,fresh));
      console.log('PASS unedited Accept and Reject at video end');
      const assigned = await makeFixtures(s);
      await context(s, (_,p)=>annotatorAccess(s,p,assigned));
      await datasetUi();
    });
  } finally {
    await browser?.close();
    await fs.rm(scratch,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
