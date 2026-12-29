// WH_TEST_QUALITY=1 python -m tests.library_fixture (disposable archive only).
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    p.on('dialog', (d) => d.accept());
    p.setDefaultTimeout(4500);
    await p.goto('http://127.0.0.1:18769/#home');
    await p.click('[data-pane="quality"]');
    await p.selectOption('[aria-label="按重叠风险筛选"]', { label: '关联其他片段' });
    assert.equal(await p.locator('.auditList summary').count(), 0);
    await p.selectOption('[aria-label="按重叠风险筛选"]', { label: '可补全' });
    await p.click('.auditList summary');
    await p.getByText('仅补全 · 昵称 1 / 时间 1').click();
    await p.getByText('撤销最近操作').click();
    await p.getByText('撤销最近操作').waitFor({ state: 'detached' });
    await p.click('.auditList summary');
    await p.getByText('确认合并', { exact: true }).click();
    await p.getByText(/当前净清理 3 条/).waitFor();
    await p.getByText('撤销最近操作').click();
    await p.waitForSelector('.auditList summary');
    await p.click('[data-pane="vault"]');
    await p.click('#vaultEnable');
    await p.waitForSelector('#vaultNow');
    await p.click('#vaultNow');
    await p.getByText(/更新 0 \/ \d+ 份/).waitFor();
    await p.click('#vaultDisable');
    await p.waitForSelector('#vaultNow', { state: 'hidden' });
    assert.deepEqual(errors, []);
    console.log('quality + background sync OK');
  } finally {
    await browser.close();
  }
})();
