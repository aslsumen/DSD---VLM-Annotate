const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const headers = token => ({authorization:'Bearer ' + token});
const rows = page => page.locator('.cand-list button');
const isDecision = request => request.method() === 'PUT' && request.url().endsWith('/annotation');

// All mutations target authenticated accounts and disposable native records.
async function hiddenDecision({server, fixture, annotator, open}, page) {
  await open(server,page,fixture.review,annotator);
  await page.locator('#review-note').fill('Hidden selection QA');
  const filter = page.getByRole('tab',{name:/^Accepted/});
  await filter.click();
  const writes = [];
  page.on('request',req => { if (isDecision(req)) writes.push(req.url()); });
  const button = page.getByRole('button',{name:'Accept candidate (A)',exact:true});
  assert.equal(await rows(page).count(),0);
  // A fixed UI may clear or disable the editor. Exercise both supported decision paths.
  if (await button.isVisible() && await button.isEnabled()) await button.click();
  await filter.focus();
  await page.keyboard.press('r');
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const candidates = await server.json('get','/searches/'+fixture.searchId+'/candidates',200,{headers:headers(annotator)});
  const persisted = candidates.filter(c => c.annotation).map(c => [c.id,c.annotation.verdict]);
  console.log('QA-004 empty Accepted list, decision PUTs:', writes.length, 'saved:', JSON.stringify(persisted));
  assert.deepEqual(writes, [], 'An empty filter must have no writable decision target');
  assert.deepEqual(persisted, []);
}

async function immediateValidation({server, fixture, annotator, open},page) {
  await open(server,page,fixture.review,annotator);
  await page.locator('#bound-start').fill('10');
  await page.locator('#bound-end').fill('1');
  await page.locator('#bound-end').blur();
  const shown = await page.locator('.field-error[role=alert]').isVisible();
  const disabled = await Promise.all(['Accept candidate (A)','Reject candidate (R)'].map(name =>
    page.getByRole('button',{name,exact:true}).isDisabled()));
  console.log('QA-003 before submission, inline error:',shown,'disabled decisions:',disabled);
  assert.deepEqual([shown,...disabled],[true,true,true]);
}

