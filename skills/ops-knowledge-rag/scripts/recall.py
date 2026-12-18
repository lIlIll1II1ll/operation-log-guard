#!/usr/bin/env python3
"""Search explicitly selected local Markdown logs, without writing an index."""
import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
from legacy_view import compact, history_view, inventory

FIELD=set('标题 问题 当前判断 Git备份 用户确认 处理 验证 结果 已证原因 已排除或失败的方案 证据 剩余风险 可复用经验 回归条件 下一步 关联历史'.split())
META=re.compile(r'^<!--\s*ops_meta:\s*(\{.*\})\s*-->$',re.M)
SECRET=re.compile(r'(?i)(?:password|token|passwd|密码|令牌|api[_-]?key|bearer)(?:\s*[:=：]\s*|\s+)\S+|://[^/\s]+:[^/\s]+@|\bsudo\s+\d{4,}\b')
H=re.compile(r'^(#{1,6})\s+(.+?)\s*$')
B=re.compile(r'^\*\*([^*]{2,180})\*\*')
FENCE=re.compile(r'^ {0,3}(\x60{3,}|~{3,})')


def clean(value):
    return SECRET.sub('[已脱敏]', ' '.join(value.split()))


def blocks(lines):
    """Return heading offsets without splitting code blocks or V1/V2 fields."""
    marks=[]
    fence=''
    for i,line in enumerate(lines):
        code=FENCE.match(line)
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence=''
            continue
        if code:
            fence=code[1]
            continue
        h=H.match(line)
        b=B.match(line)
        if (h and (h[1]!='###' or h[2] not in FIELD)) or (b and (not i or not lines[i-1].strip())):
            marks.append(i)
    if lines and (not marks or marks[0]>0):
        marks.insert(0,0)
    return marks


def data_files(root):
    """Read recognized direct children only, never traverse linked directories."""
    docs = root / 'docs'
    if not docs.is_dir() or docs.is_symlink():
        return
    files = [docs / '问题处理记录.md', docs / 'operations.md']
    for name in ('问题处理记录', '重要问题处理记录', '重要问题记录', 'operations'):
        folder = docs / name
        if folder.is_dir() and not folder.is_symlink():
            files.extend(sorted(folder.glob('*.md')))
    for path in files:
        if not path.is_symlink() and path.is_file() and path.resolve() == path:
            yield str(path), path.read_bytes()


def read(roots, warnings):
    docs, rows, projects = {}, [], {}
    for key, root in roots.items():
        if not root.is_dir():
            warnings.append('缺少目录 ' + key)
            continue
        first = len(rows)
        count = 0
        for path, raw in data_files(root):
            count += 1
            lines = raw.decode('utf-8-sig').splitlines()
            docs[path] = lines
            marks = blocks(lines)
            for start, end in zip(marks, marks[1:] + [len(lines)]):
                entry = parse(key, path, lines, start, end)
                if entry['text']:
                    rows.append(entry)
        if not count:
            warnings.append('未找到问题记录 ' + key)
        projects[key] = dict(files=count, sections=len(rows) - first)
    return rows, docs, dict(projects=projects, files=len(docs), sections=len(rows))


