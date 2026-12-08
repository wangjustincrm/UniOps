// D0-7 spike checks. Runs inside the Playwright Docker image (see ../run.sh).
// Serves each production build with the production CSP from this process,
// drives it with playwright-core, and writes ../results/results.json.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const RESULTS = path.join(ROOT, 'results');
const CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; " +
  "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";
const EXE = '/ms-playwright/chromium_headless_shell-1155/chrome-linux/headless_shell';
const AXE = fs.readFileSync(path.join(HERE, 'node_modules/axe-core/axe.min.js'), 'utf8');

const CANDIDATES = [
  { id: 'baseui', label: 'Base UI (as-is)', dist: 'baseui/dist', port: 4701 },
  { id: 'baseui-csp', label: 'Base UI + CSPProvider disableStyleElements', dist: 'baseui/dist-csp', port: 4705 },
  { id: 'aria', label: 'React Aria Components (as-is)', dist: 'aria/dist', port: 4702 },
  { id: 'aria-csp', label: 'React Aria + static pressable stylesheet', dist: 'aria/dist-csp', port: 4706 },
  { id: 'radix', label: 'Radix (as-is)', dist: 'radix/dist', port: 4703 },
  { id: 'radix-shim', label: 'Radix + CSSOM alias', dist: 'radix/dist-shim', port: 4704 },
];

const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png' };

function serve(dir, port) {
  const root = path.join(ROOT, dir);
  const server = http.createServer((req, res) => {
    let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    if (p.endsWith('/')) p += 'index.html';
    const file = path.join(root, path.normalize(p));
    if (!file.startsWith(root)) { res.writeHead(403); res.end(); return; }
    fs.readFile(file, (err, data) => {
      if (err) { res.writeHead(404, { 'Content-Security-Policy': CSP }); res.end('not found'); return; }
      res.writeHead(200, {
        'Content-Type': TYPES[path.extname(file)] ?? 'application/octet-stream',
        'Content-Security-Policy': CSP,
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(data);
    });
  });
  return new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve(server)));
}

const INIT = () => {
  window.__csp = [];
  document.addEventListener('securitypolicyviolation', (e) => {
    window.__csp.push({
      directive: e.effectiveDirective, blocked: e.blockedURI, sample: e.sample,
      source: `${e.sourceFile}:${e.lineNumber}:${e.columnNumber}`,
    });
  }, true);
};

async function isActive(locator) {
  return locator.evaluate((el) => el === document.activeElement || el.contains(document.activeElement));
}
async function activeDesc(page) {
  return page.evaluate(() => {
    const a = document.activeElement;
    if (!a) return 'none';
    const name = a.getAttribute('aria-label') || a.textContent?.trim().slice(0, 30) || '';
    return `${a.tagName.toLowerCase()}${a.id ? '#' + a.id : ''}[role=${a.getAttribute('role') ?? ''}] "${name}"`;
  });
}
async function describedText(locator) {
  return locator.evaluate((el) => {
    const ids = (el.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean);
    return ids.map((id) => document.getElementById(id)?.textContent ?? '').join(' | ');
  });
}

/** Runs one named step; records pass/fail and keeps going. */
function stepper(list) {
  return async (name, fn) => {
    try {
      const detail = await fn();
      list.push({ name, pass: true, detail: detail ?? '' });
    } catch (e) {
      list.push({ name, pass: false, detail: String(e.message ?? e).split('\n')[0].slice(0, 300) });
    }
  };
}
function assert(cond, msg) { if (!cond) throw new Error(msg); }

async function openPicker(scope, page) {
  await scope.getByTestId('parent-trigger').click();
  const lb = page.getByRole('listbox');
  await lb.waitFor({ state: 'visible', timeout: 3000 });
  return lb;
}