async function concurrentReview({server,fixture,admin,annotator,secondAdminSession}) {
  const candidates = await server.json('get','/searches/'+fixture.searchId+'/candidates',200,{headers:headers(admin)});
  const candidate = candidates.find(c => !c.annotation);
  assert.ok(candidate, 'Fixture requires an undecided candidate');
  const path = '/candidates/'+candidate.id;
  const url = server.base+server.api(path+'/annotation');
  const save = (actor, note, tag) => fetch(url, {
    method:'PUT', headers:{...headers(actor),'content-type':'application/json', ...(tag ? {'If-Match':tag} : {'If-None-Match':'*'})},
    body:JSON.stringify({verdict:'true_positive',note}),
  });
  const read = (actor = admin) => server.json('get',path,200,{headers:headers(actor)});
  // Both clients observed absence before either created an annotation.
  for (const actor of [annotator,admin]) {
    const seen = await server.call('get',path,200,{headers:headers(actor)});
    assert.equal((await seen.json()).annotation,null);
    assert.equal(seen.headers().etag,undefined);
  }
  // Independent per-reviewer rows: Ana's first save does not block the admin's first save.
  const first = await save(annotator,'first');
  assert.equal(first.status,200);
  assert.ok(first.headers.get('etag'));
  const delayed = await save(admin,'admin independent first');
  assert.equal(delayed.status,200);
  const adminOwn = await delayed.json();
  assert.equal(adminOwn.annotation.note,'admin independent first');
  assert.equal(adminOwn.annotation.reviewer_user_id > 0,true);
  const anaBeforeResponse = await server.call('get',path,200,{headers:headers(annotator)});
  const anaBefore = await anaBeforeResponse.json();
  assert.equal(anaBefore.annotation.note,'first');
  assert.equal(anaBeforeResponse.headers().etag,first.headers.get('etag'));

  // Same reviewer (admin, two sessions) stale-edit race: one 200, one 412.
  const detailResponse = await server.call('get',path,200,{headers:headers(admin)});
  const detail = await detailResponse.json();
  const tag = detailResponse.headers().etag;
  assert.ok(tag);
  const responses = await Promise.all([save(admin,'left',tag),save(secondAdminSession,'right',tag)]);
  assert.deepEqual(responses.map(r=>r.status).sort(),[200,412]);
  const winner = responses[0].ok ? 'left' : 'right';
  assert.equal((await responses.find(r=>!r.ok).json()).details.current.note,winner);
  assert.equal((await read(admin)).annotation.note,winner);
  // Ana's row is still untouched by the admin race.
  assert.equal((await read(annotator)).annotation.note,'first');
  const staleClear = await fetch(url,{method:'DELETE',headers:{...headers(admin),'If-Match':tag}});
  assert.equal(staleClear.status,412);
  assert.equal((await read(admin)).annotation.note,winner);

  // Clear the admin's own row; Ana's independent decision survives.
  const latest = responses.find(r=>r.ok).headers.get('etag');
  assert.equal((await fetch(url,{method:'DELETE',headers:{...headers(admin),'If-Match':latest}})).status,204);
  const cleared = await read(admin);
  assert.equal(cleared.annotation,null);
  assert.equal(cleared.review_version,3);
  assert.equal((await read(annotator)).annotation.note,'first');

  // Two first saves by the same reviewer race on the pair's unique key/clock.
  const competing = await Promise.all([save(admin,'create 0'),save(secondAdminSession,'create 1')]);
  assert.deepEqual(competing.map(r=>r.status).sort(),[200,412]);
  const created = competing.find(r=>r.ok);
  const winnerAnnotation = (await created.json()).annotation;
  const rejected = await competing.find(r=>!r.ok).json();
  assert.equal(rejected.code,'REVIEW_STALE_WRITE');
  assert.deepEqual(rejected.details.current,winnerAnnotation);
  const afterResponse = await server.call('get',path,200,{headers:headers(admin)});
  assert.equal(afterResponse.headers().etag,created.headers.get('etag'));
  const stored = await afterResponse.json();
  assert.deepEqual(stored.annotation,winnerAnnotation);
  const obsolete = await save(admin,'stale after recreation',latest);
  assert.equal(obsolete.status,412);
  assert.equal((await read(admin)).annotation.note,stored.annotation.note);
}

async function oldBookmark({server,fixture,admin,open},page) {
  const opts = {headers:headers(admin)};
  const legacy = await server.json('post','/projects',201,{...opts,data:{name:'Legacy camera'}});
  const action = await server.json('post','/projects/'+legacy.id+'/actions',201,{...opts,data:{name:'Legacy prompt',description:'Warehouse door'}});
  assert.deepEqual([legacy.id,action.id],[fixture.id,fixture.searchId],'Fixture needs colliding IDs from separate namespaces');
  const hash = '#/datasets/'+legacy.id+'/searches/'+action.id+'/review';
  await open(server,page,hash,admin);
  await page.getByRole('heading',{name:'Datasets',exact:true}).waitFor();
  assert.equal(await page.locator('.review__detail').count(),0);

}

module.exports.runBeta = async function runBeta(env) {
  const failures = [];
  async function check(name, run) {
    try {
      await run();
      console.log('PASS',name);
    } catch (error) {
      console.error('FAIL',name,error.message);
      failures.push(name);
    }
  }
  await check('QA-004 filter and decision target', () => env.context((_,p) => hiddenDecision(env,p)));
  await check('QA-003 feedback immediately after editing', () => env.context((_,p) => immediateValidation(env,p)));
  await check('REV-3 independent reviewers, conditional edit race, stale clear and create-only race', async () => concurrentReview({...env,fixture:await env.freshFixture()}));
  await check('Legacy review bookmark identity', () => env.context((_,p) => oldBookmark(env,p)));
  if (process.argv.includes('--scale')) {
    await check('DS-4 / NFR-4 / NFR-7 scale, restart and media cleanup', () => scaleAndMedia(env));
  }
  if (failures.length) throw Error(failures.length + ' failed acceptance checks: '+failures.join(', '));
};

