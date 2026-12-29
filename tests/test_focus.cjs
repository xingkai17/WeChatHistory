// Run against tests.library_fixture only. Synthetic chats and previews.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ locale: 'zh-CN' });
    page.setDefaultTimeout(3500);
    const errors = [];
    page.on('pageerror', (e) => {
      errors.push(e.message);
      console.error(e.message);
    });
    const now = Math.floor(Date.now() / 1000);
    const message = (body, i) => ({
      body,
      sender: 'other',
      nickname: '小禾',
      segment: 1,
      message_at: now - 600 + i * 60,
      captured_at: now,
      time_source: 'wechat',
    });
    const data = ['一组', '二组'].map((name, i) => ({
      id: (i ? 'b' : 'a').repeat(16),
      title: '群聊·' + name,
      category: '普通群',
      updated: now,
      extra: [],
      messages: [message(i ? '市集改为周六，因为下雨，影响布展' : '市集决定周五开场', i)],
    }));
    data[0].messages.push(message('市集请你明天跟进下布展', 2));
    data[1].messages.push({
      ...message('稍后确认', 3),
      nickname: null,
      speaker_hint: '示例昵称',
      message_at: null,
      time_source: 'unknown',
      time_bounds: [now - 600, null],
    });
    await page.route('**/api/history', (r) => r.fulfill({ json: data }));
    await page.route('**/api/coverage', (r) =>
      r.fulfill({
        json: {
          state: {},
          items: [now, now - 120].map((first_seen) => ({
            name: '一组',
            body: '预览示例',
            first_seen,
            matched: false,
          })),
        },
      }),
    );
    await page.goto('http://127.0.0.1:18769/#home');
    const click = (s, t) =>
      page.locator(s).getByRole('button', { name: t, exact: true }).first().click();
    const tab = (t) => click('#focusTabs', t);
    const content = () => page.innerText('#focusResults');
    const fill = (name, value) => page.getByLabel(name, { exact: true }).first().fill(value);
    await page.waitForSelector('.entry', { state: 'attached' });
    await click('#focusLinks', '缺口与纠错');
    await page
      .getByText(/最近正文采集于/)
      .first()
      .waitFor();
    assert.match(await content(), /最近正文采集于/);
    assert.match(await content(), /2 次观察 → 1 组同文/);
    const mode = page.getByLabel('核对类型');
    await mode.selectOption('unknown');
    assert.match(await content(), /不早于/);
    await click('#focusResults', '标注群成员');
    await click('#focusEditor', '填入候选');
    assert.equal(await page.getByLabel('本条群昵称').inputValue(), '示例昵称');
    await fill('本条群昵称', '手动示例');
    await click('#focusEditor', '保存本条昵称');
    await mode.selectOption('manual');
    assert.match(await content(), /手动示例 · 人工标注/);
    await click('#focusResults', '修改标注');
    await click('#focusEditor', '撤销本条标注');
    await mode.selectOption('unknown');
    assert.match(await content(), /未知群成员 1/);
    await mode.selectOption('all');
    await page
      .locator('#focusResults article')
      .filter({ hasText: '市集请你' })
      .first()
      .getByText('纠错', { exact: true })
      .click();
    await fill('正确昵称', '小河');
    await click('#focusEditor', '保存昵称纠错');
    assert.match(await content(), /小禾 → 小河/);
    await fill('查会话、原文或昵称', '小河');
    assert.match(await content(), /可核对正文 · 2 条/);
    await tab('订阅回顾');
    await fill('关键词或发言人', '市集');
    await click('#focusTools', '添加订阅');
    assert.match(await content(), /3 条未读归档/);
    await click('#focusResults', '标记本批已读');
    assert.match(await content(), /0 条未读归档/);
    data[1].messages.push(message('市集最新消息', 3));
    await page.evaluate(() => load(true));
    assert.match(await content(), /1 条未读归档/);
    await click('#focusResults', '查看跨群讨论');
    assert.match(await content(), /2 个群/);
    assert.match(await content(), /原因线索 · 下雨/);
    await click('#focusResults', '记住这次变更');
    await fill('可复用的经验', '市集雨天备用计划');
    await click('#focusEditor', '保存记忆');
    assert.match(await content(), /市集雨天备用计划/);
    await click('#focusResults', '编辑');
    await fill('可复用的经验', '市集雨天启用室内场地');
    await click('#focusEditor', '保存记忆');
    await page.reload();
    await page.waitForSelector('.entry', { state: 'attached' });
    await click('#focusLinks', '会前与催办');
    await fill('参会人、项目或话题', '市集');
    assert.match(await page.inputValue('#focusResults textarea'), /室内场地/);
    assert.match(await page.getByLabel('催办草稿').inputValue(), /布展/);
    await page.evaluate(() => profileStore.setItem(taskKey(records.find((r) => r.task)), '已完成'));
    await fill('参会人、项目或话题', '布展');
    assert.equal(await page.getByLabel('催办草稿').count(), 0);
    await tab('长期记忆');
    page.once('dialog', (d) => d.accept());
    await click('#focusResults', '忘记');
    assert.match(await content(), /已确认记忆 · 0/);
    await tab('订阅回顾');
    assert.match(await content(), /1 条未读归档/);
    await click('#focusResults', '取消订阅');
    await page.click('#libClose');
    await page.locator('.entry').filter({ hasText: '一组' }).first().click();
    await page.waitForSelector('.focusCorrection');
    await page.click('#openHome');
    await click('#focusLinks', '缺口与纠错');
    await click('#focusResults', '撤销纠错');
    assert.equal(await page.locator('.focusCorrection').count(), 0);
    await page.evaluate(() =>
      persist('wechat.focus.notes', [{ body: '隔离测试', tag: '市集', kind: '事实', updated: 1 }]),
    );
    await page.goto('http://127.0.0.1:18769/?account=bbbbbbbbbbbbbbbbbbbbbbbb#home');
    await click('#focusLinks', '长期记忆');
    assert.match(await content(), /已确认记忆 · 0/);
    await page.setViewportSize({ width: 390, height: 760 });
    for (const label of ['缺口与纠错', '订阅回顾', '跨群决策', '长期记忆', '会前与催办']) {
      await tab(label);
      assert.equal(
        await page.locator('#libBody').evaluate((e) => e.scrollWidth <= e.clientWidth + 1),
        true,
        label,
      );
    }
    assert.deepEqual(errors, []);
    console.log('五项跟进功能通过');
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