async function formScenario(step, page, scope, tag, opener) {
  const code = scope.getByLabel('Code', { exact: true });
  const name = scope.getByLabel('Name', { exact: true });
  await step(`${tag}: submit empty shows both errors, focuses Code`, async () => {
    await scope.getByRole('button', { name: 'Save' }).click();
    await scope.getByText('Code is required').waitFor({ timeout: 2000 });
    await scope.getByText('Name is required').waitFor({ timeout: 2000 });
    assert(await isActive(code), `focus is on ${await activeDesc(page)}`);
    const inv = await code.getAttribute('aria-invalid');
    const desc = await describedText(code);
    return `aria-invalid=${inv}; describedby="${desc}"`;
  });
  await step(`${tag}: error linked to field (aria-describedby)`, async () => {
    const desc = await describedText(name);
    assert(desc.includes('Name is required'), `Name describedby="${desc}"`);
    return desc;
  });
  await step(`${tag}: code filled, submit focuses Name`, async () => {
    await code.fill('A1');
    await code.blur();
    await scope.getByRole('button', { name: 'Save' }).click();
    await page.waitForTimeout(150);
    assert(await isActive(name), `focus is on ${await activeDesc(page)}`);
    assert(!(await scope.getByText('Code is required').isVisible()), 'Code error still visible');
  });
  await step(`${tag}: picker opens with 8 options, choose one`, async () => {
    const lb = await openPicker(scope, page);
    const n = await lb.getByRole('option').count();
    assert(n === 8, `options=${n}`);
    await lb.getByRole('option', { name: 'Dairy' }).click();
    await lb.waitFor({ state: 'hidden', timeout: 3000 });
    const t = await scope.getByTestId('parent-trigger').textContent();
    assert(t.includes('Dairy'), `trigger text "${t}"`);
    if (opener) assert(await page.getByRole('dialog', { name: 'New category' }).isVisible(), 'dialog closed by picker');
    return `focus after choose: ${await activeDesc(page)}`;
  });
  if (opener) {
    await step(`${tag}: Escape in picker closes only the picker`, async () => {
      const lb = await openPicker(scope, page);
      await page.keyboard.press('Escape');
      await lb.waitFor({ state: 'hidden', timeout: 3000 });
      await page.waitForTimeout(200);
      assert(await page.getByRole('dialog', { name: 'New category' }).isVisible(), 'dialog was closed too');
    });
  }
}

async function scenarios(browser, base, cand) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.addInitScript(INIT);
  const consoleCsp = [];
  page.on('console', (m) => { if (/Content Security Policy/i.test(m.text())) consoleCsp.push(m.text().slice(0, 400)); });
  page.on('pageerror', (e) => { if (/Content Security Policy/i.test(e.message)) consoleCsp.push(e.message.slice(0, 400)); });
  const steps = [];
  const step = stepper(steps);
  await page.goto(base + '/');
  await page.getByRole('heading', { level: 1 }).waitFor();

  const pageForm = page.getByTestId('page-form');
  await formScenario(step, page, pageForm, 'page', null);
  await step('page: valid submit shows Saved', async () => {
    await pageForm.getByLabel('Name', { exact: true }).fill('Alpha');
    await pageForm.getByLabel('Name', { exact: true }).blur();
    await pageForm.getByRole('button', { name: 'Save' }).click();
    await page.getByTestId('status').getByText('Saved A1 (page)').waitFor({ timeout: 2000 });
  });

  const opener = page.getByRole('button', { name: 'New category (dialog)' });
  const dialog = page.getByRole('dialog', { name: 'New category' });
  const openDialog = async () => {
    await opener.click();
    await dialog.waitFor({ state: 'visible', timeout: 3000 });
    await page.waitForTimeout(200);
  };
  await step('dialog: opens, focus moves inside, named', async () => {
    await openDialog();
    assert(await isActive(dialog), `focus is on ${await activeDesc(page)}`);
    const nm = await dialog.evaluate((el) => el.getAttribute('aria-labelledby')
      ? document.getElementById(el.getAttribute('aria-labelledby'))?.textContent : el.getAttribute('aria-label'));
    assert(nm === 'New category', `accessible name "${nm}"`);
  });
  await step('focus return: Escape', async () => {
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden', timeout: 3000 });
    await page.waitForTimeout(200);
    assert(await isActive(opener), `focus is on ${await activeDesc(page)}`);
  });
  await step('focus return: Cancel', async () => {
    await openDialog();
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await dialog.waitFor({ state: 'hidden', timeout: 3000 });
    await page.waitForTimeout(200);
    assert(await isActive(opener), `focus is on ${await activeDesc(page)}`);
  });
  await openDialog().catch(() => {});
  await formScenario(step, page, dialog, 'dialog', opener);
  await step('focus return: after valid submit (+ Saved)', async () => {
    await dialog.getByLabel('Name', { exact: true }).fill('Beta');
    await dialog.getByLabel('Name', { exact: true }).blur();
    await dialog.getByRole('button', { name: 'Save' }).click();
    await dialog.waitFor({ state: 'hidden', timeout: 3000 });
    await page.waitForTimeout(200);
    await page.getByTestId('status').getByText('Saved A1 (dialog)').waitFor({ timeout: 2000 });
    assert(await isActive(opener), `focus is on ${await activeDesc(page)}`);
  });

  // Keyboard table.
  const grid = page.getByRole('grid', { name: 'Items' });
  const rowIndexOfFocus = () => page.evaluate(() => {
    const r = document.activeElement?.closest('[role=row], tr');
    if (!r) return -1;
    return [...document.querySelectorAll('[role=grid] tbody tr')].indexOf(r);
  });
  const count = () => page.getByTestId('sel-count').textContent();
  const bodyRows = grid.locator('tbody tr');
  await step('table: 10 body rows', async () => {
    const n = await bodyRows.count();
    assert(n === 10, `rows=${n}`);
  });
  await step('table: arrow keys move focus', async () => {
    await bodyRows.nth(0).focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    const i = await rowIndexOfFocus();
    assert(i === 2, `focused row index ${i} (${await activeDesc(page)})`);
    await page.keyboard.press('ArrowUp');
    const j = await rowIndexOfFocus();
    assert(j === 1, `after ArrowUp row index ${j}`);
  });
  await step('table: Space toggles selection, count shown', async () => {
    await page.keyboard.press('Space');
    assert((await bodyRows.nth(1).getAttribute('aria-selected')) === 'true', 'row 1 not aria-selected');
    let c = await count();
    assert(/^1 selected/.test(c), `count "${c}"`);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Space');
    c = await count();
    assert(/^2 selected/.test(c), `count "${c}"`);
    await page.keyboard.press('Space');
    c = await count();
    assert(/^1 selected/.test(c), `after untoggle count "${c}"`);
  });
  await step('table: select-all checkbox', async () => {
    const all = grid.getByRole('checkbox', { name: 'Select all rows' });
    // React Aria's checkbox input is visually hidden: click its label instead.
    const allTarget = (await all.evaluateHandle((el) => el.closest('label') ?? el)).asElement();
    await allTarget.click();
    let c = await count();
    assert(/^10 selected/.test(c), `after select all "${c}"`);
    await allTarget.click();
    c = await count();
    assert(/^0 selected/.test(c), `after clear all "${c}"`);
    await all.focus();
    await page.keyboard.press('Space');
    c = await count();
    assert(/^10 selected/.test(c), `keyboard select all "${c}"`);
  });

  await page.waitForTimeout(300);
  const violations = await page.evaluate(() => window.__csp);
  await ctx.close();
  return { steps, violations, consoleCsp };
}

