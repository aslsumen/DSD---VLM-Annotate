const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { randomUUID, createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { promisify } = require('node:util');
const { chromium, request } = require('playwright');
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
  const child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '0', '--no-access-log'], { cwd: backend, env });
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += String(chunk); });
  for (let tries = 0; tries < 100 && !stderr.includes('Uvicorn running') && child.exitCode === null; tries++) await sleep(60);
  const base = stderr.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
  assert(base, stderr);
  const http = await request.newContext({ baseURL: base });
  const api = id => '/api/v1' + id;
  async function call(method, id, expected, opts = {}) {
    const response = await http[method](api(id), opts);
    assert.equal(response.status(), expected, method + ' ' + id + ' HTTP ' + response.status());
    return response;
  }
  async function json(...args) { return (await call(...args)).json(); }
  return { db, base, runtime, api, call, json,
    worker: () => run(python, ['-m', 'app.worker', '--drain'], { cwd: backend, env, timeout: 75_000 }),
    close: async () => { await http.dispose();  child.kill('SIGTERM'); } };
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
  ctx.on('page', p => { p.setDefaultTimeout(6_500); p.on('pageerror', err => errors.push(err.message)); });
  try { await use(ctx, await ctx.newPage()); assert.deepEqual(errors, []); } finally { await ctx.close(); }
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
  const p = await s.json('post','/projects',201,{headers,data:{name,description:''}});
  const file = 'synthetic-a.mp4';
  await s.call('post','/projects/'+p.id+'/videos',201,{
    headers, multipart:{file:{name:file,mimeType:'video/mp4',buffer:input}},
  });
  const action = await s.json('post','/projects/'+p.id+'/actions',201,{headers,data:{name:name+' search',description:'A person stretches.'}});
  await s.call('post','/projects/'+p.id+'/actions/'+action.id+'/jobs',202,{headers,data:{adapter:'mock'}});
  await s.worker();
  const search = '#/datasets/'+p.id+'/searches/'+action.id;
  return { id:p.id, hash:'#/datasets/'+p.id, search, name, actionId:action.id, review:search+'/review', mp4 };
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
    await accept(p).evaluate(button => button.click());
    await p.locator('.field-error[role=alert]').waitFor();
    await turns(p);
    assert.equal(await field(p,'start').inputValue(),start);
    assert.equal(await field(p,'end').inputValue(),end);
    assert.equal(requests,0);
  }
  await note(p).fill('Final note from the focus recovery check');
  await field(p,'start').fill('0,137');
  await field(p,'end').fill('1.843');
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
  await accept(p).evaluate(button => button.click());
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
  const exportJob = await s.json('post','/projects/'+project.id+'/exports',202,{data:{include_unreviewed:false}});
  await s.worker();
  const zip = await s.call('get','/exports/'+exportJob.export.id+'/download',200);
  const zipPath = path.join(s.runtime,'review.zip');
  await fs.writeFile(zipPath,await zip.body());
  const {stdout:json} = await run(python,['-c',
    'import sys,zipfile; print(zipfile.ZipFile(sys.argv[1]).read("manifest.json").decode())',zipPath]);
  const item = JSON.parse(json).items.find(x=>x.candidate_id === candidate.id);
  assert.deepEqual(item.final,{start_seconds:0.137,end_seconds:1.843});
  assert.equal(item.note,body.note);
  await run(python, [path.join(__dirname, 'verify-openlabel.py'), zipPath, String(candidate.id)]);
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
  const logout=p.waitForFunction(key=>localStorage.getItem(key)===null,'vlm-annotate.api-token');
  await signOut(other).click();
  await logout;
  await signIn(other).waitFor();
  await uiLogin(other);
  await waitNote(p,'');
  assert.equal(await note(p).inputValue(),'');
  await note(p).fill('Private to first identity');
  await storage(other,await login(s,emailB));
  await p.getByText('Synthetic Annotator',{exact:true}).waitFor();
  await waitNote(p,'');
  await storage(other,await login(s));
  await p.getByText('Synthetic Administrator',{exact:true}).waitFor();
  await waitNote(p,'');
  console.log('PASS draft recovered after 503; cross-tab logout and account replacement discarded prior drafts');
}


async function boundary(s, p, project) {
  // Fix the mock detector output at the boundary. The file, upload, duration
  // probe, review requests and database writes all use the production paths.
  const [video] = await s.json('get', '/projects/'+project.id+'/videos', 200);
  const candidates = await s.json('get', '/projects/'+project.id+'/candidates', 200);
  for (const c of candidates) {
    await dbEdit(s, 'UPDATE candidates SET end_seconds=? WHERE id=?', video.duration_seconds, c.id);
  }
  await review(s, p, project, await login(s));
  for (const [label, verdict] of [['Accept candidate (A)', 'true_positive'], ['Reject candidate (R)', 'false_positive']]) {
    assert.equal(Number(await field(p,'end').inputValue()), video.duration_seconds);
    const saved = p.waitForResponse(r => annotation(r.request()));
    await p.getByRole('button',{name:label,exact:true}).click();
    const response = await saved;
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
  const paused = hold(p,s.base+s.api('/projects/'+project.id+'/videos'),'POST',false);
  await paused.ready;
  try {
    await p.locator('input[type=file]').setInputFiles(project.mp4);
    await within(paused.started);
    await p.route('**/auth/me',r=>r.fulfill({status:503,json:{}}),{times:1});
    await advance(p);
    await unavailable(p).waitFor();
    assert.match(await within(paused.failed), /abort|cancel|fail/i);
    assert(await tokenIn(p));
  } finally { paused.release(); await paused.done; }
}

(async () => {
  scratch = await fs.mkdtemp(path.join(os.tmpdir(),'vlm-review-'));
  try {
    ffmpeg = (await run(python,['-c','import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'])).stdout.trim();
    browser = await chromium.launch({channel:process.env.CHROME_CHANNEL});
    await withServer('auth', async s => {
      await accounts(s);
      const project = await makeFixtures(s);
      await context(s, (_,p)=>checkTimestamp(s,p,project));
      console.log('PASS reauthentication, pending save, SQLite and OpenLABEL');
      await context(s, (ctx,p)=>tabDrafts(s,ctx,p,project));
      await context(s, (_,p)=>pendingUpload(s,p,project));
      console.log('PASS pending upload canceled on heartbeat 503');
      const fresh = await makeFixtures(s);
      await context(s, (_,p)=>boundary(s,p,fresh));
      console.log('PASS unedited Accept and Reject at video end');
    });
  } finally {
    await browser?.close();
    await fs.rm(scratch,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
