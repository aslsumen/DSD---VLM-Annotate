// W3C WebDriver smoke against the same disposable API and worker fixtures as Playwright.
const assert = require('node:assert/strict');
module.exports = async function smoke(server, fixture, email, password, expire, management, fixtures) {
  const endpoint = process.env.WEBDRIVER_URL;
  const name = process.env.ENGINE;
  let session = '';
  async function command(method, path, body) {
    const response = await fetch(endpoint + session + path, {method,
      headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)});
    const {value} = await response.json();
    if (!response.ok) throw Error(value.message);
    return value;
  }
  async function element(selector) {
    const value = await command('POST','/element',{using:'css selector',value:selector});
    return '/element/' + value['element-6066-11e4-a52e-4f735466cecf'];
  }
  async function waitFor(expression, attempts = 100) {
    for (let i=0;i<attempts;i++) {
      if (await command('POST','/execute/sync',{script:'return Boolean('+expression+')',args:[]})) return;
      await new Promise(resolve=>setTimeout(resolve,150));
    }
    throw Error('Timed out waiting for '+expression);
  }
  const options = {browserName:name};
  const firefoxBinary = process.env.FIREFOX_BINARY;
  if (name === 'firefox' && firefoxBinary) {
    options['moz:firefoxOptions'] = {binary: firefoxBinary};
  }
  const created = await command('POST','/session',{capabilities:{alwaysMatch:options}});
  session = '/session/'+created.sessionId;
  try {
    console.log('BROWSER',created.capabilities.browserName,created.capabilities.browserVersion);
    const goto = hash=>command('POST','/url',{url:server.base+'/'+hash});
    const click = async selector=>command('POST',await element(selector)+'/click',{});
    await goto('#/');
    await waitFor("document.querySelector('#signin-email')");
    const type = async (selector,text) => command('POST',await element(selector)+'/value',{text});
    const regression = process.argv.includes('--regressions');
    const script = (script,args=[]) => command('POST','/execute/sync',{script,args});
    const token = () => script("return localStorage.getItem('vlm-annotate.api-token')");
    const headers = async () => ({authorization:'Bearer '+await token()});
    async function signIn(account = email) {
      await type('#signin-email',account);
      await type('#signin-password',password);
      await click('form button[type=submit]');
    }
    await signIn();
    if (management) {
      const byText = async label => {
        const result = await command('POST','/execute/sync',{script:"return Array.from(document.querySelectorAll('button,a')).find(e=>e.textContent.trim()===arguments[0])",args:[label]});
        assert.ok(result,label);
        await command('POST','/element/'+result['element-6066-11e4-a52e-4f735466cecf']+'/click',{});
      };
      await waitFor("document.body.innerText.includes('No datasets yet')");
      assert.equal(await command('POST','/execute/sync',{script:"return document.querySelectorAll('.dataset-card').length",args:[]}),0);
      await byText('New dataset');
      await type('[role=dialog] input','Native manager dataset');
      await byText('Create dataset');
      await waitFor("document.querySelector('input[type=file]')");
      const fs = require('node:fs/promises');
      const second = require('node:path').join(server.runtime,'native-second.mp4');
      await fs.copyFile(fixture.mp4,second);
      await type('input[type=file]',fixture.mp4+'\n'+second);
      await waitFor("document.querySelector('tbody')?.innerText.includes('native-second.mp4')");
      await byText('New search');
      await waitFor("document.querySelector('#search-prompt')");
      await type('#search-prompt','Native browser multi-video');
      if (regression) {
        const dataset = Number((await script('return location.hash')).split('/')[3]);
        await script(`const send = window.fetch.bind(window);
          window.launches = [];
          window.fetch = async (input, options) => {
            if (options?.method !== 'POST' || !String(input).endsWith('/searches')) return send(input, options);
            const response = await send(input, options);
            launches.push({key:new Headers(options.headers).get('Idempotency-Key'),status:response.status});
            if (launches.length === 1) throw new TypeError('Synthetic lost response');
            return response;
          };`);
        await byText('Run search');
        await waitFor("document.body.innerText.includes('Search launch could not be confirmed')");
        await byText('Retry starting search');
        await waitFor("document.body.innerText.includes('Cancel search')");
        const launches = await script('return launches');
        assert.equal(launches.length,2);
        assert.ok(launches[0].key);
        assert.equal(launches[0].key,launches[1].key);
        assert.equal(launches[0].status,202);
        const opts = {headers:await headers()};
        const history = await server.json('get','/datasets/'+dataset+'/searches',200,opts);
        assert.equal(history.length,1);
        const path = '/searches/'+history[0].id;
        const queued = await server.json('get',path,200,opts);
        await byText('Cancel search');
        await waitFor("document.body.innerText.includes('Canceled')");
        const canceled = await server.json('get',path,200,opts);
        assert.equal(canceled.queued_videos,0);
        await fixtures.failJob(queued.videos[0].job_id);
        await command('POST','/refresh',{});
        await waitFor("document.body.innerText.includes('Retry failed videos')");
        await byText('Retry failed videos');
        await waitFor("document.body.innerText.includes('Cancel search')");
        const retried = await server.json('get',path,200,opts);
        assert.equal(retried.queued_videos,1);
        assert.notEqual(retried.videos[0].job_id,queued.videos[0].job_id);
        assert.equal(retried.videos[1].job_id,queued.videos[1].job_id);
        await server.worker();
        await waitFor("document.body.innerText.includes('Partial results')");
        console.log('PASS lost-response replay with identical key and one search, cancellation, selective failed-job retry and partial result');
        return;
      }
      await byText('Run search');
      await waitFor("document.querySelectorAll('tbody tr:not(.stage-detail-row)').length === 2 && document.body.innerText.includes('Cancel search')");
      await server.worker('--once');
      await waitFor("document.body.innerText.includes('1 of 2 videos processed')");
      await server.worker();
      await waitFor("document.body.innerText.includes('Review candidates')");
      await byText('Review candidates');
      await waitFor("document.querySelector('.cand-list')?.innerText.includes('native-second.mp4')");
      console.log('PASS manager isolation, dataset creation, two-file upload, search launch, per-video rows, aggregate progress and review');
      return;
    }
    await waitFor("document.querySelector('a.dataset-card')");
    console.log('PASS sign-in and assigned dataset');
    await goto('#/datasets/1/searches/1/review');
    await waitFor("document.querySelector('a.dataset-card')");
    assert.equal(await command('POST','/execute/sync',{script:"return document.querySelector('.review__detail') === null",args:[]}),true);
    await goto(fixture.review);
    await waitFor("document.querySelector('video')?.readyState >= 2 && document.querySelector('video').currentSrc.startsWith('blob:') && Math.abs(document.querySelector('video').currentTime - Number(document.querySelector('#bound-start').value)) < 0.2");
    console.log('PASS legacy bookmark, native review, protected playback and seek');
    async function clickText(label,selector='button') {
      const button = await script("return Array.from(document.querySelectorAll(arguments[0])).find(e=>e.textContent.trim().startsWith(arguments[1]))",[selector,label]);
      assert.ok(button, label);
      await command('POST','/element/'+button['element-6066-11e4-a52e-4f735466cecf']+'/click',{});
    }
    if (regression) {
      await script(`const send = window.fetch.bind(window);
        const revoke = URL.revokeObjectURL.bind(URL);
        const create = URL.createObjectURL.bind(URL);
        window.media = { full:document.querySelector("video").currentSrc, urls:[], revoked:[], started:false, aborted:false };
        URL.createObjectURL = blob => { const url = create(blob); media.urls.push(url); return url; };
        URL.revokeObjectURL = url => { media.revoked.push(url); revoke(url); };
        window.fetch = (input, options) => {
          if (!String(input).endsWith('/clip') || media.started) return send(input, options);
          media.started = true;
          return new Promise((resolve,reject) => options.signal.addEventListener('abort', () => {
            media.aborted = true;
            reject(options.signal.reason);
          }, {once:true}));
        };`);
      await clickText('Proposal preview');
      await waitFor('media.started');
      await clickText('Full');
      await waitFor("media.aborted && media.urls.length === 0 && document.querySelector('video')?.currentSrc === media.full && document.querySelector('video')?.readyState >= 2");
      await goto('#/');
      await waitFor('media.revoked.includes(media.full) && media.urls.every(url => media.revoked.includes(url))');
      console.log('PASS media AbortSignal on source change and object URL revocation on exit');
      await goto(fixture.review);
      await waitFor("document.querySelector('#review-note')");
      await type('#review-note','Firefox draft before interruption');
      await script(`const send = window.fetch.bind(window);
        window.networkLost = false;
        window.fetch = (input, options) => {
          if (!networkLost && String(input).endsWith('/auth/me')) {
            networkLost = true;
            return Promise.reject(new TypeError('Synthetic network interruption'));
          }
          return send(input, options);
        };`);
      await waitFor("document.body.innerText.includes('Authentication unavailable')",320);
      await clickText('Try again');
      await waitFor("document.querySelector('#review-note')?.value==='Firefox draft before interruption'");
      console.log('PASS transient heartbeat network failure and same-user draft restoration');
      const original = await command('GET','/window');
      const second = await command('POST','/window/new',{type:'tab'});
      await command('POST','/window',{handle:second.handle});
      await goto('#/');
      await waitFor("document.querySelector('a.dataset-card')");
      await clickText('Sign out');
      await command('POST','/window',{handle:original});
      await waitFor("document.querySelector('#signin-email')");
      await command('POST','/window',{handle:second.handle});
      await waitFor("document.querySelector('#signin-email')");
      await signIn(fixtures.adminEmail);
      await waitFor("document.querySelector('a.dataset-card')");
      await command('POST','/window',{handle:original});
      await waitFor("!document.querySelector('#review-note') || document.querySelector('#review-note').value==='' ");
      await goto(fixture.review);
      await waitFor("document.querySelector('#review-note')?.value==='' ");
      console.log('PASS cross-tab sign-out and account replacement discard prior draft');
      return;
    }
    await clickText('Proposal preview');
    await waitFor("document.querySelector('video')?.loop && document.querySelector('video')?.readyState >= 2");
    await clickText('Accepted','[role=tab]');
    await waitFor("document.querySelectorAll('.cand-list button').length===0 && !document.querySelector('#review-note')");
    await command('POST','/actions',{actions:[{type:'key',id:'keyboard',actions:[{type:'keyDown',value:'a'},{type:'keyUp',value:'a'}]}]});
    const candidates = async () => server.json('get','/searches/'+fixture.searchId+'/candidates',200,{headers:{authorization:'Bearer '+await token()}});
    assert.ok((await candidates()).every(row=>!row.annotation));
    await clickText('All','[role=tab]');
    await waitFor("document.querySelector('#review-note')");
    await type('#review-note','Native browser recovery');
    await expire(await token());
    await waitFor("document.querySelector('#signin-email')",320);
    await signIn();
    await waitFor("document.querySelector('#review-note')?.value==='Native browser recovery'");
    console.log('PASS clip playback, empty filter shortcut, session expiry and draft recovery');
    await click('button[aria-label="Accept candidate (A)"]');
    await waitFor("document.body.innerText.includes('Candidate accepted.') || document.querySelector('[aria-live]')?.textContent.includes('Candidate accepted.') || Array.from(document.querySelectorAll('[aria-live]')).some(e=>e.textContent.includes('Candidate accepted.'))");
    assert.ok((await candidates()).some(row=>row.annotation?.note==='Native browser recovery'));
    await goto('#/export');
    await waitFor("document.body.innerText.includes('access to this page')");
    console.log('PASS annotation and annotator export restriction');
  } finally {await command('DELETE','');}
};
