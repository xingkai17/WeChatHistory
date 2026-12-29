'use strict';
const $ = id => document.getElementById(id);
let member = '', memberChat = '';
let chats = [], selected = '', mode = 'all', type = 'all', query = '', pending = false, lastData = '';
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function highlight(node, text) {
  if (!query) { node.textContent = text; return; }
  const escaped = Array.from(query, ch => '.*+?^$()[]{}|\\'.includes(ch) ? '\\' + ch : ch).join('');
  const parts = text.split(new RegExp('(' + escaped + ')', 'igu'));
  parts.forEach((part,i) => node.append(i%2 ? el('mark','',part) : part));
}
const match = text => text.toLowerCase().includes(query);
function avatar(c) {
  const short = Array.from(c.name.replace(/[\s【】［］]/g,'')).slice(0,2).join('');
  const chip=el('div','avatar a'+(parseInt(c.id.slice(-4),16)%6),short||'群');
  if(c.category) chip.append(el('span','groupMark','群'));
  return chip;
}
function toggle(button,on) {
  button.classList.toggle('on',on);
  button.setAttribute('aria-pressed',String(on));
}
function dayKey(t) {
  if (!t) return '';
  const d=new Date(t*1000);
  return [d.getFullYear(),pad(d.getMonth()+1),pad(d.getDate())].join('-');
}
function clock(t, seconds=false) {
  const d=new Date(t*1000);
  return pad(d.getHours())+':'+pad(d.getMinutes())+(seconds?':'+pad(d.getSeconds()):'');
}
function timeHint(m) {
  if (m.sidebar_time) return '侧栏时间推算';
  if (m.overlap_time) return '跨片段推算';
  if (m.message_at || !m.time_bounds) return '';
  const [a,b]=m.time_bounds;
  return [a?'不早于 '+stamp(a,true):'',b?'不晚于 '+stamp(b,true):''].filter(Boolean).join(' · ');
}
function timeInfo(m) {
  const label=m.time_source==='import'?'文件导入':m.time_source==='wechat'?'微信显示':m.bracketed?'同片段前后时间推算':m.time_source==='inferred'?'推算时间':'未知';
  const message=m.message_at?(timeHint(m)||label)+' '+(m.time_source==='inferred'?stamp(m.message_at,true):clock(m.message_at)):timeHint(m)||'消息时间未知';
  const capture=m.captured_at?'采集于 '+dayKey(m.captured_at)+' '+clock(m.captured_at,true):'采集时间未知';
  const info=el('div','time-info',message);
  if(m.captured_at) info.append(el('span','captured',' · '+capture));
  info.title=(m.message_at&&m.time_source!=='inferred'?dayKey(m.message_at)+' ':'')+message+' · '+capture;
  return info;
}
let showRepeats = false;
function compactMessages(c, matches) {
  if (showRepeats) return matches;
  const visible = new Set(matches);
  return matches.filter(m => !visible.has(c.messages[m.repeat_of]));
}
function filterChats() {
  const day=$('day').value, basis=$('basis').value;
  return chats.filter(c=>type==='all'||(type==='group')===Boolean(c.category)).map(c=>{
    const named = match(c.name);
    const messages = c.messages.filter(m=>(!day||dayKey(m[basis])===day) &&
      (named||match(m.body)||match(m.label||"")));
    const extra = day ? [] : named ? c.extra : c.extra.filter(match);
    return {...c,messages:compactMessages(c,messages),extra};
  }).filter(c=>(!day && match(c.name))||c.messages.length||c.extra.length);
}
function render(reset=true) {
  const results = filterChats();
  $('listCount').textContent=results.length;
  $('dateToggle').classList.toggle('applied',Boolean($('day').value));
  $('dateLabel').textContent=$('day').value||'日期';
  $('searchKey').hidden=Boolean(query);
  $('clearDay').disabled=!$('day').value;
  document.querySelector('[data-mode="extra"]').disabled=Boolean($('day').value);
  let current = results.find(c=>c.id===selected);
  if(!current) {
    current = results[0];
    selected = current?.id || '';
    reset = true;
  }
  if(reset && mode!=='me') mode = current && !current.messages.length && current.extra.length ? 'extra':'all';
  for(const btn of $('types').children) toggle(btn,btn.dataset.type===type);
  const list = $('list'), scroll = list.scrollTop;
  list.replaceChildren();
  for(const c of results) {
    const entry = el('button','entry');
    toggle(entry,c.id===selected);
    const summary=el('div','summary'), top=el('div','line'), bottom=el('div','line');
    const title=el('strong'), preview=el('span','preview');
    highlight(title,c.name);
    const m=c.messages.at(-1);
    highlight(preview,m ? (m.sender==='me'?'我：':m.label?m.label+'：':'')+m.body : c.extra.at(-1) || (c.unavailable?'暂时无法读取':'暂无记录'));
    top.append(title,el('time','',stamp(c.updated)));
    bottom.append(preview,el('small','',c.messages.length+' 条'));
    summary.append(top,bottom);
    entry.append(avatar(c),summary);
    entry.onclick=()=>{selected=c.id;mode='all';document.body.classList.add('open');render();};
    list.append(entry);
  }
  list.scrollTop=scroll;
  if(!current) list.append(el('div','empty',$('day').value?'当天没有匹配记录，时间未知的消息未计入':query?'没有匹配的会话或文字':'暂无会话'));
  renderThread(current,reset);
}
const imageObserver=new IntersectionObserver(entries=>{
  for(const entry of entries) if(entry.isIntersecting){
    imageObserver.unobserve(entry.target);
    loadPicture(entry.target);
  }
});
async function loadPicture(button) {
  try {
    const response=await archiveFetch('/api/image/'+button.dataset.image,{headers:{'X-Archive-Viewer':'1'}});
    if(!response.ok) throw Error();
    const data=await response.blob();
    if(!button.isConnected) return;
    const image=new Image();
    image.alt='导入的图片';
    const url=URL.createObjectURL(data);
    try {
      image.src=url;
      await image.decode();
    } finally { URL.revokeObjectURL(url); }
    button.replaceChildren(image);
    button.onclick=()=>{
      const dialog=$('pictureDialog');
      dialog.prepend(image);
      dialog.onclose=()=>button.prepend(image);
      dialog.showModal();
    };
  } catch {
    button.textContent='图片加载失败，点击重试';
    button.onclick=()=>loadPicture(button);
  }
}
function renderThread(c,reset) {
  const box=$('thread'), scroll=box.scrollTop;
  const stick=reset || box.scrollHeight-box.clientHeight-scroll<50;
  for(const btn of $('modes').children) toggle(btn,btn.dataset.mode===mode);
  imageObserver.disconnect();
  box.replaceChildren();
  $('replyHere').disabled=true;
  $('replyHere').onclick=null;
  $('bottom').disabled=!c;
  $('name').textContent=c?.name || '未选择会话';
  $('name').title=c?.name||'';
  $('details').textContent='';
  $('status').textContent='';
  $('people').hidden=true;
  if(!c) return;
  if(memberChat!==c.id) { member=''; memberChat=c.id; }
  if(c.category && mode==='all') {
    const options=new Map();
    for(const m of c.messages) {
      if(!m.person) continue;
      const item=options.get(m.person)||{label:m.label,count:0};
      item.count++;
      options.set(m.person,item);
    }
    $('people').hidden=false;
    const menu=$('person');
    menu.replaceChildren(new Option('全部成员',''));
    for(const [key,item] of options) menu.add(new Option(item.label+' ('+item.count+')',key));
    if(!options.has(member)) member='';
    menu.value=member;
  } else member='';
  const category=c.category ? (c.category==='待确认'?'群类型待确认':c.category)+(c.members?' · '+c.members+' 人':'') : '非群聊';
  $('details').textContent=category+'　·　最近入库 '+stamp(c.updated,true);
  const extra=mode==='extra';
  const rows=extra ? c.extra.map(body=>({body})) : c.messages.filter(m=>mode==='me'?m.sender==='me':!member||m.person===member);
  if(!extra && mode==='all'){
    const visible=new Set(rows);
    const target=records.find(r=>r.chat.id===c.id&&!r.me&&visible.has(r.m));
    if(target){
      $('replyHere').disabled=false;
      $('replyHere').onclick=()=>{
        if(($('incoming').value||$('intent').value||$('drafts').childElementCount) &&
           !confirm('带入当前消息会替换回复框里的内容，继续吗？')) return;
        openReply();
        bringChat(target);
      };
    }
  }
  if(c.unavailable) box.append(el('div','empty','该会话归档读取不完整，请刷新重试'));
  else if(!rows.length) box.append(el('div','empty',extra?'没有其他文字':mode==='me'?'没有匹配的本人消息':'没有气泡消息，可查看其他文字'));
  let segment, previousTime;
  for(const m of rows) {
    if(!extra && segment!==m.segment) {
      segment=m.segment; previousTime=null;
      box.append(el('div','divider','采集片段 '+segment));
    }
    if(!extra && m.message_at && (!previousTime || dayKey(m.message_at)!==dayKey(previousTime) || Math.abs(m.message_at-previousTime)>=300)) {
      const caption=dayKey(m.message_at)+'  '+clock(m.message_at)+(m.time_source==='inferred'?'（推算）':'');
      box.append(el('div','divider clock',caption));
    }
    previousTime=m.message_at;
    const mine=m.sender==='me';
    const row=el('div',extra?'row extra':mine?'row me':'row');
    if(!extra) row.append(mine?el('div','avatar','我'):c.category?el('div','avatar',m.nickname?Array.from(m.nickname).slice(0,2).join(''):'?'):avatar(c));
    const bubble=el('div','bubble');
    highlight(bubble,m.body);
    if(m.image_id){
      const preview=el('button','message-picture','正在加载图片…');
      preview.dataset.image=m.image_id;
      preview.setAttribute('aria-label','查看大图');
      bubble.prepend(preview);
      imageObserver.observe(preview);
    }
    if(extra) row.append(bubble);
    else {
      const block=el('div','speaker-block');
      if(m.label) {
        const speaker=el('div','speaker');
        highlight(speaker,m.label);
        if(m.avatar_match) speaker.append(el('small','avatar-match',m.avatar_evidence?'近似头像 · '+m.avatar_evidence+' 条依据':'头像匹配'));
        if(m.speaker_hint&&!m.manualLabel)speaker.append(el('small','avatar-match','侧栏候选 · '+m.speaker_hint+'（待核对）'));
        block.append(speaker);
      }
      block.append(bubble,timeInfo(m));
      if (typeof focusDesk !== 'undefined') focusDesk.annotate(block,c,m);
      row.append(block);
    }
    box.append(row);
  }
  $('status').textContent='显示 '+rows.length+' 条　·　'+(extra?'未归属文字，可能包含界面信息':'按采集片段展示，片段间顺序不确定');
  box.scrollTop=stick?box.scrollHeight:scroll;
}
async function load(force=false) {
  if(pending) return;
  pending=true;
  $('refresh').disabled=true;
  try {
    const r=await archiveFetch('/api/history',{headers:{'X-Archive-Viewer':'1'},cache:'no-store'});
    if(!r.ok) throw Error();
    const raw=await r.text();
    if(view==="coverage" && $("desk").open) readCoverage();
    const statusChanged=await readStatus();
    if(raw!==lastData || force || statusChanged) {
      chats=JSON.parse(raw).map(prepareChat);
      const total=chats.reduce((a,c)=>a+compactMessages(c,c.messages).length,0);
      const mine=chats.reduce((a,c)=>a+compactMessages(c,c.messages).filter(m=>m.sender==='me').length,0);
      const repeats=chats.reduce((a,c)=>a+c.messages.filter(m=>Number.isInteger(m.repeat_of)).length,0);
      const switcher=$('repeats');
      switcher.hidden=!repeats;
      switcher.textContent=showRepeats?'折叠重复':'已折叠 '+repeats+' 条';
      switcher.onclick=()=>{showRepeats=!showRepeats;load(true);};
      $('stats').replaceChildren(el('b','',chats.length),'会话',el('b','',total),'消息',el('b','',mine),'我发送');
      refreshDesk();
      window.dispatchEvent(new Event("archive-loaded"));
      render(!lastData);
      if($('profile').open) renderProfile();
      if($('reply').open) replyProfile();
      lastData=raw;
    }
    $('updated').textContent='读取于 '+clock(Date.now()/1000,true);
    $('sync').textContent='仅本机统计 · 页面可见时每 15 秒检查 · 上次读取 '+clock(Date.now()/1000,true);
    $('refresh').title='上次读取 '+new Date().toLocaleTimeString();
  } catch {
    $('updated').textContent='读取失败';
    $('status').textContent='读取失败，请检查本机服务后刷新';
    $('replyScope').textContent='记录读取失败，使用已有样本或通用口语';
    $('health').textContent='读取失败，数据可能过期';
    $('sync').textContent='读取失败，当前统计可能已过期，稍后自动重试';
    lastData='';
  } finally {
    pending=false;
    $('refresh').disabled=false;
  }
}
$('person').onchange=e=>{member=e.target.value;renderThread(filterChats().find(c=>c.id===selected),true);};
function changeDate() {
  member=''; mode='all'; $('list').scrollTop=0; render();
}
$('day').onchange=$('basis').onchange=changeDate;
$('clearDay').onclick=()=>{$('day').value=''; changeDate();};
$('refresh').onclick=()=>load(true);
$('dateToggle').onclick=()=>{
  const dates=$('dateFilters');
  dates.hidden=!dates.hidden;
  $('dateToggle').setAttribute('aria-expanded',String(!dates.hidden));
};
function focusList(){
  document.body.classList.remove('open');
  $('search').focus();
  $('search').select();
}
$('conversations').onclick=focusList;
if(!/Mac/i.test(navigator.platform)) $('searchKey').textContent='Ctrl K';
document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){
    e.preventDefault();focusList();
  }
});
function density(compact){
  const thread=$('thread');
  const end=thread.scrollHeight-thread.scrollTop-thread.clientHeight<50;
  thread.classList.toggle('compact',compact);
  $('compact').setAttribute('aria-pressed',String(compact));
  if(end)thread.scrollTop=thread.scrollHeight;
}
density(saved('wechat.compact',false));
$('compact').onclick=()=>{
  const compact=!$('thread').classList.contains('compact');
  density(compact);
  persist('wechat.compact',compact);
};
$('openCoverage').onclick=()=>{chooseView('coverage');$('work').click();};
$('search').oninput=e=>{member='';query=e.target.value.trim().toLowerCase();mode='all';$('list').scrollTop=0;render();};
for(const btn of $('types').children) btn.onclick=()=>{type=btn.dataset.type;$('list').scrollTop=0;render();};
for(const btn of $('modes').children) btn.onclick=()=>{mode=btn.dataset.mode;renderThread(filterChats().find(c=>c.id===selected),true);};
$('bottom').onclick=()=>{$('thread').scrollTop=$('thread').scrollHeight;};
$('back').onclick=()=>document.body.classList.remove('open');
document.addEventListener('visibilitychange',()=>{if(!document.hidden)load();});
setInterval(()=>{if(!document.hidden)load();},15000);
load();

