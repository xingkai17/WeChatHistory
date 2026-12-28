// Run with tests.library_fixture. Use Chromium's temporary origin-private file system.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const one = 'a'.repeat(16),
  two = 'b'.repeat(16),
  other = 'c'.repeat(16);
const now = new Date(2026, 3, 17, 15, 36).getTime() / 1000;
function chat(id, title, ...texts) {
  return {
    id,
    title: '群聊·' + title,
    category: '普通微信群',
    updated: now,
    extra: [],
    messages: texts.map((body, i) => ({
      body,
      sender: 'other',
      nickname: '小林',
      segment: 1,
      message_at: now - 60 * (texts.length - i),
      captured_at: now,
      time_source: 'wechat',
    })),
  };
}
const archive = [
  chat(one, '春日市集筹备组', '雨天方案决定改到连廊东门', '请确认下摊位图', '决定周六上午九点开场'),
  chat(two, '春日市集设计组', '海报新增入口示意图', '排版问题已修复', '海报决定用第二版'),
  chat(other, '【夏季展览】志愿者', '夏季展览排班调整'),
];
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1420, height: 950 }, locale: 'zh-CN' });
    const errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    p.on('dialog', (d) => d.accept());
    p.setDefaultTimeout(5500);
    await p.addInitScript(() => {
      localStorage.setItem('wechat.projects', JSON.stringify(['春日市集']));
      window.showDirectoryPicker = () => navigator.storage.getDirectory();
      const interval = window.setInterval;
      window.setInterval = (fn, ms, ...args) => {
        if (ms === 30000) window.tickVault = fn;
        return interval(fn, ms, ...args);
      };
    });
    await p.route('**/api/history', (route) => route.fulfill({ json: archive }));
    await p.goto('http://127.0.0.1:18769/');
    await p.waitForSelector('#list .entry');
    await p.click('#openLibrary');
    await p.click('[data-pane="vault"]');
    await p.selectOption('#graphProject', '春日市集');
    assert.equal(await p.locator('#vaultGraph .source').count(), 2);
    await p.click('#vaultGraph [title="决策与背景"]');
    assert.match(await p.innerText('#graphDetails'), /海报决定/);
    await p.check('#withKnowledge');
    await p.locator('#withKnowledge').blur();
    await p.mouse.move(0, 0);
    if (process.env.WH_VAULT_SHOT)
      await p.locator('#library').screenshot({ path: process.env.WH_VAULT_SHOT });
    await p.setViewportSize({ width: 390, height: 800 });
    assert.ok(
      await p.evaluate(
        () =>
          document.querySelector('#libBody').scrollWidth <=
          document.querySelector('#libBody').clientWidth + 1,
      ),
    );
    await p.setViewportSize({ width: 1420, height: 950 });
    await p.selectOption('#noteChat', one);
    await p.click('#pickDir');
    await p.click('#syncNotes');
    const wait = () => p.waitForFunction(() => !document.querySelector('#syncNotes').disabled);
    await wait();
    const read = (scope) =>
      p.evaluate(async (scope) => {
        const base = await (await navigator.storage.getDirectory()).getDirectoryHandle('WeChatHistory');
        const folder = await base.getDirectoryHandle('知识库-default-' + scope);
        const files = {};
        for await (const [name, f] of folder.entries()) files[name] = await (await f.getFile()).text();
        return files;
      }, scope);
    const single = await read(one);
    assert.doesNotMatch(JSON.stringify(single), /海报|夏季展览/);
    await p.check('#autoNote');
    await p.selectOption('#noteChat', '');
    assert.equal(await p.isChecked('#autoNote'), false);
    await p.click('#syncNotes');
    await wait();
    const files = await read('all');
    const project = Object.keys(files).find((k) => /^项目-春日市集-\w+\.md$/.test(k));
    const topic = project.slice(0, -3) + '-决策与背景.md';
    assert.match(files[topic], /海报决定/);
    assert.doesNotMatch(files[topic], /夏季展览/);
    assert.match(files[one + '.md'], /春日市集 · 决策与背景/);
    for (const body of Object.values(files))
      for (const [, target] of body.matchAll(/\[\[([^|]+)\|/g)) {
        assert.ok(target.startsWith('WeChatHistory/知识库-default-all/'));
        assert.ok(files[target.split('/').pop() + '.md'], target);
      }
    await p.click('#syncNotes');
    await wait();
    assert.match(await p.innerText('#libStatus'), /更新 0 份/);
    await p.check('#autoNote');
    const update = async (text) => {
      archive[0].messages.push({ ...archive[0].messages[0], body: text, message_at: now });
      await p.evaluate(async () => {
        await load(true);
        window.tickVault();
      });
      await wait();
    };
    await update('决定延长一小时');
    assert.match((await read('all'))[topic], /延长一小时/);
    await p.evaluate(async (name) => {
      const base = await (await navigator.storage.getDirectory()).getDirectoryHandle('WeChatHistory');
      const folder = await base.getDirectoryHandle('知识库-default-all');
      const writer = await (await folder.getFileHandle(name)).createWritable();
      await writer.write('手工保留');
      await writer.close();
    }, topic);
    await update('决定取消延长');
    assert.equal((await read('all'))[topic], '手工保留');
    assert.equal(await p.isChecked('#autoNote'), false);
    assert.match(await p.innerText('#libStatus'), /已被编辑/);
    assert.deepEqual(errors, []);
    console.log('图谱、专题、双链、范围隔离、增量同步、手改保护通过');
  } finally {
    await browser.close();
  }
})();