def cards(roots, docs, warnings):
    """Accept only cards whose cited lines can be verified in selected logs."""
    for project, root in roots.items():
        file = root / 'docs' / 'cases.json'
        if file.resolve() != file or not file.is_file():
            continue
        items = json.loads(file.read_bytes())
        if not isinstance(items, list):
            raise ValueError('案例文件必须为数组')
        ids = set()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('案例必须为对象')
            key = item.get('issue')
            if not isinstance(key, str) or not re.fullmatch(r'CASE-[A-Z0-9-]+', key) or key in ids:
                raise ValueError('案例编号无效或重复')
            ids.add(key)
            fields = ('title', 'lesson', 'regression', 'limit')
            if not all(isinstance(item.get(k), str) and item[k].strip() for k in fields):
                raise ValueError(key + ' 缺少案例信息')
            if not isinstance(item.get('refs'), list) or not item['refs']:
                raise ValueError(key + ' 缺少引用')
            refs = []
            for ref in item['refs']:
                if not isinstance(ref, dict) or not isinstance(ref.get('file'), str):
                    raise ValueError(key + ' 引用格式不正确')
                rel = Path(ref['file'])
                if rel.is_absolute() or '..' in rel.parts:
                    raise ValueError(key + ' 引用超出项目')
                path = str(root / 'docs' / rel)
                matches = [i for i, line in enumerate(docs.get(path, []), 1)
                           if line.strip() and sha256(line.encode()).hexdigest() == ref.get('sha256')]
                if len(matches) != 1:
                    warnings.append(key + ' 原文已变、不可用或不唯一，暂不采用这条经验')
                    break
                refs.append(dict(source=path, line=matches[0]))
            else:
                record = {k: clean(item[k]) for k in fields}
                yield dict(record, issue=key, state='经验卡', project=project, refs=refs,
                           text=' '.join(record.values()), **refs[-1])


def parse(root,source,lines,start,end):
    text='\n'.join(lines[start:end]).strip()
    head=lines[start]
    h=H.match(head)
    b=B.match(head)
    title=h[2] if h else b[1] if b else head[:90]
    # Only an entry header can set event metadata. Never promote quoted examples.
    match=META.match(text.partition('\n')[2].lstrip()) if h and h[1]=='##' else None
    meta={}
    if match:
        try:
            meta=json.loads(match[1])
        except ValueError:
            pass
        if not isinstance(meta,dict):
            meta={}
        text=META.sub('',text,count=1)
    explicit=re.search(r'^### 标题\s*\n\s*[-*]?\s*([^\n]+)',text,re.M)
    if explicit:
        title=explicit[1]
    tags=meta.get('tags')
    record=dict(title=clean(title)[:140],project=root,source=source,line=start+1,end=end,
                text=text,meta=meta,state='historical',
                tags=[clean(t) for t in tags if isinstance(t,str)] if isinstance(tags,list) else [])
    if meta.get('schema')=='opguard/2':
        for k in ('issue','state','target','at','version','device','layer','kind','supersedes','entry_id'):
            record[k]=clean(str(meta.get(k,'')))
        if not record['issue'] or datetime.fromisoformat(record['at']).tzinfo is None:
            raise ValueError(f'缺少问题编号或时间偏移 {source}#{start+1}')
        fields=re.split(r'(?m)^### ([^\n]+)\n',text)
        record['fields']={k:clean(v.strip().lstrip('- ')) for k,v in zip(fields[1::2],fields[2::2])}
    return record


def merge(rows):
    """Do not collapse different machines, unkeyed notes or successive versions."""
    groups=defaultdict(list)
    for r in rows:
        if r.get('issue'):
            groups[r['project'],r['issue'],r['target']].append(r)
        else:
            yield r
    for events in groups.values():
        events.sort(key=lambda it: datetime.fromisoformat(it['at']))
        latest=next((r for r in reversed(events) if r['state']!='note'),events[-1])
        row=dict(latest)
        row['text']='\n'.join(e['text'] for e in events)
        row['timeline']=[{k:e[k] for k in ('state','version','at','source','line','entry_id','kind','title')} for e in events]
        row['history']=[{k:e['fields'][k] for k in ('关联历史','已排除或失败的方案','可复用经验','回归条件') if k in e['fields']} for e in events]
        row['history']=[e for e in row['history'] if e]
        row['tags']=list(dict.fromkeys(tag for e in events for tag in e['tags']))
        row['links']=list(dict.fromkeys(e['supersedes'] for e in events if e['supersedes']))
        row['related']=list(dict.fromkeys(label for e in events for label in
                            re.findall(r'(?<![A-Za-z0-9_-])(?:CASE-[A-Z0-9-]+|HIST-[0-9a-f]{20})(?![A-Za-z0-9_-])',
                                       e['fields'].get('关联历史',''))))
        row['previous']=' '.join(' '.join(e[k] for k in ('title','version','state','device','layer')) for e in events)
        yield row


