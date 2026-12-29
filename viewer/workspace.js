'use strict';
// Local project rules, manual task decisions and aggregate style feedback.
function saved(key,fallback){
  try {return JSON.parse(profileStore.getItem(key))??fallback;} catch{return fallback;}
}
function persist(key,value){
  try { profileStore.setItem(key,JSON.stringify(value)); return true; }
  catch { $('explain').textContent='浏览器存储不可用，修改未保存'; return false; }
}
function actionButton(title,fn){
  const btn=el('button','',title);btn.onclick=fn;return btn;
}
function chooseView(name){
  document.querySelector('[data-view="'+name+'"]').click();
}
function rebuildProjects(){
  const select=$('projectName'), previous=select.value||saved('wechat.currentProject','');
  const names=projectNames(records);
  select.replaceChildren(new Option('所有项目线索',''));
  for(const name of names) if(name) select.add(new Option(name,name));
  if(names.has(previous)) select.value=previous;
  for(const id of ['askProject','briefProject']){
    const menu=$(id), term=menu.value;
    menu.replaceChildren(new Option('全部项目',''));
    for(const name of names) if(name) menu.add(new Option(name,name));
    if(term&&!names.has(term))menu.add(new Option(term,term));
    menu.value=term;
  }
}
function projectRows(){
  const term=$('projectName').value, filter=$('projectType').value;
  const rows=records.filter(r=>term?(r.chat.name+' '+r.text).toLowerCase().includes(term.toLowerCase()):
    r.tags.length||r.task||workWords.test(r.text));
  const metrics=el('div','facts');
  for(const [name,n] of [['关联会话',new Set(rows.map(r=>r.chat.id)).size],
    ['决策候选',rows.filter(r=>r.tags.includes('决策与背景')).length],
    ['需求变更',rows.filter(r=>r.tags.includes('变更记录')).length],
    ['待跟进',rows.filter(r=>r.task&&stateOf(r)==='待跟进').length]]){
    const stat=el('div');stat.append(el('small','',name),el('b','',String(n)));metrics.append(stat);
  }
  $('records').append(metrics);
  $('askCurrent').disabled=!term;
  projectSummary(term,rows);
  $('removeProject').disabled=!saved('wechat.projects',[]).includes(term);
  return rows.filter(r=>filter==='全部记录'||(filter==='待跟进'?r.task&&stateOf(r)==='待跟进':r.tags.includes(filter)))
    .sort((a,b)=>(a.time||Infinity)-(b.time||Infinity)||(a.chat===b.chat?a.i-b.i:0));
}
function taskInfo(r){
  const data=saved(taskKey(r)+'.details',{});
  const owner=r.pledged?'我':r.text.match(/@([^\s，。！？,]{1,18})/)?.[1]||
    r.text.match(/([\p{L}]{2,8})负责/u)?.[1]||'';
  const match=r.text.match(/(今天|明天|后天|下周[一二三四五六日天]|\d{1,2}月\d{1,2}[日号])(?:\s*(上午|下午|晚上)?\s*(\d{1,2})(?:点|[:：])(\d{1,2})?)?/);
  let due='';
  if(match&&r.m.message_at){
    const d=new Date(r.m.message_at*1000), date=match[1];
    let valid=true;
    if(date.includes('月')){
      const [month,day]=date.match(/\d+/g).map(Number);
      d.setMonth(month-1,day);
      valid=d.getMonth()===month-1&&d.getDate()===day;
    } else if(date.startsWith('下周')){
      d.setDate(d.getDate()+7-(d.getDay()+6)%7+'一二三四五六日'.indexOf(date.at(-1).replace('天','日')));
    } else d.setDate(d.getDate()+['今天','明天','后天'].indexOf(date));
    let hour=Number(match[3]??18), minute=Number(match[4]??0);
    if(['下午','晚上'].includes(match[2])&&hour<12) hour+=12;
    if(valid&&hour<24&&minute<60){
      d.setHours(hour,minute,0,0);
      due=dayKey(d.getTime()/1000)+'T'+clock(d.getTime()/1000);
    }
  }
  return {owner:data.owner??owner,due:data.due??due,confirmed:data.owner!==undefined,history:data.history||[]};
}
function auditTask(r,event,values={}){
  const key=taskKey(r)+'.details', old=saved(key,{});
  return persist(key,{...old,...values,history:[...(old.history||[]),{at:Date.now(),event}].slice(-20)});
}
function addTaskPanel(box,r){
  const data=taskInfo(r), details=el('details','taskDetails');
  details.append(el('summary','',(data.confirmed?'已确认':'候选')+' · '+(data.owner||'负责人待定')+' · '+
    (data.due?data.due.replace('T',' '):'截止时间待定')+' · 查看跟进记录'));
  const controls=el('div','tools');
  const owner=el('input'),due=el('input');
  owner.placeholder='负责人';owner.setAttribute('aria-label','负责人');owner.value=data.owner;owner.maxLength=40;
  due.type='datetime-local';due.setAttribute('aria-label','截止时间');due.value=data.due;
  controls.append(owner,due,actionButton('保存并按截止时间提醒',()=>{
    if(!auditTask(r,'修改负责人和截止时间',{owner:owner.value.trim(),due:due.value}))return;
    const key=taskKey(r);
    if(due.value&&stateOf(r)==='待跟进') profileStore.setItem(key+'.due',String(new Date(due.value).getTime()));
    else profileStore.removeItem(key+'.due');
    profileStore.removeItem(key+'.notified');
    updateBadge();drawDesk();
  }));
  details.append(controls,el('small','','日期未写时分时建议 18:00。请核对后保存，信息仅保存在此浏览器。'));
  for(const item of data.history.slice().reverse()) details.append(el('p','',stamp(item.at/1000,true)+' · '+item.event));
  box.append(details);
}
function inferClosures(){
  const actions=/已(?:经)?(?:处理|修复|解决|完成|更新|上线|提交|恢复)|搞定了|修好了|解决了/;
  for(const r of records){
    if(!r.task||r.m.followup!=null)continue;
    const terms=r.text.toLowerCase().replace(/我来|明天|今天|负责|麻烦|跟进|确认|处理|问题|修复|一下|需要|提交|更新|解决|完成/g,' ').match(/[a-z0-9]{3,}|[\p{Script=Han}]{2,}/gu)||[];
    if(!terms.length)continue;
    const messages=r.chat.messages;
    for(let i=r.i+1;i<Math.min(messages.length,r.i+61);i++){
      const m=messages[i];
      if(m.segment!==r.m.segment)break;
      if((r.pledged&&m.sender!=='me'&&!r.chat.category)||!actions.test(m.body)||/[?？]|还没|没有|尚未|未完成|能否|是否|[吗么]$/.test(m.body))continue;
      if(terms.some(t=>m.body.toLowerCase().includes(t))) {r.followup=i;break;}
    }
    if(r.followup==null)r.followup=closureCandidate(r,terms);
  }
}
function learningKey(){
  return 'wechat.preferences.'+personKey(JSON.stringify([contextChat||'general',$('replyScene').value]));
}
function learnedStyle(profile){
  const base=replyStyle(profile);
  if(!$('learning').checked)return base;
  const learned=saved(learningKey(),[]);
  const actual=contextChat?languageProfile(chats.filter(c=>c.id===contextChat)):
    {n:0,short:0,plain:0,habits:{}};
  const habits={...actual.habits};
  let short=actual.short,plain=actual.plain;
  for(const sample of learned){
    short+=sample.short;plain+=sample.plain;
    for(const [k,n] of Object.entries(sample.habits)) habits[k]=(habits[k]||0)+n;
  }
  const n=actual.n+learned.length;
  if(!n)return base;
  const combined=replyStyle({n,short,plain,habits});
  for(const [key,a,b] of [['question','么','吗'],['check','看下','看一下'],['what','啥','什么'],['ok','可以','好'],['laugh','笑死','哈哈'],['soft','呀','啊']]){
    if((habits[a]||0)===(habits[b]||0)) combined[key]=base[key];
  }
  return {...combined,accepted:learned.length,observed:actual.n};
}
function learnDraft(value,button){
  const {n,short,plain,habits}=languageProfile([{messages:[{sender:'me',body:value}]}]);
  if(!n){$('replyStatus').textContent='请选择 120 字以内的普通文字';return;}
  const key=learningKey();
  if(!persist(key,[...saved(key,[]),{short,plain,habits}].slice(-50)))return;
  button.disabled=true;button.textContent='已学习';replyProfile();
  $('replyStatus').textContent='已保存措辞和标点统计，未保存草稿原文';
}
function initWorkspace(){
  $('learning').checked=saved('wechat.learn',false);
  $('learning').onchange=()=>{if(!$('learning').checked)comparisons.clear();persist('wechat.learn',$('learning').checked);clearDrafts();replyProfile();};
  $('forget').onclick=()=>{comparisons.clear();profileStore.removeItem('wechat.replyScores');profileStore.removeItem(learningKey());clearDrafts();replyProfile();$('replyStatus').textContent='已清除当前范围的采纳统计';};
  $('askCurrent').onclick=()=>{
    $('askProject').value=$('projectName').value;
    $('kind').selectedIndex=0;
    $('question').value='';
    chooseView('knowledge');$('question').focus();
  };
  $('addProject').onclick=()=>{
    const term=$('projectTerm').value.trim();
    if(!term)return;
    const names=new Set(saved('wechat.projects',[]));names.add(term);
    if(!persist('wechat.projects',[...names]))return;
    $('projectTerm').value='';persist('wechat.currentProject',term);rebuildProjects();$('projectName').value=term;limit=30;drawDesk();
  };
  $('removeProject').onclick=()=>{
    persist('wechat.projects',saved('wechat.projects',[]).filter(t=>t!==$('projectName').value));
    persist('wechat.currentProject','');$('projectName').value='';rebuildProjects();drawDesk();
  };
  for(const id of ['projectName','projectType']) $(id).onchange=()=>{persist('wechat.currentProject',$('projectName').value);limit=30;drawDesk();};
}