async function scaleAndMedia({server:s, admin, open, ffmpeg, run, context, hold}) {
  const opts = {headers:headers(admin)};
  const dataset = await s.json('post','/datasets',201,{...opts,data:{name:'Twenty camera clips'}});
  const base = '/datasets/'+dataset.id;
  const paths = [];
  for (const [size, count, duration] of [['1280x720',2,300],['1920x1080',1,300],['320x180',17,12]]) {
    const seed = path.join(s.runtime,size+'-seed.mp4');
    await run(ffmpeg,['-v','error','-y','-f','lavfi','-i','testsrc2=size='+size+':rate=24',
      '-t','1','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',seed]);
    const file = path.join(s.runtime,size+'.mp4');
    await run(ffmpeg,['-v','error','-y','-stream_loop','-1','-i',seed,'-t',String(duration),'-c','copy','-movflags','+faststart',file]);
    for (let i=0;i<count;i++) {
      const dest = path.join(s.runtime,'camera-'+String(paths.length+1).padStart(2,'0')+'.mp4');
      await fs.link(file,dest);
      paths.push(dest);
    }
  }
  await context(async (ctx,p) => {
    await open(s,p,'#/workspace'+base,admin);
    await p.locator('input[type=file]').setInputFiles(paths);
    await p.getByText('camera-20.mp4',{exact:true}).waitFor({timeout:150_000}).catch(async failure => {
      throw new Error('Scale uploads incomplete. ' + (await p.getByRole('alert').allTextContents()).join(' '), {cause:failure});
    });
    const videos = await s.json('get',base+'/videos',200,opts);
    const hd = videos.filter(v => [720,1080].includes(v.height));
    assert.deepEqual(hd.map(v=>v.height).sort((a,b)=>a-b),[720,720,1080]);
    assert.ok(hd.every(v => Math.abs(v.duration_seconds - 300) < 0.05 && v.status === 'ready'));
    console.log('HD uploads',JSON.stringify(hd.map(v=>[v.width,v.height,v.duration_seconds,v.size_bytes])),
      'plus',videos.filter(v=>v.height===180).length,'sub-HD videos accepted');
    const search = await s.json('post',base+'/searches',202,{...opts,data:{prompt:'Beta scale fixture',adapter_name:'mock'}});
    assert.equal(search.queued_videos,20);
    const statusPath = '#/workspace'+base+'/searches/'+search.id;
    await p.goto(s.base+'/'+statusPath);
    await p.getByRole('heading',{name:'Waiting in the queue'}).waitFor();
    await s.worker('--once');
    const partial = await s.json('get','/searches/'+search.id,200,opts);
    assert.deepEqual([partial.done_videos,partial.queued_videos],[1,19]);
    await p.getByText('1 of 20 videos processed',{exact:true}).waitFor({timeout:15_000});
    assert.equal(await p.locator('tbody tr').count(),20);
    await s.restart();
    const restarted = await s.json('get','/searches/'+search.id,200,opts);
    assert.deepEqual([restarted.done_videos,restarted.queued_videos],[1,19]);
    await s.worker();
    const finished = await s.json('get','/searches/'+search.id,200,opts);
    assert.deepEqual([finished.status,finished.done_videos,finished.failed_videos],['done',20,0]);
    console.log('Restart: after one worker exit and API restart counts stayed 1 done / 19 queued; fresh worker finished all 20');
    // Playback streams: <video src> hits /stream with the media cookie and Range requests.
    const ranges = [];
    p.on('response', r => {
      if (/\/videos\/\d+\/stream$/.test(r.url())) {
        ranges.push({url:r.url(),status:r.status(),range:r.request().headers().range,contentRange:r.headers()['content-range']});
      }
    });
    await p.reload();
    let cdp;
    const rss = {};
    if (ctx.browser().browserType().name() === 'chromium' && process.platform !== 'win32') {
      cdp = await ctx.browser().newBrowserCDPSession();
    }
    async function sample(label) {
      if (!cdp) return;
      const {processInfo} = await cdp.send('SystemInfo.getProcessInfo');
      const pids = [...new Set(processInfo.map(x=>x.id).filter(x=>x>0))];
      const {stdout} = await run('ps',['-o','rss=','-p',pids.join(',')]);
      rss[label] = stdout.trim().split(/\s+/).reduce((sum,value)=>sum+Number(value),0);
    }
    await sample('beforeReviewKiB');
    await p.goto(s.base+'/'+statusPath+'/review');
    const candidates = await s.json('get','/searches/'+search.id+'/candidates?limit=1000',200,opts);
    await p.waitForFunction(n => document.querySelectorAll('.cand-list button').length===n,candidates.length);
    assert.equal(new Set(candidates.map(c=>c.video_id)).size,20);
    assert.equal(await p.getByRole('combobox').count(),0);
    const row = name => rows(p).filter({hasText:name}).first();
    const decoded = () => p.waitForFunction(() => {
      const video = document.querySelector('video');
      return video?.readyState >= 2 && /\/videos\/\d+\/stream$/.test(video.currentSrc) &&
        (() => {
          // Frame mode shows the start as a frame number: the player rests on that frame's centre.
          const value = Number(document.querySelector('#bound-start')?.value);
          const frames = /frame/i.test(document.querySelector('label[for=bound-start]')?.textContent || '');
          return Math.abs(video.currentTime - (frames ? (value + 0.5) / 24 : value)) < 0.15;
        })();
    },undefined,{timeout:30_000});
    await row('camera-01.mp4').click();
    await decoded();
    await sample('firstHDKiB');
    // A 300 s HD file starts without being downloaded: only a small part is buffered.
    const first = await p.evaluate(() => {
      const v = document.querySelector('video');
      return {duration:v.duration,buffered:v.buffered.length ? v.buffered.end(v.buffered.length-1) : 0,
        preload:v.preload,blob:v.currentSrc.startsWith('blob:')};
    });
    assert.equal(first.blob,false);
    assert.equal(first.preload,'metadata');
    assert.ok(first.duration > 299 && first.buffered < first.duration - 1,JSON.stringify(first));
    assert.ok(ranges.length > 0 && ranges.every(r => r.status === 206 && r.range?.startsWith('bytes=')),JSON.stringify(ranges));
    // Seeking issues a new Range request instead of needing the whole file.
    const before = ranges.length;
    await p.evaluate(() => { document.querySelector('video').currentTime = 150; });
    await p.waitForFunction(() => { const v = document.querySelector('video'); return !v.seeking && Math.abs(v.currentTime - 150) < 0.5 && v.readyState >= 2; },undefined,{timeout:30_000});
    assert.ok(ranges.slice(before).some(r => r.status === 206 && !r.contentRange?.startsWith('bytes 0-')),JSON.stringify(ranges.slice(before)));
    // A stalled stream of the previous selection must not block the next one.
    const second = videos.find(v=>v.original_filename==='camera-02.mp4');
    const stream = s.api('/videos/'+second.id+'/stream');
    const delayed = hold(p,s.base+stream,'GET',false);
    await delayed.ready;
    try {
      await row('camera-02.mp4').click();
      await Promise.race([delayed.started,new Promise((_,reject)=>setTimeout(()=>reject(Error('Stream did not start')),8000))]);
      await row('camera-03.mp4').click();
      await decoded();
    } finally { delayed.release(); await delayed.done; }
    for (const name of ['camera-04.mp4','camera-09.mp4','camera-01.mp4','camera-20.mp4']) await row(name).click();
    await decoded();
    await sample('afterSwitchKiB');
    const [decision] = await Promise.all([
      p.waitForResponse(r=>r.request().method()==='PUT' && r.url().endsWith('/annotation')),
      p.getByRole('button',{name:'Accept candidate (A)',exact:true}).click(),
    ]);
    assert.equal(decision.status(),200);
    await p.getByRole('tab',{name:/^Accepted/}).click();
    await p.waitForFunction(() => document.querySelectorAll('.cand-list button').length===1);
    await p.getByRole('tab',{name:/^Unreviewed/}).click();
    await p.waitForFunction(n => document.querySelectorAll('.cand-list button').length===n,candidates.length-1);
    await p.goto(s.base+'/#/');
    await sample('afterLeavingKiB');
    assert.ok(ranges.every(r => r.status === 206),JSON.stringify(ranges));
    console.log('Scale review',candidates.length,'candidates / 20 videos; streamed via',ranges.length,'range responses (all 206), first HD buffered',
      Math.round(first.buffered)+'s of',Math.round(first.duration)+'s','browser-process RSS samples',JSON.stringify(rss));
    if (cdp) await cdp.detach();
  });
}
