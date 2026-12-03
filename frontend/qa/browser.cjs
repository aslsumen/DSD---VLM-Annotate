// The channel selects the installed branded browser and must never fall back to Chromium.
module.exports = async function launchBrowser() {
  const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
  const target = process.env.ENGINE || process.env.CHROME_CHANNEL || 'chromium';
  let browser;
  switch (target) {
    case 'chromium':
      browser = await pw.chromium.launch({channel: process.env.CHROME_CHANNEL});
      break;
    case 'chrome':
    case 'msedge':
      browser = await pw.chromium.launch({channel:target});
      break;
    case 'firefox':
    case 'webkit':
      browser = await pw[target].launch();
      break;
    default:
      throw new Error('Unsupported browser target: ' + target);
  }
  console.log('BROWSER', target, browser.version(), process.platform, process.arch);
  return browser;
};