let graphPage=0, graphChat='';
function drawNetwork(){
  $('more').hidden=true;
  selectedRows=[];
  const query=$('graphQuery').value.trim().toLowerCase();
  const days=Number($('graphPeriod').value);
  const cutoff=days?Date.now()/1000-days*86400:0;
  const groups=new Map(), ids=new Map(), links=associations();
  for(const id of people.keys())ids.set(personKey(id),id);
  const seen=new Set();
  for(const [id,person] of people){
    if(seen.has(id))continue;
    const related=[...new Set([id,...(links[personKey(id)]||[]).map(k=>ids.get(k)).filter(Boolean)])];
    const channels=new Map();
    const names=[];
    for(const key of related){
      seen.add(key);
      const p=people.get(key);
      names.push(p.name);
      for(const r of p.rows){
        if(days&&(!r.time||r.time<cutoff))continue;
        const chat=r.chat.id;
        if(!channels.has(chat))channels.set(chat,{id:chat,name:r.chat.name,count:0,group:!!r.chat.category});
        channels.get(chat).count++;
      }
    }
    if(!channels.size||!names.join(' ').toLowerCase().includes(query))continue;
    const count=[...channels.values()].reduce((n,c)=>n+c.count,0);
    groups.set(id,{id,name:person.name,channels,count,names});
  }

  const rows=[...groups.values()].filter(p=>!graphChat||p.channels.has(graphChat));
  if(graphChat)for(const p of rows){
    const channel=p.channels.get(graphChat);
    p.channels=new Map([[graphChat,channel]]);p.count=channel.count;
  }
  rows.sort((a,b)=>b.count-a.count||a.name.localeCompare(b.name,'zh'));
  const total=Math.max(1,Math.ceil(rows.length/8));
  graphPage=Math.min(total-1,Math.max(0,graphPage));
  const current=rows.slice(graphPage*8,graphPage*8+8);
  const chatsHere=[...new Map(current.flatMap(p=>[...p.channels])).values()];
  const chatIndices=new Map(chatsHere.map((c,i)=>[c.id,i]));
  $('explain').textContent=rows.length+' 份联系人档案 · 左侧点击查看原文，右侧点击筛选会话。群聊只计识别到的成员发言，单聊计双方消息。连线只表示记录归属。';
  const host=$('records'), nav=el('div','tools graphBar');
  if(graphChat) nav.append(actionButton('清除会话筛选',()=>{graphChat='';graphPage=0;drawDesk();}));
  const prev=actionButton('上一页',()=>{graphPage--;drawDesk();});
  const next=actionButton('下一页',()=>{graphPage++;drawDesk();});
  prev.disabled=!graphPage;next.disabled=graphPage>=total-1;
  nav.append(el('b','','联系人'),el('small','', (graphPage+1)+' / '+total),prev,next,el('b','','会话'));
  host.append(nav);
  if(!current.length){host.append(el('p','no-data','暂无匹配的联系人记录'));return;}
  const stage=el('div','network'),height=Math.max(3,current.length,chatsHere.length)*68;
  stage.style.height=height+'px';
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox','0 0 1000 '+height);
  svg.setAttribute('preserveAspectRatio','none');
  svg.setAttribute('aria-hidden','true');
  stage.append(svg);
  const cy=(i,size)=>(i+.5)*height/size;
  function node(pos,side,name,detail,click){
    const button=actionButton('',click);
    button.className='graphNode '+side;
    button.style.top=pos+'px';
    button.title=name+' · '+detail;
    button.append(el('b','',name),el('small','',detail));
    stage.append(button);
    return button;
  }
  current.forEach((p,i)=>{
    const y=cy(i,current.length), paths=[];
    const b=node(y,'personNode',p.name, p.count+' 条'+(p.names.length>1?' · 已关联 '+p.names.length+' 份档案':''),
      ()=>{$('contact').value=p.id;chooseView('contacts');});
    b.title=p.names.join(' / ');
    for(const c of p.channels.values()){
      const dest=cy(chatIndices.get(c.id),chatsHere.length);
      const line=document.createElementNS(svg.namespaceURI,'path');
      line.setAttribute('d','M 355 '+y+' C 495 '+y+', 505 '+dest+', 645 '+dest);
      line.setAttribute('stroke-width',Math.min(8,1+Math.log2(c.count)));
      svg.append(line);paths.push(line);
    }
    b.onmouseenter=b.onfocus=()=>paths.forEach(l=>l.classList.add('activeEdge'));
    b.onmouseleave=b.onblur=()=>paths.forEach(l=>l.classList.remove('activeEdge'));
  });
  chatsHere.forEach((c,i)=>node(cy(i,chatsHere.length),'chatNode',c.name,c.group?'群聊':'单聊或公众号',
    ()=>{graphChat=c.id;graphPage=0;drawDesk();}));
  host.append(stage);
}

