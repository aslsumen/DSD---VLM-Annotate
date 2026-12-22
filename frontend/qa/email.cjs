// Email delivery against a real API and worker (VLM_EMAIL_BACKEND=console): the invitation and the
// self-service reset arrive as emails whose links work, and an unknown address gets the same answer.
const assert = require('node:assert/strict');

exports.publicUrl = 'http://qa.invalid';

exports.runEmail = async function runEmail({server: s, context, open, login, head, password}) {
  const admin = await login(s);
  // Setting up the accounts invited the annotator: that email goes out first, to someone else.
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
    const emails = /\nTo: (\S+)\nSubject: [^\n]*\n[\s\S]*?http:\/\/qa\.invalid\/#\/(invite|reset-password)\/([\w%-]+)/g;
    return [...stderr.matchAll(emails)]
      .filter(m => m[1] === to)
      .map(m => ({route: m[2], token: decodeURIComponent(m[3])}));
  };

  let invitation;
  await context(async (_, p) => {
    await open(s, p, '#/users', admin);
    await p.getByRole('button', {name: 'Invite user', exact: true}).click();
    await dialog(p).locator('#invite-email').fill(newcomer);
    await dialog(p).getByRole('button', {name: 'Create invitation'}).click();
    await dialog(p).locator('.dialog-title').getByText('Invitation sent', {exact: true}).waitFor();
    await dialog(p).getByText('An invitation email is on its way to', {exact: false}).waitFor();
    assert.equal(await dialog(p).getByText('does not send emails', {exact: false}).count(), 0);
    await shot(p, 'email-invitation-sent');
    const fallback = (await dialog(p).locator('.copy-box__text').innerText()).trim();
    await dialog(p).getByRole('button', {name: 'Done'}).click();
    [invitation] = await delivered(newcomer);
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
};
