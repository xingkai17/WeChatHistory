"""Visible WeChat previews are evidence only. Never feed them to the message archive."""
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import closing



UNREAD = re.compile(r'^\s*[\[【](\d{1,4}\+?)条(?:未读)?(?:消息)?[\]】]\s*')
HIDDEN = re.compile(r'^(?:你)?(?:收到|有)?(?:了)?(?:一条|\d+条)?(?:微信)?(?:新)?消息[。！!]?$',re.I)


def clean(t):
    return re.sub(r'\s+', ' ', t).strip()


def norm(t):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', t)).casefold()


def clipped(t):
    return t.endswith(('…','...','..')) or '…' in t or '...' in t


def badge(side, y):
    import cv2
    import numpy as np
    crop=side[max(0,y-13):y+9,90:116].astype(np.int16)
    if not crop.size: return ''
    b,g,r=cv2.split(crop)
    mask=((r>180)&(r-g>60)&(r-b>40)).astype(np.uint8)
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,top,w,h=cv2.boundingRect(c)
        if 14<=x+w/2<=21 and 5<=h<=21 and 5<=w<=26 and cv2.contourArea(c)>14:
            return '有未读' if h>10 else '红点'
    return ''


def sidebar(side, fields, *, windows=False):
    height,width=side.shape[:2]
    lines=[(round(y*height),round(x*width),round(h*height),clean(t))
           for t,x,y,w,h,c in fields if c>=.38 and t.strip() and y*height>=55]
    rows=[]
    for top,left,h,name in sorted(lines):
        if windows:
            if not (108 <= left <= 155 and 10 <= h <= 25 and top+34 < height): continue
        elif not (111<=left<=127 and 12<=h<=24 and top+34<height): continue
        if name.startswith(('[草稿]','【草稿】','[Draft]')): continue
        # Require a separate timestamp at the right edge and a visible avatar.
        clocks=[t for y,x,_,t in lines if abs(y-top)<=5 and x>=width-94 and x>left+35
                and re.search(r'\d|昨天|前天|星期|周[一二三四五六日]',t)]
        avatar = side[top:top+30, left-43:left-12] if windows else side[top:top+30,73:106]
        if len(clocks)!=1 or avatar.std()<6: continue
        parts=sorted((x,t) for y,x,_,t in lines if 13<=y-top<=28 and 109<=x<width-5)
        if not parts or (abs(parts[0][0]-left)>9 if windows else parts[0][0]>134): continue
        body=clean(' '.join(p[1] for p in parts))
        if re.search(r'^[\[【]?(草稿|Draft)',body,re.I): continue
        match=UNREAD.match(body)
        unread=match[1] if match else badge(side,top)
        body=UNREAD.sub('',body)
        if body and not HIDDEN.fullmatch(body):
            rows.append((name,body,clocks[0],unread))
    return rows


def banner(lines):
    fields=[clean(t) for t in lines if isinstance(t,str) and clean(t)]
    if len(fields)<2 or len(fields)>4: return None
    name,body=fields[0],clean(' '.join(fields[1:]))
    if len(name)>100 or HIDDEN.fullmatch(body) or re.search(
            r'新消息通知|显示预览|内容已隐藏|new message|notification hidden|点击查看|条新消息',body,re.I):
        return None
    return name,body,'',''


def compatible(a,b):
    a,b=norm(a),norm(b)
    if a==b: return True
    short,long=(a,b) if a.endswith('...') else (b,a)
    return short.endswith('...') and len(short.rstrip('.'))>=5 and long.startswith(short.rstrip('.'))