// Project memory stores references only. Re-check membership after any archive edit.
function inProject(r,term){
  return !term || (r.chat.name+' '+r.text).toLowerCase().includes(term.toLowerCase());
}
function memoryKey(term){return 'wechat.memory.'+personKey(term.toLowerCase());}
function memoryId(r){return personKey(JSON.stringify([r.uid,r.m.nickname,r.m.captured_at,r.m.message_at]));}
function memoryButton(r,term){
  const key=memoryKey(term), id=memoryId(r);
  const button=actionButton('',()=>{
    const ids=new Set(saved(key,[]));
    if(ids.has(id))ids.delete(id);else ids.add(id);
    if(persist(key,[...ids]))drawDesk();
  });
  button.textContent=saved(key,[]).includes(id)?'移出项目记忆':'记入项目';
  return button;
}
function projectSummary(term,rows){
  if(!term)return;
  const pins=new Set(saved(memoryKey(term),[]));
  const box=el('div','memoryBox');
  box.append(el('b','','项目记忆 · '+term));
  for(const [title,group] of [
    ['已标记',rows.filter(r=>pins.has(memoryId(r)))],
    ['决策与变更',rows.filter(r=>r.tags.some(t=>['决策与背景','变更记录'].includes(t)))],
    ['未闭环',rows.filter(r=>r.task&&stateOf(r)==='待跟进')]
  ]){
    const line=el('div','memoryLine');
    line.append(el('b','',title+' · '+group.length));
    for(const r of group.sort((a,b)=>b.time-a.time).slice(0,title==='已标记'?20:3)){
      const ref=el('details');
      ref.append(el('summary','',stampRow(r)+' · '+r.text.slice(0,60)),el('p','',source(r)+'\n'+r.text));
      if(title==='已标记')ref.append(memoryButton(r,term));
      line.append(ref);
    }
    box.append(line);
  }
  $('records').append(box);
}
function relevantEvidence(q,rows){
  const term=$('askProject').value;
  const pins=new Set(term?saved(memoryKey(term),[]):[]);
  const set=new Set();
  const hits=ranked(q,rows);
  return (hits.length?hits:rows.slice()).sort((a,b)=>Number(pins.has(memoryId(b)))-Number(pins.has(memoryId(a)))).filter(r=>{
    const key=JSON.stringify([r.chat.id,r.speaker,r.text,r.m.message_at]);
    if(set.has(key))return false;
    set.add(key);return true;
  }).slice(0,16);
}
function evidenceLinks(sample,text){
  const box=$('evidence');
  const cited=new Set([...text.matchAll(/\[(\d+)\]/g)].map(m=>Number(m[1])));
  box.replaceChildren(el('b','',cited.size?'引用原文':'检索依据 · 模型未标注编号'));
  const ids=sample.map(r=>selectedRows.indexOf(r)+1);
  if([...cited].some(i=>!ids.includes(i)))box.append(el('small','','存在无效引用，请核对'));
  for(const i of ids){
    if(cited.size&&!cited.has(i))continue;
    const r=selectedRows[i-1];
    box.append(actionButton('['+i+'] '+r.chat.name,()=>{
      limit=Math.max(i,limit);
      $('records').querySelector('.rows')?.remove(); renderRows();
      const card=$('records').querySelector('.rows').children[i-1];
      card.querySelector('details').open=true;
      card.scrollIntoView({block:'center'});
    }));
  }
  box.hidden=false;
}

