"""Offline analysis of read-only snapshots. No WeChat APIs or UI interaction."""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from analysis.local_model import infer

from project_paths import WEB
INITIAL_SKILL = 'bf691ad8c6eb47b29367f07a71c24eb666014f4a2a86732d00d2084851770818'
LABELS = {
    '产品需求': '用户提出新功能需求，产品需要增加功能并进行验收',
    '技术方案': '开发设计技术架构，数据库接口和服务端实现方案',
    '业务规则': '业务规定和权限限制，满足条件才能操作审批',
    '决策与背景': '经过讨论最终决定采用这个方案，因为成本较低',
    '问题与解决': '线上故障需要排查，报错问题已经修复并验证通过',
    '变更记录': '需求发生变更，之前的功能方案改为新的流程',
    '待办': '请帮忙跟进处理一下这个事情，确认后给我反馈',
}
DONE = re.compile(r'已(?:经)?(?:处理|修复|完成|解决|恢复|发布|上线|验证通过)|(?:修好|搞定|处理好|解决|修复|完成|恢复正常)了|测试通过')
UNSURE = re.compile(r'[?？]|没有|未|没能|没解决|还没|尚未|是否|如果|待验证|计划|预计|(?:吗|么|吧)[。！]?$')
PRIVATE = re.compile(r'密码|验证码|密钥|银行卡|口令|账户号码|(?:\d[ -]?){12}|(?:https?://|[A-Za-z0-9_=-]{32,})', re.I)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Encoder:
    def __init__(self, folder):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        self.tokens = Tokenizer.from_file(str(folder / 'tokenizer.json'))
        self.tokens.enable_padding()
        self.tokens.enable_truncation(max_length=512)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.engine = ort.InferenceSession(str(folder / 'model_quantized.onnx'),
                                           options, providers=['CPUExecutionProvider'])
        self.labels = self.encode(list(LABELS.values()))

    def encode(self, texts):
        np = self.np
        batch = self.tokens.encode_batch(texts)
        keys = {'input_ids':'ids', 'attention_mask':'attention_mask', 'token_type_ids':'type_ids'}
        inputs = {k.name:np.array([getattr(t,keys[k.name]) for t in batch], dtype=np.int64)
                  for k in self.engine.get_inputs()}
        data = self.engine.run(None,inputs)[0][:,0,:]
        return data / np.maximum(np.linalg.norm(data,axis=1,keepdims=True),1e-9)


def semantic_links(chat, vectors):
    """Only suggest closures with explicit evidence and a known ordering."""
    messages = chat['messages']
    done = [i for i,m in enumerate(messages) if DONE.search(m['body']) and not UNSURE.search(m['body'])]
    for i,m in enumerate(messages):
        if not re.search('问题|异常|失败|故障|修复|排查|报错|处理|跟进|确认|待办|需要|麻烦',m['body']):
            continue
        if DONE.search(m['body']) or m['key'] not in vectors:
            continue
        best = 0.0
        for j in done:
            other = messages[j]
            if other['key'] not in vectors or j==i:
                continue
            same = m['segment']==other['segment']
            if same:
                if j<=i: continue
            elif not (other['message_at'] and m['message_at'] and other['message_at']>m['message_at']):
                continue
            sim = float(vectors[m['key']] @ vectors[other['key']])
            nearby = same and j-i<=3 and not chat['category']
            words = lambda t: set(re.findall(r'(?=([\w]{2}))',t))
            overlap = words(m['body']) & words(other['body']) - {'问题','解决','处理','修复','确认','完成','这个','已经'}
            if sim>best and ((sim>=0.66 and overlap) or (nearby and sim>=0.52)):
                m['followup']=j
                m['evidence']=other['key']
                best=sim


def update_skill(path, text, db):
    # Only replace this app's known generated version. Respect manual edits and deletion.
    if path.is_symlink() or not path.is_file() or path.parent.is_symlink():
        return '未安装'
    current = path.read_text()
    row=db.execute("SELECT value FROM meta WHERE key='skill'").fetchone()
    if current!=text and digest(current)!=(row[0] if row else INITIAL_SKILL):
        return '保留手动修改'
    if current!=text:
        tmp=path.with_name('.voice-%d.tmp'%os.getpid())
        with tmp.open('x') as file:
            file.write(text)
        tmp.replace(path)
    db.execute("INSERT OR REPLACE INTO meta VALUES ('skill',?)",(digest(text),))
    return '已同步'


def periods(entries):
    groups={}
    for stamp,chat,sender,text in sorted(entries):
        if PRIVATE.search(text): continue
        day=dt.date.fromtimestamp(stamp)
        for key in ('日报'+day.isoformat(),'周报'+(day-dt.timedelta(days=day.weekday())).isoformat()):
            groups.setdefault(key,[]).append([day.isoformat(),chat,sender,text])
    return groups


def compose(rows):
    names={}
    parts=[]
    for day,chat,sender,text in rows:
        number=names.setdefault(chat,len(names)+1)
        parts.append(f'{day} 会话{number} {sender}：{text}')
    return '\n'.join(parts)


