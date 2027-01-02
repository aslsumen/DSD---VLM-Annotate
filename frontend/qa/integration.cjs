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
async function start(label, extraEnv = {}) {
  const runtime = await fs.mkdtemp(path.join(scratch, label + '-'));
  const db = path.join(runtime, 'browser.db');
  const backend = path.join(src, 'backend');
  const env = { ...process.env, TMPDIR: runtime, VLM_DATABASE_URL: 'sqlite:///' + db, VLM_DATA_DIR: path.join(runtime, 'data'),
    VLM_AUTH_REQUIRED: 'true', VLM_API_TOKEN: '', VLM_AUTO_CREATE_SCHEMA: 'false',
    VLM_RATE_LIMIT_ENABLED: 'false',
    VLM_VLM_ADAPTER: 'mock', VLM_BOOTSTRAP_TOKEN: secret, PYTHONDONTWRITEBYTECODE: '1', ...extraEnv };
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
async function withServer(label, use, extraEnv) {
  const app = await start(label, extraEnv);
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
const FPS = 25; // frame rate of the synthetic review video
// mp4 is frame-accurate (review in frames); webm is not (review stays in seconds).
async function makeFixtures(s, format = 'mp4') {
  const mp4 = path.join(s.runtime, 'synthetic-720p.mp4');
  await run(ffmpeg, ['-y', '-v','error','-f','lavfi','-i','testsrc2=size=1280x720:rate=' + FPS,'-t','12','-c:v','libx264','-pix_fmt','yuv420p',mp4]);
  const webm = path.join(s.runtime, 'synthetic-360p.webm');
  if (format === 'webm') await run(ffmpeg, ['-y', '-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=' + FPS,'-t','12','-c:v','libvpx','-b:v','500k',webm]);
  // 'blocks': frame n carries n in 16 black/white blocks, so the browser can read back which frame it shows.
  const blocks = path.join(s.runtime, 'frame-blocks.mp4');
  if (format === 'blocks') {
    await run(ffmpeg, ['-y','-v','error','-f','lavfi','-i',
      'color=c=black:size=160x16:rate=' + FPS + ',format=gray,geq=lum=\'gte(mod(floor(N/pow(2,floor(X/10))),2),1)*219+16\',scale=640:64:flags=neighbor',
      '-frames:v','300','-c:v','libx264','-crf','12','-bf','2','-pix_fmt','yuv420p',blocks]);
  }
  const input = await fs.readFile(format === 'webm' ? webm : format === 'blocks' ? blocks : mp4);
  const name = 'QA dataset';
  const headers = auth(await login(s));
  const dataset = await s.json('post', '/datasets', 201, {headers, data: {name}});
  const base = '/datasets/' + dataset.id;
  await s.call('post', base + '/members', 201, {headers, data: {email: emailB}});
  await s.call('post', base + '/videos', 201, {
    headers, multipart: {file: format === 'webm'
      ? {name: 'synthetic-a.webm', mimeType:'video/webm', buffer:input}
      : {name: format === 'blocks' ? 'frame-blocks.mp4' : 'synthetic-a.mp4', mimeType:'video/mp4', buffer:input}},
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
// In the page: the player sits on the frame (or, in seconds mode, the time) shown in the Start field.
function startShown(fps) {
  const video = document.querySelector('video'), start = document.querySelector('#bound-start').value;
  const frames = /frame/i.test(document.querySelector('label[for=bound-start]').textContent);
  return frames ? Math.abs(video.currentTime - (Number(start) + 0.5) / fps) < 0.5 / fps : Math.abs(video.currentTime - Number(start)) < 0.1;
}
const accept = p => p.getByRole('button',{name:'Accept candidate (A)',exact:true});
const annotation = q => q.method() === 'PUT' && q.url().endsWith('/annotation');
const field = (p, name) => p.locator('#bound-' + name);
const note = p => p.locator('#review-note');
const unavailable = p => head(p,'Authentication unavailable');
const reviewRows = p => p.locator('ol.cand-list button');
const turns = p => p.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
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
  // Frame mode: whole frame numbers from 0 to 299 (12 s at 25 fps), the end on or after the start.
  assert.match(await p.locator('label[for=bound-start]').innerText(), /frame/i);
  for (const [start,end] of [['','30'],['5',''],['junk','30'],['-1','30'],['0','300'],['31','30'],['1.5','30'],['0','1e1'],['0x5','30']]) {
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
  // Frames 12..45 inclusive = [0.48 s, 1.84 s): the end is stored as the edge after the last frame.
  await field(p,'start').fill('12');
  await field(p,'end').fill('45');
  assert.ok(await accept(p).isEnabled());
  assert.equal(await p.locator('.field-error[role=alert]').count(),0);
  assert.equal(await p.evaluate(() => document.activeElement.id),'bound-end');
  await expire(s, token);
  await advance(p);
  await signIn(p).waitFor();
  await uiLogin(p);
  await waitNote(p,'Final note from the focus recovery check');
  assert.equal(await field(p,'start').inputValue(),'12');
  assert.equal(await field(p,'end').inputValue(),'45');
  const sent = p.waitForRequest(annotation);
  const committed = defer(), deliver = defer(), complete = defer();
  await p.route('**/annotation',async route => {
    try { const res = await route.fetch(); committed.resolve(res); await deliver.promise; await route.fulfill({response:res}); }
    finally { complete.resolve(); }
  },{times:1});
  await accept(p).click();
  const body = (await sent).postDataJSON();
  assert.deepEqual([body.corrected_start_seconds,body.corrected_end_seconds],[0.48,1.84]);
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
  assert.equal(await field(p,'start').inputValue(),'12');
  assert.equal(await field(p,'end').inputValue(),'45');
  await p.reload();
  await showReview(p);
  await reviewRows(p).first().click();
  assert.equal(await note(p).inputValue(),body.note);
  assert.equal(await field(p,'end').inputValue(),'45');
  const {stdout:row} = await run(python,['-c',
    'import sqlite3,json,sys; print(json.dumps(sqlite3.connect(sys.argv[1]).execute("select corrected_start_seconds,corrected_end_seconds,note from annotations where candidate_id=?",(sys.argv[2],)).fetchone()))',s.db,String(candidate.id)]);
  assert.deepEqual(JSON.parse(row),[0.48,1.84,body.note]);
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
  const datasetVerified = await run(python, [path.join(__dirname, 'verify-openlabel.py'), datasetZip, String(candidate.id), '0.48', '1.84', '12', '45']);
  assert.deepEqual(JSON.parse(datasetVerified.stdout).final,{start_seconds:0.48,end_seconds:1.84,start_frame:12,end_frame:45});
  const {stdout:datasetCheck} = await run(python,['-c',
    'import sys,zipfile,json,csv,io; z=zipfile.ZipFile(sys.argv[1]); m=json.loads(z.read("manifest.json")); r=list(csv.DictReader(io.StringIO(z.read("labels.csv").decode()))); print(json.dumps([m["dataset"],m["items"][0]["search"]["prompt"],"project" in m,r[0]["prompt"]]))',datasetZip]);
  assert.deepEqual(JSON.parse(datasetCheck),[{id:project.id,name:project.name},'A person stretches.',false,'A person stretches.']);
  await exportRow.getByRole('button', {name:'Delete', exact:true}).click();
  await p.getByText('No exports yet. Create one to download this dataset.', {exact:true}).waitFor();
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
  assert.deepEqual(item.final,{start_seconds:0.48,end_seconds:1.84,start_frame:12,end_frame:45});
  assert.equal(item.note,body.note);
  const verified = await run(python, [path.join(__dirname, 'verify-openlabel.py'), zipPath, String(legacyCandidate.id), '0.48', '1.84', '12', '45']);
  const {archived_clip_sha256, ...fields} = JSON.parse(verified.stdout);
  const clip = await s.call('get','/candidates/'+legacyCandidate.id+'/clip',200,credentials);
  const previewHash = createHash('sha256').update(await clip.body()).digest('hex');
  console.log('Legacy ZIP observation', JSON.stringify({...fields, archiveUsesProposalPreview:previewHash===archived_clip_sha256}));

}
// Exercise cookie-streamed playback against real protected media and disposable accounts.
async function reviewCache(s, ctx, p, project) {
  const blobs = [];
  p.on('request', req => { if (req.url().startsWith('blob:')) blobs.push(req.url()); });
  const mediaCookie = async () => (await ctx.cookies()).find(cookie => cookie.name === 'vlm_media');
  await clock(p);
  const admin = await login(s);
  await review(s,p,project,admin);
  const ready = () => p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  const source = p.getByRole('button',{name:'Source video',exact:true});
  const clip = p.getByRole('button',{name:'Proposal preview',exact:true});
  await ready();
  // The media cookie is the caller's own session token, HttpOnly and never readable from the page.
  const cookie = await mediaCookie();
  assert.equal(cookie?.value,admin);
  assert.equal(cookie.httpOnly,true);
  assert.equal(cookie.sameSite,'Strict');
  assert.equal(await p.evaluate(() => document.cookie.includes('vlm_media')),false);
  const firstUrl = await p.locator('video').getAttribute('src');
  assert.match(firstUrl,/^\/api\/v1\/videos\/\d+\/stream$/);
  await clip.click();
  await ready();
  assert.match(await p.locator('video').getAttribute('src'),/^\/api\/v1\/candidates\/\d+\/clip$/);
  await source.click();
  await ready();
  assert.equal(await p.locator('video').getAttribute('src'),firstUrl);
  await reviewRows(p).nth(1).click();
  await ready();
  await note(p).fill('Cache expiry draft');
  await expire(s,admin);
  await advance(p);
  await signIn(p).waitFor();
  await uiLogin(p);
  await waitNote(p,'Cache expiry draft');
  await ready();
  await p.getByRole('tab',{name:/^Unreviewed/}).click();
  await reviewRows(p).nth(1).click();
  const successor = await reviewRows(p).nth(2).innerText();
  await p.getByRole('checkbox',{name:'Auto-advance to next unreviewed'}).uncheck();
  await accept(p).click();
  await p.waitForFunction(expected => document.querySelector('.cand.is-current')?.innerText === expected,successor);
  const other = await ctx.newPage();
  await open(s,other,'#/');
  const replacement = await login(s,emailB);
  await storage(other,replacement);
  await head(p,'Datasets').waitFor();
  await p.goto(s.base+'/'+project.review);
  await ready();
  // The new account's playback authenticates with its own cookie, minted from its own bearer token.
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 2);
  assert.equal((await mediaCookie())?.value,replacement);
  assert.deepEqual(blobs,[]);
  console.log('PASS media cookie playback, source/clip switching, expiry, draft recovery, filtered successor and fresh account media');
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
    // Frame mode: the end is the last frame, so the last frame of the video at its end.
    assert.equal(Number(await field(p,'end').inputValue()), video.frame_count - 1);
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


// What the browser really shows: draw the paused video to a canvas and read the frame number back.
const shownFrame = p => p.evaluate(() => {
  const video = document.querySelector('video');
  const canvas = document.createElement('canvas');
  canvas.width = 640; canvas.height = 64;
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  ctx.drawImage(video, 0, 0, 640, 64);
  let frame = 0;
  for (let bit = 0; bit < 16; bit++) if (ctx.getImageData(bit * 40 + 20, 32, 1, 1).data[0] > 128) frame |= 1 << bit;
  return frame;
});
const readout = p => p.locator('#frame-readout');
const readoutFrame = async p => Number(await readout(p).getAttribute('data-frame'));
async function settledOn(p, frame) {
  await p.waitForFunction(n => document.querySelector('#frame-readout')?.dataset.frame === String(n) &&
    !document.querySelector('video').seeking, frame);
  assert.equal(await shownFrame(p), frame, 'the picture is frame ' + frame);
  assert.ok(Math.abs(await p.evaluate(() => document.querySelector('video').currentTime) - (frame + 0.5) / FPS) < 0.5 / FPS);
}

// Frame mode in the browser: stepping, setting bounds from the picture, and the saved result.
async function frameReview(s, p, project) {
  const token = await login(s);
  await review(s, p, project, token);
  await readout(p).waitFor();
  await p.waitForFunction(() => document.querySelector('#frame-readout').dataset.frame !== '');
  const start = Number(await field(p,'start').inputValue());
  // Selecting a candidate lands on its start frame (not the one before it).
  await settledOn(p, start);
  assert.match(await readout(p).innerText(), new RegExp('Frame\\s+' + start + '\\s*/\\s*300'));
  assert.equal(await p.locator('label[for=bound-end]').innerText(), 'End (last frame)');

  // "." x7 shows frame start+7; rapid presses must not lose steps.
  for (let k = 0; k < 7; k++) await p.keyboard.press('.');
  await settledOn(p, start + 7);
  for (let k = 0; k < 3; k++) await p.keyboard.press(',');
  await settledOn(p, start + 4);
  await p.keyboard.press('Shift+.');
  await settledOn(p, start + 14);
  await p.keyboard.press('Shift+,');
  await settledOn(p, start + 4);

  // Set start / set end from the picture; the end is the last included frame.
  await p.keyboard.press('[');
  assert.equal(await field(p,'start').inputValue(), String(start + 4));
  await p.keyboard.press('Shift+.');
  await settledOn(p, start + 14);
  await p.keyboard.press(']');
  assert.equal(await field(p,'end').inputValue(), String(start + 14));
  await p.getByText(/· 11 frames · 0\.44 s/).waitFor();

  // Steppers and handles move by one frame, ten with Shift.
  await p.getByRole('button',{name:'start plus one frame'}).click();
  assert.equal(await field(p,'start').inputValue(), String(start + 5));
  await p.getByRole('button',{name:'start minus one frame'}).click({modifiers:['Shift']});
  assert.equal(await field(p,'start').inputValue(), String(Math.max(0, start - 5)));
  await field(p,'start').fill(String(start + 4));
  await p.getByRole('slider',{name:'Event end'}).focus();
  await p.keyboard.press('ArrowLeft');
  assert.equal(await field(p,'end').inputValue(), String(start + 13));
  await p.keyboard.press('Shift+ArrowRight');
  assert.equal(await field(p,'end').inputValue(), String(start + 23));
  await p.keyboard.press('ArrowLeft');
  await p.keyboard.press('Shift+ArrowLeft');
  assert.equal(await field(p,'end').inputValue(), String(start + 12));
  // Never below one frame.
  await p.getByRole('slider',{name:'Event start'}).focus();
  await p.keyboard.press('Shift+ArrowRight');
  assert.equal(await field(p,'start').inputValue(), String(start + 12));
  await field(p,'start').fill(String(start + 4));

  // With the video focused the arrows step frames instead of skipping seconds.
  await p.evaluate(() => document.querySelector('video').focus());
  await p.keyboard.press('ArrowRight');
  await settledOn(p, start + 15);
  await p.keyboard.press('ArrowLeft');
  await p.keyboard.press('Shift+ArrowLeft');
  await settledOn(p, start + 4);
  await p.getByRole('button',{name:'Next frame'}).click();
  await settledOn(p, start + 5);
  await p.getByRole('button',{name:'Previous frame'}).click({modifiers:['Shift']});
  await settledOn(p, Math.max(0, start - 5));

  // Clip view shows no frame number; a frame key moves to the full video at the same moment first.
  await p.getByRole('button',{name:'Proposal preview',exact:true}).click();
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1 && /\/clip$/.test(document.querySelector('video').src));
  assert.equal(await readout(p).count(), 0);
  await p.keyboard.press('.');
  await p.waitForFunction(() => /\/stream$/.test(document.querySelector('video')?.currentSrc ?? ''));
  await readout(p).waitFor();
  await p.waitForFunction(() => document.querySelector('#frame-readout').dataset.frame !== '');
  const resumed = await readoutFrame(p);
  assert.ok(resumed > 0 && !(await p.evaluate(() => document.querySelector('video').seeking)));
  assert.equal(await shownFrame(p), resumed);

  // Save frames start+4 .. start+13; the picture at the saved start frame is that frame.
  await field(p,'start').fill(String(start + 4));
  await field(p,'end').fill(String(start + 13));
  const sent = p.waitForRequest(annotation);
  await accept(p).click();
  const body = (await sent).postDataJSON();
  assert.deepEqual([body.corrected_start_seconds, body.corrected_end_seconds],
    [Number(((start + 4) / FPS).toFixed(3)), Number(((start + 14) / FPS).toFixed(3))]);
  await p.getByText('Candidate accepted.',{exact:true}).waitFor({state:'attached'});
  await p.reload();
  await showReview(p);
  await reviewRows(p).first().click();
  await p.waitForFunction(() => document.querySelector('#bound-start')?.value !== undefined);
  assert.equal(await field(p,'start').inputValue(), String(start + 4));
  assert.equal(await field(p,'end').inputValue(), String(start + 13));
  await settledOn(p, start + 4);
  // The export carries the frame numbers the reviewer saw.
  const headers = auth(token);
  const created = await s.json('post','/datasets/' + project.id + '/exports',202,{headers,data:{include_unreviewed:false}});
  await s.worker();
  const zip = path.join(s.runtime,'frames.zip');
  await fs.writeFile(zip, await (await s.call('get','/exports/' + created.export.id + '/download',200,{headers})).body());
  const {stdout} = await run(python,['-c','import sys,zipfile,json; m=json.loads(zipfile.ZipFile(sys.argv[1]).read("manifest.json")); print(json.dumps([m["schema_version"],[[i["final"],i["video"]["frame_count"]] for i in m["items"]]]))',zip]);
  const [version, items] = JSON.parse(stdout);
  assert.equal(version, '1.2');
  assert.deepEqual(items.map(([final]) => [final.start_frame, final.end_frame]), [[start + 4, start + 13]]);
  assert.equal(items[0][1], 300);

  // An untouched candidate stays untouched even though its 0.5 s proposal is not on frame edges.
  await reviewRows(p).nth(1).click();
  await p.waitForFunction(id => document.querySelector('#bound-start') && !document.querySelector('#bound-start').disabled, null);
  const proposals = await s.json('get','/searches/' + project.searchId + '/candidates',200,{headers});
  const plain = proposals.find(c => !c.annotation);
  assert.notEqual(Math.round(plain.start_seconds * FPS) / FPS, plain.start_seconds, 'fixture needs an off-edge proposal');
  const untouched = p.waitForRequest(annotation);
  await p.getByRole('button',{name:'Reject candidate (R)',exact:true}).click();
  const sentUntouched = (await untouched).postDataJSON();
  assert.equal('corrected_start_seconds' in sentUntouched, false);
  const record = await (await p.waitForResponse(r => annotation(r.request()))).json().catch(() => null);
  const after = (await s.json('get','/searches/' + project.searchId + '/candidates',200,{headers})).find(c => c.id === plain.id);
  assert.equal(after.annotation.corrected_start_seconds, null);
  console.log('PASS frame review: stepping, set start/end, handles, clip view and saved frames', JSON.stringify({start, record: record ? 'seen' : 'late'}));
}

// Videos without a frame index (webm) keep the seconds interface unchanged.
// Frames | Seconds toggle on a frame-accurate video: the readouts switch, the choice sticks, and a save
// made in seconds still lands on whole frames (the server snaps it).
async function unitToggle(s, p, project) {
  const token = await login(s);
  await review(s, p, project, token);
  await readout(p).waitFor();
  const unit = name => p.locator('#unit-' + name);
  assert.equal(await unit('frames').getAttribute('aria-pressed'), 'true', 'frames is the default');
  const frames = [await field(p,'start').inputValue(), await field(p,'end').inputValue()];

  await unit('seconds').click();
  await readout(p).waitFor({state:'detached'});
  assert.equal(await p.locator('label[for=bound-start]').innerText(), 'Start (seconds)');
  assert.equal(await p.getByRole('button',{name:'start plus half a second'}).count(), 1);
  assert.equal(await p.locator('#set-start-frame').count(), 0);
  // Switching alone changes nothing: no draft, nothing adjusted, no Reset.
  assert.equal(await p.getByRole('button',{name:'Reset',exact:true}).count(), 0);
  assert.equal(await p.getByText(/Unsaved bounds/).count(), 0);
  // Frame keys do nothing in seconds mode.
  const before = [await field(p,'start').inputValue(), await field(p,'end').inputValue()];
  for (const key of [',', '.', '[', ']']) await p.keyboard.press(key);
  assert.deepEqual([await field(p,'start').inputValue(), await field(p,'end').inputValue()], before);
  // The choice is kept for the next visit.
  await p.reload();
  await showReview(p);
  assert.equal(await unit('seconds').getAttribute('aria-pressed'), 'true');
  await p.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);

  // Save 0.5 .. 1.9 typed in seconds: stored as the frames it names (13..47 at 25 fps).
  await field(p,'start').fill('0.5');
  await field(p,'end').fill('1.9');
  const sent = p.waitForRequest(annotation);
  await accept(p).click();
  const body = (await sent).postDataJSON();
  assert.deepEqual([body.corrected_start_seconds, body.corrected_end_seconds], [0.5, 1.9]);
  await p.getByText('Candidate accepted.',{exact:true}).waitFor({state:'attached'});
  const saved = (await s.json('get','/searches/' + project.searchId + '/candidates',200,{headers:auth(token)}))
    .find(c => c.annotation?.corrected_start_seconds != null);
  assert.deepEqual([saved.annotation.corrected_start_seconds, saved.annotation.corrected_end_seconds], [0.52, 1.92]);
  await p.reload();
  await showReview(p);
  await reviewRows(p).first().click();
  await p.waitForFunction(() => Number(document.querySelector('#bound-end')?.value) > 0);
  assert.equal(await unit('seconds').getAttribute('aria-pressed'), 'true');
  assert.deepEqual([await field(p,'start').inputValue(), await field(p,'end').inputValue()], ['0.52', '1.92']);
  assert.equal(await p.getByText(/Unsaved bounds/).count(), 0);
  await unit('frames').click();
  await readout(p).waitFor();
  assert.deepEqual([await field(p,'start').inputValue(), await field(p,'end').inputValue()], ['13', '47']);
  assert.equal(await p.getByText(/Unsaved bounds/).count(), 0);
  console.log('PASS Frames | Seconds toggle: readouts, persistence, and a seconds save snapped to frames', JSON.stringify({typed:[0.5,1.9], stored:[0.52,1.92], frames:[13,47], before:frames}));
}
async function secondsReview(s, p, project) {
  const token = await login(s);
  await review(s, p, project, token);
  assert.equal(await p.locator('label[for=bound-start]').innerText(), 'Start (seconds)');
  assert.equal(await readout(p).count(), 0);
  await p.getByRole('button',{name:'start plus half a second'}).waitFor();
  const before = Number(await field(p,'start').inputValue());
  await p.getByRole('button',{name:'start plus half a second'}).click();
  assert.equal(Number(await field(p,'start').inputValue()), before + 0.5);
  for (const key of ['.', ',', '[', ']']) await p.keyboard.press(key);
  assert.equal(Number(await field(p,'start').inputValue()), before + 0.5);
  await field(p,'start').fill('0,137');
  await field(p,'end').fill('1.843');
  const sent = p.waitForRequest(annotation);
  await accept(p).click();
  const body = (await sent).postDataJSON();
  assert.deepEqual([body.corrected_start_seconds, body.corrected_end_seconds], [0.137, 1.843]);
  await p.getByText('Candidate accepted.',{exact:true}).waitFor({state:'attached'});
  await p.reload();
  await showReview(p);
  await reviewRows(p).first().click();
  assert.equal(await field(p,'start').inputValue(), '0.137');
  assert.equal(await field(p,'end').inputValue(), '1.843');
  console.log('PASS seconds mode is unchanged for a video without a frame index');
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
  assert.equal(await p.locator('tbody tr:not(.stage-detail-row)').count(),2);
  await p.getByRole('button',{name:'Cancel search'}).click();
  await p.getByText('Canceled',{exact:true}).first().waitFor();
  await p.getByText('Search canceled',{exact:true}).waitFor();
  await p.getByText('2 canceled',{exact:true}).waitFor();
  assert.equal(await p.getByRole('button',{name:'Retry canceled'}).count(),1);
  assert.equal(await p.getByRole('button',{name:'Retry failed videos'}).count(),0);
  await p.goto(s.base + '/#/workspace' + base);
  // Dataset history shows Canceled too (old ownership-era "did not complete" is gone).
  await p.getByText('2 canceled',{exact:true}).waitFor();
  assert.equal(await p.getByText('2 did not complete',{exact:true}).count(),0);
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
    p.getByRole('button',{name:'Retry failed & canceled'}).click(),
  ]);
  const updated = await retried.json();
  // Phase 4 retry re-opens both failed and canceled videos (independent of the old
  // owner-based retry that left canceled rows stopped).
  assert.equal(updated.queued_videos,2);
  assert.notEqual(updated.videos[0].job_id,failed);
  assert.notEqual(updated.videos[1].job_id,result.videos[1].job_id);
  // Stop the second replacement before the worker runs so the first can still
  // demonstrate a real partial-results state and stage detail.
  await s.call('post','/jobs/'+updated.videos[1].job_id+'/cancel',200,{headers:admin});
  await s.worker();
  await p.reload();
  await p.getByText('Partial results',{exact:true}).waitFor();
  await p.getByText(/1 canceled\. Results from completed videos/).waitFor();
  // Per-video stage detail: expandable, recorded for the finished video, no extra table row while collapsed.
  const stagesButton = p.getByRole('button',{name:'Stages',exact:true}).first();
  assert.equal(await stagesButton.getAttribute('aria-expanded'),'false');
  await stagesButton.click();
  assert.equal(await p.getByRole('button',{name:'Hide stages'}).getAttribute('aria-expanded'),'true');
  const stageList = p.getByRole('list',{name:'Processing stages'});
  await stageList.waitFor();
  for (const stage of ['queued','analyzing','finalizing','clips']) await stageList.locator('[data-stage='+stage+'][data-state=done], [data-stage='+stage+'][data-state=skipped]').waitFor();
  assert.equal(await p.locator('tbody tr:not(.stage-detail-row)').count(),2);
  await p.getByRole('button',{name:'Hide stages'}).click();
  assert.equal(await stageList.count(),0);
  await p.getByRole('link',{name:'Review candidates'}).click();
  await showReview(p);
  await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
  assert.match(await p.locator('video').getAttribute('src'), /^\/api\/v1\/videos\/\d+\/stream$/);
  await p.waitForFunction(startShown,FPS);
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
  assert.match(await p.locator('video').getAttribute('src'), /^\/api\/v1\/candidates\/\d+\/clip$/);
  const preview = await p.getByText(/ · Stored preview /).innerText();
  const currentStart = Number(await field(p,'start').inputValue());
  const candidates = await s.json('get','/searches/'+result.id+'/candidates',200,{headers:admin});
  const selected = candidates.find(row => Math.round(row.start_seconds * FPS) === currentStart);
  await p.waitForFunction(offset => {
    const clock = document.querySelector('.player__meta .tabular').textContent.split(':').map(Number);
    const seconds = clock.reduce((s, part) => s * 60 + part, 0);
    return Math.abs(seconds - (offset + document.querySelector('video').currentTime)) < .05;
  },selected.preview_start_seconds);
  const start = selected.preview_start_seconds >= 1 ? 0 : 11;
  assert.ok(start + 1 <= selected.preview_start_seconds || start >= selected.preview_end_seconds);
  await p.getByRole('checkbox',{name:'Auto-advance to next unreviewed'}).uncheck();
  await field(p,'start').fill(String(start * FPS));
  await field(p,'end').fill(String((start + 1) * FPS - 1));
  await accept(p).click();
  await p.getByText(/Saved bounds · /).waitFor();
  const savedNote = await note(p).inputValue();
  await note(p).fill(savedNote + ' draft');
  await p.getByText(/ · Unsaved note/).waitFor();
  assert.equal(await p.getByText(/Unsaved bounds/).count(),0);
  await note(p).fill(savedNote);
  await p.getByText(/Saved bounds · /).waitFor();
  assert.equal(await p.getByText(/Unsaved note/).count(),0);
  await field(p,'start').fill(String(start * FPS + 1));
  await p.getByText(/Unsaved bounds · /).waitFor();
  assert.equal(await p.getByText(/Unsaved note/).count(),0);
  await field(p,'start').fill(String(start * FPS));
  await p.getByText(/Saved bounds · /).waitFor();
  assert.equal(await p.getByText(/ · Stored preview /).innerText(),preview);
  await p.getByRole('button',{name:'Source video',exact:true}).click();
  // The start frame's centre, a hair into the second the bound names.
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
                await p.getByRole('checkbox',{name:/Auto-advance/}).uncheck();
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
    // Independent annotations: the previous account's saved verdict must not be
    // projected to the next account as a read-only decision or stale draft.
    await p.waitForFunction(()=>document.querySelector('#review-note') !== null);
    assert.equal(await p.getByText('This decision is read-only for your account.').count(),0);
    assert.notEqual(await note(p).inputValue(),'pending at logout');
    await p.evaluate(()=>window.finishOldSession());
    await turns(p);
    assert.equal(await p.getByText('Your draft is preserved').count(),0);
    assert.notEqual(await note(p).inputValue(),'pending at logout');
    assert.equal(await p.getByRole('button',{name:/Clear decision/}).count(),0);
  });
  console.log('PASS pending write isolated across logout and account switch (independent annotations)');
  assert.deepEqual(failures,[]);
  await queueIsolation(s,fixture);
}

