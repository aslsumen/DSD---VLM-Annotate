// Dataset members (add, invite, remove), candidate thumbnails and large queues against a real API.
const assert = require('node:assert/strict');

exports.runDatasetUi = async function runDatasetUi({
  server: s, context, freshFixture, open, login, uiLogin, auth, head, run, python, password, emailA, emailB,
  holdDialogRequest,
}) {
  const admin = {headers: auth(await login(s))};
  const fixture = await freshFixture();
  const base = '/datasets/' + fixture.id;
  const thumbs = p => p.locator('.cand-list .cand__thumb');
  const thumbRequest = url => /\/candidates\/\d+\/thumbnail$/.test(url);
  const members = async () => (await s.json('get', base + '/members', 200, admin)).map(m => m.email);
  const field = p => p.locator('#member-email');
  const addButton = p => p.getByRole('button', {name: 'Add member', exact: true});
  const memberRow = (p, text) => p.locator('.members tbody tr').filter({hasText: text});
  const dialog = p => p.getByRole('dialog');
  const removeButton = (p, name) => p.getByRole('button', {name: 'Remove ' + name, exact: true});
  /**
   * The focused element: "dialog" for the dialog panel, a control of the dialog by its text,
   * anything else as "outside: " + its #id, accessible label or tag (BODY when focus is lost).
   */
  const focused = p => p.evaluate(() => {
    const active = document.activeElement;
    if (active?.getAttribute('role') === 'dialog') return 'dialog';
    if (active?.closest('[role=dialog]')) return active.textContent.trim();
    return 'outside: ' + (active?.id ? '#' + active.id : active?.getAttribute('aria-label') || active?.tagName);
  });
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
    // Closing while the invitation is created would hide its link, which is shown only once.
    const invited = await holdDialogRequest(p, 'POST', '/auth/invitations', 'Create invitation');
    await invited();
    await dialog(p).getByText('This server does not send emails', {exact: false}).waitFor();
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

    // Removal asks first, keeps the row on Cancel, and revokes access on confirmation.
    // The dialog is driven from the keyboard, as a keyboard user would (WAI-ARIA dialog pattern).
    await removeButton(p, 'New Comer').focus();
    await p.keyboard.press('Enter');
    await dialog(p).getByText('The review decisions they saved are kept.', {exact: false}).waitFor();
    // Focus starts on Cancel and stays in the dialog both ways.
    assert.equal(await focused(p), 'Cancel');
    const tabs = [];
    for (const key of ['Shift+Tab', 'Shift+Tab', 'Tab', 'Tab', 'Tab']) {
      await p.keyboard.press(key);
      tabs.push(await focused(p));
    }
    assert.deepEqual(tabs, ['Remove member', 'Cancel', 'Remove member', 'Cancel', 'Remove member']);
    // Escape cancels and gives focus back to the button that opened the dialog.
    await p.keyboard.press('Escape');
    await dialog(p).waitFor({state: 'detached'});
    assert.equal(await focused(p), 'outside: Remove New Comer');
    assert.ok((await members()).includes(newcomer));
    for (const dismissal of ['backdrop', 'Cancel', 'Escape']) {
      const opener = removeButton(p, 'New Comer');
      if (dismissal === 'backdrop') {
        await opener.focus();
        await p.keyboard.press('Enter');
        await p.locator('.dialog-backdrop').click({position: {x: 2, y: 2}});
      } else {
        await opener.click();
        if (dismissal === 'Cancel') await dialog(p).getByRole('button', {name: 'Cancel'}).click();
        else await p.keyboard.press('Escape');
      }
      await dialog(p).waitFor({state: 'detached'});
      assert.equal(await focused(p), 'outside: Remove New Comer');
    }
    // A typed address enables Add member, so the lock checked below comes from the running removal.
    const submit = p.locator('.members form button[type=submit]');
    await field(p).fill(spare);
    assert.ok(await submit.isEnabled());
    await removeButton(p, 'New Comer').focus();
    await p.keyboard.press('Enter');
    assert.equal(await focused(p), 'Cancel');
    // While the removal runs, only the dialog says so: the add form stays "Add member", disabled.
    let release;
    const held = new Promise(r => { release = r; });
    const deleting = url => url.pathname.startsWith('/api/v1' + base + '/members/');
    await p.route(deleting, async route => { await held; await route.continue(); });
    await p.keyboard.press('Tab');
    assert.equal(await focused(p), 'Remove member');
    await p.keyboard.press('Enter');
    await dialog(p).getByRole('button', {name: 'Removing…'}).waitFor();
    // Both dialog buttons are now disabled. Focus is on the dialog before any other key is
    // pressed (Chromium would drop it to the page, WebKit would keep it on a disabled button).
    assert.equal(await focused(p), 'dialog');
    assert.equal(await submit.innerText(), 'Add member');
    assert.ok(await submit.isDisabled());
    for (const key of ['Tab', 'Shift+Tab']) {
      await p.keyboard.press(key);
      assert.equal(await focused(p), 'dialog');
    }
    release();
    await p.getByText('New Comer was removed from this dataset.', {exact: false}).waitFor();
    await p.unroute(deleting);
    await memberRow(p, newcomer).waitFor({state: 'detached'});
    // The row and its Remove button are gone: focus goes to the add form, which stays.
    assert.equal(await focused(p), 'outside: #member-email');
    assert.ok(await submit.isEnabled());
    await field(p).fill('');
    assert.ok(!(await members()).includes(newcomer));

    // Someone else removed the member first: the list catches up instead of failing.
    const spareMember = (await s.json('get', base + '/members', 200, admin)).find(m => m.email === spare);
    await s.call('delete', base + '/members/' + spareMember.user_id, 204, admin);
    await removeButton(p, spareMember.full_name).click();
    await dialog(p).getByRole('button', {name: 'Remove member'}).click();
    await p.getByText(spareMember.full_name + ' is no longer a member of this dataset.').waitFor();
    await memberRow(p, spare).waitFor({state: 'detached'});
    assert.equal(await focused(p), 'outside: #member-email');

    // An Administrator listed as a member keeps access: the dialog must not promise otherwise.
    const globalAdmin = 'ui-global-admin@example.test';
    await invite(globalAdmin, 'administrator');
    await s.call('post', base + '/members', 201, {...admin, data: {email: globalAdmin}});
    await p.reload();
    await removeButton(p, 'QA ui-global-admin').click();
    await dialog(p).getByText('Administrators open every dataset, so they keep access to this one.', {exact: false}).waitFor();
    assert.equal(await dialog(p).getByText('will no longer open this dataset', {exact: false}).count(), 0);
    await dialog(p).getByRole('button', {name: 'Remove member'}).click();
    await p.getByText('As an Administrator, they still open every dataset.', {exact: false}).waitFor();
    await memberRow(p, globalAdmin).waitFor({state: 'detached'});
    await s.call('get', base, 200, {headers: auth(await login(s, globalAdmin))});
  });
  console.log('PASS administrator adds, invites, assigns after acceptance and removes members');

  // Dataset Administrator: own dataset only; adds and invites Annotators and Dataset
  // Administrators but not Administrators; removes Annotators only; no account listing.
  const manager = 'ui-manager@example.test';
  const peer = 'ui-peer@example.test';
  const helper = 'ui-helper@example.test';
  await invite(manager, 'dataset_admin');
  await invite(helper, 'annotator');
  await s.call('post', base + '/members', 201, {...admin, data: {email: manager}});
  await context(async (_, p) => {
    const listings = [];
    p.on('request', q => { if (q.url().endsWith('/auth/users')) listings.push(q.url()); });
    await open(s, p, fixture.hash, await login(s, manager));
    await memberRow(p, manager).waitFor();
    await p.getByText('Only an Administrator can remove a Dataset Administrator from this dataset.', {exact: false}).waitFor();
    await field(p).fill('ui-global-admin@example.test');
    await addButton(p).click();
    await p.getByRole('alert').getByText('Dataset Administrators cannot add Administrators', {exact: false}).waitFor();
    await p.getByRole('button', {name: 'Invite new user'}).click();
    await dialog(p).locator('#invite-email').fill(peer);
    await dialog(p).getByRole('radio', {name: 'Dataset Administrator', exact: true}).click();
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    const link = (await dialog(p).locator('.copy-box__text').innerText()).trim();
    await dialog(p).getByRole('button', {name: 'Done'}).click();

    // Accepting the global role and receiving access to this dataset are separate steps.
    const accepted = await s.json('post', '/auth/accept-invitation', 201, {
      data: {token: link.split('/').pop(), full_name: 'QA Peer', password},
    });
    assert.equal(accepted.user.role, 'dataset_admin');
    const peerAuth = {headers: auth(accepted.access_token)};
    await s.call('get', base, 404, peerAuth);
    await field(p).fill(peer);
    await addButton(p).click();
    await memberRow(p, peer).waitFor();
    await s.call('get', base, 200, peerAuth);
    await field(p).fill(helper);
    await field(p).press('Enter');
    await memberRow(p, helper).waitFor();
    await p.getByRole('button', {name: 'Invite new user'}).click();
    assert.deepEqual(await dialog(p).getByRole('radio').allInnerTexts(), ['Annotator', 'Dataset Administrator']);
    await dialog(p).locator('#invite-email').fill(helper);
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    await dialog(p).getByText('an account with this email already exists').waitFor();
    await p.keyboard.press('Escape');
    await dialog(p).waitFor({state: 'detached'});
    assert.deepEqual(listings, []);

    // No Remove button on their own row nor on a peer's; Annotator rows have one.
    assert.equal(await memberRow(p, manager).getByRole('button', {name: /^Remove/}).count(), 0);
    assert.equal(await memberRow(p, peer).getByRole('button', {name: /^Remove/}).count(), 0);
    assert.equal(await memberRow(p, emailB).getByRole('button', {name: /^Remove/}).count(), 1);
    const helperName = 'QA ' + helper.split('@')[0];
    await removeButton(p, helperName).click();
    await dialog(p).getByRole('button', {name: 'Remove member'}).click();
    await memberRow(p, helper).waitFor({state: 'detached'});
  });
  assert.ok((await members()).includes(peer));
  assert.ok(!(await members()).includes(helper));
  // The server enforces the same rules as the hidden buttons.
  const managed = await s.json('get', base + '/members', 200, admin);
  const managerAuth = {headers: auth(await login(s, manager))};
  for (const email of [manager, peer]) {
    await s.call('delete', base + '/members/' + managed.find(m => m.email === email).user_id, 403, managerAuth);
  }
  await s.call('delete', base + '/members/' + managed.find(m => m.email === peer).user_id, 204, admin);
  console.log('PASS dataset administrator adds Annotators and Dataset Administrators, removes Annotators only; the members panel never lists accounts');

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

  // Users page (USR-7): an Administrator changes a role, deactivates and reactivates an account.
  const staff = 'ui-staff@example.test';
  await invite(staff, 'annotator');
  const staffToken = await login(s, staff);
  const account = async () => (await s.json('get', '/auth/users', 200, admin)).find(u => u.email === staff);
  await context(async (_, p) => {
    await open(s, p, '#/users', await login(s));
    const staffName = 'QA ui-staff';
    await p.getByRole('button', {name: 'Change role of ' + staffName}).waitFor();
    // Their own row: another Administrator has to change it.
    assert.ok(await p.getByRole('button', {name: 'Change role of Synthetic Administrator'}).isDisabled());
    assert.ok(await p.getByRole('button', {name: 'Deactivate Synthetic Administrator'}).isDisabled());

    const staffRow = p.locator('tr').filter({hasText: staff});
    let releaseReset;
    const pendingReset = new Promise(resolve => { releaseReset = resolve; });
    await p.route('**/auth/password-reset/links', async route => {
      await pendingReset;
      await route.continue();
    }, {times: 1});
    await staffRow.getByRole('button', {name: 'Reset password'}).click();
    try {
      await staffRow.getByText('Generating…').waitFor();
      assert.ok(await staffRow.getByRole('button', {name: /^Change role/}).isDisabled());
      assert.ok(await staffRow.getByRole('button', {name: /^Deactivate/}).isDisabled());
      assert.ok(await p.getByRole('button', {name: 'Invite user'}).isDisabled());
    } finally {
      releaseReset();
    }
    await dialog(p).getByRole('button', {name: 'Done'}).click();
    await p.getByRole('button', {name: 'Change role of ' + staffName}).click();
    await dialog(p).getByText(staff, {exact: true}).waitFor();
    assert.ok(await dialog(p).getByRole('button', {name: 'Save role'}).isDisabled());
    await dialog(p).getByRole('radio', {name: 'Dataset Administrator', exact: true}).click();
    await dialog(p).getByText('keep the datasets they are a member of', {exact: false}).waitFor();
    await dialog(p).getByRole('button', {name: 'Save role'}).click();
    await p.getByRole('status').getByText(staffName + ' is now a Dataset Administrator.').waitFor();
    assert.equal((await account()).role, 'dataset_admin');
    // The open session gets the new role on its next request.
    assert.equal((await s.json('get', '/auth/me', 200, {headers: auth(staffToken)})).role, 'dataset_admin');

    await p.getByRole('button', {name: 'Deactivate ' + staffName}).click();
    await dialog(p).getByText('signed out everywhere', {exact: false}).waitFor();
    await dialog(p).getByText(staff, {exact: true}).waitFor();
    await p.route('**/auth/users', route => route.fulfill({
      status: 503, json: {code: 'SERVICE_UNAVAILABLE', message: 'List temporarily unavailable'},
    }), {times: 1});
    await dialog(p).getByRole('button', {name: 'Deactivate account'}).click();
    await p.getByText('List temporarily unavailable').waitFor();
    await staffRow.getByText('Deactivated', {exact: true}).waitFor();
    assert.ok(await staffRow.getByRole('button', {name: 'Reset password'}).isDisabled());
    await p.getByRole('status').getByText(staffName + ' is deactivated and was signed out everywhere.').waitFor();
    await p.getByRole('button', {name: 'Reactivate ' + staffName}).waitFor();
    assert.equal((await account()).is_active, false);
    await s.call('get', '/auth/me', 401, {headers: auth(staffToken)});
    const refused = await s.json('post', '/auth/login', 403, {data: {email: staff, password}});
    assert.equal(refused.code, 'ACCOUNT_DISABLED');

    await p.getByRole('button', {name: 'Reactivate ' + staffName}).click();
    await dialog(p).getByText(staff, {exact: true}).waitFor();
    await dialog(p).getByRole('button', {name: 'Reactivate account'}).click();
    await p.getByRole('status').getByText(staffName + ' can sign in again.').waitFor();
    assert.equal((await account()).is_active, true);
  });
  await login(s, staff);
  console.log('PASS administrator changes a role, deactivates and reactivates an account from the Users page');

  // A Dataset Administrator sees their level and below, read-only; an Annotator sees no account list.
  await context(async (_, p) => {
    await open(s, p, '#/users', await login(s, manager));
    const rows = p.locator('.table tbody tr');
    await rows.filter({hasText: manager}).waitFor();
    const listed = await rows.allInnerTexts();
    for (const email of [manager, staff, emailB]) assert.ok(listed.some(row => row.includes(email)), email);
    for (const email of [emailA, 'ui-global-admin@example.test']) assert.ok(!listed.some(row => row.includes(email)), email);
    await p.getByText('Dataset Administrators and Annotators', {exact: false}).first().waitFor();
    assert.equal(await p.getByRole('columnheader', {name: 'Actions'}).count(), 0);
    assert.equal(await p.getByRole('button', {name: /^(Change role|Deactivate|Reactivate|Reset password)/}).count(), 0);
    await p.getByRole('button', {name: 'Invite user'}).waitFor();
  });
  await context(async (_, p) => {
    const listings = [];
    p.on('request', q => { if (q.url().endsWith('/auth/users')) listings.push(q.url()); });
    await open(s, p, '#/', await login(s, emailB));
    const nav = p.getByRole('navigation', {name: 'Primary'});
    await nav.getByText('Datasets', {exact: true}).waitFor();
    assert.equal(await nav.getByText('Users', {exact: true}).count(), 0);
    await p.goto(s.base + '/#/users');
    await p.getByText('Only Administrators and Dataset Administrators can', {exact: false}).waitFor();
    assert.deepEqual(listings, []);
  });
  console.log('PASS dataset administrator lists their level and below read-only; annotator sees no user list');

  // Long account names wrap in the Users table and its dialogs on a phone-sized screen.
  const longEmail = 'maximiliana.wolfeschlegelsteinhausenbergerdorff@example-organisation.test';
  const longName = 'Maximiliana Wolfeschlegelsteinhausenbergerdorff-Featherstonehaugh';
  const longInvite = await s.json('post', '/auth/invitations', 201, {...admin, data: {email: longEmail, role: 'annotator'}});
  await s.call('post', '/auth/accept-invitation', 201, {data: {token: longInvite.token, full_name: longName, password}});
  await context(async (_, p) => {
    await p.setViewportSize({width: 390, height: 844});
    await open(s, p, '#/users', await login(s));
    const row = p.locator('tr').filter({hasText: longEmail});
    await row.waitFor();
    const spill = locator => locator.evaluateAll(nodes => nodes.filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.textContent));
    assert.deepEqual(await spill(row.locator('td').first().locator('span')), []);
    const cell = await row.locator('td').first().boundingBox();
    // Bounded by the long email, but wide enough that ordinary names stay on one line.
    assert.ok(cell.width >= 160 && cell.width <= 330, 'user cell width ' + cell.width);
    const staffName = p.locator('tr').filter({hasText: 'ui-staff@example.test'}).locator('td').first().locator('span.strong');
    const lines = node => { const range = document.createRange(); range.selectNodeContents(node); return range.getClientRects().length; };
    assert.equal(await staffName.evaluate(lines), 1, 'a short name stays on one line');
    assert.ok(await row.locator('td').first().locator('span.strong').evaluate(lines) > 1, 'the long name wraps');
    if (process.env.QA_SHOTS) await p.screenshot({path: process.env.QA_SHOTS + '/users-390.png', fullPage: true});
    const dialogFits = async label => {
      const box = await dialog(p).boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= 390 + 0.5, label + ' dialog spans ' + JSON.stringify(box));
      assert.deepEqual(await spill(dialog(p).locator('.dialog-title, .dialog-body p, .dialog-body strong')), [], label);
      if (process.env.QA_SHOTS) await p.screenshot({path: process.env.QA_SHOTS + '/' + label + '-390.png'});
      await p.keyboard.press('Escape');
      await dialog(p).waitFor({state: 'detached'});
    };
    await row.getByRole('button', {name: /^Change role/}).click();
    await dialogFits('change-role');
    await row.getByRole('button', {name: /^Deactivate/}).click();
    await dialogFits('deactivate');
    await row.getByRole('button', {name: 'Reset password'}).click();
    await dialog(p).getByText(longEmail).waitFor();
    await dialogFits('reset-link');
  });
  console.log('PASS long account names wrap in the Users table and its dialogs at 390 px');

  // Thumbnails come from the protected thumbnail route and carry a real picture.
  const candidates = await s.json('get', '/searches/' + fixture.searchId + '/candidates', 200, admin);
  assert.ok(candidates.length >= 2);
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
      // The server scales frames to 320 px wide.
      assert.deepEqual([picture.jpeg, picture.width], [true, 320]);
      assert.ok(picture.height > 0);
      assert.ok(picture.colours > 8, 'frame of the test pattern is not blank: ' + picture.colours);
    }
    assert.equal(requests.length, candidates.length, 'one thumbnail read per candidate');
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
  // A non-member gets no picture (404 hides that the candidate exists).
  const outsider = 'ui-outsider@example.test';
  await invite(outsider, 'annotator');
  await s.call('get', '/candidates/' + candidates[0].id + '/thumbnail', 404, {headers: auth(await login(s, outsider))});
  console.log('PASS protected candidate thumbnails render once per candidate');

  // Refresh shows what the server holds, even for a decision saved on this screen.
  await context(async (_, p) => {
    // Only the reported total is faked, so that Refresh is offered on a small queue.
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
    // Awaited together, so a timeout of either is caught here and the context can still save its trace.
    const [saved] = await Promise.all([
      p.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith('/annotation')),
      p.getByRole('button', {name: 'Accept candidate (A)', exact: true}).click(),
    ]);
    const {id} = await saved.json();
    await p.getByText(/1 of \d+ reviewed/).waitFor();
    const before = await counts();
    // The same account clears the decision elsewhere (another tab).
    await s.call('delete', '/candidates/' + id + '/annotation', 204, {headers: auth(token)});
    await Promise.all([
      p.waitForResponse(r => r.url().includes('/searches/' + fixture.searchId + '/candidates')),
      p.getByRole('button', {name: 'Refresh', exact: true}).click(),
    ]);
    await p.getByText(/0 of \d+ reviewed/).waitFor();
    assert.deepEqual(await counts(), {accepted: before.accepted - 1, unreviewed: before.unreviewed + 1, reviewed: before.reviewed - 1});
    await p.getByRole('tab', {name: /Unreviewed/}).click();
    assert.equal(await p.locator('.cand-list li').count(), candidates.length);
  });
  console.log('PASS Refresh replaces a decision saved earlier with the server state');

  // Fallback: no frame, broken bytes, or a reply that is not an image.
  for (const [label, reply] of [
    ['missing', {status: 404, contentType: 'application/json', body: '{"code":"THUMBNAIL_NOT_AVAILABLE","message":"none"}'}],
    ['corrupt', {status: 200, contentType: 'image/jpeg', body: 'not a jpeg'}],
    ['not an image', {status: 200, contentType: 'text/html', body: '<html></html>'}],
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
  // The frame is read from the source video, so a failed preview clip still gets one.
  await run(python, ['-c', 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("update candidates set clip_status=\'failed\' where search_id=?",(sys.argv[2],)); c.commit()', s.db, String(fixture.searchId)]);
  await context(async (_, p) => {
    await open(s, p, fixture.review, token);
    await p.waitForFunction(n => [...document.querySelectorAll('.cand__thumb[data-thumb="ready"]')].length === n, candidates.length, {timeout: 20_000});
  });
  console.log('PASS thumbnail fallback for a missing, corrupt or non-image reply; failed clips still get a picture');

  // DS-7: a search runs again on the videos uploaded after it, leaving the processed ones alone.
  const grown = await freshFixture();
  const grownBase = '/datasets/' + grown.id;
  const detail = () => s.json('get', '/searches/' + grown.searchId, 200, admin);
  const before = await detail();
  assert.equal(before.new_videos, 0);
  await context(async (_, p) => {
    await open(s, p, grown.search, await login(s));
    await p.getByRole('link', {name: 'Review candidates'}).waitFor();
    assert.equal(await p.getByRole('button', {name: /^Run on/}).count(), 0);
    await s.call('post', grownBase + '/videos', 201, {...admin, multipart: {file: {
      name: 'synthetic-later.mp4', mimeType: 'video/mp4', buffer: await require('node:fs/promises').readFile(grown.mp4),
    }}});
    assert.equal((await detail()).new_videos, 1);
    // Headless Chromium keeps every tab visible even after bringToFront().
    await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await p.getByRole('button', {name: 'Run on 1 new video'}).waitFor({timeout: 10000});
  });
  await context(async (_, p) => {
    await open(s, p, grown.search, await login(s, emailB));
    await p.getByText('1 ready video of this dataset is not part of this search yet.', {exact: false}).waitFor();
    await p.getByText('A Dataset Administrator or Administrator can run the search on them.', {exact: false}).waitFor();
    assert.equal(await p.getByRole('button', {name: /^Run on/}).count(), 0);
  });
  await context(async (_, p) => {
    await open(s, p, grown.search, await login(s));
    await p.getByText('videos already processed are not run again', {exact: false}).waitFor();
    // The 202 arrives but the refresh after it is held: the page still shows "1 new video",
    // and the button must stay disabled so that a second click sends no second POST.
    let posts = 0, holding = false, releaseDetail, heldDetail;
    const detailHeld = new Promise(resolve => { heldDetail = resolve; });
    const detailReleased = new Promise(resolve => { releaseDetail = resolve; });
    await p.route(url => url.pathname.endsWith('/searches/' + grown.searchId + '/extend'), async route => {
      posts += 1;
      const response = await route.fetch();
      holding = true;
      await route.fulfill({response});
    });
    await p.route(url => url.pathname.endsWith('/searches/' + grown.searchId), async route => {
      if (holding && route.request().method() === 'GET') { heldDetail(); await detailReleased; }
      await route.continue();
    });
    const run = p.getByRole('button', {name: 'Run on 1 new video'});
    await run.click();
    await detailHeld;
    assert.equal(await run.isDisabled(), true, 'the action is enabled again before the refreshed data');
    await run.dispatchEvent('click');
    await p.waitForTimeout(300);
    assert.equal(posts, 1);
    releaseDetail();
    await p.getByRole('button', {name: /^Run on/}).waitFor({state: 'detached'});
    assert.equal(posts, 1);
    await p.unrouteAll({behavior: 'ignoreErrors'});
    await p.locator('.table tbody tr').filter({hasText: 'synthetic-later.mp4'}).waitFor();
    assert.equal(await p.getByText('not part of this search yet', {exact: false}).count(), 0);
    const extended = await detail();
    assert.equal(extended.total_videos, 2);
    assert.equal(extended.new_videos, 0);
    assert.ok(['queued', 'running'].includes(extended.status), extended.status);
    const kept = before.videos[0];
    assert.equal(extended.videos.find(row => row.video_id === kept.video_id).job_id, kept.job_id);
    const again = await s.json('post', grownBase + '/searches/' + grown.searchId + '/extend', 409, admin);
    assert.equal(again.code, 'SEARCH_UP_TO_DATE');
    await s.worker();
    await p.getByRole('link', {name: 'Review candidates'}).waitFor({timeout: 20_000});
    const settled = await detail();
    assert.equal(settled.status, 'done');
    assert.equal(settled.done_videos, 2);
    assert.ok(settled.candidates_total > before.candidates_total);
  });
  console.log('PASS a search runs on a video uploaded after it; the processed video is not run again');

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
    const pages = [];
    p.on('request', q => {
      if (thumbRequest(q.url())) thumbnailReads++;
      if (q.url().includes('/searches/' + large.searchId + '/candidates')) pages.push(new URL(q.url()).searchParams.get('offset'));
    });
    await open(s, p, large.search, await login(s));
    await p.getByText(total + ' candidates in 1 video').waitFor();
    assert.equal(await p.getByText('candidates are loaded', {exact: false}).count(), 0);
    await p.goto(s.base + '/' + large.review);
    await p.locator('#review-note').waitFor({timeout: 20_000});
    await p.waitForFunction(n => document.querySelectorAll('.cand-list li').length === n, total, {timeout: 20_000});
    assert.equal(await p.getByText(/Showing \d+ of/).count(), 0);
    await p.getByText(`0 of ${total} reviewed`).waitFor();
    await p.locator('.cand__thumb[data-thumb="ready"]').first().waitFor({timeout: 20_000});
    assert.ok(thumbnailReads > 0 && thumbnailReads < 60, 'only rows near the screen are read: ' + thumbnailReads);
    // Two pages per load (search page, then review page), each with offsets 0 and 1000.
    assert.deepEqual(pages, ['0', '1000', '0', '1000']);
  });
  console.log('PASS every candidate of a queue larger than one API page is listed');

  // A failing later page keeps the first one and says what is missing.
  await context(async (_, p) => {
    const secondPage = url => url.pathname.endsWith('/candidates') && url.searchParams.get('offset') === '1000';
    await p.route(secondPage, route => route.fulfill({status: 500, json: {code: 'INTERNAL', message: 'boom'}}));
    await open(s, p, large.search, await login(s));
    await p.getByText('The other candidates could not be loaded', {exact: false}).waitFor({timeout: 20_000});
    await p.goto(s.base + '/' + large.review);
    await p.getByText(`Showing 1000 of ${total} candidates`).waitFor({timeout: 20_000});
    await p.getByText('The other candidates could not be loaded', {exact: false}).waitFor();
    assert.equal(await p.locator('.cand-list li').count(), 1000);
    await p.locator('#review-note').waitFor();
    await p.unroute(secondPage);
    await p.getByRole('button', {name: 'Retry', exact: true}).click();
    await p.getByText('The other candidates could not be loaded', {exact: false}).waitFor({state: 'detached', timeout: 20_000});
    assert.equal(await p.locator('.cand-list li').count(), total);
  });
  console.log('PASS a failing later page keeps the first one and is reported');

  // A candidate added between two pages, ordered before the offset, is still listed.
  await context(async (_, p) => {
    let inserted = false;
    const secondPage = url => url.pathname.endsWith('/searches/' + large.searchId + '/candidates') && url.searchParams.get('offset') === '1000';
    await p.route(secondPage, async route => {
      if (!inserted) {
        inserted = true;
        // Same video and start as the first row, rank 0: the server orders it first.
        await run(python, ['-c', `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
cols = [r[1] for r in c.execute("pragma table_info(candidates)") if r[1] != "id"]
row = dict(zip(cols, c.execute("select %s from candidates where search_id=? order by video_id, start_seconds, rank, id limit 1" % ",".join(cols), (sys.argv[2],)).fetchone()))
row["rank"] = 0
c.execute("insert into candidates (%s) values (%s)" % (",".join(cols), ",".join("?" * len(cols))), [row[k] for k in cols])
c.commit()
`, s.db, String(large.searchId)]);
      }
      await route.continue();
    });
    await open(s, p, large.review, await login(s));
    await p.locator('#review-note').waitFor({timeout: 20_000});
    await p.waitForFunction(n => document.querySelectorAll('.cand-list li').length === n, total + 1, {timeout: 20_000});
    assert.ok(inserted);
    assert.equal(await p.getByText('Some candidates may be missing').count(), 0);
  });
  const listed = await s.json('get', '/searches/' + large.searchId + '/candidates?limit=1000&offset=1000', 200, admin);
  assert.equal(listed.length, total + 1 - 1000);
  console.log('PASS a candidate added between two pages is listed');

  // Same as above, then the new read fails: the rows already read stay on screen.
  const insertFirst = () => run(python, ['-c', `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
cols = [r[1] for r in c.execute("pragma table_info(candidates)") if r[1] != "id"]
row = dict(zip(cols, c.execute("select %s from candidates where search_id=? order by video_id, start_seconds, rank, id limit 1" % ",".join(cols), (sys.argv[2],)).fetchone()))
row["rank"] = c.execute("select min(rank) from candidates where search_id=?", (sys.argv[2],)).fetchone()[0] - 1
c.execute("insert into candidates (%s) values (%s)" % (",".join(cols), ",".join("?" * len(cols))), [row[k] for k in cols])
c.commit()
`, s.db, String(large.searchId)]);
  const candidatePage = url => url.pathname.endsWith('/searches/' + large.searchId + '/candidates');
  const searchTotal = async () => (await s.json('get', '/searches/' + large.searchId, 200, admin)).candidates_total;
  await context(async (_, p) => {
    const before = await searchTotal();
    const offsets = [];
    await p.route(candidatePage, async route => {
      const offset = new URL(route.request().url()).searchParams.get('offset');
      offsets.push(offset);
      if (offsets.length === 2) await insertFirst();
      if (offsets.length === 3) return route.fulfill({status: 503, json: {code: 'UNAVAILABLE', message: 'busy'}});
      await route.continue();
    });
    await open(s, p, large.review, await login(s));
    await p.getByText('The other candidates could not be loaded (busy)', {exact: false}).waitFor({timeout: 20_000});
    assert.deepEqual(offsets, ['0', '1000', '0']);
    assert.equal(await p.locator('.cand-list li').count(), before);
    // The 503 is shown, but the list was seen to change: no "Showing X of Y" from the stale total.
    await p.getByText('Some candidates may be missing', {exact: true}).waitFor();
    assert.equal(await p.getByText(/^Showing \d+ of \d+ candidates$/).count(), 0);
    await p.locator('#review-note').waitFor();
    await p.unroute(candidatePage);
    await p.getByRole('button', {name: 'Retry', exact: true}).click();
    await p.waitForFunction(n => document.querySelectorAll('.cand-list li').length === n, before + 1, {timeout: 20_000});
  });
  console.log('PASS a new read that fails keeps the candidates already read');

  // A list that changes during every read: known count only, a warning and Retry.
  await context(async (_, p) => {
    // Three videos finished, but the candidate pages contain rows from just one.
    await p.route(url => url.pathname.endsWith('/searches/' + large.searchId), async route => {
      const response = await route.fetch();
      const search = await response.json();
      await route.fulfill({response, json: {...search, total_videos: 3, done_videos: 3}});
    });
    await p.route(candidatePage, async route => {
      if (new URL(route.request().url()).searchParams.get('offset') === '1000') await insertFirst();
      await route.continue();
    });
    await open(s, p, large.search, await login(s));
    const notice = p.getByText('candidates are loaded.', {exact: false});
    await notice.waitFor({timeout: 20_000});
    const text = await notice.innerText();
    assert.match(text, /^\d+ candidates are loaded\./, text);
    // The title and the Done step say "loaded" too: the true total is unknown.
    const loaded = text.match(/^(\d+)/)[1];
    await p.getByRole('heading', {name: loaded + ' candidates loaded from 1 video', exact: true}).waitFor();
    await p.locator('.step', {hasText: loaded + ' candidates loaded'}).waitFor();
    assert.equal(await p.getByText(/candidates in 1 video/).count(), 0);
    await p.getByText('The search added candidates while the list was loading', {exact: false}).waitFor();
    await p.getByRole('button', {name: 'Retry', exact: true}).waitFor();
    await p.unroute(candidatePage);
    await p.goto(s.base + '/' + large.review);
    await p.locator('#review-note').waitFor({timeout: 20_000});
    await p.waitForFunction(n => document.querySelectorAll('.cand-list li').length === n, await searchTotal(), {timeout: 20_000});
  });
  console.log('PASS a list that keeps changing gives the known count and offers Retry');

  // Without email delivery, Forgot password points to an Administrator instead of offering a form.
  await context(async (_, p) => {
    await p.goto(s.base + '/#/forgot-password');
    await p.getByText('This server does not send password-reset emails', {exact: false}).waitFor();
    await p.getByText('use Reset password on your account', {exact: false}).waitFor();
    assert.equal(await p.locator('#forgot-email').count(), 0);
  });
  console.log('PASS Forgot password without email delivery explains the Administrator link');

  // The Email page says email is off and offers no test email; a Dataset Administrator has no Email page.
  await context(async (_, p) => {
    await open(s, p, '#/email', await login(s));
    await p.getByText('Email is off', {exact: true}).waitFor();
    await p.locator('dl.facts').getByText('Off', {exact: true}).waitFor();
    assert.ok(await p.getByRole('button', {name: 'Send test email'}).isDisabled());
    if (process.env.QA_SHOTS) await p.screenshot({path: process.env.QA_SHOTS + '/email-page-off.png'});
  });
  await context(async (_, p) => {
    await open(s, p, '#/', await login(s, manager));
    await p.getByRole('link', {name: 'Users', exact: true}).waitFor();
    assert.equal(await p.getByRole('link', {name: 'Email', exact: true}).count(), 0);
  });
  console.log('PASS the Email page explains that email is off; only Administrators see it');

  // Datasets list: search by name, ignoring case and accents.
  for (const name of ['Kitchen Vidéos QA', 'Warehouse QA']) await s.json('post', '/datasets', 201, {...admin, data: {name}});
  await context(async (_, p) => {
    await open(s, p, '#/', await login(s, emailB));
    const box = p.getByRole('searchbox', {name: 'Search datasets by name'});
    await box.fill(fixture.name);
    await p.locator('.dataset-card__name').filter({hasText: fixture.name}).first().waitFor();
    await box.fill('Warehouse QA');
    await p.getByText('No dataset matches this search').waitFor();
  });
  await context(async (_, p) => {
    const transient = await s.json('post', '/datasets', 201, {...admin, data: {name: 'Temporary card'}});
    // The filter must work before statistics arrive.
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    await p.route('**/api/v1/datasets/stats', async route => {
      await pending;
      await route.continue();
    });
    await open(s, p, '#/', await login(s));
    const cards = p.locator('.dataset-card__name');
    await cards.filter({hasText: 'Warehouse QA'}).waitFor();
    const all = await cards.count();
    const box = p.getByRole('searchbox', {name: 'Search datasets by name'});
    await box.fill('videos kitchen');
    await p.getByRole('status').getByText('1 of ' + all + ' datasets').waitFor();
    assert.deepEqual(await cards.allInnerTexts(), ['Kitchen Vidéos QA']);
    await box.fill('zzz-no-such-dataset');
    await p.getByText('No dataset matches this search').waitFor();
    await p.getByRole('button', {name: 'Clear search'}).click();
    await p.waitForFunction(n => document.querySelectorAll('.dataset-card__name').length === n, all);
    assert.equal(await box.inputValue(), '');
    await s.call('delete', '/datasets/' + transient.id, 204, {
      headers: {...admin.headers, 'If-Match': transient.deletion_etag},
    });
    release();
    await p.locator('.dataset-card__stats .figure').filter({hasText: /^0$/}).first().waitFor();
    assert.equal(await cards.count(), all - 1);
    assert.equal(await cards.filter({hasText: transient.name}).count(), 0);
  });
  console.log('PASS datasets are searched by name, ignoring case and accents');

  // A stale confirmation must not delete a replacement with the same name: IDs are never reused.
  await context(async (_, p) => {
    const data = {name: 'Reused number'};
    const original = await s.json('post', '/datasets', 201, {...admin, data});
    const path = '/datasets/' + original.id;
    await open(s, p, '#/workspace' + path, await login(s));
    await p.getByRole('button', {name: 'Delete dataset'}).click();
    await dialog(p).getByLabel('Type ' + data.name + ' to confirm').fill(data.name);
    await s.call('delete', path, 204, {headers: {...admin.headers, 'If-Match': original.deletion_etag}});
    const replacement = await s.json('post', '/datasets', 201, {...admin, data});
    assert.notEqual(replacement.id, original.id);
    await dialog(p).getByRole('button', {name: 'Delete dataset'}).click();
    await p.getByText('DATASET_NOT_FOUND', {exact: true}).first().waitFor();
    await dialog(p).waitFor({state: 'detached'});
    const kept = await s.json('get', '/datasets/' + replacement.id, 200, admin);
    assert.equal(kept.deletion_etag, replacement.deletion_etag);
  });
  console.log('PASS stale confirmation preserves the replacement dataset');

  await context(async (_, p) => {
    const ds = await s.json('post', '/datasets', 201, {...admin, data: {name: 'Changing inventory'}});
    const path = '/datasets/' + ds.id;
    await open(s, p, '#/workspace' + path, await login(s));
    const remove = p.locator('.page-header').getByRole('button', {name: 'Delete dataset'});
    await remove.click();
    await dialog(p).getByRole('textbox').fill(ds.name);
    await s.call('post', path + '/searches', 202, {...admin, data: {prompt: 'wave', adapter_name: 'mock'}});
    await dialog(p).getByRole('button', {name: 'Delete dataset'}).click();
    await p.getByText('DATASET_CHANGED', {exact: true}).first().waitFor();
    await dialog(p).waitFor({state: 'detached'});
    await p.locator('.page-header').getByText(/0 videos · 1 search/).waitFor();
    await remove.click();
    await dialog(p).getByText(/0 videos and 1 search/).waitFor();
    assert.equal(await dialog(p).getByRole('textbox').inputValue(), '');
    await dialog(p).getByRole('textbox').fill(ds.name);
    await dialog(p).getByRole('button', {name: 'Delete dataset'}).click();
    await p.getByRole('searchbox', {name: 'Search datasets by name'}).waitFor();
    await s.call('get', path, 404, admin);
  });
  console.log('PASS a changed deletion summary requires a new confirmation');

  // A multiline name confirms when typed on one line; a long unbroken name wraps at 390 px.
  await context(async (_, p) => {
    await p.setViewportSize({width: 390, height: 844});
    const token = await login(s);
    const multi = await s.json('post', '/datasets', 201, {...admin, data: {name: 'Line one\nLine two'}});
    await open(s, p, '#/workspace/datasets/' + multi.id, token);
    await p.getByRole('button', {name: 'Delete dataset'}).click();
    const typed = dialog(p).getByRole('textbox');
    await typed.fill('Line one Line two');
    assert.equal(await dialog(p).getByRole('button', {name: 'Delete dataset'}).isEnabled(), true);
    await dialog(p).getByRole('button', {name: 'Cancel'}).click();
    await s.call('delete', '/datasets/' + multi.id, 204, {headers: {...admin.headers, 'If-Match': multi.deletion_etag}});

    const long = await s.json('post', '/datasets', 201, {...admin, data: {name: 'W'.repeat(200)}});
    await open(s, p, '#/workspace/datasets/' + long.id, token);
    await p.getByRole('button', {name: 'Delete dataset'}).click();
    await dialog(p).waitFor();
    const widths = await p.evaluate(() => {
      const box = el => el.getBoundingClientRect();
      const dialogBox = document.querySelector('[role="dialog"]');
      return {
        page: document.documentElement.scrollWidth,
        heading: box(document.querySelector('.page-header h1')).right,
        dialog: box(dialogBox).right,
        overflow: [...dialogBox.querySelectorAll('*')].filter(el => el.scrollWidth > el.clientWidth + 1 &&
          getComputedStyle(el).overflowX === 'visible' && el.clientWidth > 0).length,
      };
    });
    assert.ok(widths.page <= 390, JSON.stringify(widths));
    assert.ok(widths.heading <= 390 && widths.dialog <= 390, JSON.stringify(widths));
    assert.equal(widths.overflow, 0, JSON.stringify(widths));
    if (process.env.QA_SHOTS) await p.screenshot({path: process.env.QA_SHOTS + '/dataset-delete-long-390.png'});
    await dialog(p).getByRole('button', {name: 'Cancel'}).click();
    await s.call('delete', '/datasets/' + long.id, 204, {headers: {...admin.headers, 'If-Match': long.deletion_etag}});
  });
  console.log('PASS multiline and long dataset names confirm and wrap at 390 px');

  // A deletion answered after the person opened another dataset must not move them.
  await context(async (_, p) => {
    const token = await login(s);
    const slow = await s.json('post', '/datasets', 201, {...admin, data: {name: 'Slow answer'}});
    const other = await s.json('post', '/datasets', 201, {...admin, data: {name: 'Opened meanwhile'}});
    let release, sent;
    const held = new Promise(resolve => { release = resolve; });
    const requested = new Promise(resolve => { sent = resolve; });
    await p.route(url => url.pathname.endsWith('/datasets/' + slow.id), async route => {
      if (route.request().method() !== 'DELETE') return route.continue();
      sent();
      const response = await route.fetch();
      await held;
      await route.fulfill({response});
    });
    await open(s, p, '#/workspace/datasets/' + slow.id, token);
    await p.getByRole('button', {name: 'Delete dataset'}).click();
    await dialog(p).getByRole('textbox').fill(slow.name);
    await dialog(p).getByRole('button', {name: 'Delete dataset'}).click();
    await requested;
    await p.evaluate(id => { location.hash = '#/workspace/datasets/' + id; }, other.id);
    await head(p, other.name).waitFor();
    release();
    await p.waitForTimeout(500);
    assert.equal(await p.evaluate(() => location.hash), '#/workspace/datasets/' + other.id);
    await head(p, other.name).waitFor();
    await s.call('get', '/datasets/' + slow.id, 404, admin);
  });
  console.log('PASS a late deletion answer does not leave the dataset opened meanwhile');

  // EXP-2: an export holds the accepted candidates; rejected ones are added as negatives only when ticked.
  const labelled = await freshFixture();
  const labelledCandidates = await s.json('get', '/searches/' + labelled.searchId + '/candidates', 200, admin);
  assert.ok(labelledCandidates.length >= 2, 'the mock search proposes at least two candidates');
  const [kept, dropped] = labelledCandidates;
  await s.call('put', '/candidates/' + kept.id + '/annotation', 200, {...admin, data: {verdict: 'true_positive'}});
  await s.call('put', '/candidates/' + dropped.id + '/annotation', 200, {...admin, data: {verdict: 'false_positive'}});
  await context(async (_, p) => {
    await open(s, p, '#/export?dataset=' + labelled.id, await login(s));
    const rejectedBox = p.getByRole('checkbox', {name: 'Include rejected candidates as negatives'});
    const create = p.getByRole('button', {name: 'Create export', exact: true});
    const posted = () => p.waitForRequest(r => r.method() === 'POST' && /\/datasets\/\d+\/exports$/.test(new URL(r.url()).pathname));
    assert.equal(await rejectedBox.isChecked(), false, 'accepted only by default');
    let request = posted();
    await create.click();
    assert.deepEqual((await request).postDataJSON(), {include_unreviewed: false, include_rejected: false, format: 'openlabel'});
    await s.worker('--drain');
    await p.reload();
    await p.getByText('Ready', {exact: true}).first().waitFor({timeout: 20_000});
    await p.getByRole('checkbox', {name: 'Include rejected candidates as negatives'}).check();
    request = posted();
    await p.getByRole('button', {name: 'Create export', exact: true}).click();
    assert.equal((await request).postDataJSON().include_rejected, true);
    await s.worker('--drain');
    await p.reload();
    await p.getByText('· with rejected as negatives').waitFor({timeout: 20_000});
    if (process.env.QA_SHOTS) await p.screenshot({path: process.env.QA_SHOTS + '/export-rejected-option.png', fullPage: true});
  });
  const [withRejected, acceptedOnly] = await s.json('get', '/datasets/' + labelled.id + '/exports', 200, admin);
  assert.deepEqual([acceptedOnly.include_rejected, acceptedOnly.item_count], [false, 1]);
  assert.deepEqual([withRejected.include_rejected, withRejected.item_count], [true, 2]);
  console.log('PASS exports leave rejected candidates out unless "Include rejected candidates as negatives" is ticked');

  // Reviews can change between the request and the worker's snapshot.
  const changed = await freshFixture();
  const changedBase = '/datasets/' + changed.id + '/exports';
  await s.call('post', changedBase, 202, {...admin, data: {include_unreviewed: true}});
  const changedCandidates = await s.json('get', '/searches/' + changed.searchId + '/candidates', 200, admin);
  for (const row of changedCandidates) {
    await s.call('put', '/candidates/' + row.id + '/annotation', 200, {...admin, data: {verdict: 'false_positive'}});
  }
  await s.worker('--drain');
  await context(async (_, p) => {
    await open(s, p, '#/export?dataset=' + changed.id, await login(s));
    await p.getByText('No candidates match the export options anymore', {exact: false}).waitFor();
    assert.equal(await p.getByRole('button', {name: 'Download'}).count(), 0);
    await p.getByRole('checkbox', {name: 'Include unreviewed candidates'}).check();
    await p.getByRole('button', {name: 'Create export', exact: true}).click();
    await p.getByText('No candidates match the selected options.', {exact: false}).waitFor();
  });
  assert.equal((await s.json('get', changedBase, 200, admin)).length, 1);
  console.log('PASS empty exports show a reason both at creation and after reviews change');

  // Deleting a dataset: refused while a search runs, then removes videos, searches, decisions and exports.
  const doomed = await freshFixture();
  const doomedBase = '/datasets/' + doomed.id;
  const [candidate] = await s.json('get', '/searches/' + doomed.searchId + '/candidates', 200, admin);
  await s.call('put', '/candidates/' + candidate.id + '/annotation', 200, {...admin, data: {verdict: 'true_positive'}});
  const exported = await s.json('post', doomedBase + '/exports', 202, {...admin, data: {}});
  await s.worker();
  const running = await s.json('post', doomedBase + '/searches', 202, {...admin, data: {prompt: 'A person waves.', adapter_name: 'mock'}});
  await context(async (_, p) => {
    await open(s, p, doomed.hash, await login(s, emailB));
    await head(p, doomed.name).waitFor();
    assert.equal(await p.getByRole('button', {name: 'Delete dataset'}).count(), 0);
  });
  await context(async (_, p) => {
    await open(s, p, doomed.hash, await login(s));
    const remove = p.getByRole('button', {name: 'Delete dataset'});
    await remove.waitFor();
    assert.ok(await remove.isDisabled());
    const current = await s.json('get', doomedBase, 200, admin);
    const busy = await s.json('delete', doomedBase, 409, {headers: {...admin.headers, 'If-Match': current.deletion_etag}});
    assert.equal(busy.code, 'DATASET_BUSY');
    await s.call('post', doomedBase + '/searches/' + running.id + '/cancel', 200, admin);
    await p.waitForFunction(() => !document.querySelector('.page-header button.btn-danger')?.disabled, null, {timeout: 20_000});
    await remove.click();
    await dialog(p).getByText('every review decision and every export of this dataset', {exact: false}).waitFor();
    const confirm = dialog(p).getByRole('button', {name: 'Delete dataset'});
    assert.ok(await confirm.isDisabled());
    await dialog(p).getByLabel('Type ' + doomed.name + ' to confirm').fill('QA');
    assert.ok(await confirm.isDisabled());
    await dialog(p).getByLabel('Type ' + doomed.name + ' to confirm').fill(doomed.name);
    await confirm.click();
    await p.waitForFunction(() => location.hash === '#/' || location.hash === '');
    await p.getByRole('heading', {name: 'Datasets'}).waitFor();
  });
  await s.call('get', doomedBase, 404, admin);
  await s.call('get', '/searches/' + doomed.searchId, 404, admin);
  await s.call('get', '/exports/' + exported.export.id, 404, admin);
  await s.call('get', '/candidates/' + candidate.id, 404, admin);
  await s.call('get', base, 200, admin);
  console.log('PASS dataset deletion waits for running searches, then removes videos, searches, decisions and exports');
};
