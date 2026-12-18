#!/usr/bin/env python3
"""Append one auditable event. Never call a project's log writer or rewrite its issue index."""
import argparse
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
from zoneinfo import ZoneInfo

sys.path.insert(0,str(Path(__file__).resolve().parent))
from snapshot import canonical, create, require, verify

STATES = 'note planned reproduced diagnosed candidate verified deployed accepted failed rolled_back superseded retired'.split()
FIELDS = dict(problem='问题', analysis='当前判断', related='关联历史', approval='用户确认', rollback='Git备份',
              action='处理', verification='验证', result='结果', cause='已证原因',
              rejected='已排除或失败的方案', evidence='证据', residual='剩余风险',
              lesson='可复用经验', regression='回归条件', next='下一步')
CONTEXT = ['target','version','device','layer','kind','supersedes']
SECRET = re.compile(r'(?i)-----BEGIN [^\n]*PRIVATE KEY|(?:password|passwd|token|api[_-]?key|密码|令牌)(?:\s*[:=：]\s*|\s+)\S+|bearer\s+\S+|://[^/\s]+:[^/\s]+@|\bsudo\s+\d{4,}\b')


def options():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('log_file',type=Path,help='Project log, normally docs/问题处理记录.md')
    p.add_argument('--title',default='变更记录')
    p.add_argument('--timezone',default='UTC',help='IANA timezone, default UTC')
    p.add_argument('--layout',choices=('auto','single','daily'),default='auto')
    p.add_argument('--state',choices=STATES,default='note')
    p.add_argument('--risk',choices=('ordinary','meaningful','major'),default='meaningful')
    p.add_argument('--issue',help='Stable case ID across events, generated for first entry')
    for key in [*FIELDS,*CONTEXT,'tags']:
        p.add_argument('--'+key,default='')
    p.add_argument('--git-backup',action='store_true',help='Include scoped Git diffs and HEAD, requires --backup-file or --new-file')
    p.add_argument('--backup-file',action='append',default=[],help='Repeat for each existing file relative to project root')
    p.add_argument('--new-file',action='append',default=[],help='Record explicitly absent files, never auto-delete')
    p.add_argument('--repo-root',type=Path,help='Project root for containment and backup')
    p.add_argument('--backup-dir',type=Path)
    p.add_argument('--backup-label')
    p.add_argument('--rollback-sha256',help='Existing snapshot manifest hash or external package SHA-256')
    return p.parse_args()


def validate(a):
    for key,val in vars(a).items():
        if isinstance(val,str):
            val=val.strip()
            require(not SECRET.search(val) and '\x00' not in val and '<!--' not in val and '-->' not in val,
                    f'请先脱敏或清理参数 {key}')
            if key not in FIELDS or key=='rollback':
                require(len(val.splitlines())<=1, f'{key} 应为单行')
            setattr(a,key,val)
    a.issue=a.issue or 'ISS-'+uuid.uuid4().hex[:16]
    require(re.fullmatch(r'[\w.-]{1,96}',a.issue) and a.title,'问题编号或标题无效')
    require(a.problem or a.action or a.result or a.analysis or a.cause,'拒绝空白记录，请说明问题或处理结果')
    if a.supersedes:
        require(a.target and a.supersedes!=a.issue and re.fullmatch(r'[\w.-]{1,96}',a.supersedes),
                '请指定同一目标下被替代的其他问题编号')
    if a.state!='note':
        require(a.target,'请写明 --target，跨设备分别记录')
    if a.state=='planned':
        require(a.problem and a.analysis,'改前需写明问题和计划')
    if a.state=='diagnosed':
        require(a.cause and a.evidence,'定因需要原因与证据')
    if a.state=='reproduced':
        require(a.verification and a.evidence and a.kind,'复现需写明操作、证据与类型')
    if a.state in ('verified','deployed','accepted','rolled_back'):
        require(a.version and a.verification and a.result and a.evidence and a.kind,
                '验收、部署、回退需写明版本、验证类型、检查、证据和结论')
    if a.state=='failed':
        require(a.result and (a.verification or a.evidence),'失败需记录结果和反例')
    if a.state=='superseded':
        require(a.result and a.next and a.evidence,'请指出替代方案及其证据')
    if a.state in ('accepted','rolled_back','retired'):
        require(a.result and a.lesson and a.regression,'收尾需要结论、经验和回归条件')
    if a.risk=='major':
        require(a.state!='note' and a.approval and (a.backup_file or a.new_file or
                (a.rollback and a.rollback_sha256)), '重大操作需明确状态、已获批准的范围与可验备份')
    require(not (a.rollback and (a.git_backup or a.backup_file or a.new_file)), '不能同时创建及引用备份')
    require(not a.rollback_sha256 or a.rollback, '必须同时提供备份路径')
    require(not (a.backup_dir or a.backup_label) or a.backup_file or a.new_file,
            '请列出备份范围')


