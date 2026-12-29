// Synthetic archive, disposable browser storage and local fixture only.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const p = await browser.newPage();
    const errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    p.setDefaultTimeout(5000);
    const now = Math.floor(Date.now() / 1000);
    const message = (body, segment, t = now) => ({
      sender: 'me',
      body,
      segment,
      message_at: t,
      time_source: 'wechat',
    });
    const archive = [
      {
        id: 'a'.repeat(16),
        title: '【展会】筹备',
        updated: now,
        extra: [],
        messages: [
          message('我明天跟进展台海报', 1, now - 90000),
          message('展台海报已经完成', 2),
          message('尽快确认下展台布置', 2),
        ],
      },
      { id: 'b'.repeat(16), title: '其他', updated: now, extra: [], messages: [message('其他内容', 1)] },
    ];
    await p.route('**/api/history', (r) => r.fulfill({ json: archive }));
    await p.goto('http://127.0.0.1:18769/#desk');
    await p.waitForFunction(() => records.length === 4);
    await p.click('[data-view="tasks"]');
    await p.selectOption('#state', { label: '优先处理' });
    assert.match(await p.innerText('#records'), /展台布置/);
    await p.selectOption('#state', { label: '疑似已解决' });
    assert.match(await p.innerText('#records'), /跨片段/);
    await p.getByRole('button', { name: '完成', exact: true }).click();
    await p.click('#exitDesk');
    await p.click('#openLibrary');
    await p.click('[data-pane="daily"]');
    await p.selectOption('#briefProject', { label: '展会' });
    const text = await p.innerText('#briefText');
    assert.match(text, /当日标记完成 · 1/);
    assert.doesNotMatch(text, /其他内容/);
    assert.deepEqual(errors, []);
    console.log('跨片段闭环、优先处理与项目简报通过');
  } finally {
    await browser.close();
  }
})();
