# 检索说明

工具按中英文关键词、标题、目标、标签和原文排序。默认返回前三项。查询只读本地 Markdown，不执行项目脚本或启动服务。

## 来源和范围

- 每次至少指定一个 `--root`。仅读取 `docs/operations.md`、`docs/问题处理记录.md`，以及 `docs/` 下 `operations`、`问题处理记录`、`重要问题处理记录`、`重要问题记录` 四个目录直接包含的 Markdown 文件。跳过这些位置的符号链接。
- 重复 `--root` 可联查多个明确选定的项目。同一问题号在不同项目、不同目标分别显示。可加 `--target` 精确限定已标注的目标。
- `--stats` 给出覆盖与缺失引用。`--inventory --json` 列旧段落及位置。加 `--review` 只看尚未发现关联的计划。结果为零仅代表没有命中该规则。
- `--issue` 查询问题号、旧段落编号或经验卡。`--limit` 可取 1 到 100。加 `--json` 查看完整事件次序。用 `--raw` 查未经过案例合并的原文命中。
- 未找到日志、经验卡失效或读取失败时会提示并返回非零退出码。正常查询无匹配时返回空列表或无匹配提示。

## 旧文和新事件

旧文使用 Markdown 标题或独立成段的粗体标题。代码围栏里的标题跳过。旧记录的编号由本机文件路径、段落原文摘要和同文出现次序生成。单纯在前面新增不同段落不会改号。移动项目、改写段落或重排完全相同的副本可能影响编号。迁移时先保存原清单并核对新旧位置。

用 `--related` 在新事件中记录完整 `HIST-` 编号，随后可从旧段落反查。原文与同一证据目录有关联时仍需确认是否为同一次试验。备注不会覆盖上次已记录的处置状态。

## 可选经验卡

显式加 `--cards` 才会读取各项目的 `docs/cases.json`。卡片只引用本次能读到的日志。每个引用由相对 `docs/` 的文件名和一整行 UTF-8 原文的 SHA-256 组成，去掉换行，保留空格。每行都须唯一匹配，否则跳过该卡并产生警告。

以下是虚构项目的生成示例。先确保旧文确实支持结论，再从已核对的文件生成卡片。示例使用独占创建保护已有文件。

```python
from hashlib import sha256
import json
from pathlib import Path

docs = Path("docs")
line = "两次请求等待同一把锁，缩小持锁范围后复测通过。"
assert (docs / "operations.md").read_text(encoding="utf-8").splitlines().count(line) == 1
card = {
    "issue": "CASE-REFRESH",
    "title": "并发刷新超时",
    "lesson": "先看等待区间，再检查写入处理时间。",
    "limit": "只验证了两个并发请求。",
    "regression": "固定同步点，再运行两个客户端。",
    "refs": [{"file": "operations.md", "sha256": sha256(line.encode()).hexdigest()}]
}
with (docs / "cases.json").open("x", encoding="utf-8") as stream:
    json.dump([card], stream, ensure_ascii=False, indent=2)
```

检索结果会显示本地路径和摘要。不要将结果直接贴入公开讨论。
