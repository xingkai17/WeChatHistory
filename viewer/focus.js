'use strict';
// Browser-only overlays. Never modify source text or feed corrections back to OCR.
const focusDesk = (() => {
  const sections = ['缺口与纠错', '订阅回顾', '跨群决策', '长期记忆', '会前与催办'];
  const hints = [
    '仅统计看见过的预览。纠错按会话保存，原文不变，同样的识别结果再次出现时展示参考。',
    '首次显示所有命中。确认已读后只回顾新增归档，含补录旧消息。不会改变微信未读状态。',
    '同一关键词在不同群的讨论按消息时间排列。系统仅提取候选，请核对上下文，未知时间另列。',
    '从原文提炼经验，确认后保存。输入问题检索相似经验，可修改、忘记或查看来源。',
    '按会话、联系人或议题整理材料。负责人和期限可能是推算值，草稿仅供编辑和复制。',
  ];
  const box = $('focusResults'),
    tools = $('focusTools'),
    editor = $('focusEditor');
  const key = 'wechat.focus.';
  const get = (kind) => saved(key + kind, []);
  const say = (t) => ($('libStatus').textContent = t);
  let tab = 0,
    generation = 0;
  let fixes = get('fixes');
  const id = (r) => taskKey(r) + '/' + (r.m.captured_at || 0);
  const lower = (s) => s.trim().toLowerCase();
  const has = (s, t) => lower(s).includes(lower(t));
  const topicMatch = (r, t) =>
    has(r.text + ' ' + r.chat.name + ' ' + r.speaker, t) ||
    references(r.chat, r.m).some((f) => has(f.to, t));
  const pending = (r) => r.task && stateOf(r) === '待跟进';
  const decision = (r) => r.tags.some((t) => ['变更记录', '决策与背景'].includes(t));
  const byTime = (a, b) => b.time - a.time;
  const title = (id) => chats.find((c) => c.id === id)?.name || '会话不可用';
  function save(kind, rows) {
    if (!persist(key + kind, rows)) {
      say('浏览器存储不可用或已满，本次操作未保存');
      return false;
    }
    if (kind === 'fixes') {
      fixes = rows;
      render(false);
    }
    return true;
  }
  function field(label, value = '', long = false) {
    const n = el(long ? 'textarea' : 'input');
    n.placeholder = label;
    n.value = value;
    n.setAttribute('aria-label', label);
    if (long) n.rows = 4;
    return n;
  }
  function select(label, options) {
    const n = el('select');
    n.setAttribute('aria-label', label);
    for (const [value, name] of options) n.add(new Option(name, value));
    return n;
  }
  const scope = () => select('限定会话', [['', '全部会话'], ...chats.map((c) => [c.id, c.name])]);
  const btn = (t, fn) => actionButton(t, fn);
  function line(parent, ...parts) {
    const n = el('div', 'tools');
    n.append(...parts);
    parent.append(n);
  }
  function card(parent, label, text, highlight = false) {
    const n = el('article', highlight ? 'highlight' : '');
    n.append(el('small', '', label), el('strong', '', text));
    parent.append(n);
    return n;
  }
  function count(text) {
    box.append(el('p', 'focusCount', text));
  }
  function page(rows, draw, parent = box) {
    let i = 0;
    const more = btn('查看更多', () => {
      more.remove();
      for (const r of rows.slice(i, i + 20)) draw(r);
      i += 20;
      if (i < rows.length) parent.append(more);
    });
    more.click();
  }
  function evidence(n, r) {
    const d = el('details');
    d.append(el('summary', '', '查看同片段原文'));
    for (const m of neighbours(r, 2, 2))
      d.append(
        el(
          m === r.m ? 'b' : 'p',
          '',
          (m.sender === 'me' ? '我' : m.label || r.chat.name) + ' · ' + m.body,
        ),
      );
    n.append(d);
  }
  function row(r, label = '', parent = box) {
    const n = card(parent, [label, source(r)].filter(Boolean).join(' · '), r.text, !!label);
    annotate(n, r.chat, r.m);
    evidence(n, r);
    if (r.chat.category && !r.me && !r.m.nickname)
      line(
        n,
        btn(r.m.manualLabel ? '修改标注' : '标注群成员', () => labelMember(r)),
      );
    line(
      n,
      btn('记为经验', () => editNote(r)),
      btn('纠错', () => correct(r)),
    );
    return n;
  }
  function edit(header, ...nodes) {
    editor.replaceChildren(
      el('b', '', header),
      ...nodes,
      btn('关闭编辑', () => editor.replaceChildren()),
    );
    editor.scrollIntoView({ block: 'nearest' });
  }
  function applyLabels() {
    const labels = new Map(get('members').map((x) => [x.ref, x.name]));
    for (const r of records) {
      if (!r.chat.category || r.me || r.m.nickname) continue;
      const name = labels.get(id(r));
      r.m.manualLabel = name || '';
      r.speaker = r.m.label = name ? name + ' · 人工标注' : '未知群成员';
      r.m.person = JSON.stringify([null, name || null]);
    }
  }
  function labelMember(r) {
    const input = field('本条群昵称', r.m.manualLabel || '');
    input.maxLength = 48;
    const options = select('同群已见昵称', [
      ['', '选择同群昵称或手动输入'],
      ...[...new Set(r.chat.messages.map((m) => m.nickname || m.manualLabel).filter(Boolean))].map(
        (n) => [n, n],
      ),
    ]);
    options.onchange = () => {
      input.value = options.value;
    };
    const suggestion = el(
      'p',
      '',
      r.m.speaker_hint
        ? '侧栏同文候选 · ' + r.m.speaker_hint + '（请核对）'
        : '没有可靠的侧栏昵称依据',
    );
    const extra = el('details');
    extra.append(el('summary', '', '查看同群未归属短文本 · 可能含界面文字，不代表发言人'));
    for (const t of (r.chat.extra || [])
      .filter((t) => t.length <= 24 && !/[：:]|https?|^\d+$/i.test(t))
      .slice(0, 40))
      extra.append(el('p', '', t));
    const update = (name) => {
      const rest = get('members').filter((x) => x.ref !== id(r));
      if (name) rest.push({ ref: id(r), name });
      if (save('members', rest)) {
        applyLabels();
        render(false);
        open(0);
        say('仅更新本条的本机显示，不改变原始档案。');
      }
    };
    edit(
      '只标注这条消息 · ' + r.chat.name,
      el('p', '', r.text),
      suggestion,
      ...(r.m.speaker_hint
        ? [
            btn('填入候选', () => {
              input.value = r.m.speaker_hint;
            }),
          ]
        : []),
      extra,
      options,
      input,
      btn('保存本条昵称', () =>
        input.value.trim() ? update(input.value.trim()) : say('请输入群昵称'),
      ),
      ...(r.m.manualLabel ? [btn('撤销本条标注', () => update(''))] : []),
    );
  }
  function references(c, m) {
    if (m.time_source === 'import') return [];
    return fixes.filter(
      (f) => f.chat === c.id && (f.kind === '昵称' ? m.label : m.body.trim()) === f.from,
    );
  }
  function annotate(block, c, m) {
    for (const f of references(c, m))
      block.append(el('small', 'focusCorrection', f.kind + '纠错参考 · ' + f.to));
  }
  function correct(r) {
    if (r.m.time_source === 'import') {
      say('导入原文不参与 OCR 纠错');
      return;
    }
    const opts = [['正文', r.text]];
    if (!r.me && r.m.nickname && r.m.label) opts.push(['昵称', r.m.label]);
    const nodes = [];
    for (const [kind, from] of opts) {
      const old = get('fixes').find(
        (x) => x.chat === r.chat.id && x.kind === kind && x.from === from,
      );
      const replacement = field('正确' + kind, old?.to || from, kind === '正文');
      nodes.push(
        el('p', '', kind + '原文 · ' + from),
        replacement,
        btn('保存' + kind + '纠错', () => {
          const to = replacement.value.trim();
          if (!to || to === from) return say('请输入与原文不同的内容');
          const list = get('fixes').filter(
            (x) => !(x.chat === r.chat.id && x.kind === kind && x.from === from),
          );
          if (save('fixes', [{ chat: r.chat.id, kind, from, to }, ...list])) {
            open(0);
            say('已保存。聊天气泡下显示参考，不改变成员身份。');
          }
        }),
      );
    }
    edit('同一会话完全匹配时提示 · ' + r.chat.name, ...nodes);
  }
  async function gaps() {
    const token = generation;
    const q = field('查会话、原文或昵称'),
      s = scope();
    const mode = select('核对类型', [
      ['all', '全部记录'],
      ['unknown', '未知群成员'],
      ['manual', '已标注成员'],
      ['time', '缺少消息时间'],
      ['hint', '时间补全依据'],
      ['preview', '仅看待补全预览'],
    ]);
    tools.append(
      s,
      q,
      mode,
      btn('跨片段去重', () => document.querySelector('[data-pane=quality]').click()),
    );
    let previews = null;
    function draw() {
      box.replaceChildren();
      const subset = chats.filter((c) => !s.value || s.value === c.id);
      const messages = subset.flatMap((c) => c.messages);
      const unknown = subset
        .filter((c) => c.category)
        .flatMap((c) => c.messages)
        .filter((m) => m.sender === 'other' && !m.nickname && !m.manualLabel);
      count(
        '新增时间推算 ' +
          messages.filter((m) => m.sidebar_time || m.overlap_time).length +
          ' · 仅有时间范围 ' +
          messages.filter((m) => !m.message_at && m.time_bounds).length +
          ' · 未知群成员 ' +
          unknown.length,
      );
      if (['all', 'preview'].includes(mode.value)) {
        if (previews === null) count('正在核对预览…');
        else if (!previews) count('预览读取失败，可重新打开此页重试');
        else {
          const groups = new Map();
          let total = 0,
            distinct = 0;
          for (const p of previews) {
            const target = p.chat || p.suggested_chat;
            if (
              p.matched ||
              !has(p.name + ' ' + p.body + ' ' + (target ? title(target) : ''), q.value) ||
              (s.value && (target ? target !== s.value : title(s.value) !== p.name))
            )
              continue;
            total++;
            if (!groups.has(p.name)) groups.set(p.name, new Map());
            const items = groups.get(p.name);
            const body = p.body.trim().replace(/\s+/gu, ' ');
            if (!items.has(body)) {
              items.set(body, []);
              distinct++;
            }
            items.get(body).push(p);
          }
          count(
            '待补全预览 · ' +
              groups.size +
              ' 个会话名称 · ' +
              total +
              ' 次观察 → ' +
              distinct +
              ' 组同文，展开查看每次记录',
          );
          page([...groups], ([name, items]) => {
            const first = items.values().next().value[0];
            const cs = chats.filter((c) => (first.chat ? c.id === first.chat : c.name === name));
            const last =
              cs.length === 1
                ? cs[0].messages.reduce(
                    (t, m) => (m.time_source === 'import' ? t : Math.max(t, m.captured_at || 0)),
                    0,
                  )
                : 0;
            const n = card(
              box,
              name + ' · ' + items.size + ' 组待核对',
              first.suggested_chat
                ? '截断标题，可能是「' + title(first.suggested_chat) + '」 · 未计为匹配'
                : cs.length > 1
                  ? '同名会话，无法确定归属'
                  : last
                    ? '最近正文采集于 ' + stamp(last, true)
                    : '没有可核对的正文采集时间',
            );
            const d = el('details');
            d.append(el('summary', '', '查看预览 · 可手动打开微信或分享补齐'));
            for (const [text, events] of items) {
              const e = el('details');
              e.append(el('summary', '', events.length + ' 次 · ' + text));
              for (const event of events)
                e.append(
                  el(
                    'p',
                    '',
                    stamp(event.first_seen, true) +
                      ' · ' +
                      [event.sidebar ? '侧栏' : '', event.notification ? '通知' : '']
                        .filter(Boolean)
                        .join(' + ') +
                      ' · ' +
                      event.body,
                  ),
                );
              d.append(e);
            }
            n.append(d);
          });
        }
      }
      if (mode.value === 'preview') return;
      const rules = fixes.filter(
        (f) => (!s.value || f.chat === s.value) && has(title(f.chat) + f.from + f.to, q.value),
      );
      count('纠错参考 · ' + rules.length + ' 条');
      page(rules, (f) =>
        line(
          card(box, title(f.chat) + ' · ' + f.kind, f.from + ' → ' + f.to),
          btn('撤销纠错', () => {
            if (
              save(
                'fixes',
                fixes.filter((x) => x !== f),
              )
            )
              draw();
          }),
        ),
      );
      const rows = records
        .filter(
          (r) =>
            r.m.time_source !== 'import' &&
            (mode.value === 'all' ||
              (mode.value === 'unknown' &&
                r.chat.category &&
                !r.me &&
                !r.m.nickname &&
                !r.m.manualLabel) ||
              (mode.value === 'manual' && r.m.manualLabel) ||
              (mode.value === 'time' && !r.m.message_at) ||
              (mode.value === 'hint' && timeHint(r.m))) &&
            (!s.value || r.chat.id === s.value) &&
            topicMatch(r, q.value),
        )
        .sort((a, b) => (b.m.captured_at || 0) - (a.m.captured_at || 0));
      count('可核对正文 · ' + rows.length + ' 条（上方统计含纯链接，正文列表不含纯链接）');
      page(rows, (r) => row(r));
    }
    q.oninput = s.onchange = mode.onchange = draw;
    draw();
    await readCoverage();
    if (token !== generation) return;
    previews = coverageData?.items || false;
    draw();
  }
  function subscriptions() {
    const s = scope(),
      q = field('关键词或发言人');
    const add = btn('添加订阅', () => {
      const term = q.value.trim(),
        chat = s.value;
      const list = get('subs');
      if (!term && !chat) return say('请选择会话或填写关键词');
      if (list.some((x) => x.chat === chat && lower(x.term) === lower(term)))
        return say('已经订阅');
      if (save('subs', [{ term, chat, seen: [] }, ...list])) open();
    });
    tools.append(s, q, add);
    const list = get('subs');
    if (!list.length) count('选择一个会话，或输入项目词跨会话订阅。');
    for (const sub of list) {
      const seen = new Set(sub.seen);
      const all = records.filter(
        (r) => (!sub.chat || sub.chat === r.chat.id) && topicMatch(r, sub.term),
      );
      const rows = all
        .filter((r) => !seen.has(id(r)))
        .sort((a, b) => (b.m.captured_at || 0) - (a.m.captured_at || 0));
      const n = card(
        box,
        (sub.chat ? title(sub.chat) : '全部会话') +
          ' · ' +
          (sub.term || '全部正文') +
          (sub.at ? ' · 上次确认 ' + stamp(sub.at, true) : ' · 首次回顾'),
        rows.length +
          ' 条未读归档 · ' +
          rows.filter(decision).length +
          ' 条决策或变更 · ' +
          rows.filter(pending).length +
          ' 项待跟进',
        rows.length > 0,
      );
      const actions = [];
      if (rows.length)
        actions.push(
          btn('标记本批已读', () => {
            sub.seen = all.map(id);
            sub.at = Date.now() / 1000;
            if (save('subs', list)) open();
          }),
        );
      if (sub.term) actions.push(btn('查看跨群讨论', () => open(2, sub.term)));
      actions.push(
        btn('取消订阅', () => {
          if (
            save(
              'subs',
              list.filter((x) => x !== sub),
            )
          )
            open();
        }),
      );
      line(n, ...actions);
      const highlights = rows.filter((r) => decision(r) || pending(r));
      for (const r of (highlights.length ? highlights : rows).slice(0, 3))
        n.append(el('p', '', source(r) + ' · ' + r.text.slice(0, 120)));
      if (rows.length) {
        const cues = rows
          .slice(0, 3)
          .map((r) => r.text.slice(0, 80))
          .join(' ');
        const suggestions = related(sub.term + ' ' + cues).slice(0, 2);
        for (const note of suggestions)
          n.append(el('p', 'focusCount', '相似经验 · ' + note.body.slice(0, 140)));
        const d = el('details');
        d.append(el('summary', '', '展开本批全部原文'));
        n.append(d);
        d.ontoggle = () => {
          if (d.open && d.children.length === 1)
            page(rows, (r) => row(r, r.tags.join(' / '), d), d);
        };
      }
    }
  }
  function topics(term) {
    const q = field('输入项目或话题', term);
    const filter = select('讨论类型', [
      ['all', '全部讨论'],
      ['decisions', '只看决策与变更'],
    ]);
    tools.append(
      q,
      filter,
      btn('加入会前准备', () => open(4, q.value)),
    );
    function draw() {
      box.replaceChildren();
      const term = q.value.trim();
      const groups = records.filter((r) => r.chat.category);
      if (!term) {
        const map = new Map();
        for (const r of groups) {
          for (const word of [
            ...saved('wechat.projects', []),
            ...(lower(r.text).match(
              /[a-z][a-z0-9_-]{3,}|[\p{Script=Han}]{2,6}(?:项目|上线|方案|接口|故障|需求)/gu,
            ) || []),
          ]) {
            if (!word || !topicMatch(r, word) || /^(http|https|www)$/i.test(word)) continue;
            if (!map.has(word)) map.set(word, new Set());
            map.get(word).add(r.chat.id);
          }
        }
        count('输入关键词，或从多个群共同提到的话题开始');
        for (const [word, ids] of [...map]
          .filter((x) => x[1].size >= 2)
          .sort((a, b) => b[1].size - a[1].size)
          .slice(0, 20))
          line(
            box,
            btn(word + ' · ' + ids.size + ' 个群', () => {
              q.value = word;
              draw();
            }),
          );
        return;
      }
      const matches = groups.filter((r) => topicMatch(r, term));
      const hits = matches
        .filter((r) => filter.value === 'all' || decision(r))
        .sort((a, b) => (a.m.message_at || Infinity) - (b.m.message_at || Infinity));
      count(
        new Set(matches.map((r) => r.chat.id)).size +
          ' 个群 · ' +
          matches.length +
          ' 条讨论 · ' +
          matches.filter(decision).length +
          ' 条决策或变更候选',
      );
      const timeline = hits.filter((r) => r.m.message_at && decision(r));
      const changes = [];
      for (let i = 1; i < timeline.length; i++) {
        const prev = timeline[i - 1],
          next = timeline[i];
        if (next.tags.includes('变更记录') && prev.m.message_at < next.m.message_at)
          changes.push([prev, next]);
      }
      if (changes.length) {
        count('相邻决策与变更对照 · 请确认是否为同一事项');
        page(changes.reverse(), ([prev, next]) => {
          const n = card(box, '之前 · ' + source(prev), prev.text, true);
          n.append(el('small', '', '后续 · ' + source(next)), el('strong', '', next.text));
          for (const [name, pattern] of [
            ['原因', /(?:因为|由于|原因是?)[：:]?([^。！？\n]+)/],
            ['影响', /(?:影响|导致)[：:]?([^。！？\n]+)/],
          ]) {
            n.append(el('p', '', name + '线索 · ' + (next.text.match(pattern)?.[1] || '未明确')));
          }
          line(
            n,
            btn('记住这次变更', () => editNote(next, null, prev.text + ' → ' + next.text, term)),
          );
        });
      }
      count('讨论原文 · ' + hits.length + ' 条');
      page(hits, (r) => row(r, (!r.m.message_at ? '消息时间未知 · ' : '') + r.tags.join(' / ')));
    }
    filter.onchange = q.oninput = draw;
    draw();
  }
  function editNote(r, note = null, initial = '', topic = '') {
    const tag = field('主题', note?.tag ?? topic);
    const body = field('可复用的经验', note?.body ?? (initial || r?.text || ''), true);
    const kind = select(
      '记忆类型',
      ['经验', '决定', '偏好', '事实'].map((t) => [t, t]),
    );
    kind.value = note?.kind || '经验';
    edit(
      '保存到当前账号的浏览器 · 请核对敏感内容',
      tag,
      kind,
      body,
      btn('保存记忆', () => {
        if (!body.value.trim()) return say('请填写记忆内容');
        const item = {
          tag: tag.value.trim(),
          body: body.value.trim(),
          kind: kind.value,
          ref: note?.ref || (r ? id(r) : ''),
          updated: Date.now() / 1000,
          uuid: note?.uuid || crypto.randomUUID(),
        };
        if (save('notes', [item, ...get('notes').filter((x) => x.uuid !== item.uuid)])) {
          open(3);
          say('已保存，可随时编辑或忘记');
        }
      }),
    );
  }
  function related(query) {
    const q = lower(query);
    const words = new Set(q.match(/[a-z0-9_-]{2,}/g) || []);
    for (const x of q.matchAll(/(?=([\p{Script=Han}]{2}))/gu)) words.add(x[1]);
    return get('notes')
      .map((n) => {
        const full = lower(n.tag + ' ' + n.body);
        return [
          n,
          !q || full.includes(q) ? 1000 : [...words].filter((w) => full.includes(w)).length,
        ];
      })
      .filter((x) => x[1])
      .sort((a, b) => b[1] - a[1])
      .map((x) => x[0]);
  }
  function notes(term) {
    const q = field('检索相似经验', term);
    tools.append(
      q,
      btn('新建记忆', () => editNote(null, null, '', q.value)),
    );
    function draw() {
      box.replaceChildren();
      const matches = related(q.value),
        refs = new Map(records.map((r) => [id(r), r]));
      count('已确认记忆 · ' + matches.length + ' 条');
      page(matches, (n) => {
        const c = card(
          box,
          [n.kind, n.tag, stamp(n.updated, true)].filter(Boolean).join(' · '),
          n.body,
          true,
        );
        if (n.ref) {
          const r = refs.get(n.ref);
          if (r) {
            c.append(el('small', '', source(r)));
            evidence(c, r);
          } else c.append(el('small', '', '原消息已变动或不可用'));
        }
        line(
          c,
          btn('编辑', () => editNote(null, n)),
          btn('复制经验', () => copy(n.body)),
          btn('忘记', () => {
            if (
              confirm('从本浏览器删除这条记忆？原聊天仍保留。') &&
              save(
                'notes',
                get('notes').filter((x) => x.uuid !== n.uuid),
              )
            ) {
              editor.replaceChildren();
              draw();
            }
          }),
        );
      });
      const used = new Set(get('notes').map((x) => x.ref));
      const candidates = records
        .filter(
          (r) =>
            !used.has(id(r)) &&
            topicMatch(r, q.value) &&
            (decision(r) || /解决|修复|复盘|根因|经验|以后|习惯/.test(r.text)),
        )
        .sort(byTime);
      count('原文候选 · 确认后才会保存');
      page(candidates, (r) => row(r));
    }
    q.oninput = draw;
    draw();
  }
  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      say('已复制，未发送');
    } catch {
      say('无法访问剪贴板，请手动复制');
    }
  }
  function meeting(term) {
    const s = scope(),
      q = field('参会人、项目或话题', term);
    tools.append(s, q);
    function draw() {
      box.replaceChildren();
      const topic = q.value.trim();
      if (!s.value && !topic) return count('选择会话或输入议题后生成会前材料。');
      const rows = records
        .filter((r) => (!s.value || r.chat.id === s.value) && topicMatch(r, topic))
        .sort(byTime);
      const tasks = rows
        .filter(pending)
        .map((r) => [r, taskInfo(r)])
        .sort((a, b) => (a[1].due || '9999').localeCompare(b[1].due || '9999'));
      const decisions = rows.filter(decision).slice(0, 6);
      const experience = related(topic || title(s.value)).slice(0, 3);
      const summary = [
        (s.value ? title(s.value) : '跨会话') + ' · ' + (topic || '会前准备'),
        '相关发言人 · ' +
          ([...new Set(rows.filter((r) => !r.me).map((r) => r.speaker))].slice(0, 12).join('、') ||
            '待确认'),
      ];
      for (const [name, list] of [
        ['近期原文', rows.slice(0, 3)],
        ['决策与变更候选', decisions],
      ]) {
        summary.push(
          name + '（' + list.length + '）',
          ...list.map((r) => '• ' + source(r) + ' · ' + r.text.slice(0, 160)),
        );
      }
      summary.push(
        '可复用记忆（' + experience.length + '）',
        ...experience.map((n) => '• ' + n.body),
        '待跟进候选（' + tasks.length + '）',
        ...tasks.map(
          ([r, t]) =>
            '• ' +
            (t.owner || '负责人待定') +
            ' / ' +
            (t.due || '期限待定') +
            ' · ' +
            r.text.slice(0, 120) +
            ' · ' +
            source(r),
        ),
      );
      const report = field('会前提纲', summary.join('\n'), true);
      report.rows = 11;
      box.append(
        report,
        btn('复制会前提纲', () => copy(report.value)),
      );
      count('逐项核对 · ' + tasks.length + ' 条催办候选');
      page(tasks, ([r, t]) => {
        const resolved = (r.m.followup ?? r.followup) != null;
        const label = [
          resolved ? '疑似已解决，先核对' : overdue(r) ? '超过提醒时间或 24 小时' : '待确认',
          t.owner || '负责人待定',
          t.due || '期限待定',
          source(r),
        ].join(' · ');
        const c = card(box, label, r.text, true);
        evidence(c, r);
        if (resolved) {
          const reply = r.chat.messages[r.m.followup ?? r.followup];
          if (reply) c.append(el('p', '', '后续 · ' + reply.body));
        }
        const draft = field(
          '催办草稿',
          (t.owner && t.owner !== '我' ? t.owner + '，' : '') +
            '之前提到的「' +
            r.text.slice(0, 80) +
            '」' +
            (t.due ? '，计划时间 ' + t.due.replace('T', ' ') : '') +
            '，现在进展怎么样了？有阻塞的话一起看下。',
          true,
        );
        c.append(
          draft,
          btn('复制草稿', () => copy(draft.value)),
        );
      });
    }
    s.onchange = q.oninput = draw;
    draw();
  }
  function open(index = tab, term = '') {
    say('仅在当前浏览器按档案保存。不会改写原文或自动发送。');
    tab = index;
    generation++;
    for (const n of [tools, box, editor]) n.replaceChildren();
    $('focusTitle').textContent = sections[tab];
    $('focusHint').textContent = hints[tab];
    [...$('focusTabs').children].forEach((b, i) =>
      b.setAttribute('aria-pressed', String(i === tab)),
    );
    $('libBody').scrollTop = 0;
    [gaps, subscriptions, topics, notes, meeting][tab](term);
  }
  sections.forEach((label, i) => {
    $('focusTabs').append(btn(label, () => open(i)));
    $('focusLinks').append(
      btn(label, () => {
        tab = i;
        document.querySelector('[data-pane=focusDesk]').click();
      }),
    );
  });
  window.addEventListener('archive-loaded', () => {
    if (!$('library').open || $('focusDesk').hidden || editor.children.length) return;
    if (
      tab === 1 &&
      !tools.querySelector('input').value &&
      !tools.querySelector('select').value &&
      !box.querySelector('details[open]')
    )
      open();
    else say('档案已更新，重新点击当前栏目可刷新结果。');
  });
  return { open, annotate, applyLabels };
})();
