'use strict';
// Browser preview, manual export and the local Node worker share the same renderer.
const pad = (n) => String(n).padStart(2, '0');
function stamp(t, full = false) {
  const d = new Date(t * 1000);
  const day = pad(d.getMonth() + 1) + '/' + pad(d.getDate());
  const time = pad(d.getHours()) + ':' + pad(d.getMinutes());
  if (full) return d.getFullYear() + '/' + day + ' ' + time;
  return d.toDateString() === new Date().toDateString() ? time : day;
}
function prepareChat(c) {
  c.name = c.title.replace(/^群聊·/, '');
  if (!c.category) return c;
  const names = new Map();
  for (const m of c.messages) {
    if (!m.nickname) continue;
    if (!names.has(m.nickname)) names.set(m.nickname, new Set());
    names.get(m.nickname).add(m.variant || 0);
  }
  for (const m of c.messages) {
    if (m.sender === 'me') continue;
    m.person = JSON.stringify([m.nickname, m.variant]);
    m.label = m.nickname || '未知群成员';
    if (names.get(m.nickname)?.size > 1) m.label += m.variant ? ' · ' + m.variant : ' · 头像不明';
  }
  return c;
}
function taskKey(r) {
  // Keep message bodies and names out of task keys.
  let h = 2166136261,
    b = 5381;
  for (let i = 0; i < r.uid.length; i++) {
    const code = r.uid.charCodeAt(i);
    h = Math.imul(h ^ code, 16777619);
    b = Math.imul(b, 33) ^ code;
  }
  return 'wechat.task.' + (h >>> 0).toString(36) + '-' + (b >>> 0).toString(36);
}
function projectNames(rows, tracked = saved('wechat.projects', [])) {
  const names = new Set(tracked);
  for (const r of rows) {
    for (const t of [r.chat.name, r.text]) {
      const match = t.match(/^(?:群聊·)?【([^】]{2,20})】|^([\p{L}\d_-]{2,12}项目)(?:组|[\s，。:：]|$)/u);
      if (match) names.add((match[1] || match[2]).trim());
    }
  }
  return names;
}
function note(c, heading = true) {
  const lines = ['# ' + c.name.replace(/[\r\n<>!\[\]]/g, ' '), '', '    WeChatHistory · ' + c.id, ''];
  if (!heading) lines.splice(0, 2);
  for (const m of c.messages)
    lines.push(
      '    ' +
        (m.message_at ? stamp(m.message_at, true) : '时间未知') +
        ' ' +
        (m.sender === 'me' ? '我' : (m.nickname || '对方').replace(/[\r\n]/g, ' ')) +
        '  ' +
        m.body.replace(/[\r\n]+/g, '\n    '),
    );
  return lines.join('\n');
}
async function checksum(text) {
  const bytes = await (globalThis.crypto || require('node:crypto').webcrypto).subtle.digest(
    'SHA-256',
    new TextEncoder().encode(text),
  );
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('');
}
// Derive both the preview and the exported edges from the same scoped archive.
function knowledgeFor(included, source = records, tracked = undefined, statusFor = stateOf) {
  const ids = new Set(included.map((c) => c.id));
  const rows = source.filter((r) => ids.has(r.chat.id)).sort((a, b) => b.time - a.time);
  const terms = new Map();
  for (const name of projectNames(rows, tracked)) {
    const key = name.trim().toLowerCase();
    if (key && !terms.has(key)) terms.set(key, name);
  }
  const projects = [];
  const pending = new Set(rows.filter((r) => r.task && statusFor(r) === '待跟进'));
  function add(name, matches) {
    const sources = new Map(),
      topics = new Map();
    function group(map, key, row) {
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(row);
    }
    for (const r of matches) {
      group(sources, r.chat.id, r);
      for (const tag of r.tags) group(topics, tag, r);
      if (pending.has(r)) group(topics, '待跟进', r);
    }
    projects.push({ name, rows: matches, sources, topics });
  }
  add('全部线索', rows);
  const searchable = rows.map((r) => (r.chat.name + ' ' + r.text).toLowerCase());
  for (const [key, name] of terms) {
    const hits = rows.filter((_, i) => searchable[i].includes(key));
    if (hits.length) add(name, hits);
    if (projects.length === 13) break;
  }
  return projects;
}

// Generated links use controlled targets. Keep untrusted message text in indented code.
const plainTitle = (s) =>
  s
    .replace(/[^\p{L}\p{N} ·_-]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 60) || '未命名';
async function knowledgeFiles(included, folderName, ...options) {
  const files = new Map(),
    backlinks = new Map(included.map((c) => [c.id, new Set()]));
  const link = (id, title) => '[[WeChatHistory/' + folderName + '/' + id + '|' + plainTitle(title) + ']]';
  const index = '知识索引',
    home = link(index, index);
  const contents = ['# 知识索引', '', '按关键词归类，提问和建议也可能命中，请核对原文。', ''];
  const projects = knowledgeFor(included, ...options);
  for (const [i, p] of projects.entries()) {
    const key = i
      ? '项目-' + plainTitle(p.name).slice(0, 22) + '-' + (await checksum(p.name.toLowerCase())).slice(0, 12)
      : '全部线索';
    const project = link(key, p.name);
    contents.push('- ' + project + ' · ' + p.sources.size + ' 个会话 · ' + p.rows.length + ' 条线索');
    const lines = ['# ' + plainTitle(p.name), '', home, '', '## 专题', ''];
    for (const [tag, rows] of p.topics) {
      const id = key + '-' + tag,
        topic = link(id, tag);
      lines.push('- ' + topic + ' · ' + rows.length + ' 条');
      const body = [
        '# ' + plainTitle(p.name) + ' · ' + tag,
        '',
        home + ' / ' + project,
        '',
        '以下为自动分类的候选原文，按时间倒序排列。',
        '',
      ];
      for (const r of rows) {
        backlinks.get(r.chat.id).add(link(id, p.name + ' · ' + tag));
        const time = r.time ? stamp(r.time, true) + (r.m.message_at ? '' : '（采集）') : '时间未知';
        body.push(
          link(r.chat.id, r.chat.name) + ' · ' + time + ' · ' + plainTitle(r.speaker),
          '',
          '    ' + r.text.replace(/[\r\n]+/g, '\n    '),
          '',
        );
      }
      files.set(id, body.join('\n'));
    }
    lines.push('', '## 来源会话', '');
    for (const [id, rows] of p.sources) {
      backlinks.get(id).add(project);
      lines.push('- ' + link(id, rows[0].chat.name) + ' · ' + rows.length + ' 条');
    }
    files.set(key, lines.join('\n'));
  }
  contents.push('', '## 会话', '');
  for (const c of included) {
    contents.push('- ' + link(c.id, c.name));
    files.set(
      c.id,
      [
        '# ' + plainTitle(c.name),
        '',
        home,
        ...backlinks.get(c.id),
        '',
        '## 聊天原文',
        '',
        note(c, false),
      ].join('\n'),
    );
  }
  files.set(index, contents.join('\n'));
  return files;
}

if (typeof module !== 'undefined' && require.main === module) {
  const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
  const chats = input.chats.map(prepareChat);
  const rows = require('./insights.js').indexed(chats);
  knowledgeFiles(chats, input.folder, rows, input.projects, (r) => input.states[taskKey(r)] || '待跟进').then(
    (files) => process.stdout.write(JSON.stringify([...files])),
  );
}
