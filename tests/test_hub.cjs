// Only run against the disposable library fixture.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1400, height: 960 }, locale: 'zh-CN' });
    const errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    p.on('dialog', (d) => d.accept());
    p.setDefaultTimeout(6000);
    const tab = (id) => p.click('[data-pane="' + id + '"]');
    await p.goto('http://127.0.0.1:18769/#home');
    await p.waitForSelector('#numbers article');
    const count = await p.evaluate(() => chats.length);
    await tab('quality');
    await p.waitForSelector('#quality article');
    await tab('gallery');
    await p.waitForFunction(() => document.querySelector('#assetsGrid').textContent);
    await tab('accounts');
    await p.fill('#accountName', '本地演示' + Date.now());
    await p.click('#newAccount');
    await p.locator('#accountList article').last().getByText('切换账号').waitFor();
    await p.locator('#accountList article').last().getByText('切换账号').click();
    await p.waitForURL('**/?account=*#home');
    await p.waitForFunction(() => document.querySelector('#stats').textContent.includes('会话'));
    assert.equal(await p.evaluate(() => chats.length), 0);
    await tab('intake');
    await p.waitForFunction(() => !document.querySelector('#identityFields').disabled);
    assert.equal(await p.inputValue('#identityNames'), '');
    assert.equal(await p.isVisible('#readInbox'), false);
    for (const [i, name] of ['市集筹备组', '市集设计组'].entries()) {
      const txt = ['修改海报样式', '修改签到位置', '修改入场时间', '市集海报可能延期，请确认？']
        .map((s, j) => '·小夏\n2026年4月17日 11:0' + j + '\n' + name + s)
        .join('\n');
      await p.setInputFiles('#archives', {
        name: '分享.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from(txt),
      });
      await p.click('#previewFiles');
      await p.waitForFunction(() => !document.querySelector('#mapping').hidden);
      await p.fill('#newTitle', name);
      await p.click('#writeFiles');
      await p.waitForFunction((n) => chats.length === n, i + 1);
    }
    await tab('home');
    assert.match(await p.innerText('#attention'), /延期/);
    assert.match(await p.innerText('#attention'), /反复修改/);
    assert.match(await p.innerText('#attention'), /可能未回复/);
    await p.fill('#crossTerm', '海报');
    await p.click('#crossFind');
    assert.match(await p.innerText('#crossList'), /2 个群/);
    assert.deepEqual(
      await p.evaluate(() => {
        const c = chats[0],
          now = Math.ceil(Date.now() / 1000);
        $('learning').checked = true;
        trackReply(c.id, '明天确认下');
        const msg = { body: '明天确认下', sender: 'me', captured_at: now, message_at: now };
        c.messages.push({ ...msg, time_source: 'import' });
        measureReplies();
        const before = saved('wechat.replyScores', []);
        c.messages.push({ ...msg, time_source: 'wechat' });
        measureReplies();
        return [before, saved('wechat.replyScores', []), JSON.stringify(localStorage).includes(msg.body)];
      }),
      [[], [100], false],
    );
    await tab('jobs');
    await p.locator('#journal article').first().getByText('撤销导入').click();
    await p.waitForFunction(() => chats.length === 1);
    await tab('accounts');
    await p.locator('#accountList article').first().getByText('切换账号').click();
    await p.waitForURL('http://127.0.0.1:18769/#home');
    await p.waitForFunction(() => document.querySelector('#stats').textContent.includes('会话'));
    assert.equal(await p.evaluate(() => chats.length), count);
    assert.deepEqual(await p.evaluate(() => saved('wechat.replyScores', [])), []);
    assert.deepEqual(errors, []);
    console.log('工作首页、风险、跨群、回复对比、质量、账号隔离和撤销通过');
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
