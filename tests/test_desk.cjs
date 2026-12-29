// Run with playwright-core and Chrome. The private archive is always intercepted.
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const now=Math.floor(Date.now()/1000);
const msg=(body,sender='other',message_at=now,segment=2)=>({sender,body,segment,message_at,time_source:'wechat'});
const archive=[{id:'aaaaaaaaaaaaaaaa',title:'研发组',category:'普通微信群',updated:now,extra:[],messages:[
  msg('独立片段，不应带入','other',now,1),
  msg('我明天跟进支付问题','me',now-90000),
  msg('今天上线么','me'),
  {...msg('支付失败怎么处理？'),nickname:'老张',variant:1},
  {...msg('支付失败已修复，按方案调整接口'),nickname:'老张',variant:2},
]}, {id:'bbbbbbbbbbbbbbbb',title:'小林',updated:now-2,extra:[],messages:[
  msg('周末一起吃饭哈哈','me'),msg('排期你负责','me'),msg('需求文档需要更新','other',null)
]}];
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const p=await browser.newPage();
    p.setDefaultTimeout(5000);
    const errors=[];
    p.on('pageerror',err=>errors.push(err.message));
    await p.route('**/api/history',route=>route.fulfill({json:archive}));
    await p.route('**/api/coverage',route=>route.fulfill({json:{
      state:{window:{status:'background',updated:now},notification:{status:'listening',updated:now}},
      items:[
        {name:'列表会话',body:'待核实的摘要',first_seen:now,unread:'红点',sidebar:1,notification:0,matched:false},
        {name:'通知会话',body:'已匹配的预览',first_seen:now,unread:'',sidebar:1,notification:1,matched:true}
      ]
    }}));
    let last;
    await p.route('**/api/model',route=>{
      last=route.request().postDataJSON();
      return route.fulfill({json:'测试草稿'});
    });
    await p.addInitScript(()=>{
      window.notes=[];
      window.Notification=class {
        static permission='granted';
        static async requestPermission(){return this.permission;}
        constructor(title,options){window.notes.push({title,options});}
      };
    });
    await p.route('**/api/models',route=>route.fulfill({json:[{name:'示例',model:'demo',url:'https://model.example/v1/chat/completions'},{type:'codex',name:'Codex CLI',model:'默认模型',url:'OpenAI 云端'}]}));
    await p.goto((process.env.WX_VIEWER_URL||'http://127.0.0.1:18765')+'/#desk');
    const tab=name=>p.click('[data-view="'+name+'"]');
    await p.waitForSelector('#records article');
    await tab('coverage');
    await p.waitForSelector('#records article');
    assert.match(await p.innerText('.facts'),/50%/);
    assert.match(await p.innerText('#explain'),/后台/);
    await p.selectOption('#coverageFilter',{label:'通知来源'});
    assert.equal(await p.locator('#records article').count(),1);
    assert.match(await p.innerText('#records'),/已匹配的预览/);
    await p.selectOption('#coverageFilter',{label:'待补全'});
    assert.match(await p.innerText('#records'),/待核实的摘要/);
    await tab('knowledge');
    assert.doesNotMatch(await p.innerText('#records'),/待核实的摘要/);
    await p.fill('#question','之前支付失败怎么解决的');
    await p.click('#ask');
    await p.waitForFunction(()=>document.querySelector('#answer').textContent.includes('测试草稿'));
    assert.equal(last.task,'ask');
    assert.match(last.content,/已修复/);
    assert.doesNotMatch(last.content,/独立片段/);
    await tab('projects');
    await p.fill('#projectTerm','支付');
    await p.click('#addProject');
    assert.equal(await p.locator('#records article').count(),3);
    await p.selectOption('#projectType',{label:'变更记录'});
    assert.equal(await p.locator('#records article').count(),1);
    assert.match(await p.innerText('#records'),/调整接口/);
    await p.getByRole('button',{name:'记入项目',exact:true}).click();
    assert.match(await p.innerText('.memoryBox'),/已标记 · 1/);
    await p.click('#askCurrent');
    assert.equal(await p.inputValue('#askProject'),'支付');
    await p.fill('#question','进展');
    await p.click('#ask');
    await p.waitForSelector('#evidence button');
    assert.match(last.content,/项目标记/);
    assert.doesNotMatch(last.content,/周末|排期你负责|今天上线/);
    await p.locator('#evidence button').first().click();
    assert.equal(await p.locator('#records article details[open]').count(),1);
    await tab('tasks');
    await p.selectOption('#state',{label:'疑似已解决'});
    assert.match(await p.innerText('#records'),/我明天跟进支付问题/);
    await p.selectOption('#state',{label:'我的承诺'});
    assert.match(await p.innerText('#records'),/超 24 小时/);
    assert.equal(await p.evaluate(()=>notes.length),0);
    await p.click('#notify');
    assert.equal(await p.evaluate(()=>notes[0].options.body),'1 项待跟进');
    await p.evaluate(()=>updateBadge());
    assert.equal(await p.evaluate(()=>notes.length),1);
    await p.selectOption('select[aria-label="设置提醒时间"]','hour');
    await p.selectOption('#state',{label:'到期提醒'});
    assert.equal(await p.locator('#records article').count(),0);
    await p.selectOption('#state',{label:'已设提醒'});
    assert.match(await p.innerText('#records'),/提醒于/);
    await p.evaluate(()=>{
      const time=Date.now()+3600001;
      Date.now=()=>time;
      updateBadge();updateBadge();
    });
    assert.equal(await p.evaluate(()=>notes.length),2);
    await p.selectOption('#state',{label:'到期提醒'});
    assert.match(await p.innerText('#records'),/已到期/);
    await p.click('#notify');
    await p.click('.taskDetails summary');
    assert.equal(await p.inputValue('.taskDetails input[aria-label=负责人]'),'我');
    assert.match(await p.inputValue('.taskDetails input[type=datetime-local]'),/T18:00/);
    await p.fill('.taskDetails input[aria-label=负责人]','项目负责人');
    await p.getByText('保存并按截止时间提醒').click();
    await p.selectOption('#state',{label:'我的承诺'});
    assert.match(await p.innerText('#records'),/已确认 · 项目负责人/);
    await p.getByRole('button',{name:'完成',exact:true}).click();
    assert.doesNotMatch(await p.innerText('#records'),/我明天/);
    await p.reload();
    await p.waitForSelector('#records article');
    await tab('tasks');
    await p.selectOption('#state',{label:'已完成'});
    assert.match(await p.innerText('#records'),/我明天/);
    await p.click('.taskDetails summary');
    assert.match(await p.innerText('.taskDetails'),/已完成/);
    await tab('projects');
    assert.equal(await p.inputValue('#projectName'),'支付');
    assert.match(await p.innerText('.memoryBox'),/已标记 · 1/);
    await p.click('#askCurrent');
    await p.route('**/api/model',route=>route.fulfill({status:503,body:'Unavailable'}));
    await p.fill('#question','进展');
    await p.click('#ask');
    await p.waitForFunction(()=>document.querySelector('#answer').textContent.includes('本地检索摘录'));
    await p.unroute('**/api/model');
    await p.route('**/api/model',route=>{
      last=route.request().postDataJSON();
      return route.fulfill({json:'测试草稿'});
    });
    await tab('projects');
    await p.click('#removeProject');
    await tab('reports');
    assert.doesNotMatch(await p.innerText('#records'),/需求文档/);
    await p.selectOption('#period',{label:'时间未知'});
    assert.match(await p.innerText('#records'),/需求文档/);
    await tab('contacts');
    assert.equal(await p.locator('#contact option').count(),3);
    await p.click('#linkPerson');
    await p.selectOption('#peer',{index:1});
    await p.click('#connect');
    assert.equal(await p.locator('#linked button').count(),1);
    await tab('network');
    assert.equal(await p.locator('.personNode').count(),2);
    await p.reload();
    await p.waitForSelector('#records article');
    await tab('contacts');
    await p.click('#linkPerson');
    assert.equal(await p.locator('#linked button').count(),1);
    await p.click('#linked button');
    assert.equal(await p.locator('#linked button').count(),0);
    await tab('network');
    assert.equal(await p.locator('.personNode').count(),3);
    assert.equal(await p.locator('.network path').count(),3);
    await p.fill('#graphQuery','研发组');
    assert.equal(await p.locator('.personNode').count(),2);
    await p.locator('.chatNode').first().click();
    await p.getByText('清除会话筛选').click();
    await p.locator('.personNode').first().click();
    assert.equal(await p.getAttribute('[data-view=contacts]','aria-pressed'),'true');
    await p.click('#exitDesk');
    await p.click('#portrait');
    await p.selectOption('#scene',{label:'朋友聊天'});
    assert.match(await p.innerText('#analysis'),/有效样本 1 条/);
    assert.doesNotMatch(await p.evaluate(()=>skillText()),/老张|支付|小林|一起吃饭/);
    await p.click('#closeProfile');
    await p.click('#compose');
    await p.click('#fromChat');
    await p.click('#aiReply');
    await p.waitForSelector('#candidate0');
    assert.equal(last.task,'reply');
    assert.match(last.content,/今天上线么/);
    assert.doesNotMatch(last.content,/独立片段|小林/);
    await p.selectOption('#reply .modelChoice',{label:'示例 · demo'});
    last=null;
    await p.click('#aiReply');
    assert.match(await p.innerText('#outbound'),/今天上线么/);
    await p.click('#modelConfirm button[value=cancel]');
    assert.equal(last,null);
    await p.click('#aiReply');
    await p.click('#modelConfirm button[value=yes]');
    await p.waitForSelector('#candidate0');
    assert.equal(last.confirmed,true);
    assert.equal(last.provider.model,'demo');
    await p.selectOption('#reply .modelChoice',{label:'Codex CLI · 默认模型'});
    assert.equal(await p.inputValue('#desk .modelChoice'),'1');
    last=null;
    await p.click('#aiReply');
    assert.match(await p.innerText('#destination'),/Codex CLI.*OpenAI 云端/);
    await p.click('#modelConfirm button[value=cancel]');
    assert.equal(last,null);
    await p.click('#aiReply');
    await p.click('#modelConfirm button[value=yes]');
    await p.waitForSelector('#candidate0');
    assert.equal(last.provider.type,'codex');
    assert.equal(last.confirmed,true);
    await p.check('#learning');
    await p.click('#generate');
    await p.fill('#candidate0','看看明天再确认么');
    await p.locator('#drafts button').filter({hasText:'采纳并学习'}).first().click();
    assert.match(await p.innerText('#replyScope'),/已采纳 1 条/);
    assert.doesNotMatch(await p.evaluate(()=>JSON.stringify(localStorage)),/看看明天再确认么/);
    await p.click('#forget');
    assert.match(await p.innerText('#replyScope'),/已采纳 0 条/);
    assert.deepEqual(errors,[]);
    console.log('工作助手页面测试通过');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
