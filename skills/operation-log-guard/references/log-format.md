# 记录和恢复

在可信项目中使用 Python 3.10 以上版本。先把 `GUARD` 指向本技能的 `scripts` 目录，`PROJECT` 指向真实项目根。下面的名称和数据均为虚构示例。

## 写入前

```bash
LOG="$PROJECT/docs/operations.md"
python3 -IB "$GUARD/append_issue_log.py" "$LOG" --repo-root "$PROJECT" \
  --issue CACHE-12 --target staging --state planned --title '缓存刷新超时' \
  --problem '同一条目并行刷新时第二个调用超时' \
  --analysis '固定两个客户端，在写入前暂停一次，观察锁等待' \
  --backup-file src/cache.py --new-file tests/test_refresh.py
```

- `--backup-file` 可重复，使用规范的项目内相对路径。`--new-file` 只登记尚不存在的文件。仅备份选定范围内的普通文件。已有 HEAD 的 Git 根可加 `--git-backup` 保存限定范围的状态、差异和未跟踪清单。
- 备份默认位于 `~/.local/state/operation-log-guard/snapshots/`，也可用 `--backup-dir` 指向私有目录。清单包含路径，原件和补丁不脱敏。避免备份含凭据的文件。勿将日志、恢复目录或备份发布到公开仓库。
- `--layout auto` 发现与日志同名的无扩展名目录时自动按日写入。可显式选 `daily` 或 `single`。默认 UTC，可用 `--timezone` 指定 IANA 时区。配套检索支持 `docs/operations.md` 和 `docs/问题处理记录.md` 两种入口及对应日切目录。
- 使用回执里的 `LOG_FILE`、`ISSUE` 和 `EVENT` 查回。调用失败时先核对已有记录和快照，再决定是否补写。追加使用文件锁，外部编辑器可能不遵守该锁。

## 还原演练

核对本次回执中的 `BACKUP` 或 `GIT_BACKUP` 和 `SHA256`。演练目录必须尚不存在，且在快照外。切勿直接执行日志里的文本。

```bash
python3 -IB "$GUARD/snapshot.py" "$BACKUP" --sha256 "$SHA256" --extract-to "$DRILL"
```

确认文件已还原到独立目录。快照保留内容和部分模式信息，演练不自动恢复 ACL、属主、数据库状态或服务状态，也不会删除已登记的新增路径。正式回退前要检查其后发生的改动。

## 写入结果

```bash
python3 -IB "$GUARD/append_issue_log.py" "$LOG" --repo-root "$PROJECT" \
  --issue CACHE-12 --target staging --state verified --title '并发刷新回归' \
  --version demo-2 --kind '隔离测试' --action '缩短持锁区间' \
  --verification '同一输入并行请求 20 轮' --result '全部在预算内，未做生产验证' \
  --evidence '测试报告中的 refresh 用例' --regression '并行刷新并注入失败'
```

| 状态 | 记录要求 |
| --- | --- |
| `note` | 补充说明，保留最近一次正式状态 |
| `planned` | 问题、判断和拟验证的条件 |
| `reproduced`、`diagnosed` | 前者写类型、验证和证据，后者写已证原因及证据 |
| `candidate`、`failed` | 候选写实际形成的内容，失败写结果及证据或验证过程 |
| `verified`、`deployed` | 版本、类型、验证、结果和证据 |
| `accepted`、`rolled_back` | 同上，另记经验和回归条件 |
| `superseded`、`retired` | 前者记结果、下一步和证据，后者记结果、经验和回归条件 |

除备注外需提供 `--target`。每条至少填写问题、判断、处理、结果或原因之一。用 `--rejected` 记反例，`--residual` 记限制，`--related` 写原文编号与取舍理由。替代方案可用 `--supersedes` 指向旧问题，但旧记录的状态仍需按事实单独追加。

重大变更用 `--risk major`，说明已有授权范围 `--approval`，同时创建快照或用 `--rollback` 与 `--rollback-sha256` 引用经核实的材料。外部单文件只验证摘要，仍需自行确认适用性。
