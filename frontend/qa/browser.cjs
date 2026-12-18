// Playwright browser selection for QA and demo-video scripts.
// - ENGINE=chromium (default) auto-detects an installed Chromium/Chrome binary:
//   explicit PLAYWRIGHT_CHROMIUM_EXECUTABLE, the Playwright cache (any installed
//   revision on Windows/macOS/Linux), then common Chrome/Chromium install paths.
// - ENGINE=chrome / msedge / firefox / webkit use Playwright channels/engines.
// No browser is ever downloaded here.
const fs = require('fs');
const os = require('os');
const path = require('path');

function existsFile(candidate) {
  try { return !!candidate && fs.statSync(candidate).isFile(); } catch { return false; }
}

function listDirs(parent) {
  try { return fs.readdirSync(parent, {withFileTypes: true}).filter((d) => d.isDirectory()).map((d) => d.name); } catch { return []; }
}

function playwrightCacheRoots() {
  const home = os.homedir();
  if (process.platform === 'win32') {
    return [path.join(process.env.LOCALAPPDATA || path.join(home, 'AppData', 'Local'), 'ms-playwright')];
  }
  if (process.platform === 'darwin') return [path.join(home, 'Library', 'Caches', 'ms-playwright')];
  return [path.join(home, '.cache', 'ms-playwright'), path.join(home, '.cache', 'ms-playwright-go')];
}

function scanPlaywrightCache() {
  const found = [];
  for (const root of playwrightCacheRoots()) {
    for (const entry of listDirs(root).filter((name) => /^chromium-\d+$/.test(name)).sort().reverse()) {
      const base = path.join(root, entry);
      const suffixes = process.platform === 'win32'
        ? ['chrome-win64/chrome.exe', 'chrome-win/chrome.exe', 'chrome-win/chrome-headless-shell.exe']
        : process.platform === 'darwin'
          ? ['chrome-mac/Chromium.app/Contents/MacOS/Chromium', 'chrome-mac-arm64/Chromium.app/Contents/MacOS/Chromium', 'chrome-mac-x64/Chromium.app/Contents/MacOS/Chromium']
          : ['chrome-linux64/chrome', 'chrome-linux/chrome'];
      for (const suffix of suffixes) {
        const binary = path.join(base, ...suffix.split('/'));
        if (existsFile(binary)) found.push(binary);
      }
    }
  }
  return found;
}

function commonChromePaths() {
  const home = os.homedir();
  if (process.platform === 'win32') {
    const roots = [process.env.PROGRAMFILES, process.env['PROGRAMFILES(X86)'], process.env.LOCALAPPDATA].filter(Boolean);
    return roots.flatMap((root) => [
      path.join(root, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      path.join(root, 'Chromium', 'Application', 'chrome.exe'),
    ]);
  }
  if (process.platform === 'darwin') {
    return [
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      '/Applications/Chromium.app/Contents/MacOS/Chromium',
      path.join(home, 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    ];
  }
  return [
    '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser',
    '/snap/bin/chromium', '/opt/google/chrome/chrome',
  ];
}

function detectChromiumExecutable(pw) {
  // 1. Explicit override always wins.
  if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE) return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  // 2. Playwright's own expected revision, if already installed.
  try {
    const expected = pw.chromium.executablePath();
    if (existsFile(expected)) return expected;
  } catch { /* fall through to filesystem scan */ }
  // 3. Any installed Playwright Chromium revision (e.g. package expects 1248 but 1259 is present).
  const cached = scanPlaywrightCache();
  if (cached.length) return cached[0];
  // 4. System Chrome/Chromium.
  for (const candidate of commonChromePaths()) if (existsFile(candidate)) return candidate;
  return null;
}

module.exports = async function launchBrowser() {
  const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
  const target = process.env.ENGINE || process.env.CHROME_CHANNEL || 'chromium';
  let browser;
  switch (target) {
    case 'chromium': {
      const executablePath = detectChromiumExecutable(pw);
      const options = executablePath ? {executablePath} : {};
      try {
        browser = await pw.chromium.launch(options);
      } catch (error) {
        // Last resort on hosts where only a branded Chrome/Edge is installed.
        if (process.platform === 'darwin' || process.platform === 'linux') {
          throw error;
        }
        try {
          browser = await pw.chromium.launch({channel: 'chrome'});
        } catch {
          throw error;
        }
      }
      if (executablePath) console.log('BROWSER_EXECUTABLE', executablePath);
      break;
    }
    case 'chrome':
    case 'msedge':
      browser = await pw.chromium.launch({channel: target});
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