class Store:
    def __init__(self,root):
        self.path=root/'previews.sqlite'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS items(
                id INTEGER PRIMARY KEY,name TEXT,body TEXT,stamp TEXT,unread TEXT,
                sidebar INTEGER,notification INTEGER,first_seen INTEGER,last_seen INTEGER);
              CREATE INDEX IF NOT EXISTS by_name ON items(name,id);
              CREATE TABLE IF NOT EXISTS state(source TEXT PRIMARY KEY,status TEXT,updated INTEGER);
            """)

    def write(self,source,rows,status='ok',now=None):
        now=int(time.time()) if now is None else now
        with closing(sqlite3.connect(self.path,timeout=3)) as db, db:
            db.row_factory=sqlite3.Row
            db.execute('INSERT OR REPLACE INTO state VALUES(?,?,?)',(source,status,now))
            counts=Counter(row[0] for row in rows) if source=='notification' else {}
            for name,body,stamp,unread in rows:
                if not name or not body: continue
                side=source=='sidebar'
                recent=db.execute('SELECT * FROM items WHERE name=? ORDER BY id DESC LIMIT 10',(name,)).fetchall()
                # Several banners from one chat may be visible together.
                # Re-observing A and B must not alternate inserts forever.
                same=next((r for r in recent if r[source] and
                           (counts.get(name,0)<2 or compatible(r['body'],body))),None)
                match=None
                if same and compatible(same['body'],body) and (
                        (side and same['stamp']==stamp and now-same['last_seen']<43200)
                        or (not side and now-same['last_seen']<=10)):
                    match=same
                if not match and not clipped(name):
                    choices=[r for r in recent if not r[source] and now-r['first_seen']<=120 and compatible(r['body'],body)]
                    if len(choices)==1: match=choices[0]
                if match:
                    db.execute("""UPDATE items SET body=?,stamp=?,unread=?,sidebar=?,notification=?,last_seen=?
                                  WHERE id=?""",(
                        max((body,match['body']),key=lambda t:len(norm(t).rstrip('.'))),
                        stamp or match['stamp'],unread if side else match['unread'],
                        int(side or match['sidebar']),int(not side or match['notification']),now,match['id']))
                else:
                    db.execute('INSERT INTO items VALUES(NULL,?,?,?,?,?,?,?,?)',
                               (name,body,stamp,unread,int(side),int(not side),now,now))


def matches(row,chat):
    text=row['body']
    if len(norm(text))<3 or re.fullmatch(r'[\[【].*[\]】]',text): return False
    if chat['category']:
        parts=re.split(r'[:：]',text,maxsplit=1)
        if len(parts)!=2: return False
        sender,text=parts
    if len(norm(text))<3: return False
    candidates=[]
    for m in chat['messages']:
        if m['sender']!='other': continue
        if chat['category'] and (not m.get('nickname') or norm(m['nickname'])!=norm(sender)): continue
        t=m.get('captured_at') or m.get('message_at')
        if not t or t<row['first_seen']-120: continue
        if compatible(text,m['body']): candidates.append(m)
    return len(candidates)==1


def outgoing(row, chat):
    """A sidebar without unread badges can also show our own last text."""
    text = norm(row['body'])
    if (chat['category'] or not row['sidebar'] or row['notification']
            or row['unread'] or clipped(text) or len(text) < 8
            or re.fullmatch(r'\[.*\]', text)):
        return None
    hits = [m for m in chat['messages']
            if m.get('captured_at') and abs(m['captured_at'] - row['first_seen']) <= 600
            and norm(m['body']) == text]
    if len(hits) != 1:
        return None
    m = hits[0]
    if m['sender'] == 'me' and m.get('time_source') != 'import':
        return m
    return None


def coverage(root,chats):
    path=root/'previews.sqlite'
    if not path.is_file(): return {'items':[],'state':{}}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(r) for r in db.execute('SELECT * FROM items ORDER BY id DESC LIMIT 1000')]
        state={r['source']:dict(r) for r in db.execute('SELECT * FROM state')}
    by_name={}
    for c in chats:
        by_name.setdefault(norm(c['title'].removeprefix('群聊·')),[]).append(c)
    for row in rows:
        candidates=by_name.get(norm(row['name']),[])
        row['matched']=False
        if clipped(row['name']):
            prefix = norm(row['name']).removesuffix('...').rstrip('.')
            if len(prefix) >= 4 and '..' not in prefix:
                possible = [c for name, group in by_name.items() if name.startswith(prefix) for c in group]
                if len(possible) == 1:
                    row['suggested_chat'] = possible[0]['id']
        elif len(candidates)==1:
            row['chat']=candidates[0]['id']
            row['matched']=matches(row,candidates[0])
            if not row['matched'] and outgoing(row,candidates[0]):
                row.update(matched=True, outgoing=True)
    return {'items':rows,'state':state}
