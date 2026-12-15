# 单片工作流

## 环境和原片

`$W` 是 `batch.py claim` 分配的绝对工作目录，每次运行先核对其中 `job.json`。不要在生成目录单独启动新批次。以下 PowerShell 假设技能安装在默认目录。

```powershell
$env:PYTHONUTF8='1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$S = Join-Path $HOME '.codex\skills\reels-packager\scripts'
Set-Location -LiteralPath $W
$j = Get-Content -Raw -Encoding UTF8 -LiteralPath .\job.json | ConvertFrom-Json
$R = Split-Path -Parent $j.source
python -B -X utf8 "$S\runtime.py" --root $R doctor
python -B -X utf8 "$S\runtime.py" run "$S\media.py" prepare $W
```

`doctor` 检查 FFmpeg、ffprobe、可选 Blender、Python 媒体包及 RAQM，自动复用已验证的环境，缓存的解释器指针每次检查有效性。可设 `REELS_PYTHON` 指向一个已有解释器。没有可用环境才在主会话一次性建立共享环境，例如 Windows 下使用 `python -m venv --system-site-packages "$env:LOCALAPPDATA\reels-packager\venv"`，用该环境安装缺失的 `numpy scipy soundfile av pillow opencv-python-headless`，复测 RAQM。源片和目标语言都无需下载识别模型。运行时脚本使用当前工作目录，自动把技能脚本加入 Python 搜索路径。

- 看 `overview.jpg`，按拍摄实际确认朝向、头部位置和光线。需要更密的帧时用 `python -B -X utf8 "$S\runtime.py" run "$S\media.py" frames $W 0 2 4 9`，读取 `close.jpg`。传入的是源帧号，不能超过 `meta.json` 的帧数减一。
- 用模型直接听完 `listen/index.json` 对应的 WAV。优先使用环境原生媒体通道，例如下方 Node REPL 代码，每次选几段，直到听完。重叠部分去重，正文按每段实际 `start` 还原到原片时间。无音频返回时检查输出类型、缩短片段或重连原生通道，不能用命令行转录代替听写。`voice.wav` 是与视频起点对齐的 48 kHz 单声道人声工作副本。
- `quiet.json` 是低电平候选区间，单位秒。它无权判定词界、犹豫或断句。用 FFmpeg 截取候选点前后一起听，确认起音和尾韵再剪。弱辅音、否定词、数字、方言连读要跨段复听。听到重复半句时，选一次完整自然的表达。
- `clock=last_pts_only` 表示末帧单独错一帧，核实末尾听感后按实际帧数输出。`clock=trim_last_frame` 表示仅最后一帧偏离固定节奏且无法确定应归入哪个时刻。看末尾逐帧图、听尾音并对比 `tail_pts_frames` 和 `tail_audio_end_sec`。如果末帧已无有效信息，可在 `drop` 显式排除末帧，如 `[(n-1,n)]`。确保保留原有尾音。若最后的声画仍有内容，先按真实时码归一化工作副本。`clock=normalize_first` 时先将可变帧率或跳时码源片按实际时间重采样到合理恒帧率的工作副本，保留同步原声，再按副本重新提帧标词。HDR 先做经抽帧确认的 SDR 色调映射。勿粗暴改原片帧率。用其他合成工具时同样保留源片与成片时间映射。

```js
// 在 node_repl 的原生运行环境内执行。每次取 2 至 4 段，调整起点。
const w = String.raw`实际工作目录`
const fs = await import('node:fs/promises')
const path = await import('node:path')
const folder = path.join(w, 'listen')
const spans = JSON.parse(await fs.readFile(path.join(folder,'index.json'),'utf8'))
for (const v of spans.slice(0,3)) {
  nodeRepl.write([v.start,v.end])
  const b = await fs.readFile(path.join(folder, v.file))
  await nodeRepl.emitAudio('data:audio/wav;base64,'+b.toString('base64'))
}
```

## 单一时间轴

按实际口播写独立的 `edit.py`，脚本库提供底层操作。支持自选后期工具，最终仍按下一节验证。片段均为整数帧 [起点, 终点)，从 0 起算。先分开手工记录源片字幕和需要的动作，再统一映射到片内帧。

