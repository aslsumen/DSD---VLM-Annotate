// Intersection of Vite 7, @vitejs/plugin-react 5 and Vitest 4 in frontend/package-lock.json.
// Runs before npm ci, so it must not depend on installed packages.
function supported(version) {
  if (!/^\d+\.\d+\.\d+$/.test(version)) return false;
  const [major, minor] = version.split(".").map(Number);
  return (major === 20 && minor >= 19) || (major === 22 && minor >= 12) || major >= 24;
}

if (require.main === module && !supported(process.versions.node)) {
  console.error(`Node.js 20.19+ (20.x), 22.12+ (22.x) or >=24 required (found ${process.version}).`);
  process.exitCode = 1;
}

module.exports = supported;