async function reviewIntegrity(s, fixture) {
  const admin = await login(s);
  const member = await login(s,emailB);
  const admin2 = await login(s);
  const peerEmail = 'review-peer@example.test';
  const invitation = await s.json('post','/auth/invitations',201,{
    headers:auth(admin),data:{email:peerEmail,role:'annotator'},
  });
  const peer = await s.json('post','/auth/accept-invitation',201,{
    data:{token:invitation.token,full_name:'Peer reviewer',password:secret},
  });
  await s.call('post','/datasets/'+fixture.id+'/members',201,{headers:auth(admin),data:{email:peerEmail}});
  const all = await s.json('get','/searches/'+fixture.searchId+'/candidates',200,{headers:auth(admin)});
  assert.ok(all.length > 1, 'fixture needs multiple candidates');
  const memberId = (await s.json('get','/auth/me',200,{headers:auth(member)})).id;
  const adminId = (await s.json('get','/auth/me',200,{headers:auth(admin)})).id;

  // Independent rows: member reviews every candidate; the admin browser must see
  // them all as unreviewed, accept one for the admin's own row, and clearing the
  // admin's row must leave the member's decisions intact.
  for (const candidate of all) {
    await s.call('put','/candidates/'+candidate.id+'/annotation',200,{
      headers:{...auth(member),'If-None-Match':'*'},data:{verdict:'false_positive',note:'member first'},
    });
  }
  let targetId;
  await context(s, async (_,p) => {
    await open(s,p,fixture.review,admin);
    await reviewRows(p).first().click();
    await p.waitForFunction(()=>document.querySelector('#review-note') !== null);
    assert.equal(await note(p).inputValue(),'');
    assert.equal(await p.getByText('This decision is read-only for your account.').count(),0);
    // Keep the same candidate selected after saving, then clear the admin's row.
    await p.getByRole('checkbox',{name:/Auto-advance/}).uncheck();
    await note(p).fill('admin independent');
    const [decision] = await Promise.all([
      p.waitForResponse(r=>r.request().method()==='PUT' && r.url().endsWith('/annotation')), accept(p).click(),
    ]);
    assert.equal(decision.status(),200);
    const targetPath = new URL(decision.url()).pathname;
    targetId = Number(targetPath.match(/\/candidates\/(\d+)\/annotation$/)[1]);
    const saved = await decision.json();
    assert.equal(saved.annotation.note,'admin independent');
    assert.equal(saved.annotation.reviewer_user_id,adminId);
    const adminView = await s.json('get','/candidates/'+targetId,200,{headers:auth(admin)});
    assert.equal(adminView.annotation.note,'admin independent');
    const memberView = await s.json('get','/candidates/'+targetId,200,{headers:auth(member)});
    assert.equal(memberView.annotation.note,'member first');
    assert.equal(memberView.annotation.verdict,'false_positive');
    assert.equal(memberView.annotation.reviewer_user_id,memberId);
    assert.notEqual(adminView.annotation.reviewer_user_id,memberId);

    const [cleared] = await Promise.all([
      p.waitForResponse(r=>r.request().method()==='DELETE' && r.url().endsWith('/annotation')),
      p.getByRole('button',{name:/Clear decision/}).click(),
    ]);
    assert.equal(cleared.status(),204);
    await p.getByText('Decision cleared. Candidate is unreviewed again.').waitFor({state:'attached'});
    assert.equal((await s.json('get','/candidates/'+targetId,200,{headers:auth(admin)})).annotation,null);
    assert.equal((await s.json('get','/candidates/'+targetId,200,{headers:auth(member)})).annotation.note,'member first');
  });
  for (const candidate of all) {
    await s.call('delete','/candidates/'+candidate.id+'/annotation',204,{headers:auth(member)});
  }
  for (const candidate of all) {
    assert.equal((await s.json('get','/candidates/'+candidate.id,200,{headers:auth(admin)})).annotation,null);
    assert.equal((await s.json('get','/candidates/'+candidate.id,200,{headers:auth(member)})).annotation,null);
  }
  console.log('PASS independent reviewer rows: no cross-user leak, clear keeps the other row');

  // Two annotators' first saves on the same candidate both succeed independently.
  const path = '/candidates/'+targetId+'/annotation';
  const detail = '/candidates/'+targetId;
  const racers = [member,peer.access_token];
  const identities = await Promise.all(racers.map(token=>s.json('get','/auth/me',200,{headers:auth(token)})));
  const replies = await Promise.all(racers.map((token,i)=>fetch(s.base+s.api(path),{
    method:'PUT',headers:{...auth(token),'content-type':'application/json','If-None-Match':'*'},
    body:JSON.stringify({verdict:'true_positive',note:'parallel reviewer '+i}),
  })));
  assert.deepEqual(replies.map(r=>r.status).sort(),[200,200]);
  const replyTags = replies.map(r=>r.headers.get('etag'));
  for (const [index, response] of replies.entries()) {
    const created = await response.json();
    assert.equal(created.annotation.reviewer_user_id,identities[index].id);
    assert.equal(created.annotation.note,'parallel reviewer '+index);
    const own = await s.json('get',detail,200,{headers:auth(racers[index])});
    assert.equal(own.annotation.note,'parallel reviewer '+index);
  }
  const adminAfterParallel = await s.json('get',detail,200,{headers:auth(admin)});
  assert.equal(adminAfterParallel.annotation,null);
  for (const [index, token] of racers.entries()) {
    assert.ok(replyTags[index]);
    await s.call('delete',path,204,{headers:{...auth(token),'If-Match':replyTags[index]}});
    assert.equal((await s.json('get',detail,200,{headers:auth(token)})).annotation,null);
  }
  console.log('PASS parallel annotator creates: 200/200, independent rows preserved');

  // Same-user stale edit, draft preservation/recovery and clear/recreate race.
  const save = (token, note, tag) => s.call('put',path,200,{
    headers:{...auth(token), ...(tag ? {'If-Match':tag} : {})},data:{verdict:'true_positive',note},
  });
  const first = await save(admin,'original owner');
  await context(s, async (_,p) => {
    await p.route('**'+detail,async route=>{
      const response = await route.fetch();
      const headers = {...response.headers()};
      delete headers.etag;
      await route.fulfill({response,headers});
    },{times:1});
    await open(s,p,fixture.review,admin);
    await p.getByRole('tab',{name:/^Accepted/}).click();
    await reviewRows(p).first().click();
    const reload = p.getByRole('button',{name:'Reload decision'});
    await reload.waitFor();
    assert.ok(await accept(p).isDisabled());
    await reload.click();
    await note(p).fill('my unsaved draft');
    await p.getByRole('checkbox',{name:/Auto-advance/}).uncheck();
    await save(admin2,'newer saved note',first.headers().etag);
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

    // A different reviewer never sees the admin's accepted decision in their list.
    await context(s, async (_,other)=>{
      await open(s,other,fixture.review,member);
      await other.getByRole('tab',{name:/^Accepted/}).click();
      await turns(other);
      assert.equal(await other.locator('ol.cand-list li').count(),0);
      assert.equal(await other.getByText('This decision is read-only for your account.').count(),0);
      assert.equal((await s.json('get',detail,200,{headers:auth(member)})).annotation,null);
    });

    // External clear of the admin's own row -> stale PUT -> recovery recreates its own row.
    await note(p).fill('draft after external clear');
    const beforeClear = await s.call('get',detail,200,{headers:auth(admin)});
    await s.call('delete',path,204,{headers:{...auth(admin2),'If-Match':beforeClear.headers().etag}});
    const [removed] = await Promise.all([
      p.waitForResponse(r=>r.url().endsWith(path) && r.request().method()==='PUT'), accept(p).click(),
    ]);
    assert.equal(removed.status(),412);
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
  console.log('PASS same-user stale race, draft recovery, clear/recreate and read-failure paths');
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
    if (process.argv.includes('--email')) {
      const email = require('./email.cjs');
      await withServer('email', async s => {
        await accounts(s);
        await email.runEmail({server: s, context: use => context(s, use), open, login, head, password: secret, dbEdit});
      }, {VLM_EMAIL_BACKEND: 'console', VLM_PUBLIC_URL: email.publicUrl, VLM_AUTH_INVITATION_HOURS: '24'});
      return;
    }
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
      if (process.argv.includes('--frame-review')) {
        await context(s, async (_,p)=>frameReview(s,p,await makeFixtures(s,'blocks')));
        await context(s, async (_,p)=>unitToggle(s,p,await makeFixtures(s,'blocks')));
      await context(s, async (_,p)=>secondsReview(s,p,await makeFixtures(s,'webm')));
        return;
      }
      if (process.argv.includes('--review-ux')) {
        const exportFixture = await makeFixtures(s);
        await context(s, (_,p)=>checkTimestamp(s,p,exportFixture));
        console.log('PASS authenticated dataset export ZIP and timestamp recovery');
        await context(s, async (_,p)=>frameReview(s,p,await makeFixtures(s,'blocks')));
        await context(s, async (_,p)=>unitToggle(s,p,await makeFixtures(s,'blocks')));
      await context(s, async (_,p)=>secondsReview(s,p,await makeFixtures(s,'webm')));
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
      await context(s, async (_,p)=>frameReview(s,p,await makeFixtures(s,'blocks')));
      await context(s, async (_,p)=>unitToggle(s,p,await makeFixtures(s,'blocks')));
      await context(s, async (_,p)=>secondsReview(s,p,await makeFixtures(s,'webm')));
      await context(s, (ctx,p)=>tabDrafts(s,ctx,p,project));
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