| 接口 | 用途 |
|---|---|
| `from reel import Edit, fit, encode, SR` | 时间轴、裁切、流式编码、采样率 |
| `e=Edit(drop=cuts, hold=tail)` | 删除源帧区间并附加尾帧。也可以用 `take=segments` 代替 drop，按给定顺序重排，如把后面的真实问句放到片头 |
| `e.n, e.moving, e.rate, e.samples` | 成片总帧数、去尾帧数、精确帧率、混音样本数 |
| `e.locate(i), e.map_range(a,b)` | 源帧或区间映射至一个或多个成片位置，已删内容返回空列表 |
| `e.voice(fade_ms=10)` | 拼接单声道人声，默认接点约 10 ms 交叉淡化。原片先有硬静音时按实际回听调整。语尾被切时先恢复相邻帧 |
| `e.sample(k)` | 成片帧号换算到 48 kHz。非整数帧率也从绝对起点四舍五入，避免每帧累计误差 |
| `fit(im, anchor=(.48,.37), at=(.5,.32), zoom=1.16)` | 按输入归一化锚点和输出目标重构画面，优先关注眼线，裁切在原画范围内 |
| `from graphics import inset` | `inset(frame, live, (x,y,w,h), focus=(eye_x,eye_y), span=crop_w, eye_y=.44, radius=r, rim=sw, rgb=(R,G,B))` 取当前帧清晰的 BGR 原声讲者，放入成片指定矩形。focus 是原片双眼中点，span 是原片裁切宽度，eye_y 是双眼在小窗中的相对高度。正方形半边长圆角为正圆，rim 为可选内描边像素。参数按镜头实测。 |
| `from graphics import line, sprite, stamp` | `line` 整行塑形，`sprite` 读现成透明道具或图集单元，`stamp` 将预乘透明图层以中心点合成到 BGR 画面，可传 scale、angle、opacity |
| `e.plan(hidden, screens=keyframes)` | 写 `plan.json`，传成片里真人不可见的所有区间，尾帧自动扣除，关键帧由创意和风险点决定 |
| `encode(e, paint, language='ara')` | 默认从 `mix.wav` 配音轨。paint 接收成片帧号、源帧号、源画面，返回 1920×1080×3 的 uint8 BGR 数组。语言码依实际素材而定 |

例如使用 `line('كل شهر',114,'#123E38',weight=845)`。西文数字另排 `line('30%',126,'#0E6861',file='number.ttf',direction='ltr',language='en')`。传入 `stamp(frame,sprite_img,x,y)`。查可见包围框，避免给字母逐个加动画而断开连字。内置 Alexandria、Cairo、数字字体可跨会话复用，其他文字体系用合适字体的绝对路径。

自行创作配乐和拟音或选合适的声音，给语音留频段、动态和空白。最终混音用 `soundfile.write('mix.wav', mix, SR, subtype='PCM_24')`，数组为 `(e.samples,2)`。高频字尾需确认没被支付音、金币和转场盖住。优先在人声清楚的前提下控制整片响度和真峰值，本批参考约 −16 至 −14 LUFS、峰值低于 −1 dBTP。

### 角落真人小窗

在 `paint(k,ix,im)` 内保留未经文字遮挡的 `im`，合成好主画面后使用 `inset`。例如原片双眼中点在 (753,1000)，头部宽约 440 像素，要在左上角保留肩膀与头饰，可先试 `inset(frame,im,(68,246,344,344),focus=(753,1000),span=620,eye_y=.46,radius=172,rim=4,rgb=(250,245,232))`。移动人物要按关键帧平滑调整 focus，构图到边时检查裁切。图解在右边时可用左侧小窗，图解满幅时可用上下分屏或短暂纯素材镜头。看整段预览后确认遮挡、嘴型、切入切出的位置。小窗移出或淡入期间无法辨认时计入 hidden。不要把示例尺寸或边框写死到每条成片。

## 渲染、复核和交付

```powershell
python -B -X utf8 "$S\runtime.py" heavy .\edit.py
python -B -X utf8 "$S\runtime.py" run "$S\media.py" verify $W
```

Blender 等单独重任务用 `runtime.py tool <可执行程序> <参数>`。verify 已在内部领一次渲染锁，外层必须用 run。用其他软件输出时工作文件同样命名为 `master.mp4`。编解码建议 H.264、yuv420p、BT.709、方形像素、CFR、faststart，AAC 48 kHz 双声道。`plan.json` 可以手写，最小示例如下，数值仅用于展示格式。

```json
{"frames":300,"fps":"25","speaker":[[0,120],[175,293]],"checkpoints":[0,94,211],"master":"mix.wav","screens":[0,4,93,94,120,174,175,211,260,299]}
```

`speaker` 是成片时间轴上讲者可辨的有序非重叠区间。`checkpoints` 标记需和混音母带交叉比对的剪点。若使用其他软件且无独立母带，省去 `master`，不会得到采样级对齐结论，需单独检查音画同步。已交付后的单独复验可使用 `runtime.py heavy "$S\check_reel.py" 成片路径 --plan .\plan.json --report .\recheck.json --sheet .\recheck.jpg`。

查看 `proof.jpg`，按需要从真正的 MP4 再提取疑点帧。按照前面的原生播放方法，换成 `listen-final` 复听编码成片，重点听每个剪口前后和末词。`audit.json` 记录全程时间戳、流规格、响度、可疑帧、出镜比例核算及母带相关性。采样级一致只代表编码前后的音频对齐，原始口型仍须结合画面核实。修正后重新运行 verify。最后由执行者按下面的方式交付。

```powershell
python -B -X utf8 "$S\batch.py" publish $W --note '本条画面设计与实质性修复的简短说明'
```

发布命令仅将经过校验的本地文件落到 `Reels 成片`，核对交付哈希，写 `done.json` 并释放队列名额。命令不连接社交平台。
