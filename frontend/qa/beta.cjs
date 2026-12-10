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
    method:'PUT', headers:{...headers(actor),'content-type':'application/json', ...(tag ? {'If-Match':tag} : {})},
    body:JSON.stringify({verdict:'true_positive',note}),
  });
  const read = () => server.json('get',path,200,{headers:headers(admin)});
  // Both clients saw absence. A privileged client's delayed first save can become an override.
  for (const actor of [annotator,admin]) {
    const seen = await server.call('get',path,200,{headers:headers(actor)});
    assert.equal((await seen.json()).annotation,null);
    assert.equal(seen.headers().etag,undefined);
  }
  const first = await save(annotator,'first');
  assert.equal(first.status,200);
  assert.equal((await save(admin,'delayed first save')).status,200);
  assert.equal((await read()).annotation.note,'delayed first save');
  console.log('KNOWN LIMITATION: delayed headerless create by an authorized actor overwrote first save');

  // Use two sessions authorized throughout the race, including after either wins.
  const detail = await server.call('get',path,200,{headers:headers(admin)});
  const tag = detail.headers().etag;
  assert.ok(tag);
  const responses = await Promise.all([save(admin,'left',tag),save(secondAdminSession,'right',tag)]);
  assert.deepEqual(responses.map(r=>r.status).sort(),[200,412]);
  const winner = responses[0].ok ? 'left' : 'right';
  assert.equal((await responses.find(r=>!r.ok).json()).details.current.note,winner);
  assert.equal((await read()).annotation.note,winner);
  const staleClear = await fetch(url,{method:'DELETE',headers:{...headers(admin),'If-Match':tag}});
  assert.equal(staleClear.status,412);
  assert.equal((await read()).annotation.note,winner);

  const latest = responses.find(r=>r.ok).headers.get('etag');
  assert.equal((await fetch(url,{method:'DELETE',headers:{...headers(admin),'If-Match':latest}})).status,204);
  const actors = [annotator,admin];
  const competing = await Promise.all(actors.map((actor,i)=>save(actor,'create '+i)));
  const stored = await read();
  console.log('Concurrent headerless first-save observation',competing.map(r=>r.status),'persisted',stored.annotation.note);
  assert.ok(competing.some(r=>r.ok));
  for (const [i,r] of competing.entries()) {
    if (r.ok) assert.equal(r.status,200);
    else {
      assert.ok([403,409].includes(r.status));
      assert.equal((await r.json()).code,r.status===409 ? 'REVIEW_CONFLICT' : 'REVIEW_FORBIDDEN');
      assert.notEqual(stored.annotation.note,'create '+i);
    }
  }
  assert.ok(['create 0','create 1'].includes(stored.annotation.note));
  const obsolete = await save(admin,'stale after recreation',latest);
  assert.equal(obsolete.status,412);
  assert.equal((await read()).annotation.note,stored.annotation.note);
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
  await check('REV-3 conditional edit race, stale clear and first-create limitation', async () => concurrentReview({...env,fixture:await env.freshFixture()}));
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
    await p.addInitScript(() => {
      const live = new Map();
      const stats = window.betaMedia = {created:0,revoked:0,bytes:0,peakBytes:0,aborts:[]};
      const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
      URL.createObjectURL = blob => {
        const url = create(blob);
        live.set(url,blob.size);
        stats.created++; stats.bytes += blob.size; stats.peakBytes = Math.max(stats.bytes,stats.peakBytes);
        return url;
      };
      URL.revokeObjectURL = url => {
        if (live.has(url)) { stats.bytes -= live.get(url); stats.revoked++; live.delete(url); }
        return revoke(url);
      };
      const originalFetch = window.fetch.bind(window);
      window.fetch = (input,opts) => {
        if (typeof input === 'string' && input.endsWith('/stream')) {
          // fetchMedia passes an absolute URL; the check below compares API paths.
          const path = new URL(input, location.href).pathname;
          opts?.signal?.addEventListener('abort',() => stats.aborts.push(path),{once:true});
        }
        return originalFetch(input,opts);
      };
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
      return video?.readyState >= 2 && video.currentSrc.startsWith('blob:') &&
        Math.abs(video.currentTime - Number(document.querySelector('#bound-start')?.value)) < 0.15;
    },undefined,{timeout:30_000});
    await row('camera-01.mp4').click();
    await decoded();
    await sample('firstHDKiB');
    const second = videos.find(v=>v.original_filename==='camera-02.mp4');
    const stream = s.api('/videos/'+second.id+'/stream');
    const delayed = hold(p,s.base+stream,'GET',false);
    await delayed.ready;
    try {
      await row('camera-02.mp4').click();
      await Promise.race([delayed.started,new Promise((_,reject)=>setTimeout(()=>reject(Error('Stream did not start')),8000))]);
      await row('camera-03.mp4').click();
      await p.waitForFunction(path => window.betaMedia.aborts.includes(path),stream);
    } finally { delayed.release(); await delayed.done; }
    await decoded();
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
    await p.waitForFunction(() => window.betaMedia.bytes===0 && window.betaMedia.created>0);
    await sample('afterLeavingKiB');
    const stats = await p.evaluate(()=>window.betaMedia);
    assert.equal(stats.created,stats.revoked);
    console.log('Scale review',candidates.length,'candidates / 20 videos; object URLs',stats.created,'created /',stats.revoked,
      'revoked; peak live blob bytes',stats.peakBytes,'end',stats.bytes,'browser-process RSS samples',JSON.stringify(rss));
    if (cdp) await cdp.detach();
  });
}
