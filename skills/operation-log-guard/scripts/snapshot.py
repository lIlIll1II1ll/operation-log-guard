#!/usr/bin/env python3
"""Scoped file snapshots. Verification and extraction never overwrite a project."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import uuid


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(p):
    path = Path(os.path.abspath(Path(p).expanduser()))
    require(path.resolve() == path, f"路径含符号链接，请使用真实路径 {path}")
    return path


def safe_name(name):
    p = Path(name)
    require(not p.is_absolute() and bool(p.parts) and '..' not in p.parts
            and str(p) == name and not re.search(r'[\x00-\x1f\\]', name),
            "请给出项目内的规范相对路径")
    require(not any(x.lower() in ('.git', '.ssh', '.aws', '.gnupg', 'credentials',
                                  'id_rsa', 'id_ed25519', 'secrets', '.netrc', '.npmrc')
                    or x.lower().startswith('.env') or x.lower().endswith(('.key', '.pem', '.p12'))
                    for x in p.parts), '拒绝常见敏感路径，请用项目专用的受保护备份')
    return p


def fingerprint(p, dest=None):
    """Stream stable regular files. Do not follow leaf symlinks."""
    h = hashlib.sha256()
    with os.fdopen(os.open(canonical(p), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
        first = os.fstat(src.fileno())
        require(stat.S_ISREG(first.st_mode), '只支持普通文件')
        for chunk in iter(lambda: src.read(1024 * 1024), b''):
            h.update(chunk)
            if dest is not None:
                dest.write(chunk)
        last = p.lstat()
        require((first.st_ino, first.st_dev, first.st_size, first.st_ctime_ns) ==
                (last.st_ino, last.st_dev, last.st_size, last.st_ctime_ns), '读取时文件发生变化')
        return dict(sha256=h.hexdigest(), size=first.st_size, mode=first.st_mode & 0o777)


def durable(f):
    f.flush()
    os.fsync(f.fileno())


def write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('xb') as f:
        f.write(data)
        durable(f)


def copy_one(src, out):
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with out.open('xb') as f:
        record = fingerprint(src, f)
        durable(f)
    return record


def git(root, *args):
    cmd = ['git', '--no-optional-locks', '--literal-pathspecs', *args]
    result = subprocess.run(cmd, cwd=root, capture_output=True, timeout=60)
    require(result.returncode == 0, f"Git {args[0]} 失败，未完成备份，退出码 {result.returncode}")
    return result.stdout


def git_info(root, names):
    require(Path(os.fsdecode(git(root, 'rev-parse', '--show-toplevel').rstrip(b'\n'))) == root,
            '指定目录不是 Git 根')
    diff = ['diff', '--binary', '--no-ext-diff', '--no-textconv', '--no-renames']
    return {
        'git_head.txt': git(root, 'rev-parse', '--verify', 'HEAD'),
        'git_branch.txt': git(root, 'rev-parse', '--abbrev-ref', 'HEAD'),
        'git_status.txt': git(root, 'status', '--short', '--branch', '--', *names),
        'git_diff.patch': git(root, *diff, '--', *names),
        'git_diff_cached.patch': git(root, *diff, '--cached', '--', *names),
        'git_untracked.txt': git(root, 'ls-files', '--others', '--exclude-standard', '--', *names),
    }


def create(root, files, *, label, parent=None, with_git=False, absent=()):
    root = canonical(root)
    names = [str(safe_name(name)) for name in files]
    missing = [str(safe_name(name)) for name in absent]
    scope = names + missing
    require(root.is_dir() and scope and len(scope) == len(set(scope)),
            '备份需要明确且不重复的 --backup-file 或 --new-file 范围')
    for name in names:
        require(canonical(root/name).is_file(), f"找不到原文件 {name}")
    for name in missing:
        require(not os.path.lexists(canonical(root/name)), f"计划新建的文件已经存在 {name}")
    metadata = git_info(root, scope) if with_git else {}
    base = canonical(parent or Path.home()/'.local/state/operation-log-guard/snapshots')
    require(not any((root/name) in (base, *base.parents) for name in scope), '备份目录与目标冲突')
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = datetime.now(timezone.utc)
    slug = re.sub(r'[^\w.-]+', '-', label, flags=re.UNICODE).strip('.-')[:32] or 'change'
    name = f"{now:%Y%m%dT%H%M%S.%fZ}_{slug}_{uuid.uuid4().hex[:12]}"
    final = base/name
    with tempfile.TemporaryDirectory(dir=base, prefix='.pending-') as tmp:
        staging = Path(tmp)/'snapshot'
        staging.mkdir(mode=0o700)
        rows = {n: copy_one(root/n, staging/'files'/n) for n in names}
        for n, data in metadata.items():
            write(staging/n, data)
        if with_git:
            require(git_info(root, scope) == metadata, 'Git 状态发生变化')
        doc = dict(schema='operation-log-guard/2', root=str(root), created_at=now.isoformat(),
                   label=label, files=rows, absent=missing,
                   git={n: fingerprint(staging/n)['sha256'] for n in metadata})
        write(staging/'manifest.json', (json.dumps(doc, ensure_ascii=False, indent=2)+'\n').encode())
        seal = fingerprint(staging/'manifest.json')['sha256']
        write(staging/'SHA256SUMS', (seal+'  manifest.json\n'+''.join(
            f"{v['sha256']}  files/{n}\n" for n,v in rows.items())+''.join(
            f"{h}  {n}\n" for n,h in doc['git'].items())).encode())
        verify(staging, seal)
        require(all(fingerprint(root/n) == r for n,r in rows.items()) and
                all(not os.path.lexists(root/n) for n in missing), '封存时原件已变化')
        staging.rename(final)
    return final, seal


def verify(folder, seal=None, extract=None):
    folder = canonical(folder)
    manifest = folder/'manifest.json'
    actual = fingerprint(manifest)['sha256']
    require(seal is None or actual == seal, '清单指纹不匹配')
    doc = json.loads(manifest.read_bytes())
    require(doc['schema']=='operation-log-guard/2' and (doc['files'] or doc['absent']), '空或未知快照')
    expected = {'manifest.json', 'SHA256SUMS'}
    lines = [actual+'  manifest.json\n']
    require(len(set(doc['absent'])) == len(doc['absent']), '新增文件清单重复')
    for n,r in doc['files'].items():
        path = folder/'files'/safe_name(n)
        current = fingerprint(path)
        require(current['sha256']==r['sha256'] and current['size']==r['size'], f"原件损坏 {n}")
        expected.add('files/'+n)
        lines.append(f"{r['sha256']}  files/{n}\n")
    for n in doc['absent']:
        safe_name(n)
        require(n not in doc['files'], '新增与原件范围冲突')
    for n,digest in doc['git'].items():
        require(safe_name(n).name==n and fingerprint(folder/n)['sha256']==digest, 'Git 附件损坏')
        expected.add(n)
        lines.append(f"{digest}  {n}\n")
    items = list(folder.rglob('*'))
    require(not any(p.is_symlink() for p in items) and
            {str(p.relative_to(folder)) for p in items if not p.is_dir()}==expected, '清单外文件或链接')
    require((folder/'SHA256SUMS').read_bytes()==''.join(lines).encode(), '校验表不匹配')
    if extract:
        require(seal is not None, '恢复演练必须提供记录中的 --sha256')
        target = canonical(extract)
        require(not target.is_relative_to(folder) and not target.exists(), '只允许快照外全新演练目录')
        target.mkdir(mode=0o700)
        for n,r in doc['files'].items():
            out=target/n
            rec=copy_one(folder/'files'/n, out)
            require(rec['sha256']==r['sha256'] and fingerprint(out)['sha256']==r['sha256'], '恢复演练不一致')
    return actual, doc


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--sha256',help='Trusted manifest fingerprint from the change record')
    parser.add_argument('--extract-to',type=Path,help='Stage private copies in a new directory only')
    args=parser.parse_args()
    try:
        digest, doc=verify(args.folder,args.sha256,args.extract_to)
        print(json.dumps(dict(manifest_sha256=digest, verified_files=len(doc['files']),
                              absent=doc['absent'], pinned=bool(args.sha256)),ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(1, f'校验失败 {exc}\n')