def render(a,now,event):
    meta=dict(schema='opguard/2', entry_id=event, issue=a.issue, state=a.state, risk=a.risk,
              at=now.isoformat(), tags=list(dict.fromkeys(x.strip() for x in a.tags.split(',') if x.strip())),
              **{k:getattr(a,k) for k in CONTEXT if getattr(a,k)})
    if a.rollback_sha256:
        meta['rollback_sha256']=a.rollback_sha256
    data=json.dumps(meta,ensure_ascii=False,separators=(',',':')).replace('-->',r'--\u003e')
    lines=['',f"## {now:%Y-%m-%d %H:%M:%S.%f %z} {a.issue} {a.state} {a.target}",'',
           f'<!-- ops_meta: {data} -->','','### 标题','',f'- {a.title}','']
    for key,label in FIELDS.items():
        value=getattr(a,key)
        if value:
            lines.extend(['### '+label,''])
            if key=='rollback':
                lines.append('- '+('Git 与文件快照' if a.git_backup else
                                   '文件快照' if a.backup_file or a.new_file else '引用回退材料'))
            lines.extend('- '+s.removeprefix('- ') for s in value.splitlines() if s.strip())
            if key=='rollback' and a.rollback_sha256:
                lines.append('- SHA-256 '+a.rollback_sha256)
            lines.append('')
    return ('\n'.join(lines)+'\n').encode()


def main():
    os.umask(0o077)
    a=options()
    validate(a)
    log=canonical(a.log_file)
    root=canonical(a.repo_root or (log.parent.parent if log.parent.name=='docs' else Path.cwd()))
    require(root.is_dir() and log.is_relative_to(root) and log.suffix=='.md','请核对项目根和 Markdown 路径')
    now=datetime.now(ZoneInfo(a.timezone))
    event=uuid.uuid4().hex
    daily=log.with_suffix('')
    if a.layout=='daily' or (a.layout=='auto' and daily.is_dir()):
        log=canonical(daily/(now.date().isoformat()+'.md'))
    require(log.is_relative_to(root), '日切路径超出项目根')
    require(not log.exists() or (log.is_file() and log.stat().st_nlink==1),'拒绝非普通文件或硬链接')
    if a.git_backup or a.backup_file or a.new_file:
        directory,a.rollback_sha256=create(root,a.backup_file,label=a.backup_label or a.title,
            parent=a.backup_dir,with_git=a.git_backup,absent=a.new_file)
        a.rollback=str(directory)
    elif a.rollback_sha256:
        path=canonical(a.rollback)
        if path.is_dir():
            _,doc=verify(path,a.rollback_sha256)
            require(doc['root']==str(root),'快照所属项目与本项目不符')
        else:
            from snapshot import fingerprint
            require(fingerprint(path)['sha256']==a.rollback_sha256,'外部备份指纹不匹配')
        a.rollback=str(path)
    if a.rollback_sha256:
        print(('GIT_BACKUP=' if a.git_backup else 'BACKUP=')+a.rollback,flush=True)
        print('SHA256='+a.rollback_sha256,flush=True)
    payload=render(a,now,event)
    log.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(log,os.O_APPEND|os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    with os.fdopen(fd,'ab',buffering=0) as f:
        fcntl.flock(fd,fcntl.LOCK_EX)
        st=os.fstat(fd)
        require(st.st_nlink==1 and log.stat().st_ino==st.st_ino,'日志已被替换，先核对原件')
        if st.st_size==0:
            payload=('# '+log.stem+'\n').encode()+payload
        require(f.write(payload)==len(payload),'写入不完整，请按事件 ID 复核')
        os.fsync(fd)
    print('LOG_FILE='+str(log))
    print('ISSUE='+a.issue)
    print('EVENT='+event)
    if log!=a.log_file.absolute():
        print('LAYOUT=daily')


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as error:
        sys.exit(f'未完成，请核对现场。{error}')