def normal(text):
    return unicodedata.normalize('NFKC',text).casefold()


def terms(query):
    keys={}
    for word in re.findall(r'[a-z0-9_]+(?:[.:-][a-z0-9_]+)*|\.[0-9]+|[\u3400-\u9fff]+',normal(query)):
        keys[word]=max(2,min(len(word),8))
        if '\u3400'<=word[0]<='\u9fff' and len(word)>2:
            for n in (2,3):
                for i in range(len(word)-n+1):
                    keys.setdefault(word[i:i+n],n/2)
    return keys


def rank(row,keys,query):
    tags=' '.join(map(str,row.get('tags',[])))
    title=normal(' '.join([row['title'],tags]+[row.get(k,'') for k in ('target','issue','version','device','layer','previous')]))
    body=normal(row['text'])
    score=0
    for term,weight in keys.items():
        if term in title:
            score+=weight*3
        elif term in body:
            score+=weight
    if not score:
        return 0
    if query in title:
        score+=6
    if 'refs' in row and any(t in normal(row['title']+' '+tags) for t in keys if len(t)>1):
        score*=1.7
    if 'timeline' in row:
        score*=1.5
    return score


def present(r,keys):
    obj={k:v for k,v in r.items() if k not in ('text','meta','previous')}
    if 'refs' not in r:
        text=clean(r['text'])
        folded=normal(text)
        important=max((k for k in keys if k in folded),key=keys.get,default='')
        pos=max(0,folded.find(important)-65)
        obj['excerpt']=text[pos:pos+230]
    return obj


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('query', nargs='?', default='')
    p.add_argument('--root', type=Path, action='append', required=True,
                   help='Project directory. Repeat to search several projects.')
    p.add_argument('--cards', action='store_true', help='Also verify local docs/cases.json')
    p.add_argument('--issue', help='Issue, legacy paragraph, or case identifier')
    p.add_argument('--target', help='Exact target in a V2 event')
    p.add_argument('--json', action='store_true')
    p.add_argument('--stats', action='store_true')
    p.add_argument('--inventory', action='store_true', help='List historical entries with provenance')
    p.add_argument('--review', action='store_true', help='Show only plans without follow-up clues')
    p.add_argument('--raw', action='store_true', help='Show ungrouped source matches without cards')
    p.add_argument('--limit', type=int, default=3)
    a = p.parse_args()
    if not 1 <= a.limit <= 100:
        p.error('--limit 需要在 1 到 100 之间')
    query = normal(a.query.strip())
    if a.inventory and (a.stats or a.raw or a.issue or a.target or query):
        p.error('--inventory 仅可与范围、--cards、--review 和 --json 一起使用')
    if not query and not (a.issue or a.stats or a.inventory or a.review):
        p.error('请给出检索词或问题编号')
    roots = {str(t.expanduser().resolve()): t.expanduser().resolve() for t in a.root}
    warnings = []
    raw, docs, stats = read(roots, warnings)
    lessons = list(cards(roots, docs, warnings)) if a.cards else []
    rows, stats['legacy_view'] = history_view(list(merge(raw)), docs, lessons)
    stats.update(cards=len(lessons), v2_events=sum('issue' in r for r in raw), warnings=warnings)
    for warning in warnings:
        print(warning,file=sys.stderr)
    if a.stats:
        print(json.dumps(stats,ensure_ascii=False,indent=2))
        return int(bool(warnings) or not docs)
    if a.review:
        rows=[row for row in rows if row.get('needs_review')]
        lessons=[]
    if a.inventory:
        data=inventory(rows)
        if a.json:
            print(json.dumps(dict(schema='opguard-history/2.1',stats=stats,records=data),ensure_ascii=False))
        else:
            for row in data:
                first=row['origins'][0]
                print(row['history_id'],row['category'],row['title'],f"{first['source']}#L{first['line']}")
        return int(bool(warnings) or not docs)
    if a.raw:
        lessons=[]
        expanded=[]
        for row in rows:
            if 'origins' not in row:
                expanded.append(row)
                continue
            for loc in row['origins']:
                delta=loc['line']-row['line']
                expanded.append(dict(row,**loc,outcome_lines=[n+delta for n in row['outcome_lines']]))
        rows=expanded
    keys=terms(query)
    results=[]
    for r in lessons+rows:
        if a.issue and a.issue not in (r.get('issue'),r.get('history_id')) and a.issue not in (
                r.get('links',[])+r.get('related',[])+r.get('old_ids',[])):
            continue
        if a.target and r.get('target')!=a.target:
            continue
        score=rank(r,keys,query) if query else 1
        if not a.raw and not a.issue and r.get('category')=='导航或独立标题':
            score*=0.1
        if not a.raw and not a.issue and not a.review and r.get('category')=='改前或计划':
            score*=0.55
        if score:
            results.append((score,r))
    results.sort(key=lambda pair:(pair[0], 'timeline' in pair[1],
                 datetime.fromisoformat(pair[1]['at']).timestamp() if 'timeline' in pair[1] else 0),reverse=True)
    if not a.raw and not a.issue:
        results=list(compact(results))
    out=[present(r,keys) for _,r in results[:a.limit]]
    if a.json:
        print(json.dumps(out,ensure_ascii=False))
    for r in ([] if a.json else out):
        label='历史·'+r['category'] if 'history_id' in r else r['state']
        print(f"[{label}] {r.get('issue',r.get('history_id',''))} {r.get('target','')} {r['title']}")
        if 'refs' in r:
            print(r['lesson'],r['limit'])
            print('复测',r['regression'])
            linked=[e for e in rows if r['project']==e['project'] and r['issue'] in e.get('related',[])]
            if linked:
                print('另有',len(linked),'条关联记录，请按 --issue',r['issue'],'核对后续处理')
        elif 'timeline' in r:
            if r['links']:
                print('提及替代的旧问题',', '.join(r['links']),'须看本条状态和验收证据')
            trail=r['timeline']
            if len(trail)>6:
                print('共',len(trail),'项，显示最近 6 项。完整记录请使用 --json')
            for e in trail[-6:]:
                print(' ',e['at'],e['state'],e['version'],e['kind'],f"{e['source']}#L{e['line']}")
            for k in ('已证原因','结果','证据','剩余风险','下一步'):
                if r['fields'].get(k):
                    print(k,r['fields'][k])
            for entry in r['history'][-3:]:
                for k,v in entry.items():
                    print(k,v)
        else:
            print(r['excerpt'])
            if r['outcome_lines']:
                print('正文结果线索，见原文行号',*r['outcome_lines'][:4])
            if r['case_ids']:
                print('相关经验',*r['case_ids'])
            if r['neighbors']:
                print('相同证据目录，结论分别核对',*r['neighbors'])
            if r['needs_review']:
                print('仅查到改前线索，未关联后续结论')
            for follow in r['followups']:
                print('V2 关联记录',follow['issue'],follow['target'],follow['state'],follow['version'])
        refs=r.get('refs') or (r.get('origins') if not a.raw else None) or [r]
        for ref in refs:
            print(f"  {ref['source']}#L{ref['line']}")
    if not out and not a.json:
        print('未命中所选记录。')
    return int(bool(warnings) or not docs)


if __name__=='__main__':
    os.umask(0o077)
    try:
        sys.exit(main())
    except (ValueError,TypeError,OSError,KeyError) as exc:
        sys.exit(f'检索未完成 {exc}')