/** UX probe: a single mouse click on Save right after correcting a field (no blur first). */
async function rawClickProbe(browser, base) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(base + '/');
  const f = page.getByTestId('page-form');
  const save = f.getByRole('button', { name: 'Save' });
  await save.click();
  await f.getByText('Name is required').waitFor({ timeout: 2000 });
  await f.getByLabel('Code', { exact: true }).fill('A1');
  await save.click();
  await page.waitForTimeout(200);
  const firstFocusesName = await isActive(f.getByLabel('Name', { exact: true }));
  await f.getByLabel('Name', { exact: true }).fill('N1');
  await save.click();
  await page.waitForTimeout(300);
  const firstSaves = /Saved/.test(await page.getByTestId('status').textContent());
  await ctx.close();
  return { firstClickAfterFixFocusesNext: firstFocusesName, firstClickAfterFixSaves: firstSaves };
}

async function runAxe(page) {
  await page.evaluate(AXE + '\n;void 0');
  return page.evaluate(async () => {
    // eslint-disable-next-line no-undef
    const r = await axe.run(document, { resultTypes: ['violations'] });
    return r.violations.map((v) => ({
      id: v.id, impact: v.impact, help: v.help, tags: v.tags.filter((t) => /^wcag|best-practice/.test(t)),
      targets: v.nodes.slice(0, 4).map((n) => n.target.join(' ')),
      nodes: v.nodes.length,
    }));
  });
}

async function axeStates(browser, base) {
  const out = {};
  const fresh = async () => {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await ctx.newPage();
    await page.goto(base + '/');
    await page.getByRole('heading', { level: 1 }).waitFor();
    return { ctx, page };
  };
  const states = {
    'dialog closed': async () => {},
    'dialog open': async (page) => {
      await page.getByRole('button', { name: 'New category (dialog)' }).click();
      await page.getByRole('dialog', { name: 'New category' }).waitFor();
      await page.waitForTimeout(300);
    },
    'picker open (page)': async (page) => {
      await openPicker(page.getByTestId('page-form'), page);
      await page.waitForTimeout(300);
    },
    'picker open (in dialog), extra': async (page) => {
      await page.getByRole('button', { name: 'New category (dialog)' }).click();
      const d = page.getByRole('dialog', { name: 'New category' });
      await d.waitFor();
      await openPicker(d, page);
      await page.waitForTimeout(300);
    },
  };
  for (const [name, setup] of Object.entries(states)) {
    const { ctx, page } = await fresh();
    try {
      await setup(page);
      out[name] = await runAxe(page);
    } catch (e) {
      out[name] = { error: String(e.message ?? e).split('\n')[0] };
    }
    await ctx.close();
  }
  return out;
}

