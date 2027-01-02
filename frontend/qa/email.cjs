// Email delivery against a real API and worker (VLM_EMAIL_BACKEND=console): the invitation and the
// self-service reset arrive as emails whose links work, and an unknown address gets the same answer.
const assert = require('node:assert/strict');

exports.publicUrl = 'http://qa.invalid';

exports.runEmail = async function runEmail({server: s, context, open, login, head, password, dbEdit}) {
  const admin = await login(s);
  // Clear any setup mail before testing the new invitation.
  await s.worker('--drain');
  assert.equal((await s.json('get', '/health', 200)).email_delivery, true);
  const dialog = p => p.getByRole('dialog');
  // QA_SHOTS=<folder> saves a picture of each new screen.
  const shot = async (p, name) => {
    if (process.env.QA_SHOTS) await p.screenshot({path: require('node:path').join(process.env.QA_SHOTS, name + '.png')});
  };
  const newcomer = 'emailed@example.test';
  const newPassword = 'emailed-new-password';
  // The console backend writes each email to the worker log, as a mail server would deliver it.
  const delivered = async to => {
    const {stderr} = await s.worker('--drain');
    const emails = /\r?\nTo: (\S+)\r?\nSubject: [^\r\n]*\r?\n[\s\S]*?http:\/\/qa\.invalid\/#\/(invite|reset-password)\/([\w%-]+)/g;
    return [...stderr.matchAll(emails)]
      .filter(m => m[1] === to)
      .map(m => ({route: m[2], token: decodeURIComponent(m[3])}));
  };

  let invitation;
  await context(async (_, p) => {
    await open(s, p, '#/users', admin);
    await p.getByRole('button', {name: 'Invite user', exact: true}).click();
    await dialog(p).locator('#invite-email').fill(newcomer);
    const creation = p.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/auth/invitations'));
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    const {expires_at} = await (await creation).json();
    await dialog(p).locator('.dialog-title').getByText('Invitation created', {exact: true}).waitFor();
    await dialog(p).getByText(/An invitation email is scheduled to be sent to/i).waitFor();
    const expiry = await p.evaluate(value => new Date(value).toLocaleString(undefined, {
      dateStyle: 'medium', timeStyle: 'short',
    }), expires_at);
    await dialog(p).getByText('expires on ' + expiry, {exact: false}).waitFor();
    assert.doesNotMatch(await dialog(p).innerText(), /48 hours/);
    assert.equal(await dialog(p).getByText(/Share this link yourself/i).count(), 0);
    await shot(p, 'email-invitation-queued');
    const fallback = (await dialog(p).locator('.copy-box__text').innerText()).trim();
    await dialog(p).getByRole('button', {name: 'Done'}).click();
    [invitation] = await delivered(newcomer);
    assert.ok(invitation, 'the invitation email was logged');
    assert.equal(invitation.route, 'invite');
    assert.ok(fallback.endsWith('#/invite/' + encodeURIComponent(invitation.token)), 'the shown link is the emailed one');
  });

  await context(async (_, p) => {
    await p.goto(s.base + '/#/invite/' + encodeURIComponent(invitation.token));
    await p.locator('#invite-name').fill('Emailed Person');
    await p.locator('#invite-password').fill(password);
    await p.locator('#invite-confirm').fill(password);
    await p.getByRole('button', {name: 'Set password and continue'}).click();
    await p.getByText('No datasets assigned to you yet').waitFor();
  });

  await context(async (_, p) => {
    await p.goto(s.base + '/#/forgot-password');
    await p.locator('#forgot-email').waitFor();
    await shot(p, 'email-forgot-form');
    await p.locator('#forgot-email').fill(newcomer);
    await p.getByRole('button', {name: 'Send reset link'}).click();
    await head(p, 'Check your email').waitFor();
    await shot(p, 'email-forgot-sent');
    const [reset] = await delivered(newcomer);
    assert.ok(reset, 'the password reset email was logged');
    assert.equal(reset.route, 'reset-password');
    await p.goto(s.base + '/#/reset-password/' + encodeURIComponent(reset.token));
    await p.locator('#reset-password').fill(newPassword);
    await p.locator('#reset-confirm').fill(newPassword);
    await p.getByRole('button', {name: 'Set new password'}).click();
    await head(p, 'Password updated').waitFor();
  });
  await s.call('post', '/auth/login', 200, {data: {email: newcomer, password: newPassword}});

  await context(async (_, p) => {
    await p.goto(s.base + '/#/forgot-password');
    await p.locator('#forgot-email').fill('nobody@example.test');
    await p.getByRole('button', {name: 'Send reset link'}).click();
    await head(p, 'Check your email').waitFor();
    const {stderr} = await s.worker('--drain');
    assert.ok(!stderr.includes('DEV email'), 'an unknown address receives nothing');
  });
  console.log('PASS emailed invitation and reset links work; an unknown address gets the same answer and no email');

  // Administrator Email page: read-only settings, a test email, failures and clearing them.
  await dbEdit(s, "insert into email_outbox (kind, recipient, subject, status, attempts, next_attempt_at, last_error, created_at, updated_at) " +
    "values ('invitation', 'bounced@example.test', 'You are invited', 'failed', 6, datetime('now'), 'SMTPRecipientsRefused: recipient refused (SMTP 550)', datetime('now'), datetime('now'))");
  await dbEdit(s, "insert into email_outbox (kind, recipient, subject, status, attempts, next_attempt_at, created_at, updated_at) " +
    "values ('invitation', 'stuck@example.test', 'Invitation', 'sending', 1, datetime('now'), datetime('now'), datetime('now', '-11 minutes'))");
  await context(async (_, p) => {
    await open(s, p, '#/', admin);
    await p.getByRole('link', {name: 'Email', exact: true}).click();
    await head(p, 'Email').waitFor();
    const facts = p.locator('dl.facts');
    await facts.getByText('Console logs only (development, nothing is sent)').waitFor();
    await facts.getByText('http://qa.invalid').waitFor();
    assert.equal(await p.locator('input[type=password]').count(), 0, 'settings are read-only');
    await p.getByRole('cell', {name: 'bounced@example.test'}).waitFor();
    await p.getByText('Given up after 6 attempts').waitFor();
    await p.getByText('SMTPRecipientsRefused: recipient refused (SMTP 550)').waitFor();
    await p.getByText('Delivery may be stuck').waitFor();
    await shot(p, 'email-page');

    const to = p.getByLabel('Send a test email to');
    assert.equal(await to.inputValue(), 'phase3b-admin@example.test', 'defaults to the signed-in Administrator');
    await to.fill('ops@example.test');
    await p.getByRole('button', {name: 'Send test email'}).click();
    await p.getByText('Test email logged').waitFor();
    await p.getByText('Test email written to the API log. No email was sent.').waitFor();
    assert.equal(await p.getByText('The mail server accepted', {exact: false}).count(), 0);

    await p.getByRole('button', {name: 'Clear 1 given-up email'}).click();
    await dialog(p).getByRole('button', {name: 'Cancel'}).click();
    assert.equal((await s.json('get', '/admin/email', 200, {headers: {authorization: 'Bearer ' + admin}})).queue.failed, 1);

    await p.getByRole('button', {name: 'Clear 1 given-up email'}).click();
    await dialog(p).getByRole('button', {name: 'Clear all'}).click();
    await p.getByRole('status').getByText('Cleared 1 given-up email.').waitFor();
    await p.getByText('No email has failed.').waitFor();
    assert.equal(await p.getByRole('cell', {name: 'bounced@example.test'}).count(), 0);
  });
  const viewer = (await s.json('post', '/auth/login', 200, {data: {email: newcomer, password: newPassword}})).access_token;
  await context(async (_, p) => {
    await open(s, p, '#/email', viewer);
    await head(p, 'Administrators only').waitFor();
    assert.equal(await p.getByRole('link', {name: 'Email', exact: true}).count(), 0);
  });
  await s.call('get', '/admin/email', 403, {headers: {authorization: 'Bearer ' + viewer}});
  console.log('PASS the Email page shows the settings, sends a test email and clears given-up emails, for Administrators only');
};