class Analyst:
    def __init__(self, root, snapshot):
        self.root=root
        self.snapshot=snapshot
        self.info={'state':'初始化中','count':0,'reports':{}}
        self.index=({}, {})
        self.encoder=None
        self.query_lock=threading.Lock()

    def annotate(self, archive):
        _, meta=self.index
        for c in archive:
            for i,m in enumerate(c['messages']):
                m['key']=digest(m['body'])
                info=meta.get((c['id'],i))
                if info and info['key']==m['key']:
                    m.update(info)
                    j=info.get('followup')
                    if j is not None and (j>=len(c['messages']) or digest(c['messages'][j]['body'])!=info['evidence']):
                        m.pop('followup',None)
        return archive

    def search(self, query):
        if not isinstance(query,str) or not 0<len(query.strip())<=300:
            raise ValueError
        vectors,_=self.index
        if not self.encoder or not vectors: raise RuntimeError
        with self.query_lock:
            q=self.encoder.encode([query])[0]
        scores=sorted(((k,round(float(v@q),4)) for k,v in vectors.items()),key=lambda x:-x[1])
        return dict((k,v) for k,v in scores if v>=0.45)

    def sync(self, db, archive):
        enc=self.encoder
        texts={digest(m['body']):m['body'] for c in archive for m in c['messages'] if m['body'].strip()}
        vectors={k:enc.np.frombuffer(v,dtype=enc.np.float32) for k,v in db.execute('SELECT * FROM vectors') if k in texts}
        missing=sorted(texts.keys()-vectors.keys(),key=lambda k:len(texts[k]))
        for i in range(0,len(missing),16):
            keys=missing[i:i+16]
            vectors.update(zip(keys,enc.encode([texts[k] for k in keys])))
            db.executemany('INSERT OR REPLACE INTO vectors VALUES (?,?)',[(k,vectors[k].tobytes()) for k in keys])
            db.commit()
            self.info['count']=len(vectors)
        db.executemany('DELETE FROM vectors WHERE key=?',[(k,) for k, in db.execute('SELECT key FROM vectors') if k not in texts])
        meta={}
        for c in archive:
            for m in c['messages']:
                m['key']=digest(m['body'])
                if m['key'] not in vectors or len(m['body'])<6: continue
                sims=enc.labels @ vectors[m['key']]
                n=int(sims.argmax())
                if sims[n]>=(0.68 if n==len(LABELS)-1 else 0.61):
                    label=list(LABELS)[n]
                    if label=='待办': m['action']=True
                    else: m['topic']=label
            semantic_links(c,vectors)
            for i,m in enumerate(c['messages']):
                meta[c['id'],i]={k:m[k] for k in ('key','action','topic','followup','evidence') if k in m}
        self.index=(vectors,meta)
        node=shutil.which('node') or str(Path.home()/'.n/bin/node')
        raw=subprocess.run([node,str(WEB/'insights.js')],input=json.dumps(archive).encode(),
                           capture_output=True,check=True,timeout=40)
        result=json.loads(raw.stdout)
        skill=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'))/'skills/wechat-personal-voice/SKILL.md'
        state=update_skill(skill,result['skill'],db)
        groups=periods(result['entries'])
        reports={}
        todo=[]
        for key,rows in groups.items():
            content=compose(rows)
            signature=digest(content)
            cached=db.execute('SELECT summary FROM reports WHERE period=? AND hash=?',(key,signature)).fetchone()
            if cached: reports[key]=cached[0]
            else: todo.append((key,signature,content))
        db.executemany('DELETE FROM reports WHERE period=?',[(p,) for p, in db.execute('SELECT period FROM reports') if p not in reports])
        db.commit()
        self.info=dict(state='分析完成',count=len(vectors),updated=int(time.time()),skill=state,
                       reports=reports,pending=len(todo),total=sum(len(c['messages']) for c in archive))
        return todo

    def report(self,db,job):
        key,signature,content=job
        # Summarise every chunk, then reduce long periods without silently dropping rows.
        while len(content)>5400:
            pieces=[]
            while content:
                end=content.rfind('\n',0,5400) if len(content)>5400 else len(content)
                if end<1000: end=min(5400,len(content))
                pieces.append(infer(self.root/'ai',dict(task='report',background=True,content=content[:end]))[:1000])
                content=content[end:].lstrip()
            content='\n'.join(pieces)
        summary=infer(self.root/'ai',dict(task='report',background=True,content=key+'\n'+content))
        db.execute('INSERT OR REPLACE INTO reports VALUES (?,?,?)',(key,signature,summary))
        db.commit()
        self.info={**self.info,'reports':{**self.info['reports'],key:summary},'pending':self.info['pending']-1}

    def run(self):
        last=None
        todo=[]
        while True:
            try:
                if not self.encoder:
                    encoder=Encoder(self.root/'ai/encoder')
                    db=sqlite3.connect(self.root/'ai/analysis.sqlite')
                    db.executescript('CREATE TABLE IF NOT EXISTS vectors(key TEXT PRIMARY KEY,data BLOB);'
                                     'CREATE TABLE IF NOT EXISTS reports(period TEXT PRIMARY KEY,hash TEXT,summary TEXT);'
                                     'CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);')
                    self.encoder=encoder
                archive=self.snapshot(self.root)
                if any(c['unavailable'] for c in archive):
                    raise RuntimeError('Incomplete archive')
                signature=digest(json.dumps(archive))
                if signature!=last:
                    todo=self.sync(db,archive)
                    last=signature
                if todo:
                    self.report(db,todo[-1])
                    todo.pop()
                self.info['state']='分析完成'
                time.sleep(2 if todo else 15)
            except BlockingIOError:
                time.sleep(5)
            except Exception as exc:
                self.info['state']='稍后重试 · '+type(exc).__name__
                time.sleep(30)
