/* Time to the first interactive Chugg board under Chrome's "Fast 4G" preset and 4x CPU throttling.

   Needs Playwright from outside the project (Chugg has no npm install), for example:
     uv run chugg build && uv run chugg preview &
     NODE_PATH="$(npm root -g)" node scripts/first-board-timing.cjs http://127.0.0.1:4173/ --runs 3

   Each run opens a fresh browser context (no HTTP cache, no service worker) for the cold load,
   waits for the service worker to take control, then navigates again for the warm load. The
   page taps Start the moment it is enabled, then taps one of its own pieces as soon as the
   board accepts input, so "board" includes the one-second opening-name reveal before every
   drill. --cpu N sets the CPU slowdown (default 4); --shots DIR saves a cold-load timeline. */
const {chromium} = require('playwright');
const fs = require('fs');
const path = require('path');

const args = process.argv.slice(2);
const url = args.find((arg, index) => !arg.startsWith('--') && !args[index - 1]?.startsWith('--')) || 'http://127.0.0.1:4173/';
const option = name => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined);
const runs = Number(option('--runs') || 3);
const shots = option('--shots');
const label = option('--label') || 'run';
const cpu = Number(option('--cpu') || 4);

// Chrome DevTools' "Fast 4G" preset (front_end/core/sdk/NetworkManager.ts).
const FAST_4G = {
  offline: false,
  latency: 60 * 2.75,
  downloadThroughput: (9 * 1000 * 1000) / 8 * 0.9,
  uploadThroughput: (1.5 * 1000 * 1000) / 8 * 0.9,
};

/* Runs in the page before any app script and records milestones relative to navigation. */
function probe() {
  const marks = {};
  const mark = name => { if (!(name in marks)) marks[name] = Math.round(performance.now()); };
  const settings = JSON.parse(sessionStorage.getItem('probe') || '{}');
  // Whitespace-insensitive DOM, to check that Python's first render changes nothing.
  const canon = node => {
    if (node.nodeType === Node.TEXT_NODE) return JSON.stringify(node.data.replace(/\s+/g, ' ').trim()).replace(/^""$/, '');
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const attributes = [...node.attributes].map(item => `${item.name}=${JSON.stringify(item.value)}`).sort();
    return `<${node.localName} ${attributes.join(' ')}>${[...node.childNodes].map(canon).join('')}</>`;
  };
  let host;
  // Whoever binds last owns the events: Python on main; the shell first, then Python, here.
  Object.defineProperty(window, 'chuggHost', {
    configurable: true,
    get: () => host,
    set: value => {
      const bind = value.bind;
      value.bind = function (callback) {
        marks.binds = (marks.binds || 0) + 1;
        const shell = Boolean(document.getElementById('chugg-shell'));
        if (marks.binds !== (shell ? 2 : 1)) return bind.call(this, callback);
        mark('python');
        const before = canon(document.getElementById('root'));
        const result = bind.call(this, callback);
        // Python renders right after binding, in the same task.
        if (shell) setTimeout(() => {
          const after = canon(document.getElementById('root'));
          marks.handoffUnchanged = before === after;
          if (!marks.handoffUnchanged) {
            let at = 0;
            while (before[at] === after[at]) at += 1;
            marks.handoffDiff = [before.slice(Math.max(0, at - 120), at + 120), after.slice(Math.max(0, at - 120), at + 120)];
          }
          report();
        });
        report();
        return result;
      };
      host = value;
    },
  });
  const report = () => {
    const bytes = performance.getEntriesByType('resource')
      .filter(entry => !marks.interactive || entry.responseEnd <= marks.interactive)
      .reduce((sum, entry) => sum + entry.transferSize, performance.getEntriesByType('navigation')[0]?.transferSize || 0);
    window.__report?.(JSON.stringify({origin: performance.timeOrigin, marks, bytes}));
  };
  // The longest stretch the main thread could not run a timer, once the board was interactive.
  let tick = performance.now();
  setInterval(() => {
    const now = performance.now();
    if (marks.interactive && now - tick > (marks.freeze || 0)) { marks.freeze = Math.round(now - tick); marks.freezeAt = Math.round(tick); }
    tick = now;
  }, 20);
  const check = () => {
    const start = document.querySelector('.start-button');
    if (start && !start.disabled && !marks.startEnabled) {
      mark('startEnabled');
      start.click();
    }
    if (document.querySelector('.opening-intro')) mark('intro');
    if (document.querySelector('.chessboard')) mark('board');
    const own = document.querySelector('.chessboard.interactive .square[data-draggable]');
    if (own && !marks.interactive) {
      mark('interactive');
      if (!settings.noTap) { marks.tapped = Math.round(performance.now()); own.click(); }
    }
    if (marks.tapped && document.querySelector('.square.selected')) mark('responded');
    report();
  };
  new MutationObserver(check).observe(document, {subtree: true, childList: true, attributes: true});
  document.addEventListener('DOMContentLoaded', check);
}

async function run(browser, index) {
  const result = {};
  const cold = await open(browser, index, true);
  result.cold = await cold.load(cold.timeline ? timelineShots : undefined);
  if (cold.timeline) result.moved = await playAfterPython(cold);
  await cold.context.close();
  // Warm: install the service worker without throttling, let it precache and take control,
  // then load again under the same throttling.
  const warm = await open(browser, index, false, false);
  await warm.page.goto(url);
  await warm.page.waitForFunction(() => navigator.serviceWorker?.controller, null, {timeout: 300000, polling: 500});
  await warm.page.waitForTimeout(3000);
  await warm.throttle();
  result.warm = await warm.load();
  if (warm.timeline) {
    await warm.page.waitForTimeout(500);
    await warm.page.screenshot({path: path.join(shots, `${label}-warm-loaded.png`)});
  }
  await warm.context.close();
  return result;
}

