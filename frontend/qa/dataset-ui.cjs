// Dataset members, invitation, candidate thumbnails and large queues against a real API.
const assert = require('node:assert/strict');

exports.runDatasetUi = async function runDatasetUi({
  server: s, context, freshFixture, open, login, uiLogin, auth, head, run, python, password, emailA, emailB,
}) {
  const admin = {headers: auth(await login(s))};
  const fixture = await freshFixture();
  const base = '/datasets/' + fixture.id;
  const thumbs = p => p.locator('.cand-list .cand__thumb');
  const thumbRequest = url => url.endsWith('/clip?use=thumbnail');
  const members = async () => (await s.json('get', base + '/members', 200, admin)).map(m => m.email);
  const field = p => p.locator('#member-email');
  const addButton = p => p.getByRole('button', {name: 'Add member', exact: true});
  const memberRow = (p, text) => p.locator('.members tbody tr').filter({hasText: text});
  const dialog = p => p.getByRole('dialog');
  async function invite(email, role) {
    const created = await s.json('post', '/auth/invitations', 201, {...admin, data: {email, role}});
    await s.call('post', '/auth/accept-invitation', 201, {data: {token: created.token, full_name: 'QA ' + email.split('@')[0], password}});
  }

  // Administrator: suggestions, unknown account, invitation, acceptance, assignment, duplicate.
  const spare = 'spare-annotator@example.test';
  const newcomer = 'newcomer@example.test';
  await invite(spare, 'annotator');
  await context(async (_, p) => {
    await open(s, p, fixture.hash, await login(s));
    await memberRow(p, emailB).waitFor();
    await p.waitForFunction(email => [...document.querySelectorAll('#member-suggestions option')].some(o => o.value === email), spare);
    const suggested = await p.locator('#member-suggestions option').evaluateAll(options => options.map(o => o.value));
    assert.ok(!suggested.includes(emailA) && !suggested.includes(emailB), 'members and administrators are not suggested');

    assert.ok(await addButton(p).isDisabled());
    await field(p).fill(spare);
    // A click: with a suggestion open, WebKit gives the first Enter to the suggestion list.
    await addButton(p).click();
    await memberRow(p, spare).waitFor();
    await p.getByText('can now open this dataset.', {exact: false}).waitFor();
    assert.equal(await field(p).inputValue(), '');

    await field(p).fill(spare);
    await addButton(p).click();
    await p.getByRole('alert').getByText(spare + ' is already a member of this dataset.').waitFor();

    await field(p).fill(newcomer);
    await addButton(p).click();
    await p.getByRole('alert').getByRole('button', {name: 'Invite ' + newcomer}).click();
    assert.equal(await dialog(p).locator('#invite-email').inputValue(), newcomer);
    assert.equal(await dialog(p).getByRole('radio').count(), 3);
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    await dialog(p).getByText('Invitation emails are not sent yet', {exact: false}).waitFor();
    await dialog(p).getByText('An invitation does not add the person to this dataset.', {exact: false}).waitFor();
    const link = (await dialog(p).locator('.copy-box__text').innerText()).trim();
    assert.match(link, new RegExp('^' + s.base + '/#/invite/[\\w-]+$'));
    await dialog(p).getByRole('button', {name: 'Done'}).click();
    assert.ok(!(await members()).includes(newcomer), 'an invitation alone grants no access');

    // An Administrator opens every dataset: no membership step to announce.
    await p.getByRole('button', {name: 'Invite new user'}).click();
    await dialog(p).locator('#invite-email').fill('ui-admin@example.test');
    await dialog(p).getByRole('radio', {name: 'Administrator', exact: true}).click();
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    await dialog(p).locator('.copy-box__text').waitFor();
    assert.equal(await dialog(p).getByText('does not add the person to this dataset', {exact: false}).count(), 0);
    await dialog(p).getByRole('button', {name: 'Done'}).click();

    // The invitee uses the delivered link, and sees no dataset before being added.
    await context(async (_, guest) => {
      await guest.goto(link);
      await guest.locator('#invite-name').fill('New Comer');
      await guest.locator('#invite-password').fill(password);
      await guest.locator('#invite-confirm').fill(password);
      await guest.getByRole('button', {name: 'Set password and continue'}).click();
      await guest.getByText('No datasets assigned to you yet').waitFor();

      await field(p).fill(newcomer);
      await addButton(p).click();
      await memberRow(p, 'New Comer').waitFor();
      await guest.reload();
      await guest.getByRole('link', {name: new RegExp(fixture.name)}).first().waitFor();
    });
    assert.ok((await members()).includes(newcomer));
  });
  console.log('PASS administrator adds a member, invites an unknown account and assigns it after acceptance');

  // Dataset Administrator: own dataset only, Annotators only, no account listing.
  const manager = 'ui-manager@example.test';
  const peer = 'ui-peer@example.test';
  const helper = 'ui-helper@example.test';
  await invite(manager, 'dataset_admin');
  await invite(peer, 'dataset_admin');
  await invite(helper, 'annotator');
  await s.call('post', base + '/members', 201, {...admin, data: {email: manager}});
  await context(async (_, p) => {
    const listings = [];
    p.on('request', q => { if (q.url().endsWith('/auth/users')) listings.push(q.url()); });
    await open(s, p, fixture.hash, await login(s, manager));
    await memberRow(p, manager).waitFor();
    await p.getByText('You can add Annotators.', {exact: false}).waitFor();
    await field(p).fill(peer);
    await addButton(p).click();
    await p.getByRole('alert').getByText('Dataset Administrators can only add Annotators.').waitFor();
    await field(p).fill(helper);
    await field(p).press('Enter');
    await memberRow(p, helper).waitFor();
    await p.getByRole('button', {name: 'Invite new user'}).click();
    assert.deepEqual(await dialog(p).getByRole('radio').allInnerTexts(), ['Annotator']);
    await dialog(p).locator('#invite-email').fill(helper);
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    await dialog(p).getByText('an account with this email already exists').waitFor();
    await p.keyboard.press('Escape');
    await dialog(p).waitFor({state: 'detached'});
    assert.deepEqual(listings, []);
  });
  assert.ok(!(await members()).includes(peer));
  console.log('PASS dataset administrator is limited to Annotators and never lists accounts');

  // Annotator: no membership management.
  await context(async (_, p) => {
    const reads = [];
    p.on('request', q => { if (q.url().endsWith('/members')) reads.push(q.url()); });
    await open(s, p, fixture.hash, await login(s, emailB));
    await head(p, fixture.name).waitFor();
    await p.getByText('Open a finished search to review its candidates.').waitFor();
    assert.equal(await p.getByRole('heading', {name: 'Members'}).count(), 0);
    assert.deepEqual(reads, []);
  });
  console.log('PASS annotator sees no member controls');

  // Thumbnails come from the protected clips and carry a real picture.
  const candidates = await s.json('get', '/searches/' + fixture.searchId + '/candidates', 200, admin);
  assert.ok(candidates.length >= 2 && candidates.every(c => c.clip_status === 'ready'));
  const token = await login(s, emailB);
  await context(async (_, p) => {
    const requests = [];
    p.on('request', q => { if (thumbRequest(q.url())) requests.push(q.headers().authorization); });
    await open(s, p, fixture.review, token);
    await p.locator('.cand-list .cand__thumb[data-thumb="ready"] img').first().waitFor();
    await p.waitForFunction(() => [...document.querySelectorAll('.cand__thumb')].every(t => t.dataset.thumb === 'ready'));
    const pictures = await p.locator('.cand__thumb img').evaluateAll(images => Promise.all(images.map(async image => {
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
      const g = canvas.getContext('2d');
      g.drawImage(image, 0, 0);
      const data = g.getImageData(0, 0, canvas.width, canvas.height).data;
      const colours = new Set();
      for (let i = 0; i < data.length; i += 4) colours.add((data[i] >> 5) + ',' + (data[i + 1] >> 5) + ',' + (data[i + 2] >> 5));
      return {jpeg: image.src.startsWith('data:image/jpeg'), width: canvas.width, height: canvas.height, colours: colours.size};
    })));
    assert.equal(pictures.length, candidates.length);
    for (const picture of pictures) {
      assert.deepEqual([picture.jpeg, picture.width, picture.height], [true, 144, 84]);
      assert.ok(picture.colours > 8, 'frame of the test pattern is not blank: ' + picture.colours);
    }
    assert.equal(requests.length, candidates.length, 'one clip read per candidate');
    assert.ok(requests.every(header => header === 'Bearer ' + token));
    // Selecting, filtering and sorting reuse the pictures.
    await p.getByRole('button', {name: 'Time', exact: true}).click();
    await p.getByRole('tab', {name: /Accepted/}).click();
    await p.getByRole('tab', {name: /^All/}).click();
    await p.waitForFunction(() => [...document.querySelectorAll('.cand__thumb')].every(t => t.dataset.thumb === 'ready'));
    assert.equal(requests.length, candidates.length);
    // The row keeps its time label over the picture.
    assert.match(await thumbs(p).first().innerText(), /^\d+:\d\d/);
  });
  console.log('PASS protected candidate thumbnails render once per candidate');

  // Load more shows what the server holds, even for a decision saved on this screen.
  await context(async (_, p) => {
    // Only the reported total is faked, so that Load more is offered on a small queue.
    await p.route(url => url.pathname.endsWith('/searches/' + fixture.searchId), async route => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({response, json: {...body, candidates_total: body.candidates_total + 1}});
    });
    await open(s, p, fixture.review, token);
    await p.locator('#review-note').waitFor();
    const count = async name => Number((await p.getByRole('tab', {name}).innerText()).match(/\d+/)[0]);
    const counts = async () => ({accepted: await count(/Accepted/), unreviewed: await count(/Unreviewed/),
      reviewed: Number((await p.getByText(/\d+ of \d+ reviewed/).innerText()).match(/\d+/)[0])});
    const saved = p.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith('/annotation'));
    await p.getByRole('button', {name: 'Accept candidate (A)', exact: true}).click();
    const {id} = await (await saved).json();
    await p.getByText(/1 of \d+ reviewed/).waitFor();
    const before = await counts();
    // The same account clears the decision elsewhere (another tab).
    await s.call('delete', '/candidates/' + id + '/annotation', 204, {headers: auth(token)});
    const reloaded = p.waitForResponse(r => r.url().includes('/searches/' + fixture.searchId + '/candidates'));
    await p.getByRole('button', {name: 'Load more'}).click();
    await reloaded;
    await p.getByText(/0 of \d+ reviewed/).waitFor();
    assert.deepEqual(await counts(), {accepted: before.accepted - 1, unreviewed: before.unreviewed + 1, reviewed: before.reviewed - 1});
    await p.getByRole('tab', {name: /Unreviewed/}).click();
    assert.equal(await p.locator('.cand-list li').count(), candidates.length);
  });
  console.log('PASS Load more replaces a decision saved earlier with the server state');

  // Fallback: unreadable clip, broken bytes, and a clip the server never produced.
  for (const [label, reply] of [
    ['missing', {status: 404, contentType: 'application/json', body: '{"code":"CLIP_NOT_AVAILABLE","message":"none"}'}],
    ['corrupt', {status: 200, contentType: 'video/mp4', body: 'not a video'}],
  ]) {
    await context(async (_, p) => {
      await p.route(url => thumbRequest(url.href), route => route.fulfill(reply));
      await open(s, p, fixture.review, token);
      await p.waitForFunction(() => {
        const all = [...document.querySelectorAll('.cand__thumb')];
        return all.length > 0 && all.every(t => t.dataset.thumb === 'fallback');
      }, null, {timeout: 20_000});
      assert.equal(await p.locator('.cand__thumb img').count(), 0, label);
      assert.match(await thumbs(p).first().innerText(), /^\d+:\d\d/);
      // The review itself stays usable.
      await p.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
    });
  }
  await run(python, ['-c', 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("update candidates set clip_status=\'failed\' where search_id=?",(sys.argv[2],)); c.commit()', s.db, String(fixture.searchId)]);
  await context(async (_, p) => {
    let requests = 0;
    p.on('request', q => { if (thumbRequest(q.url())) requests++; });
    await open(s, p, fixture.review, token);
    await p.locator('#review-note').waitFor();
    assert.equal(await p.locator('.cand__thumb[data-thumb="fallback"]').count(), candidates.length);
    assert.equal(requests, 0);
  });
  console.log('PASS thumbnail fallback for a missing, corrupt or never generated clip');

  // A queue larger than one API page stays reachable.
  const large = await freshFixture();
  const total = 1005;
  await run(python, ['-c', `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
cols = [r[1] for r in c.execute("pragma table_info(candidates)") if r[1] != "id"]
row = dict(zip(cols, c.execute("select %s from candidates where search_id=? order by id limit 1" % ",".join(cols), (sys.argv[2],)).fetchone()))
have = c.execute("select count(*) from candidates where search_id=?", (sys.argv[2],)).fetchone()[0]
for n in range(int(sys.argv[3]) - have):
    row["rank"] = 1000 + n
    c.execute("insert into candidates (%s) values (%s)" % (",".join(cols), ",".join("?" * len(cols))), [row[k] for k in cols])
c.commit()
`, s.db, String(large.searchId), String(total)]);
  await context(async (_, p) => {
    let thumbnailReads = 0;
    p.on('request', q => { if (thumbRequest(q.url())) thumbnailReads++; });
    await open(s, p, large.search, await login(s));
    await p.getByText(total + ' candidates in 1 video').waitFor();
    await p.getByText('1000 of ' + total + ' candidates are loaded.', {exact: false}).waitFor();
    await p.goto(s.base + '/' + large.review);
    const notice = p.getByText(`Showing 1000 of ${total} candidates`);
    await notice.waitFor({timeout: 20_000});
    await p.locator('.cand__thumb[data-thumb="ready"]').first().waitFor({timeout: 20_000});
    assert.ok(thumbnailReads > 0 && thumbnailReads < 60, 'only rows near the screen are read: ' + thumbnailReads);
    // Review the first rows, then load the ones that were out of reach.
    const first = await s.json('get', '/searches/' + large.searchId + '/candidates?limit=5', 200, admin);
    for (const candidate of first) {
      await s.call('put', '/candidates/' + candidate.id + '/annotation', 200, {...admin, data: {verdict: 'true_positive'}});
    }
    await p.getByRole('button', {name: 'Load more'}).click();
    await notice.waitFor({state: 'detached', timeout: 20_000});
    assert.equal(await p.locator('.cand-list li').count(), total);
    await p.getByText(`5 of ${total} reviewed`).waitFor();
  });
  console.log('PASS candidates beyond the 1,000-row API page are reachable');

  // A failing status request keeps the first page and says what is missing.
  await run(python, ['-c', 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("delete from annotations where candidate_id in (select id from candidates where search_id=?)",(sys.argv[2],)); c.commit()', s.db, String(large.searchId)]);
  await context(async (_, p) => {
    const supplemental = url => url.pathname.endsWith('/candidates') && (url.searchParams.has('review_state') || url.searchParams.has('verdict'));
    await p.route(supplemental, route => route.fulfill({status: 500, json: {code: 'INTERNAL', message: 'boom'}}));
    await open(s, p, large.search, await login(s));
    await p.getByText('The others could not be loaded.', {exact: false}).waitFor({timeout: 20_000});
    await p.goto(s.base + '/' + large.review);
    await p.getByText(`Showing 1000 of ${total} candidates`).waitFor({timeout: 20_000});
    await p.getByText('The other candidates could not be loaded', {exact: false}).waitFor();
    assert.equal(await p.locator('.cand-list li').count(), 1000);
    await p.locator('#review-note').waitFor();
    await p.unroute(supplemental);
    await p.getByRole('button', {name: 'Retry', exact: true}).click();
    await p.getByText('The other candidates could not be loaded', {exact: false}).waitFor({state: 'detached', timeout: 20_000});
  });
  console.log('PASS a failing supplemental request keeps the first page and is reported');
};