function renderProfile() {
  const p=sceneProfile($('scene').value), box=$('analysis');
  const percent=count=>Math.round(100*count/p.n)+'%';
  box.replaceChildren();
  $('quotes').replaceChildren();
  $('samples').hidden=!p.examples.size;
  if(p.unavailable) box.append(el('div','scope',p.unavailable+' 个会话读取不完整'));
  box.append(el('div','scope','本人发送 '+p.sent+' 条 · 有效样本 '+p.n+' 条 · 来自 '+p.conversations+' 个会话'));
  if(!p.n) {
    box.append(el('p','insight','暂无符合条件的本人消息'));
    return;
  }
  const traits=[];
  if(p.n<20) traits.push('样本较少，暂只展示统计');
  else {
    if(p.short/p.n>=0.6) traits.push('以短句为主');
    else if(p.median>15) traits.push('偏好较长的表达');
    if(p.plain/p.n>=0.75) traits.push('句尾很少加标点');
    if(p.endings[0]?.[1]>=Math.max(3,p.n*0.05)) traits.push('常用「'+p.endings[0][0]+'」收尾');
  }
  if(traits.length) box.append(el('p','insight',traits.join('，')));
  const metrics=el('div','metrics');
  for(const [title,value] of [['句长中位数',p.median+' 字'],['短句占比',percent(p.short)],['句尾无标点',percent(p.plain)]]) {
    const card=el('div');
    card.append(el('b','',value),title);
    metrics.append(card);
  }
  const patterns=el('div','patterns');
  for(const [title,list] of [['常用片段',p.phrases],['句尾语气词',p.endings]]) {
    const column=el('div');
    column.append(el('h3','',title));
    if(!list.length) column.append(el('span','scope','暂无匹配'));
    for(const [word,count] of list) {
      const line=el('div','pattern'), bar=el('progress');
      bar.max=list[0][1]; bar.value=count;
      bar.setAttribute('aria-hidden','true');
      line.append(el('span','',word),bar,el('small','',count+' 条'));
      column.append(line);
    }
    patterns.append(column);
  }
  box.append(metrics,patterns);
  for(const t of p.examples) $('quotes').append(el('p','','「'+t+'」'));
}
function showProfile() {
  if(!$('profile').open) $('profile').showModal();
  renderProfile();
  load();
}
$('portrait').onclick=showProfile;
$('closeProfile').onclick=()=>$('profile').close();
$('profile').onclose=()=>{
  $('samples').open=false;
  if(location.hash==='#profile') history.replaceState(null,'',location.pathname+location.search);
};
function syncProfileHash() {
  if(location.hash==='#profile') showProfile();
  else if($('profile').open) $('profile').close();
}
window.addEventListener('hashchange',syncProfileHash);
syncProfileHash();