// An inferred deadline is a suggestion, never a scheduled notification.
function triage(r){
  const at=reminder(r);

  if(at && at<=Date.now())return ['已设提醒到期',0];
  if(at && dayKey(at/1000)===dayKey(Date.now()/1000))return ['今日提醒',1];
  if((r.m.followup??r.followup)!=null)return ['待核实结果',2];
  if(/阻塞|紧急|尽快|抓紧|故障|马上|P0/i.test(r.text))return ['紧急候选',1];
  if(overdue(r))return ['超过一天',3];
  return [r.pledged?'我的承诺':'常规跟进',r.pledged?4:5];
}
function closureCandidate(r,terms){
  // Across disconnected fragments, require a real timestamp, an explicit
  // completion, the same actor for promises and a single distinct hit.
  if(!r.m.message_at||r.m.time_source==='inferred')return;
  const strong=terms.filter(t=>t.length>=4);
  if(!strong.length)return;
  let found;
  for(const [i,m] of r.chat.messages.entries()){
    if(m.segment===r.m.segment || !m.message_at || m.time_source==='inferred' ||
       m.message_at<=r.m.message_at || m.message_at-r.m.message_at>14*86400 ||
       (r.pledged&&m.sender!=='me'))continue;
    if(!/已(?:经)?(?:处理|修复|解决|完成|更新|上线|提交|恢复)/.test(m.body)||
       /[?？]|还没|没有|尚未|未完成|能否|是否|[吗么]$/.test(m.body))continue;
    if(!strong.some(t=>m.body.toLowerCase().includes(t)))continue;
    if(found!==undefined)return;
    found=i;
  }
  return found;
}
