// Runs the speech-service unit tests (npm run test:speech). Uses services/speech/.venv when it
// exists (it has PyAV and NumPy, so the real-media decoding tests run too), otherwise the first
// Python 3.9+ on PATH (those tests are then skipped; no models are ever needed).
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import { findPython, speechDir, venvPython } from './speech-common.mjs';

const python = fs.existsSync(venvPython()) ? [venvPython(), []] : findPython();
if (!python) {
  console.error('Python 3.9 or newer is required for the speech-service tests.');
  process.exit(1);
}
const [cmd, pre] = python;
const res = spawnSync(cmd, [...pre, '-m', 'unittest', 'discover', '-s', 'tests', '-t', '.'], {
  cwd: speechDir,
  stdio: 'inherit',
});
process.exit(res.status ?? 1);