async function narrow(browser, base) {
  const ctx = await browser.newContext({ viewport: { width: 360, height: 740 } });
  const page = await ctx.newPage();
  const m = () => page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth,
  }));
  await page.goto(base + '/');
  await page.getByRole('heading', { level: 1 }).waitFor();
  const pageM = await m();
  await page.getByRole('button', { name: 'New category (dialog)' }).click();
  const d = page.getByRole('dialog', { name: 'New category' });
  await d.waitFor();
  await page.waitForTimeout(300);
  const dialogM = await m();
  const box = await d.boundingBox();
  await openPicker(d, page).catch(() => {});
  await page.waitForTimeout(200);
  const pickerM = await m();
  await ctx.close();
  return {
    page: pageM, dialog: dialogM, pickerInDialog: pickerM,
    dialogBox: box && { x: Math.round(box.x), width: Math.round(box.width) },
    pass: pageM.scrollWidth <= pageM.clientWidth && dialogM.scrollWidth <= dialogM.clientWidth,
  };
}

async function rtl(browser, base, id) {
  const ctx = await browser.newContext({ viewport: { width: 720, height: 640 } });
  const page = await ctx.newPage();
  await page.goto(base + '/?dir=rtl');
  await page.getByRole('heading', { level: 1 }).waitFor();
  const note = {};
  try {
    await page.getByRole('button', { name: 'New category (dialog)' }).click();
    const d = page.getByRole('dialog', { name: 'New category' });
    await d.waitFor();
    await page.waitForTimeout(300);
    // Measure the trigger first: a modal picker may aria-hide the dialog, hiding it from getByRole.
    const t = await d.getByTestId('parent-trigger').boundingBox();
    note.dialogDirection = await d.evaluate((el) => getComputedStyle(el).direction);
    const lb = await openPicker(d, page);
    await page.waitForTimeout(300);
    const p = await lb.boundingBox();
    note.htmlDir = await page.evaluate(() => document.documentElement.dir);
    note.popupRightEdgeVsTrigger = p && t ? Math.round((p.x + p.width) - (t.x + t.width)) : null;
    note.popupLeftEdgeVsTrigger = p && t ? Math.round(p.x - t.x) : null;
    const file = `results/${id}-rtl.png`;
    await page.screenshot({ path: path.join(ROOT, file) });
    note.screenshot = file;
  } catch (e) {
    note.error = String(e.message ?? e).split('\n')[0];
  }
  await ctx.close();
  return note;
}

const only = process.argv.slice(2);
const browser = await chromium.launch({ executablePath: EXE });
const results = {};
for (const c of CANDIDATES) {
  if (only.length && !only.includes(c.id)) continue;
  if (!fs.existsSync(path.join(ROOT, c.dist, 'index.html'))) { results[c.id] = { label: c.label, missing: true }; continue; }
  const server = await serve(c.dist, c.port);
  const base = `http://127.0.0.1:${c.port}`;
  console.log(`== ${c.label}`);
  try {
    const sc = await scenarios(browser, base, c);
    const ax = await axeStates(browser, base);
    const nw = await narrow(browser, base);
    const rt = await rtl(browser, base, c.id);
    const rc = await rawClickProbe(browser, base).catch((e) => ({ error: String(e.message ?? e).split('\n')[0] }));
    results[c.id] = { label: c.label, ...sc, axe: ax, narrow: nw, rtl: rt, rawClick: rc };
    console.log(`  raw click probe: ${JSON.stringify(rc)}`);
    for (const s of sc.steps) console.log(`  ${s.pass ? 'PASS' : 'FAIL'} ${s.name}${s.detail ? ' -- ' + s.detail : ''}`);
    console.log(`  CSP violations: ${sc.violations.length}; console CSP lines: ${sc.consoleCsp.length}`);
    for (const [k, v] of Object.entries(ax)) console.log(`  axe ${k}: ${Array.isArray(v) ? v.map((x) => `${x.id}(${x.nodes})`).join(', ') || '0' : JSON.stringify(v)}`);
    console.log(`  360px: ${JSON.stringify(nw)}`);
    console.log(`  rtl: ${JSON.stringify(rt)}`);
  } finally {
    await new Promise((r) => server.close(r));
  }
}
await browser.close();
fs.mkdirSync(RESULTS, { recursive: true });
const file = path.join(RESULTS, only.length ? `results-${only.join('-')}.json` : 'results.json');
fs.writeFileSync(file, JSON.stringify(results, null, 2));
console.log(`wrote ${path.relative(ROOT, file)}`);
