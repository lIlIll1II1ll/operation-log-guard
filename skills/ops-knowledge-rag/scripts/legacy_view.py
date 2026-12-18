"""Build a deterministic, disposable V2 view of legacy Markdown. No filesystem writes."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

RUN = re.compile(r'(?<![A-Za-z0-9_.-])((?:validation|data/reports)/[A-Za-z0-9_.-]{1,140})(?![A-Za-z0-9_.-])')
FIELDS = re.compile(r'(?m)^### (标题|问题|当前判断|Git备份|用户确认|处理|验证|结果)\s*$')
PRE = re.compile(r'(?:改动|修改|操作|修复|调整|实施|验证|执行|切换|部署|交接|应用|测试|更新|复测|变更|调试|整理|优化|移除|清理|开发|上线|排查|安装|打包|采集|实验|实播|保护|整改|试验|合并|发布|改)前|前记录|准备阶段')
CAUTION = re.compile(r'已回退|回退完成|已撤销|未通过|已停用|验收失败|已回滚|已恢复原|不再使用|撤回|已废弃|已弃用|不予上线|不予部署|不上线')
OUTCOME = re.compile(r'^(?:[-*#\s]*)(?:[^。；：:]{0,18}(?:结果|完成|实测|验证结束|回退|回滚)[：:]|'
                     r'结果如下|已恢复原|实测通过|已回退|已回滚|实测失败|实际完成|最终结果|经复核|验收未通过)')
INDEX_TITLES = {'问题处理记录索引', '当前保留的近期原始记录', '已压缩的旧日切', '历史定位页'}
LOC = ('source', 'line', 'end')
PUBLIC = ('history_id', 'project', 'title', 'format', 'category', 'case_ids', 'neighbors',
          'old_ids', 'origins', 'followups', 'fields_present', 'outcome_lines', 'needs_review')


def category(row, fields, outcomes):
    """A cue for reading the document, never a claim about live state."""
    title = row['title']
    text = row['text']
    if (title in INDEX_TITLES or Path(row['source']).name == 'README.md' or
            re.fullmatch(r'#{1,6}\s+[^\n]+', text)):
        return '导航或独立标题'
    if CAUTION.search(title):
        return '标题含回退或限制'
    if '结果' in fields:
        return '有结果字段'
    if outcomes:
        return '正文有结果线索'
    if PRE.search(title) or ('当前判断' in fields and '处理' not in fields):
        return '改前或计划'
    return '原文'


def raw_section(row, docs):
    # Include metadata in the identity; ignore only empty separator lines.
    return '\n'.join(docs[row['source']][row['line']-1:row['end']]).strip('\n')


def history_view(rows, docs, lessons):
    """Keep source locations distinct. Follow-ups belong to one project."""
    pinned = defaultdict(list)
    for case in lessons:
        for ref in case['refs']:
            pinned[ref['source']].append((ref['line'], case['issue']))
    groups = {}
    runs = defaultdict(list)
    copies = Counter()
    linked = defaultdict(list)
    v2 = []
    for row in rows:
        if 'timeline' in row:
            v2.append(row)
            for key in row['related']:
                if key.startswith('HIST-'):
                    linked[row['project'], key].append({k: row[k] for k in ('issue', 'target', 'state', 'version', 'source', 'line')})
            continue
        original = raw_section(row, docs)
        path = row['source']
        # Stable across line insertions. Identical passages retain their own occurrence.
        digest = sha256(original.encode()).hexdigest()
        key = row['source'], digest
        copies[key] += 1
        identity = '\0'.join([path, digest, str(copies[key])])
        hid = 'HIST-' + sha256(identity.encode()).hexdigest()[:20]
        loc = {k: row[k] for k in LOC}
        if hid in groups:
            raise ValueError('旧记录标识冲突，请核查来源')
        fields = FIELDS.findall(row['text'])
        aliases = [x for x in (row['meta'].get('entry_id'), row.get('index_id'))
                   if isinstance(x, str) and re.fullmatch(r'[\w.-]{1,96}', x)]
        batch = {k.rstrip('.') for k in RUN.findall(row['text']) if re.search(r'20\d{6}', k)}
        if len(batch) == 1:
            runs[row['project'], next(iter(batch))].append(hid)
        card_ids = sorted({case_id for line, case_id in pinned[row['source']]
                           if row['line'] <= line <= row['end']})
        outcomes = [number for number in range(row['line'] + 1, row['end'] + 1)
                    if OUTCOME.search(docs[row['source']][number - 1])]
        groups[hid] = dict(row, history_id=hid, origins=[loc], old_ids=sorted(set(aliases)),
                           format='V1格式' if '标题' in fields or row['meta'].get('entry_id') else '旧文档',
                           category=category(row, fields, outcomes), fields_present=fields, outcome_lines=outcomes,
                           case_ids=card_ids, neighbors=[], followups=[])
    # Same-run pointers are navigation only. Do not assign a common owner, machine,
    # chronology or status. Avoid references to omnibus folders and mixed reviews.
    batches = 0
    for members in runs.values():
        if 2 <= len(members) <= 8:
            batches += 1
            for hid in members:
                groups[hid]['neighbors'] = [key for key in members if key != hid]
    for hid, row in groups.items():
        row['followups'] = linked.get((row['project'], hid), [])
        row['needs_review'] = (row['category'] == '改前或计划' and not row['case_ids']
                               and not row['neighbors'] and not row['followups'])
    total = sum(len(row['origins']) for row in groups.values())
    if total + len(v2) != len(rows):
        raise ValueError('历史记录对账失败，未采用本轮整理')
    counts = dict(input_sections=total, unique_sections=len(groups), duplicate_copies=total-len(groups),
                  formats=dict(Counter(row['format'] for row in groups.values())),
                  categories=dict(Counter(row['category'] for row in groups.values())),
                  evidence_groups=batches, with_neighbors=sum(bool(r['neighbors']) for r in groups.values()),
                  with_cases=sum(bool(r['case_ids']) for r in groups.values()),
                  with_v2=sum(bool(r['followups']) for r in groups.values()),
                  review_unlinked=sum(r['needs_review'] for r in groups.values()),
                  unresolved_links=sorted(h for project, h in linked if h not in groups or groups[h]['project'] != project))
    return v2 + list(groups.values()), counts


def inventory(rows):
    """Produce traceable locations, never copy the log bodies or original commands."""
    return [{key: row[key] for key in PUBLIC} for row in rows if 'history_id' in row]


def compact(results):
    """One search hit per verified case when both card and source hit. Keep raw drill-down."""
    seen = set()
    for score, row in results:
        if 'refs' in row:
            seen.add((row['project'], row['issue']))
        if row.get('case_ids') and all((row['project'], key) in seen for key in row['case_ids']):
            continue
        yield score, row
