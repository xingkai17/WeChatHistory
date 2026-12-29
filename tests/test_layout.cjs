// Run against tests.library_fixture only, using synthetic conversations.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ locale: 'zh-CN' });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.setDefaultTimeout(4000);
    const now = Math.floor(Date.now() / 1000);
    const messages = ['东门集合吗？', '市集改到周六了', '收到', '我会带上物料'].map((body, i) => ({
      body,
      segment: 1,
      sender: i === 2 ? 'me' : 'other',
      nickname: i === 0 ? '小林' : '小夏',
      message_at: now - 300 + i * 60,
      captured_at: now,
      time_source: 'wechat',
    }));
    const chat = {
      id: 'a'.repeat(16),
      title: '群聊·春日市集筹备组'.repeat(4),
      category: '普通微信群',
      updated: now,
      messages: [...messages, {...messages[0], segment: 2, repeat_of: 0, captured_at: now - 86400}],
      extra: [],
    };
    await page.route('**/api/history', (r) => r.fulfill({ json: [chat] }));
    await page.goto('http://127.0.0.1:18769/');
    await page.waitForSelector('.entry');
    assert.equal(await page.locator('#thread .row').count(), 4);
    await page.click('#repeats');
    await page.waitForFunction(() => document.querySelectorAll('#thread .row').length === 5);
    await page.click('#repeats');
    await page.waitForFunction(() => document.querySelectorAll('#thread .row').length === 4);
    assert.equal(await page.evaluate(() => {
      const item={name:'示例',body:'同一条预览',stamp:'10:01',sidebar:1,first_seen:1000};
      return compactPreviews([item,item,{...item,notification:1},{...item,stamp:'10:02'},
        {...item,first_seen:100000}]).length;
    }),4);
    for (const width of [1440, 1151, 1024, 981, 800, 741, 740, 390, 320]) {
      await page.setViewportSize({ width, height: 720 });
      const overflow = await page.evaluate(() =>
        ['body', 'header', '#rail', '.filters', '.heading', 'footer'].filter((q) => {
          const node = document.querySelector(q);
          return node.scrollWidth > node.clientWidth + 1;
        }),
      );
      assert.deepEqual(overflow, [], String(width));
      if (width <= 740) {
        await page.click('.entry');
        assert.equal(await page.isVisible('#thread'), true);
        await page.click('#back');
      }
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.keyboard.press('Control+k');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'search');
    await page.click('#dateToggle');
    await page.fill('#day', '2000-01-01');
    assert.equal(await page.locator('.entry').count(), 0);
    await page.click('#clearDay');
    await page.selectOption('#person', { index: 1 });
    await page.click('#replyHere');
    assert.equal(await page.inputValue('#incoming'), '东门集合吗？');
    await page.click('#closeReply');
    await page.click('[data-mode=me]');
    assert.equal(await page.isDisabled('#replyHere'), true);
    await page.click('#compact');
    await page.reload();
    await page.waitForSelector('#thread.compact .bubble');
    for (const [button, pane, close] of [
      ['openHome', 'home', 'libClose'],
      ['openAccounts', 'accounts', 'libClose'],
      ['quickImport', 'identityNames', 'libClose'],
      ['openCoverage', 'coverage', 'exitDesk'],
    ]) {
      await page.click('#' + button);
      await page.waitForSelector('#' + pane);
      await page.click('#' + close);
    }
    assert.deepEqual(errors, []);
    console.log('布局、搜索和日期、群成员回复、显示偏好及快捷入口通过');
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