function suggestReplies(message, intent, style) {
  const {question:q,check,what,ok,laugh,soft,brief,bare}=style;
  const text=message.trim();
  const ask=s=>s+q;
  const when=text.match(/今天|明天|后天|今晚|明早|周[一二三四五六日天末]/)?.[0]||'';
  const item=text.match(/测试报告|需求文档|设计稿|安装包|排期|进度|报价|方案|合同|资料|文件|文档|数据|地址|链接|截图|日志|代码|版本|需求|接口|订单|项目/)?.[0]||'';
  let labels=['简短回复','追问一句','下一步'];
  let drafts;
  if(intent.trim()) {
    const idea=intent.trim().replace(/^(我想说|我想回复|帮我回复)[：:， ]*/,'')||intent.trim();
    const spoken=idea.replace(/您/g,'你').replace(/请问一下|请问/g,'')
      .replace(/看一下|看下/g,check).replace(/什么/g,what).replace(/吗(?=[？?。！!]*$)/,q)
      .replace(/好的[，,]/,ok+'，').replace(/稍后/g,'等下').replace(/没有办法/g,'没法').trim()||idea;
    labels=['直接说','语气放缓','分条发'];
    const split=spoken.replace(/[，。；]\s*(?=.)/g,'\n');
    drafts=[spoken,(/^[嗯哦]|^谢谢/.test(spoken)?'':'嗯，')+spoken,split===spoken?'我的意思是，'+spoken:split];
    if(split===spoken) labels[2]='说明想法';
  } else if(/辛苦|谢谢|多谢|感谢/.test(text)) {
    drafts=['没事','还有'+what+'需要帮忙的'+q,'后面有问题再说'];
  } else if(/报错|故障|异常|失败|打不开|不生效|不稳定|有问题|崩溃|闪退|不行了|用不了|卡住|不成功/.test(text)) {
    drafts=['具体'+what+'情况',ask('现在还能复现'),'发个截图，我'+check];
  } else if(/吃饭|聚餐|聚一聚|约饭|喝酒|打球|有空|方便不|方便[吗么]|开会|碰一下|聊一下|对一下|一起去/.test(text)) {
    drafts=[when+'几点'+soft,'大概多久，我'+check+'时间','时间地点发我下，我确认下'];
  } else if(/上线|发布|提测|发版/.test(text) && /能|可以|什么时候|多久|赶得上/.test(text)) {
    const action=text.match(/上线|发布|提测|发版/)[0];
    drafts=['我先'+check+'进度',ask(when?'你是想'+when+'就'+action:'这个着急'),action+'时间我确认下再回你'];
  } else if(/进度|怎么样了|好了[么吗没？?]|好没|完了|搞定|解决了|什么时候|多久|来得及|能不能|能[发给做交上提赶]|可以[发给交上提]/.test(text)) {
    drafts=['我先'+check,ask(when?'你是'+when+'就要用':'这个着急'),(item||'这个')+'我确认下再回你'];
  } else if(/发我|发下|发一下|给我|帮忙|麻烦|帮我|帮看/.test(text)) {
    drafts=['我'+check,item?'你要的是哪个'+item:ask('有具体要求'),'你把要求发我下，我先'+check];
  } else if(/方案|建议|觉得|可行|怎么做|怎么弄|要不|改成|试试|优化/.test(text)) {
    drafts=['我先'+check,ask('这个有试过'),'先试下，'+check+'效果'];
  } else if(/哈哈|笑死|搞笑/.test(text)) {
    labels=['接话','好奇','调侃'];
    drafts=[laugh,'后来呢','还得是你'];
  } else if(/多少钱|预算|费用|成本|价格/.test(text)) {
    drafts=['我先算下',ask('有大概的预算'),'具体要求发我下，我核算下'];
  } else if(/在[吗么]|你好|在不在/.test(text)) {
    drafts=['在，咋了','有'+what+'事'+soft,'你说'];
  } else if(/难受|累了|好累|烦死|压力|不舒服|心情|伤心/.test(text)) {
    labels=['关心','追问','听对方说'];
    drafts=['咋了'+soft,ask('现在好点了'),'想说的话跟我说说'];
  } else {
    drafts=[item?'我先'+check+'这个'+item:'嗯，你说说',item?'哪个'+item+soft:'具体'+what+'情况','你再说详细点，我'+check];
  }
  return drafts.map((draft,i)=>{
    let value=draft;
    if(!intent.trim() && !brief && !/^(嗯|哈哈|笑死)/.test(value)) value='嗯，'+value;
    if(bare) value=value.replace(/[。？！!?]+$/,'');
    else if(!/[。？！!?]$/.test(value)) value+=value.endsWith(q)||/^(哪个|具体|几点|多久|后来呢|咋了)/.test(draft)?'？':'。';
    return {label:labels[i],value};
  });
}

