# 排队与独立会话

以下示例用 PowerShell。在主会话执行，`$S` 表示本技能的脚本目录。其他系统替换 Python 启动命令和路径即可。工具以 UTF-8 读写 JSON，原片名称不能做去空格、补零、逗号换点等改名。

```powershell
$env:PYTHONUTF8='1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$S = Join-Path $HOME '.codex\skills\reels-packager\scripts'
$R = (Get-Location).Path
python -B -X utf8 "$S\runtime.py" --root $R doctor
python -B -X utf8 "$S\batch.py" start $R --limit 6 --dry-run
```

1. 核实 `$R` 为用户指定文件夹，检查预选名单。只枚举根目录原片，按数字自然排序。根目录已有 “ - Reels V2” 和 `Reels 成片` 内的同名成片均跳过。自定义交付目录、手写改名或混入其他素材时，先确认对应关系，改用精确点选。预览不会抽帧、试听或启动后面的原片。
2. 用下列一种方式确定名单。`--limit`、`--all` 和 `--only` 互斥。`--slots` 默认六，按实际并行能力可降低。不要因为可并发六个就自动做六个。无任务时 `batch` 为 null，结束即可。
3. 保存返回的 `batch` 路径。恢复中断时读取对应 `.reels-work/<批次>/queue.json` 和 `status`，不要重新 start 另一个相同批次。

```powershell
# 总共六条，最多同时六条。若要求处理全部，单独把 --limit 6 替换成 --all
$b = python -B -X utf8 "$S\batch.py" start $R --limit 6 --slots 6 | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $b.batch) { return }
$B = $b.batch
$next = python -B -X utf8 "$S\batch.py" claim $B | ConvertFrom-Json
$next.launched
```

仅做指名原片时，替换上面的 start 行，示例如下。若是新片，省去 `--revision V3`。已交付文件保留，显式修订选下一个空闲的版本号。

```powershell
$b = python -B -X utf8 "$S\batch.py" start $R --only '14  1.1.mp4' --revision V3 --slots 1 | ConvertFrom-Json
```

## 领片与补位

- `claim` 返回此刻新领取的任务，每个有独立的 `work` 和 `job.json`。`--count 1` 可只领一条。只给有空的执行者领取，主会话自己剪一条时也占一个名额。跨进程领片有文件锁，同一根目录各批次合计最多六个在办任务。
- 用户明确要求分别开会话且有相应工具时，用 Codex 桌面会话工具按 `launched` 开独立会话，保存每个任务对应的 ID，留在同一项目。用等候和读取会话工具跟进，禁止 GUI 操作。按工具指令返回必要的会话信息。只在用户请求的并发范围内分发。不能开独立会话时仍使用不同工作目录，主会话交错处理听写、素材和渲染，说明实际并发方式。
- 交给执行者的消息包含以下内容，替换括号内的信息，并附本次参考及用户最新约束。不得把密钥写进会话模板、脚本或输出。

> 用 $reels-packager 只完成这一个已领取的工作目录「绝对路径」。原片和目标路径以 job.json 为准。你是单片执行者，不能再领片、开会话、处理相邻文件或总结技能。用模型自己观看和听写，禁止外部听写、本地识别模型和 Computer Use。保留原语言、原声和 9:16，大字，真人出镜至少 60%，无默认渐变。可以把同步的动态角落头像或画中画与全屏口播穿插使用，保证在手机上看得清。按内容独立决定镜头。此片可探索「独立创意方向」。共用 runtime 和素材库，所有可写内容都留在本任务目录。按 workflow.md 复听和复看后运行 publish，再报告成片路径、时长、出镜比例、任何语音修复及验收记录。

- 某一条已发布且 `status` 显示 `done` 与 `verified=true` 时，在确有待办的滚动批次中马上再 `claim` 填补空位，不必等整组。总数有限的批次永远不要另起一批来补。`claim` 只发放已冻结的名单，不会自动扫描新文件。失败或执行者掉线时先看日志和现存文件，优先沿用原工作目录继续。确定已停的任务才可 `release 工作目录 --retry` 换目录重新领取。新领后旧目录不可发布。
- 用户改为“做完这批就停”时，执行 `stop` 冻结待办，让范围内的在办任务收尾。若新上限小于已在办数量，在外围立即中止超出范围的执行者和相关渲染，确认停妥后对对应工作目录执行 `release`。`stop` 本身不会杀掉运行中的进程。
- 对于 `blocked` 或 `verified=false`，检查源文件或目标是否在处理中有变化。保留现有文件，核实后再按用户指定版本单独处理。不要自动覆盖。

```powershell
python -B -X utf8 "$S\batch.py" status $B
# 用户要求停止补位时才执行
python -B -X utf8 "$S\batch.py" stop $B
```

## 共享资源

每条共用同一套解释器、FFmpeg、字体和只读素材。每个工作目录单独读写时间轴、生成图、音轨和成片。`runtime.py heavy` 与 `runtime.py tool` 共用每用户两把重渲染锁。可用内存低于约 1.8 GiB 或读不到内存数据时只开放第一把锁，不强制结束已在渲的任务。Blender 与总合成共用名额，按顺序分别调用，避免嵌套。每个 FFmpeg 实例只用少量线程。只缓存常用静态图、字形和小尺寸循环动画，逐帧推送，不把全片无压缩帧或大图序列常驻内存。
