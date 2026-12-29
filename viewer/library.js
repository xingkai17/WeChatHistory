'use strict';
function maskPrivate(text) {
  const words = new Set(saved('wechat.redactions', []));
  for (const c of chats) {
    if (c.name?.length >= 2) words.add(c.name);
    for (const m of c.messages) if (m.nickname?.length >= 2) words.add(m.nickname);
  }
  text = text
    .replace(
      /(?:授权码|验证码|密码|密钥|token|password|api[_ -]?key|bearer)\s*[：:=]?\s*[^\s，。]+/gi,
      '[凭据]',
    )
    .replace(/https?:\/\/[^\s，。]+/gi, '[链接]')
    .replace(/[\w.+-]+@[\w.-]+\.[a-z]+/gi, '[邮箱]')
    .replace(/(?:\+?\d[ -]?){7,}X?/gi, '[号码]')
    .replace(/\bsk-[\w-]{8,}/gi, '[密钥]');
  let i = 0;
  for (const w of [...words]
    .filter((w) => w && text.toLowerCase().includes(w.toLowerCase()))
    .sort((a, b) => b.length - a.length))
    text = text.replace(new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), '[代称' + ++i + ']');
  return text;
}
(() => {
  const status = (t) => ($('libStatus').textContent = t);
  const report = (node, value) => {
    node.hidden = false;
    node.textContent = value;
  };
  const line = (parent, ...nodes) => {
    const div = el('div', 'tools');
    div.append(...nodes);
    parent.append(div);
    return div;
  };
  const tap = (id, fn) => ($(id).onclick = guard(fn));
  function guard(fn) {
    return async function () {
      this.disabled = true;
      try {
        await fn();
      } catch (e) {
        status(e.message || '操作失败，请重试');
      } finally {
        this.disabled = false;
      }
    };
  }
  function download(data, name) {
    const a = el('a');
    a.href = URL.createObjectURL(new Blob([data]));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }
  async function api(op, params = {}, binary = false) {
    const r = await archiveFetch('/api/library', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Archive-Viewer': '1' },
      body: JSON.stringify({ op, ...params }),
    });
    if (!r.ok)
      throw Error(
        r.status === 429
          ? '已有本地任务运行中，请稍后重试'
          : {
              repair:'记录已变化或证据不足，请重新扫描',
              enrich:'当前已无可补信息，请重新扫描',
              undoRepair:'此会话已有新变动，无法安全撤销',
              profiles: '请检查账号名称是否重复。更换采集账号前请先停止采集',
              correct: '请先保存本人昵称、选择群聊并重新预览',
              undo: '只能撤销该会话最近且未发生后续变动的新批次',
              document: '无法读取文档，请检查格式、大小、文字层或本机依赖',
              preview: '无法预览，请检查微信聊天文件的格式和大小',
              save: '导入失败，核对会话和昵称后可重试',
              restore: '恢复失败，请核对密码、依赖或备份完整性',
              backup: '备份失败，请检查依赖、大小及数据目录',
              media: '处理失败，请核对附件格式、本机模型与依赖',
            }[op] || '本机服务暂不可用',
      );
    return binary ? r.blob() : r.json();
  }
  async function encoded(file, max = 64) {
    if (!file || file.size > max * 1024 * 1024) throw Error('请选择不超过 ' + max + ' MiB 的文件');
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = () => reject(Error('无法读取文件'));
      reader.readAsDataURL(file);
    });
  }
  function selectChats(id, first) {
    const s = $(id),
      current = s.value;
    s.replaceChildren();
    if (first) s.add(new Option(first, ''));
    chats.forEach((c) => s.add(new Option(c.title + ' · ' + c.id.slice(-5), c.id)));
    if (chats.some((c) => c.id === current)) s.value = current;
    else if (!first && selected) s.value = selected;
  }
  const current = (id) => chats.find((c) => c.id === $(id).value);
  let identities = { aliases: {}, notes: {} };
  function paintIdentity() {
    const scope = $('identityScope').value;
    const inherit = !!scope && !Object.hasOwn(identities.aliases, scope);
    $('inheritLabel').hidden = !scope;
    $('inheritSelf').checked = inherit;
    $('identityNames').disabled = inherit;
    $('identityNames').value = (identities.aliases[scope] ?? identities.aliases[''] ?? []).join('，');
  }
  function paintAuto(result) {
    const count = Object.keys(result.notes).length;
    $('autoShareState').textContent = [
      result.paused
        ? '其他账号采集中或已选定，自动归档暂停'
        : result.enabled && result.mac
          ? '已开启 · 查看服务运行时每 5 秒检查新分享'
          : '自动归档未开启',
      result.last,
      count ? count + ' 批待核对' : '',
    ]
      .filter(Boolean)
      .join(' · ');
  }
  function setIdentity(result) {
    identities = result;
    $('autoShareLabel').hidden = !result.mac;
    $('autoShare').checked = result.enabled;
    paintIdentity();
    paintAuto(result);
  }
  $('identityScope').onchange = paintIdentity;
  $('inheritSelf').onchange = () => {
    $('identityNames').disabled = $('inheritSelf').checked;
    if ($('inheritSelf').checked) $('identityNames').value = (identities.aliases[''] ?? []).join('，');
  };
  tap('saveIdentity', async () => {
    const names = $('identityNames')
      .value.split(/[,，、]/)
      .map((s) => s.trim())
      .filter(Boolean);
    setIdentity(
      await api('autoConfig', {
        enabled: $('autoShare').checked,
        scope: $('identityScope').value,
        names,
        inherit: $('inheritSelf').checked,
      }),
    );
    status('本人标识和自动归档设置已保存到本机');
  });
  let batch = [];
  const payload = async (item) =>
    item.file ? { data: await encoded(item.file) } : { pending: item.pending };
  async function preview(items) {
    batch = [];
    $('newTitle').value = '';
    $('destinationChat').value = '';
    $('destinationChat').onchange();
    $('batchList').replaceChildren();
    $('mapping').hidden = true;
    const names = new Set();
    for (const item of items) {
      const box = el('article');
      $('batchList').append(box);
      status('正在预览 ' + $('batchList').childElementCount + ' / ' + items.length);
      try {
        const info = await api('preview', await payload(item));
        const check = el('input');
        check.type = 'checkbox';
        check.checked = !item.pending || items.length === 1;
        const title = el('label');
        title.append(check, item.file?.name || item.pending);
        const infoText = el('small', '', info.count + ' 条消息 · ' + info.files.length + ' 个附件');
        box.append(title, infoText);
        const conflict = info.match && info.hint && info.match[1] !== info.hint;
        box.append(
          el(
            'b',
            '',
            info.duplicate
              ? ' · 重复'
              : info.match
                ? ' · 待确认 · ' + info.match[1] + ' · ' + info.reason
                : ' · 待确认',
          ),
        );
        if (info.hint)
          box.append(el('p', '', (conflict ? '候选冲突，请核对' : '分享前可见群') + ' · ' + info.hint));
        if (items.length === 1 && !info.duplicate && !conflict) {
          const same = chats.filter((c) => c.title === info.hint);
          const hit = info.match?.[0] || (same.length === 1 ? same[0].id : '');
          $('destinationChat').value = hit;
          $('destinationChat').onchange();
          if (!hit && info.hint) {
            $('newTitle').value = info.hint.replace(/^群聊·/, '');
            $('asGroup').checked = true;
          }
        }
        if (info.duplicate && item.pending)
          box.append(
            actionButton(
              '清理重复分享',
              guard(async () => {
                if (!confirm('仅删除待导入目录中的这一份重复文件？')) return;
                await api('clean', { pending: item.pending, hash: info.hash });
                check.disabled = true;
                box.textContent = '已清理重复分享';
              }),
            ),
          );
        if (item.pending && identities.notes[item.pending])
          box.append(el('p', '', identities.notes[item.pending]));
        for (const [person, t, text] of [info.first, info.last])
          box.append(el('p', '', stamp(t, true) + ' · ' + person + ' · ' + text.slice(0, 110)));
        info.people.forEach((n) => names.add(n));
        batch.push({ ...item, check, infoText, hash: info.hash, people: info.people });
      } catch (e) {
        box.textContent = '失败 · ' + (item.file?.name || item.pending) + ' · ' + e.message;
      }
    }
    $('myAlias').replaceChildren(
      new Option('按本人标识自动匹配', '*auto*'),
      new Option('不标注本人', ''),
      ...[...names].map((n) => new Option(n, n)),
    );
    $('mapping').hidden = !batch.length;
    status('可导入 ' + batch.length + ' / ' + items.length + ' 批，请确认会话归属');
  }
  tap('previewFiles', () => preview([...$('archives').files].map((file) => ({ file }))));
  tap('readInbox', async () => preview((await api('inbox')).pending.map((pending) => ({ pending }))));
  $('destinationChat').onchange = () => {
    $('newTitle').hidden = $('newGroup').hidden = !!$('destinationChat').value;
  };
  tap('writeFiles', async () => {
    let target = $('destinationChat').value;
    let title = current('destinationChat')?.title || $('newTitle').value.trim(),
      me = $('myAlias').value;
    const items = batch.filter((i) => i.check.checked && !i.check.disabled);
    if (!title || !items.length) throw Error('请先选择批次和会话或填写新会话名');
    if (!confirm('确认将 ' + items.length + ' 批写入「' + title + '」？请确保全部属于此会话。')) return;
    let count = 0,
      failed = 0;
    for (const item of items) {
      try {
        status('正在写入 ' + (count + failed + 1) + ' / ' + items.length);
        const res = await api('save', {
          ...(await payload(item)),
          title,
          target,
          ...(me === '*auto*' ? {} : { me: item.people.includes(me) ? me : '' }),
          group: $('asGroup').checked,
          hash: item.hash,
        });
        if (!res.duplicate) {
          target = res.id;
          const actual = chats.find((c) => c.id === target);
          if (!actual && $('asGroup').checked && !title.startsWith('群聊·')) title = '群聊·' + title;
        }
        item.check.disabled = true;
        item.check.checked = false;
        item.infoText.textContent = res.duplicate
          ? '已跳过相同文件'
          : '新增 ' + res.added + ' 条 · 匹配 ' + res.matched + ' 条';
        count++;
      } catch (e) {
        item.infoText.textContent = e.message;
        failed++;
      }
    }
    await load(true);
    selectChats('destinationChat', '新建会话');
    if (target) $('destinationChat').value = target;
    $('destinationChat').onchange();
    status('已处理 ' + count + ' 批 · 失败 ' + failed + ' 批。可重新提交未成功的批次。');
  });
  async function jobs() {
    const list = $('journal');
    list.replaceChildren();
    const data = await api('status');
    if (!data.jobs.length) list.textContent = '还没有导入记录';
    for (const row of data.jobs) {
      const box = el('article');
      list.append(box);
      box.append(
        el('b', '', (row.title || '原会话已变更') + ' · ' + stamp(row.updated, true)),
        el('p', '', row.total + ' 条 · 匹配 ' + row.matched + ' 条 · ' + row.files.length + ' 个附件'),
      );
      box.append(el('small', '', row.reason));
      if (row.undo)
        line(
          box,
          actionButton(
            '撤销导入',
            guard(async () => {
              if (!confirm('恢复该批之前的消息并移除本批附件关联。已清理的分享原件不会恢复，确认撤销？'))
                return;
              await api('undo', { batch: row.batch });
              await load(true);
              await jobs();
              status('已撤销导入');
            }),
          ),
        );
      for (const { name, id } of row.files) {
        const actions = line(
          box,
          el('span', '', name),
          actionButton(
            '保存附件',
            guard(async () =>
              download(await api('asset', { id }, true), name.replace(/[\\/:*?"<>|]/g, '_') + '.download'),
            ),
          ),
        );
        const result = el('pre');
        result.hidden = true;
        box.append(result);
        const modes = /\.(png|jpe?g|webp|gif)$/i.test(name)
          ? [
              ['提取文字', 'ocr'],
              ['本机识图', 'vision'],
            ]
          : /\.(mp[34]|m4a|wav|aac|ogg|mov|flac|amr|webm)$/i.test(name)
            ? [['转写语音', 'speech']]
            : [];
        for (const [title, mode] of modes)
          actions.append(
            actionButton(
              title,
              guard(async () => {
                if (mode === 'vision' && !confirm('将此图发给本机 Ollama，请确认使用离线模型。')) return;
                status('正在本机处理附件…');
                const text = (await api('media', { id, mode })).text;
                report(result, text);
                status('处理完成，可复制结果');
              }),
            ),
          );
      }
    }
  }
  const defaults = {
    项目复盘: '分别列出决策、变更、负责人和未解决风险，标注依据。',
    故障复盘: '区分现象、推测、已验证原因和修复结果。',
    行动清单: '提取承诺和需要我回复的事项，附原文编号。',
    日常摘要: '整理时间、地点、约定和待确认信息。',
  };
  const skills = () => ({ ...defaults, ...saved('wechat.skills', {}) });
  function chooseSkill() {
    const name = $('preset').value;
    $('skillTitle').value = name;
    $('instructions').value = skills()[name] || '';
  }
  function presets() {
    $('preset').replaceChildren(...Object.keys(skills()).map((s) => new Option(s, s)));
    const name = saved('wechat.bindings', {})[$('sceneChat').value];
    if (Object.hasOwn(skills(), name)) $('preset').value = name;
    chooseSkill();
    $('sceneOutput').hidden = true;
  }
  $('preset').onchange = chooseSkill;
  $('sceneChat').onchange = presets;
  tap('createSkill', () => {
    $('skillTitle').value = $('instructions').value = '';
    $('skillTitle').focus();
  });
  $('skillFile').onchange = guard(async () => {
    const f = $('skillFile').files[0];
    if (!f || f.size > 16000) throw Error('技能文件过大');
    const t = await f.text();
    if (t.length > 1800) throw Error('技能不能超过 1800 字');
    $('skillTitle').value = f.name.replace(/\.[^.]*$/, '').slice(0, 40);
    $('instructions').value = t;
  });
  tap('bind', () => {
    const name = $('skillTitle').value.trim(),
      instruction = $('instructions').value.trim(),
      id = $('sceneChat').value;
    if (!name || !instruction || !id || name in Object.prototype) throw Error('请填写技能并选择会话');
    if (
      !persist('wechat.skills', { ...saved('wechat.skills', {}), [name]: instruction }) ||
      !persist('wechat.bindings', { ...saved('wechat.bindings', {}), [id]: name })
    )
      throw Error('保存失败');
    presets();
    status('已保存。相同名称的技能会在绑定的会话中同步更新。');
  });
  tap('dropSkill', () => {
    const name = $('preset').value,
      s = saved('wechat.skills', {}),
      b = saved('wechat.bindings', {});
    if (!Object.hasOwn(s, name)) throw Error('内置技能不可删除');
    delete s[name];
    for (const [k, v] of Object.entries(b)) if (v === name) delete b[k];
    persist('wechat.skills', s);
    persist('wechat.bindings', b);
    presets();
  });
  tap('saveSkill', () => download($('instructions').value, ($('skillTitle').value || 'Skill') + '.md'));
  tap('savePrivacy', () => {
    persist(
      'wechat.redactions',
      $('privacyWords')
        .value.split('\n')
        .map((x) => x.trim())
        .filter(Boolean),
    );
    status('脱敏词已保存');
  });
  async function run(node, task, content) {
    report($(node), '等待模型回复…');
    const current=()=>node!=='briefResult'||$('briefText').textContent===content;
    try {
      const result=await model(task,content);
      if(current())report($(node), result);
    } catch (e) {
      if(current())report($(node), e.message);
    }
  }
  tap('applySkill', () => {
    const c = current('sceneChat');
    if (!c?.messages.length) throw Error('此会话暂无消息');
    const lines = c.messages
      .slice()
      .sort((a, b) => (b.message_at || b.captured_at) - (a.message_at || a.captured_at))
      .slice(0, 50)
      .map(
        (m, i) =>
          '[' +
          (i + 1) +
          '] ' +
          (m.sender === 'me' ? '我' : m.nickname || '对方') +
          ' ' +
          m.body.slice(0, 400),
      );
    return run(
      'sceneOutput',
      'scene',
      '分析目标：' + $('instructions').value + '\n材料（新到旧）\n' + lines.join('\n'),
    );
  });
  const today = () => dayKey(Date.now() / 1000);
  const sourceText = (r) =>
    r.chat.name +
    ' · ' +
    (r.time ? stamp(r.time, true) : '时间未知') +
    (r.m.time_source==='inferred'?'（推算）':r.m.message_at||!r.time?'':'（采集）') +
    ' · ' +
    r.speaker +
    ' · ' +
    r.text.slice(0, 230);
  function brief() {
    const date = $('briefDate').value;
    if (!date) {
      $('briefText').textContent = '请选择日期';
      $('briefMetrics').replaceChildren();
      return;
    }
    const project = $('briefProject').value;
    const scope = records.filter((r) => inProject(r, project));
    const rows = scope.filter((r) => dayKey(r.time) === date).sort((a, b) => b.time - a.time);
    const open = scope.filter((r) => r.task && stateOf(r) === '待跟进');
    const due = open.filter((r) => reminder(r) && dayKey(reminder(r) / 1000) === date);
    const carry = open.filter(
      (r) => r.time && dayKey(r.time) < date && (reminder(r) ? dayKey(reminder(r) / 1000) < date : r.pledged),
    );
    const closed = scope.filter(
      (r) =>
        r.task &&
        stateOf(r) === '已完成' &&
        dayKey(
          taskInfo(r)
            .history.filter((h) => h.event === '已完成')
            .at(-1)?.at / 1000,
        ) === date,
    );
    const verify = [...new Set([...carry, ...due, ...rows])].filter(
      (r) => r.task && stateOf(r) === '待跟进' && (r.m.followup ?? r.followup) != null,
    );
    const tasks = rows.filter((r) => r.task && stateOf(r) === '待跟进');
    const decisions = rows.filter((r) => r.tags.includes('决策与背景') || r.tags.includes('变更记录'));
    const risks = rows.filter((r) => /风险|延期|故障|未解决|阻塞|失败|回滚/.test(r.text));
    const pending = rows.filter(
      (r) =>
        !r.me &&
        /[?？]|请回复|麻烦确认/.test(r.text) &&
        !r.chat.messages.slice(r.i + 1).some((m) => m.segment === r.m.segment && m.sender === 'me'),
    );
    $('briefMetrics').replaceChildren();
    for (const [name, n] of [
      ['会话', new Set(rows.map((r) => r.chat.id)).size],
      ['文字线索', rows.length],
      ['待跟进', tasks.length],
      ['风险候选', risks.length],
    ]) {
      const card = el('div');
      card.append(el('small', '', name), el('b', '', String(n)));
      $('briefMetrics').append(card);
    }
    const lines = [
      '# ' + date + ' 每日简报 · ' + (project || '全部项目'),
      '按当前跟进状态汇总。推算和采集日期仅供核对，时间均缺失的消息不计入当日讨论。',
    ];
    for (const [heading, group] of [
      ['当日提醒', due],
      ['此前未闭环的承诺或过期提醒', carry],
      ['有解决线索，待核实', verify],
      ['当日标记完成', closed],
      ['待跟进', tasks],
      ['待回复候选', pending],
      ['决策与变更', decisions],
      ['风险线索', risks],
      ['近期讨论', rows],
    ]) {
      lines.push(
        '\n## ' + heading + ' · ' + group.length,
        ...group.slice(0, 12).map((r) => {
          const info = r.task ? taskInfo(r) : null;
          const detail = info?.confirmed
            ? [info.owner, info.due.replace('T', ' ')].filter(Boolean).join(' · ')
            : '';
          return '- ' + (detail ? detail + ' · ' : '') + sourceText(r);
        }),
      );
    }
    const result = lines.join('\n');
    if ($('briefText').textContent !== result) $('briefResult').hidden = true;
    $('briefText').textContent = result;
  }
  $('briefProject').onchange = $('briefDate').onchange = () => {
    $('briefResult').hidden = true;
    brief();
  };
  tap('today', () => {
    $('briefDate').value = today();
    $('briefDate').onchange();
  });
  tap('summaryAI', () => run('briefResult', 'report', $('briefText').textContent));
  tap('briefDownload', () => download($('briefText').textContent, '简报-' + $('briefDate').value + '.md'));
  function compare() {
    const terms = [
      ...new Set(
        $('terms')
          .value.split(/[,，、\n]/)
          .map((s) => s.trim())
          .filter(Boolean),
      ),
    ];
    if (terms.length < 2 || terms.length > 8) throw Error('请输入 2 至 8 个不同关键词');
    const focus = $('focus').value.trim().toLowerCase(),
      counts = new Map(),
      lines = [];
    for (const term of terms) {
      const found = records
        .filter(
          (r) =>
            (r.chat.name + ' ' + r.text).toLowerCase().includes(term.toLowerCase()) &&
            r.text.toLowerCase().includes(focus),
        )
        .sort((a, b) => b.time - a.time);
      const tags = new Set(found.flatMap((r) => r.tags));
      for (const tag of tags) counts.set(tag, (counts.get(tag) || 0) + 1);
      lines.push(
        '\n## ' +
          term +
          ' · ' +
          found.length +
          ' 条 · 待跟进 ' +
          found.filter((r) => r.task && stateOf(r) === '待跟进').length,
        ...found.slice(0, Math.floor(16 / terms.length)).map((r) => sourceText(r)),
      );
    }
    const joint = [...counts].filter(([, n]) => n === terms.length).map(([tag]) => tag);
    lines.unshift(
      '共同分类 · ' + (joint.join('、') || '暂无') + '\n同一条记录可能匹配多个项目，仅显示最近的部分依据。',
    );
    report($('comparison'), lines.join('\n'));
    $('compareResult').hidden = true;
    return lines.join('\n');
  }
  tap('compare', compare);
  tap('compareAI', () =>
    run(
      'compareResult',
      'scene',
      '逐项目比较下列记录中的共同风险、决策差异及可复用方案，注明出处，缺少依据时说明。\n' + compare(),
    ),
  );
  function links() {
    const stars = new Set(saved('wechat.starred', [])),
      seen = new Set(),
      list = $('bookmarks');
    list.replaceChildren();
    for (const c of chats)
      for (const m of c.messages)
        for (const url of m.body.match(/https?:\/\/[^\s，。；、<>「」]+/gi) || []) {
          if (
            seen.has(url) ||
            ($('onlyStars').checked && !stars.has(url)) ||
            !(c.name + url).toLowerCase().includes($('linkFilter').value.toLowerCase())
          )
            continue;
          seen.add(url);
          const box = el('article');
          box.append(el('small', '', c.name), el('p', '', url));
          list.append(box);
          line(
            box,
            actionButton(stars.has(url) ? '取消收藏' : '收藏', () => {
              if (stars.has(url)) stars.delete(url);
              else stars.add(url);
              persist('wechat.starred', [...stars]);
              links();
            }),
            actionButton(
              '复制链接',
              guard(() => navigator.clipboard.writeText(url)),
            ),
          );
          if (seen.size === 80) return;
        }
    if (!seen.size) list.textContent = '暂无匹配链接';
  }
  $('onlyStars').onchange = links;
  $('linkFilter').oninput = links;
  let directory,
    scope,
    writing = false;
  const synced = new Map();
  tap('pickDir', async () => {
    if (!window.showDirectoryPicker) throw Error('当前浏览器不支持目录授权，可下载 Markdown');
    const dir = await window.showDirectoryPicker({ mode: 'readwrite' });
    directory = await dir.getDirectoryHandle('WeChatHistory', { create: true });
    resetScope();
    status('目标目录已选 · ' + dir.name + '/WeChatHistory');
  });
  function includedChats(id) {
    return chats.filter((c) => !c.unavailable && (!id || c.id === id));
  }

  function previewKnowledge() {
    const projects = knowledgeFor(includedChats($('noteChat').value));
    const focused = $('vaultGraph').querySelector('[aria-pressed=true]');
    const menu = $('graphProject'),
      previous = menu.value;
    menu.replaceChildren(...projects.map((p, i) => new Option(p.name, i ? p.name : '')));
    if (projects.slice(1).some((p) => p.name === previous)) menu.value = previous;
    function render(restore = false) {
      const p = projects[menu.selectedIndex];
      const graph = $('vaultGraph'),
        details = $('graphDetails');
      graph.replaceChildren();
      details.replaceChildren();
      $('graphSummary').textContent =
        projects.length -
        1 +
        ' 个项目（最多 12 个） · 当前 ' +
        p.sources.size +
        ' 个会话 · ' +
        p.topics.size +
        ' 个专题 · ' +
        p.rows.length +
        ' 条线索';
      if (!p.rows.length) {
        details.textContent = '暂无可分析的文字，请选择其他会话。';
        return;
      }
      function node(title, rows, cls) {
        const button = actionButton('', () => {
          for (const b of graph.querySelectorAll('button'))
            b.setAttribute('aria-pressed', String(b === button));
          details.replaceChildren(el('strong', '', title + ' · ' + rows.length + ' 条相关原文'));
          let shown = 0;
          const more = actionButton('查看更多', () => {
            more.remove();
            for (const r of rows.slice(shown, shown + 5)) details.append(el('p', '', sourceText(r)));
            shown += 5;
            if (shown < rows.length) details.append(more);
          });
          more.click();
        });
        button.className = cls;
        button.title = title;
        button.append(el('span', '', title));
        if (cls !== 'center') button.append(el('b', '', String(rows.length)));
        return button;
      }
      const left = el('div', 'branch'),
        right = el('div', 'branch');
      for (const rows of [...p.sources.values()].slice(0, 7))
        left.append(node(rows[0].chat.name, rows, 'source'));
      const center = node(p.name, p.rows, 'center');
      for (const [tag, rows] of p.topics) right.append(node(tag, rows, 'topic'));
      graph.append(left, center, right);
      if (p.sources.size > 7) $('graphSummary').textContent += ' · 图中显示最近 7 个会话';
      if (!p.topics.size) $('graphSummary').textContent += ' · 暂无专题命中';
      const last =
        restore &&
        focused &&
        [...graph.querySelectorAll('button')].find(
          (b) => b.title === focused.title && b.className === focused.className,
        );
      (last || right.firstChild || center).click();
    }
    menu.onchange = () => render();
    render(true);
  }

  function resetScope() {
    scope = null;
    $('autoNote').checked = false;
    synced.clear();
  }
  function scopeKey() {
    return JSON.stringify([$('noteChat').value, $('withKnowledge').checked]);
  }
  async function sync(manual = false) {
    if (!directory || writing) throw Error('请先选择目录，并等待上次同步结束');
    const id = $('noteChat').value,
      knowledge = $('withKnowledge').checked;
    const selectedScope = scopeKey(),
      included = includedChats(id);
    if (!included.length) throw Error('没有可同步的会话');
    if (manual) {
      const mode = knowledge ? '及知识库（项目、专题和双链）' : '';
      if (
        !confirm(
          '将' + (id ? '所选会话' : '全部会话') + '的明文' + mode + '写入所选目录？已生成的同名笔记会更新。',
        )
      )
        return;
    } else if (scope !== selectedScope) return;
    writing = true;
    const controls = ['pickDir', 'noteChat', 'withKnowledge', 'syncNotes', 'autoNote'];
    for (const key of controls) $(key).disabled = true;
    try {
      const name = '知识库-' + (accountId || 'default') + '-' + (id || 'all');
      const files = knowledge
        ? await knowledgeFiles(included, name)
        : new Map(included.map((c) => [c.id, note(c)]));
      const folder = knowledge ? await directory.getDirectoryHandle(name, { create: true }) : directory;
      const pending = [];
      // Check existing notes before publishing any changes to the graph.
      for (const [key, text] of files) {
        if (!manual && synced.get(key) === text) continue;
        let file;
        try {
          file = await folder.getFileHandle(key + '.md');
        } catch (e) {
          if (e.name !== 'NotFoundError') throw e;
        }
        const original = file && (await file.getFile());
        if (original) {
          const old = await original.text();
          const [marker, ...content] = old.split('\n');
          const body = content.join('\n');
          if (marker !== '<!-- WeChatHistory ' + key + ' ' + (await checksum(body)) + ' -->')
            throw Error(key + '.md 已被编辑，为避免覆盖，已停止同步');
          if (body === text) {
            synced.set(key, text);
            continue;
          }
        }
        pending.push([key, text, original]);
      }
      for (const [key, text, original] of pending) {
        const digest = await checksum(text);
        const file = await folder.getFileHandle(key + '.md', { create: !original });
        const latest = await file.getFile();
        if (
          original
            ? latest.lastModified !== original.lastModified || latest.size !== original.size
            : latest.size
        )
          throw Error(key + '.md 在同步期间发生变动，已停止同步');
        const stream = await file.createWritable();
        await stream.write('<!-- WeChatHistory ' + key + ' ' + digest + ' -->\n' + text);
        await stream.close();
        synced.set(key, text);
      }
      scope = selectedScope;
      if (manual || pending.length)
        status(
          '同步完成 · 更新 ' +
            pending.length +
            ' 份' +
            (knowledge ? '笔记 · 打开 ' + name + '/知识索引.md' : '会话笔记'),
        );
    } catch (e) {
      resetScope();
      throw e;
    } finally {
      writing = false;
      for (const key of controls) $(key).disabled = false;
      $('autoNote').disabled=!$('vaultDisable').hidden;
    }
  }
  $('noteChat').onchange = () => {
    resetScope();
    previewKnowledge();
  };
  $('withKnowledge').onchange = resetScope;
  $('autoNote').onchange = () => {
    if (scope !== scopeKey()) {
      $('autoNote').checked = false;
      status('请先手动同步一次，确认范围');
    }
  };
  tap('syncNotes', () => sync(true));
  tap('singleNote', () => {
    const c = current('noteChat');
    if (!c) throw Error('请选择一个会话');
    download(note(c), c.id + '.md');
  });
  function password() {
    const value = $('passphrase').value;
    if (value.length < 12) throw Error('密码至少需要 12 位');
    $('passphrase').value = '';
    return value;
  }
  tap('encrypt', async () => {
    const settings = Object.fromEntries(
      profileKeys()
        .filter((k) => k.startsWith('wechat.'))
        .map((k) => [k, profileStore.getItem(k)]),
    );
    status('正在生成加密备份…');
    download(
      await api('backup', { password: password(), settings }, true),
      'WeChatHistory-' + today() + '.wch',
    );
    status('已生成备份，请妥善保管密码。');
  });
  let restored;
  tap('decrypt', async () => {
    $('settingsRestore').hidden = true;
    status('正在验证备份…');
    restored = await api('restore', {
      data: await encoded($('restoreFile').files[0], 161),
      password: password(),
    });
    report($('recovered'), '已恢复至 output/' + restored.folder + '，当前档案未改动。');
    $('settingsRestore').hidden = false;
    status('恢复完成');
  });
  tap('settingsRestore', () => {
    if (!confirm('确认从自己的可信备份覆盖同名浏览器设置？')) return;
    for (const [k, v] of Object.entries(restored.settings))
      if (k.startsWith('wechat.') && typeof v === 'string') profileStore.setItem(k, v);
    status('已恢复设置，请刷新页面');
  });
  function refreshVault() {
    const previous = $('noteChat').value;
    if (!writing) {
      selectChats('noteChat', '全部会话');
      if (previous !== $('noteChat').value) resetScope();
    }
    previewKnowledge();
  }
  function showWorker(data) {
    const name = chats.find((c) => c.id === data.scope)?.name;
    $('vaultState').textContent =
      (data.enabled ? '已启用 · ' + (data.scope ? name || '指定会话' : '全部会话') : '未启用') +
      (data.last
        ? ' · 最近同步 ' + stamp(data.last, true) + ' · 更新 ' + data.updated + ' / ' + data.total + ' 份'
        : '') +
      (data.error ? ' · ' + data.error : '');
    $('vaultDisable').hidden = $('vaultNow').hidden = !data.enabled;
    $('vaultEnable').textContent = data.enabled ? '更新后台范围' : '启用后台同步';
    if (data.enabled) $('autoNote').checked = false;
    $('autoNote').disabled = data.enabled;
  }
  tap('vaultEnable', async () => {
    const scope = $('noteChat').value;
    if (
      !confirm(
        '持续将' +
          (scope ? current('noteChat').name : '全部会话（含后续新增会话）') +
          '的明文、专题和双链写入本机 WeChatHistoryVault？关闭浏览器后仍会更新。',
      )
    )
      return;
    const projects = saved('wechat.projects', []);
    const states = Object.fromEntries(
      profileKeys()
        .filter((k) => /^wechat\.task\.[a-z0-9]+-[a-z0-9]+$/.test(k))
        .map((k) => [k, profileStore.getItem(k)])
        .filter(([, v]) => ['已完成', '已忽略'].includes(v)),
    );
    showWorker(await api('vaultConfig', { enabled: true, confirm: true, scope, projects, states }));
  });
  tap('vaultDisable', async () => showWorker(await api('vaultConfig', { enabled: false })));
  tap('vaultNow', async () => showWorker(await api('vaultRun')));
  let lastWarning = false,
    recoveredAt = 0;
  async function health() {
    try {
      const res = await api('health');
      const warnings = [];
      const labels = {
        empty_header: '标题区空白，请打开聊天',
        uncertain_title: '标题识别重试中',
        locked: '锁屏或休眠',
        unstable: '画面不稳定',
        timeout: '读取超时，自动重试',
        layout: '聊天布局未确认，自动重试',
        blank: '截图为空，自动重试',
        storage: '数据库暂不可用，自动重试',
        no_text: '暂无可读正文，10 秒后复查',
        unavailable: '微信窗口不可读',
        denied: '缺少权限',
        stopped: '采集已停止',
        unsupported: '当前系统不支持',
      };
      for (const [key, name] of [
        ['window', '正文'],
        ['notification', '通知'],
      ]) {
        const s = res[key];
        if (!s) continue;
        const msg = Date.now() / 1000 - s.updated > 60 ? '超过 60 秒未更新' : labels[s.status];
        if (msg) warnings.push(name + ' · ' + msg);
      }
      const text = warnings.join('，');
      if (lastWarning && !text && ['foreground', 'background'].includes(res.window?.status))
        recoveredAt = Date.now();
      lastWarning = !!text;
      const recovered =
        recoveredAt && Date.now() - recoveredAt < 120000
          ? '已恢复窗口读取 · ' + clock(recoveredAt / 1000, true)
          : '';
      $('openCoverage').classList.toggle('needsAttention', !!text);
      $('openCoverage').title = text || recovered || '采集覆盖';
      const alert = $('qualityHealth');
      if (alert) {
        alert.textContent =
          text ||
          recovered ||
          (res.window ? '近期未检测到采集异常' : '暂无采集心跳，请检查是否已开启三路采集');
        alert.classList.toggle('needsAttention', !!text);
      }
    } catch {
      /* The viewer may be processing a local import. */
    }
  }
  health();
  setInterval(() => {
    if (document.hidden) return;
    health();
    if ($('library').open && active === 'vault')
      api('vaultStatus')
        .then(showWorker)
        .catch(() => {});
  }, 15000);
  let active = '';
  const hub = initHub({ api, tap, guard, line, status, download, health });
  async function show(id) {
    active = id;
    for (const button of $('libNav').children) {
      toggle(button, button.dataset.pane === id);
      if (button.dataset.pane === id) button.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    for (const pane of $('libBody').children) pane.hidden = pane.id !== id;
    $('libBody').scrollTop = 0;
    status('操作仅作用于本地档案，模型请求请核对发送范围。');
    if (id === 'intake') {
      $('identityFields').disabled = true;
      selectChats('identityScope', '全局本人标识');
      setIdentity(await api('autoStatus'));
      $('identityFields').disabled = false;
      selectChats('destinationChat', '新建会话');
      $('destinationChat').onchange();
    }
    if (id === 'focusDesk') focusDesk.open();
    await hub(id);
    if (id === 'jobs') await jobs();
    if (id === 'daily') {
      $('briefDate').value = today();
      $('briefDate').onchange();
    }
    if (id === 'topics') {
      $('terms').value ||= saved('wechat.projects', []).slice(0, 8).join('，');
      links();
    }
    if (id === 'scenes') {
      selectChats('sceneChat');
      presets();
      $('privacyWords').value = saved('wechat.redactions', []).join('\n');
    }
    if (id === 'vault') {refreshVault();showWorker(await api('vaultStatus'));}
  }
  for (const b of $('libNav').children) b.onclick = guard(() => show(b.dataset.pane));
  for (const [key,pane] of Object.entries({openHome:'home',quickImport:'intake',openAccounts:'accounts'})) {
    tap(key,()=>{ $('library').showModal(); return show(pane); });
  }
  tap('openLibrary', () => {
    $('library').showModal();
    return show(location.hash === '#home' ? 'home' : 'intake');
  });
  tap('libClose', () => $('library').close());
  $('library').onclose = () => {
    $('passphrase').value = '';
    if (['#home', '#library'].includes(location.hash))
      history.replaceState(null, '', location.pathname + location.search);
  };
  window.addEventListener('archive-loaded', () => {
    if (!$('library').open) return;
    if (active === 'intake') {
      selectChats('destinationChat', '新建会话');
      $('destinationChat').onchange();
    }
    if (active === 'vault') refreshVault();
    if (active === 'daily') brief();
    if (active === 'home') hub(active).catch((e) => status(e.message));
  });
  setInterval(async () => {
    if ($('library').open && active === 'intake' && identities.enabled) {
      try {
        const info = await api('autoStatus');
        identities.notes = info.notes;
        paintAuto(info);
      } catch {
        /* The importer may hold the writer lock. */
      }
    }
  }, 6000);
  let day = today();
  setInterval(() => {
    if ($('library').open && active === 'daily') {
      if (day !== today() && $('briefDate').value === day) $('briefDate').value = today();
      day = today();
      brief();
    }
    if ($('autoNote').checked && !writing)
      sync().catch((e) => {
        $('autoNote').checked = false;
        status(e.message);
      });
  }, 30000);
  if (['#home', '#library'].includes(location.hash)) $('openLibrary').click();
  window.addEventListener('hashchange', () => {
    if (['#home', '#library'].includes(location.hash) && !$('library').open) $('openLibrary').click();
  });
})();
