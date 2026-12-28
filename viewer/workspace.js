'use strict';
// Local project rules, manual task decisions and aggregate style feedback.
function saved(key,fallback){
  try {return JSON.parse(localStorage.getItem(key))??fallback;} catch{return fallback;}
}
function persist(key,value){
  try { localStorage.setItem(key,JSON.stringify(value)); return true; }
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
  const names=new Set(saved('wechat.projects',[]));
  for(const r of records){
    for(const t of [r.chat.name,r.text]){
      const match=t.match(/^(?:群聊·)?【([^】]{2,20})】|^([\p{L}\d_-]{2,12}项目)(?:组|[\s，。:：]|$)/u);
      if(match) names.add((match[1]||match[2]).trim());
    }
  }
  select.replaceChildren(new Option('所有项目线索',''));
  for(const name of names) if(name) select.add(new Option(name,name));
  if(names.has(previous)) select.value=previous;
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
    if(due.value&&stateOf(r)==='待跟进') localStorage.setItem(key+'.due',String(new Date(due.value).getTime()));
    else localStorage.removeItem(key+'.due');
    localStorage.removeItem(key+'.notified');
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
      if(!actions.test(m.body)||/[?？]|还没|没有|尚未|未完成|能否|是否|[吗么]$/.test(m.body))continue;
      if(terms.some(t=>m.body.toLowerCase().includes(t))) {r.followup=i;break;}
    }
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
  $('learning').onchange=()=>{persist('wechat.learn',$('learning').checked);clearDrafts();replyProfile();};
  $('forget').onclick=()=>{localStorage.removeItem(learningKey());clearDrafts();replyProfile();$('replyStatus').textContent='已清除当前范围的采纳统计';};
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
