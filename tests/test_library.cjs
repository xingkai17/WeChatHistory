// Only run against a freshly initialized, disposable viewer.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
(async () => {
  const b = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const p = await b.newPage({ viewport: { width: 1420, height: 950 }, locale: 'zh-CN' });
    const errors = [];
    p.on('pageerror', (e) => errors.push(e.message));
    p.setDefaultTimeout(5500);
    p.on('dialog', (d) => d.accept());
    await p.goto('http://127.0.0.1:18769/');
    await p.waitForFunction(() => document.querySelector('#stats').textContent.includes('会话'));
    assert.equal(await p.locator('#list .entry').count(), 0);
    await p.click('#openLibrary');
    await p.fill('#identityNames', '阿青，另一个昵称');
    await p.click('#saveIdentity');
    await p.waitForFunction(() => document.querySelector('#libStatus').textContent.includes('已保存'));
    const tab = (name) => p.click('[data-pane="' + name + '"]');
    const txt = [
      '雨天方案决定改到连廊东门',
      '我来跟进夏季展览的设计图，明天确认',
      '春日市集的物料有延期风险，请确认',
      'https://example.org/market',
    ]
      .map((s, i) => '·' + (i === 1 ? '阿青' : '小林') + '\n2026年4月17日 12:0' + i + '\n' + s)
      .join('\n');
    await p.setInputFiles(
      '#archives',
      [txt, txt + '\n'].map((body, i) => ({
        name: '聊天记录' + i + '.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from(body),
      })),
    );
    await p.click('#previewFiles');
    await p.fill('#newTitle', '春日市集');
    assert.equal(await p.inputValue('#myAlias'), '*auto*');
    await p.click('#writeFiles');
    await p.waitForFunction(() => document.querySelector('#libStatus').textContent.includes('已处理 2'));
    assert.equal(await p.evaluate(() => chats[0].messages.length), 4);
    assert.equal(await p.evaluate(() => chats[0].messages.filter((m) => m.sender === 'me').length), 1);
    await tab('jobs');
    await p.waitForSelector('#journal article');
    await tab('scenes');
    await p.click('#createSkill');
    await p.fill('#skillTitle', '确认安排');
    await p.fill('#instructions', '核对安排');
    await p.click('#bind');
    await p.fill('#privacyWords', '连廊东门');
    await p.click('#savePrivacy');
    const masked = await p.evaluate(() => maskPrivate('小林 连廊东门 13800000000 hello@example.org'));
    assert.doesNotMatch(masked, /小林|连廊|138|example/);
    await tab('daily');
    await p.fill('#briefDate', '2026-04-17');
    await p.dispatchEvent('#briefDate', 'change');
    assert.match(await p.innerText('#briefText'), /延期风险/);
    await p.locator('#briefDate').blur();
    await p.mouse.move(0, 0);
    await p.waitForTimeout(350);
    if (process.env.WH_SHOT) await p.locator('#library').screenshot({ path: process.env.WH_SHOT });
    await tab('topics');
    await p.fill('#terms', '春日市集，夏季展览');
    await p.click('#compare');
    assert.match(await p.innerText('#comparison'), /夏季展览 · 1/);
    await p.getByRole('button', { name: '收藏', exact: true }).click();
    await tab('vault');
    await p.evaluate(() => {
      window.showDirectoryPicker = async () => navigator.storage.getDirectory();
    });
    await p.click('#pickDir');
    await p.click('#syncNotes');
    await p.waitForFunction(() => document.querySelector('#libStatus').textContent.includes('更新 1 份'));
    const note = await p.evaluate(async () => {
      const folder = await (await navigator.storage.getDirectory()).getDirectoryHandle('WeChatHistory');
      return (await (await folder.getFileHandle(chats[0].id + '.md')).getFile()).text();
    });
    assert.match(note, /春日市集/);
    await p.fill('#passphrase', 'Local test 12345');
    const download = p.waitForEvent('download');
    await p.click('#encrypt');
    const file = await download;
    await p.setInputFiles('#restoreFile', await file.path());
    await p.fill('#passphrase', 'Local test 12345');
    await p.click('#decrypt');
    await p.waitForSelector('#settingsRestore');
    assert.deepEqual(errors, []);
    console.log('导入、场景、脱敏、简报、项目、收藏、加密备份恢复通过');
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
