# Operation Log Guard

Two local Codex skills for recording changes and finding the evidence behind earlier decisions. Python 3.10+, Linux, MIT. No database, model download or network service required.

一条问题记录往往跨过多次尝试。第一次修复可能失败，第二次只通过了隔离测试，后来才在另一台机器上部署。这两个技能把每次尝试的目标、证据和回退放回同一条时间线。

| 技能 | 用途 | 读写范围 |
| --- | --- | --- |
| [operation-log-guard](skills/operation-log-guard/SKILL.md) | 改动前保存选定原件，按事件追加 Markdown，验证备份并在新目录演练恢复 | 指定日志、私有快照及演练目录 |
| [ops-knowledge-rag](skills/ops-knowledge-rag/SKILL.md) | 查原文与后续结果，整理旧记录，发现尚未关联的改前线索 | 只读明确指定的项目 |

两个技能可以单独使用。检索采用本地关键词、标题、标签和原文定位，支持中文及英文关键词。历史记录保留在原处。每次读取时自动生成旧文视图。

## 安装

下载 Release 压缩包并解压，或克隆仓库。在包含 `skills/` 的根目录运行以下命令。它会跳过已经存在的同名技能。Python 脚本只用标准库，Git 附件功能另需 Git。

```bash
dest="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$dest"
for skill in operation-log-guard ops-knowledge-rag; do
  if [ -e "$dest/$skill" ] || [ -L "$dest/$skill" ]; then
    printf '已存在，跳过 %s\n' "$skill"
    continue
  fi
  cp -R "skills/$skill" "$dest/"
done
```

在新会话中试用这两句话。

> 请用 $ops-knowledge-rag 查缓存刷新超时的处理记录，区分已验证方案和后来回退的方案，给出原文位置。

> 请用 $operation-log-guard 为这次改动记录计划，只备份确认会修改的文件，验证后把结果写回同一个问题号。

## 两分钟演示

在仓库根目录运行。演示只在新建的临时目录中使用虚构的记录和文件，退出后保留该目录供检查。

```bash
set -eu
demo=$(mktemp -d)
mkdir "$demo/docs"
printf 'enabled=true\n' > "$demo/cache.conf"
log="$demo/docs/operations.md"
guard="$PWD/skills/operation-log-guard/scripts"
recall="$PWD/skills/ops-knowledge-rag/scripts/recall.py"
printf '## 刷新缓存修复前\n\n两个示例客户端同时等待。\n' > "$log"

python3 -IB "$recall" --root "$demo" --inventory --review
old=$(python3 -IB "$recall" --root "$demo" --inventory --json |
  python3 -IB -c 'import json,sys; print(json.load(sys.stdin)["records"][0]["history_id"])')

python3 -IB "$guard/append_issue_log.py" "$log" --repo-root "$demo" \
  --title '刷新超时' --issue CACHE-12 --target staging --state planned \
  --problem '并发请求等待' --analysis '比较持锁时间' --related "$old 复用并发条件" \
  --backup-dir "$demo/private" --backup-file cache.conf

python3 -IB "$guard/append_issue_log.py" "$log" --repo-root "$demo" \
  --title '复测未通过' --issue CACHE-12 --target staging --state failed \
  --verification '虚构的双客户端测试' --result '仍然超时'

python3 -IB "$recall" --root "$demo" --issue "$old"
printf '演示目录 %s\n' "$demo"
```

最后一条查询会列出原段落和新事件。追踪状态为 `failed`。存在后续记录只代表有了可查的处置依据。

## 使用边界

- [写入、备份与还原](skills/operation-log-guard/references/log-format.md)涵盖状态要求、日切和回退。还原演练只写新目录。
- [历史检索与经验卡](skills/ops-knowledge-rag/references/lookup.md)介绍日志位置、旧编号稳定范围、只读清单和带原文校验的卡片。
- 脚本会检查部分敏感路径和常见凭据格式。快照仍包含原文件，Git 附件可能包含旧内容，检索结果和日志会显示路径。仅在可信项目中运行，私有保存这些产物，公开前逐项检查。
- 记录不会授予执行操作的权限，也无法代替现场验收。项目原有流程和授权范围仍然适用。

## 测试

```bash
python3 -IB -m unittest discover -s tests -v
```

测试使用临时目录，覆盖敏感字段拒绝、篡改检查、只读检索、历史关联、并发追加、跨项目隔离及可选的 Git 快照。

## License

[MIT](LICENSE)
