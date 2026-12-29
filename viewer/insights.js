'use strict';
// Shared by the viewer and the offline worker. No browser APIs or model output in the Skill.
let archiveSource=[], records=[], people=new Map();
function languageProfile(archive) {
  const texts=[];
  let sent=0, conversations=0, unavailable=0;
  for(const chat of archive) {
    if(chat.unavailable) unavailable++;
    const seen=new Set();
    for(const m of chat.messages) {
      if(m.sender!=='me') continue;
      sent++;
      const t=m.body.trim().replace(/\s+/gu,' ');
      if(!/\p{L}/u.test(t) || Array.from(t).length>120 ||
        /https?:|www\.|[\w./:+%-]{15,}|=>|^[{#]|(?:\d[ -]?){7}/i.test(t)) continue;
      seen.add(t);
    }
    if(seen.size) conversations++;
    texts.push(...seen);
  }
  const n=texts.length;
  const lengths=texts.map(t=>Array.from(t).length).sort((a,b)=>a-b);
  const median=n?(lengths[Math.floor((n-1)/2)]+lengths[Math.floor(n/2)])/2:0;
  const bare=texts.map(t=>t.replace(/[\p{P}\s]+$/gu,''));
  const endings=new Map(), counts=new Map();
  for(const t of bare) {
    const last=t.at(-1);
    if(last && '么吗呀啊吧呢哈呗哦嘛啦哇哟诶噢'.includes(last)) endings.set(last,(endings.get(last)||0)+1);
    const found=new Set();
    for(const word of t.match(/\p{Script=Han}+/gu)||[]) {
      const chars=Array.from(word);
      for(let size=2;size<=Math.min(5,chars.length);size++)
        for(let i=0;i<=chars.length-size;i++) found.add(chars.slice(i,i+size).join(''));
    }
    for(const token of found) counts.set(token,(counts.get(token)||0)+1);
  }
  const rank=(map,min=1)=>[...map].filter(([,n])=>n>=min).sort(([a,x],[b,y])=>y-x||b.length-a.length||a.localeCompare(b,'zh'));
  const phrases=[];
  for(const pair of rank(counts,2)) {
    if(phrases.length===6) break;
    if(!phrases.some(([t])=>t.includes(pair[0])||pair[0].includes(t))) phrases.push(pair);
  }
  const examples=new Set();
  for(const [token] of [...rank(endings).slice(0,2),...phrases]) {
    const sample=texts.find((t,i)=>t.length>=4 && t.length<=32 && !/[@\d]/.test(t) &&
      !examples.has(t) && (token.length===1?bare[i].endsWith(token):t.includes(token)));
    if(sample) examples.add(sample);
    if(examples.size===4) break;
  }
  const habits={};
  for(const word of ['么','吗','看下','看一下','啥','什么','可以','好','笑死','哈哈','呀','啊'])
    habits[word]=bare.filter(t=>word.length===1?t.endsWith(word):t.includes(word)).length;
  return {habits,sent,conversations,unavailable,n,median,phrases,endings:rank(endings).slice(0,6),examples,
    short:lengths.filter(x=>x<=10).length,plain:bare.filter((t,i)=>texts[i]===t).length};
}

// Only count phrases from a fixed vocabulary. Never insert archived messages into drafts.
function replyStyle(profile) {
  const {n,short,plain,habits}=profile;
  const brief=n>0 && short/n>=0.6;
  const prefer=(a,b)=>habits[a]>habits[b] || (brief && habits[a]===habits[b] && a.length<b.length)?a:b;
  return {
    question:prefer('么','吗'), check:prefer('看下','看一下'),
    what:prefer('啥','什么'), ok:prefer('可以','好'),
    laugh:prefer('笑死','哈哈'), soft:prefer('呀','啊'),
    brief, bare:n>0 && plain/n>=0.6
  };
}

const scenes=['全部场景','工作沟通','朋友聊天','团队管理','未分类'];
const kinds={
  '产品需求':/需求|产品|功能|用户故事|原型|交互|验收/,
  '技术方案':/方案|架构|实现|接口|分支|数据库|代码|部署|脚本|服务端|客户端|配置|日志|SDK|API/i,
  '业务规则':/规则|必须|只能|才可以|才能|不允许|不支持|不应该|禁止|权限|限制|审批|门槛/,
  '决策与背景':/决定|确定用|定了|就按|按这个|先不|暂缓|因为|原因是|考虑到|所以|评审通过|达成一致/,
  '问题与解决':/问题|排查|异常|报错|失败|修复|解决|故障|闪退|回滚|不生效|崩溃|恢复|修好|用不了/,
  '变更记录':/变更|调整|改为|改成|换成|改了|修改|之前是|原来是|取消|新增|删除|下线|延期/
};
const manage=/安排|分配|负责|排期|值班|请假|跟进|同步一下|对齐|优先级|进度|汇报|截止|带新人|分工|复盘|周报/;
const workWords=/发版|测试|上线|支付|项目|客户|订单|开发|研发|提测|发布|联调|迭代|会议|工单|版本|服务器|流水线|商户|发票|报价|代码|工作|QA|token/i;
const friends=/哈哈|笑死|吃饭|聚餐|红包|团建|旅游|打球|喝酒|周末|游戏|好玩|开心|放假|生日|家里|出去玩|一起玩|赚钱/;
const promise=/我(们)?(这边|会|来|再|先|去|等下|稍后|晚点|明天|今天|马上|回头|一会儿?|下午|晚上|负责|帮你|下周|确认下){0,4}(发给|发你|给你|处理|跟进|确认|看下|看一下|试下|解决|排查|安排|改下|同步|反馈|提交|整理|联系|测试|回复|发布|更新|提供|补充|上线)/;
const request=/待办|待处理|记得|别忘|麻烦|请你|帮忙|帮我|需要.{0,15}(处理|确认|测试|更新|跟进|排查|解决|补充|修改|安排|增加|提供)|尽快|抓紧|跟进下|确认下|看一下|看下|发我|排查下|更新下|待确认|待跟进/;
const settled=/已经|已完成|已处理|不用了|取消了|搞定了|解决了|发了|确认了|看过了|处理了|不需要|无需/;
const agreements=/约好|说好|定在|到时候|届时|明天|下周|周[一二三四五六日]|[0-9]+点|截止|之前发|就按/;
function sceneOf(t,tags) {
  if(manage.test(t)) return scenes[3];
  if(tags.length || workWords.test(t)) return scenes[1];
  return friends.test(t)?scenes[2]:scenes[4];
}
function neighbours(r,after=0,before=3) {
  return r.chat.messages.slice(Math.max(0,r.i-before),r.i+1+after).filter(m=>m.segment===r.m.segment);
}
function indexArchive(archive) {
  records=[]; people=new Map(); archiveSource=archive;
  for(const chat of archive) {
    const rows=[], repeats=new Map();
    const group=Boolean(chat.category);
    for(const [i,m] of chat.messages.entries()) {
      const text=m.body.trim();
      if(!text || /^https?:\/\/\S+$/i.test(text)) continue;
      const me=m.sender==='me', tags=Object.keys(kinds).filter(k=>kinds[k].test(text));
      if(m.topic && kinds[m.topic] && !tags.includes(m.topic)) tags.push(m.topic);
      const scene=sceneOf(text,tags);
      const time=m.message_at||m.captured_at||0;
      const key=JSON.stringify([chat.id,m.segment,m.sender,text]);
      const ordinal=(repeats.get(key)||0)+1;
      repeats.set(key,ordinal);
      const pledged=me && promise.test(text) && !/[?？吗么]\s*$/.test(text);
      const task=m.followup!=null || Boolean((pledged||request.test(text)||m.action) && !settled.test(text) && text.length<=350);
      const r={chat,m,i,text,time,scene,me,tags,pledged,task,uid:key+ordinal,
        speaker:me?'我':group?m.label||'未知群成员':chat.name};
      rows.push(r);
      if(!group || (!me && m.nickname)) {
        const id=JSON.stringify([chat.id,group?m.person:'']);
        if(!people.has(id)) people.set(id,{name:group?r.speaker+' · '+chat.name:chat.name,rows:[],group});
        people.get(id).rows.push(r);
      }
    }
    for(const r of rows) {
      if(r.scene===scenes[4]) {
        for(const m of neighbours(r,0,2).slice(0,-1).reverse()) {
          const nearby=sceneOf(m.body,Object.keys(kinds).filter(k=>kinds[k].test(m.body)));
          if(nearby!==scenes[4]) {r.scene=nearby; break;}
        }
      }
      records.push(r);
    }
  }
  records.sort((a,b)=>b.time-a.time||b.chat.updated-a.chat.updated||b.i-a.i);
}
function sceneProfile(scene) {
  if(!scene||scene===scenes[0]) return languageProfile(archiveSource);
  const grouped=new Map();
  for(const r of records) if(r.scene===scene) {
    if(!grouped.has(r.chat)) grouped.set(r.chat,{messages:[]});
    grouped.get(r.chat).messages.push(r.m);
  }
  return languageProfile([...grouped.values()]);
}
function styleLine(scene) {
  const p=sceneProfile(scene);
  if(!p.n) return scene+'暂无样本，参考整体习惯';
  const s=replyStyle(p);
  return scene+'（'+p.n+' 条）句长中位数 '+p.median+' 字，'+(s.brief?'多用短句，':'')+
    (s.bare?'少用句末标点，':'')+'可用「'+s.check+'」「'+s.ok+'」，疑问句可用「'+s.question+'」'+(p.n<20?'，样本少，仅供参考':'');
}
function skillText() {
  return ['---','name: wechat-personal-voice','description: 用户要求按本人微信风格起草或改写消息时，结合对话场景使用。','---',
    '# 微信表达习惯','只给可编辑草稿。优先保留用户明确的事实、时间、意图和否定，不添加承诺，不发送。根据上下文选择场景，样本不足时沿用整体风格。不要机械插入语气词。',
    ...scenes.slice(0,4).map(s=>'- '+styleLine(s)),
    '工作沟通先说结论或下一步。团队管理明确已知的分工和时间。朋友聊天可轻松自然，严肃场景避免调侃。',''].join('\n');
}

if(typeof module!=='undefined' && require.main===module) {
  const data=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
  indexArchive(data);
  const work=records.filter(r=>r.time && (r.scene===scenes[1]||r.scene===scenes[3]||r.task&&r.scene!==scenes[2]));
  const entries=work.map(r=>[r.time,r.chat.id,r.me?'我':'对方',r.text.slice(0,240)]);
  process.stdout.write(JSON.stringify({skill:skillText(),entries}));
}

if(typeof module!=='undefined') module.exports.indexed = data => { indexArchive(data);return records; };