async function open(browser, index, cold, throttled = true) {
  const context = await browser.newContext({
    viewport: {width: 390, height: 844},
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    userAgent: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36',
  });
  const reports = new Map();
  await context.exposeBinding('__report', (_source, text) => {
    const report = JSON.parse(text);
    reports.set(report.origin, report);
  });
  const page = await context.newPage();
  const timeline = Boolean(shots) && index === 0;
  if (timeline) {
    fs.mkdirSync(shots, {recursive: true});
    await page.addInitScript(() => sessionStorage.setItem('probe', JSON.stringify({noTap: true})));
  }
  await page.addInitScript(probe);
  // A cold load never gets its service worker: registration stays pending, as it does while a
  // real first visit is still precaching, so the worker can't reload or speed up the page.
  if (cold) await page.addInitScript(() => { ServiceWorkerContainer.prototype.register = () => new Promise(() => {}); });
  const throttle = async () => {
    const session = await context.newCDPSession(page);
    await session.send('Network.enable');
    await session.send('Network.emulateNetworkConditions', FAST_4G);
    if (cpu > 1) await session.send('Emulation.setCPUThrottlingRate', {rate: cpu});
  };
  if (throttled) await throttle();

  // The first report after a navigation identifies its time origin; later reloads have others.
  const state = {context, page, timeline, throttle};
  state.load = async during => {
    const seen = new Set(reports.keys());
    await page.goto(url, {waitUntil: 'commit'});
    const pending = during?.(state);
    const deadline = Date.now() + 300000;
    let origin;
    for (;;) {
      origin ??= [...reports.keys()].find(key => !seen.has(key));
      const marks = origin && reports.get(origin).marks;
      if (marks && marks.python && marks.interactive && (marks.responded || timeline) && ('handoffUnchanged' in marks || marks.binds === 1)) {
        await pending;
        return reports.get(origin);
      }
      if (Date.now() > deadline) throw new Error(`Timed out: ${JSON.stringify(marks)}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  };
  return state;
}

/* Screenshots of what a user sees at 1 s and 3 s and once Python is live, then a move that
   Python answers. Runs alongside the cold load's measurement. */
async function timelineShots(state) {
  const {page} = state;
  for (const at of [1000, 3000]) {
    await page.waitForFunction(ms => performance.now() >= ms, at, {polling: 20});
    await page.screenshot({path: path.join(shots, `${label}-cold-${at / 1000}s.png`)});
  }
  await page.waitForFunction(() => document.querySelector('.chessboard.interactive'), null, {timeout: 300000, polling: 100});
}

async function playAfterPython(state) {
  const {page} = state;
  const moved = await playExpected(page);
  await page.waitForTimeout(1200);
  await page.screenshot({path: path.join(shots, `${label}-after-python-move.png`)});
  return moved;
}

async function playExpected(page) {
  await page.waitForTimeout(500);
  await page.screenshot({path: path.join(shots, `${label}-cold-loaded.png`)});
  // Play the expected move: two wrong guesses reveal it as a hint, which is then played.
  const count = await page.locator('.training-count').textContent();
  for (let guess = 0; guess < 2; guess += 1) {
    const hinted = await page.locator('.square.hinted').count();
    if (hinted) break;
    const pieces = await page.locator('.square[data-draggable]').evaluateAll(nodes => nodes.map(node => node.dataset.value));
    for (const source of pieces) {
      await page.click(`[data-testid="square-${source}"]`);
      const targets = await page.locator('.destination').evaluateAll(nodes => nodes.map(node => node.closest('.square').dataset.value));
      if (targets.length) { await page.click(`[data-testid="square-${targets.at(-1)}"]`); break; }
      await page.click(`[data-testid="square-${source}"]`);
    }
    if ((await page.locator('.training-count').textContent()) !== count) return true;
  }
  const hinted = await page.locator('.square.hinted').evaluateAll(nodes => nodes.map(node => [node.dataset.value, Boolean(node.dataset.draggable)]));
  const from = hinted.find(([, own]) => own)?.[0];
  const to = hinted.find(([, own]) => !own)?.[0];
  if (!from || !to) return false;
  await page.click(`[data-testid="square-${from}"]`);
  await page.click(`[data-testid="square-${to}"]`);
  await page.waitForTimeout(300);
  return (await page.locator('.training-count').textContent()) !== count;
}

(async () => {
  const browser = await chromium.launch({headless: true, args: ['--disable-dev-shm-usage', '--no-sandbox']});
  const results = [];
  for (let index = 0; index < runs; index += 1) {
    const result = await run(browser, index);
    console.log(JSON.stringify(result));
    results.push(result);
  }
  await browser.close();
  const median = values => values.sort((a, b) => a - b)[Math.floor(values.length / 2)];
  for (const phase of ['cold', 'warm']) {
    const row = {};
    for (const key of ['startEnabled', 'board', 'interactive', 'responded', 'python']) {
      row[key] = median(results.map(result => result[phase].marks[key]).filter(Number.isFinite));
    }
    row.kib = Math.round(median(results.map(result => result[phase].bytes)) / 1024);
    console.log(`${label} ${phase} median: ${JSON.stringify(row)}`);
  }
})();