function replyProfile() {
  const profile=sceneProfile($('replyScene').value);
  const style=learnedStyle(profile);
  $('replyScope').textContent=profile.n?'参考本人 '+profile.n+' 条样本 · '+(style.brief?'偏短句':'自然表达')+' · 生成时用「'+style.question+'」提问':'暂无有效样本，使用通用口语';
  if($('learning').checked)$('replyScope').textContent+=' · 当前会话 '+(style.observed||0)+' 条 · 已采纳 '+(style.accepted||0)+' 条';
  return style;
}
function openReply() {
  if(!$('reply').open) $('reply').showModal();
  replyProfile();
  load();
}
function clearDrafts() {
  replyVersion++;
  $('drafts').replaceChildren();
  $('replyStatus').textContent='';
}
function generateReplies() {
  const message=$('incoming').value.trim();
  clearDrafts();
  if(!message) {
    $('replyStatus').textContent='请先输入对方的消息';
    $('incoming').focus();
    return;
  }
  const drafts=suggestReplies(message,$('intent').value,replyProfile());
  showDrafts(drafts);
}
function showDrafts(drafts) {
  drafts.forEach(({label,value},i)=>{
    const line=el('div','actions'), title=el('label','',label);
    const area=el('textarea'), copy=el('button','copy','复制');
    area.id=title.htmlFor='candidate'+i;
    area.value=value;
    area.rows=Math.min(6,Math.max(2,value.split('\n').length));
    copy.setAttribute('aria-label','复制'+label);
    copy.onclick=async()=>{
      try {
        await navigator.clipboard.writeText(area.value);
        $('replyStatus').textContent='已复制「'+label+'」';
      } catch {
        area.focus(); area.select();
        $('replyStatus').textContent='已选中草稿，请手动复制';
      }
    };
    line.append(title);
    if($('learning').checked){
      const learn=actionButton('采纳并学习',()=>learnDraft(area.value,learn));
      line.append(learn);
    }
    line.append(copy);
    $('drafts').append(line,area);
  });
  $('drafts').scrollIntoView({block:'nearest'});
}
$('compose').onclick=openReply;
$('closeReply').onclick=()=>$('reply').close();
$('generate').onclick=generateReplies;
$('incoming').oninput=$('intent').oninput=clearDrafts;
$('resetReply').onclick=()=>{
  dropContext();
  $('incoming').value=$('intent').value='';
  clearDrafts();
  $('incoming').focus();
};
$('reply').onclose=()=>{
  $('resetReply').click();
  if(location.hash==='#reply') history.replaceState(null,'',location.pathname+location.search);
};
function syncReplyHash() {
  if(location.hash==='#reply') openReply();
  else if($('reply').open) $('reply').close();
}
window.addEventListener('hashchange',syncReplyHash);
syncReplyHash();
initDesk();
