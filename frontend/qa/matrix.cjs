const {spawnSync} = require('node:child_process');
const path = require('node:path');
const targets = process.argv.slice(2);
if (!targets.length) targets.push('chromium','firefox','webkit','chrome','msedge');
let failed = false;
for (const target of targets) {
  const commands = [['integration.cjs'], ['session-recovery.mjs'], ['integration.cjs','--beta']];
  if (target === 'chromium') commands[2].push('--scale');
  for (const [file,...args] of commands) {
    const run = spawnSync(process.execPath,[path.join(__dirname,file),...args],{
      env:{...process.env, ENGINE:target, CHROME_CHANNEL:''}, stdio:'inherit',
    });
    if (run.error) console.error(run.error.message);
    console.log(target,file,args.join(' '),'exit',run.status,run.signal || '');
    if (run.status !== 0) failed = true;
  }
}
process.exitCode = failed ? 1 : 0;
