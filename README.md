# Reels Packager

面向真人口播的 Codex Skill。按每条视频的内容设计分镜、剪气口、排原语言字幕、制作动效和混音，输出 1080 × 1920 的 9:16 MP4。

剪辑时可在全屏、角落动态头像、画中画和分屏间切换。手机预览中讲者清晰可辨的时长至少占 60%。脚本负责抽帧、切分原声、合成和校验，听写与分镜由具备原生视听能力的模型完成。

## 安装

在 Windows PowerShell 中运行。若安装目录已经存在，请先确认它是否是该仓库的本地副本。

```powershell
$Skill = Join-Path $HOME '.codex\skills\reels-packager'
git clone https://github.com/chinaxay44-ansei/reels-packager.git $Skill
python -B -X utf8 "$Skill\scripts\runtime.py" doctor
```

需要 Git、Python、FFmpeg 和 ffprobe。字体已经随仓库提供。若环境检查提示缺少 Python 依赖，按[环境说明](references/workflow.md)配置一套共享环境。需要制作三维镜头时可选用 Blender。

## 在 Codex 中使用

打开视频所在文件夹，在能查看图片和听取音频的会话中调用 `$reels-packager`。例如可以直接发送下面任一句。

> 用 $reels-packager 只剪当前文件夹的第一条口播。保留原语言，讲产品时把真人放在角落，关键反问切回全屏。

> 用 $reels-packager 剪完当前文件夹剩余的口播。按内容分别设计风格，最多六路滚动并发，已有成片跳过。

独立会话需要当前环境提供对应能力。批处理共用依赖，默认最多同时运行两个重渲染任务。成片写入原片目录下的 `Reels 成片`，中间文件留在 `.reels-work`。

[Skill 入口](SKILL.md) · [分镜与人物布局](references/direction.md) · [批量调度](references/dispatch.md) · [单片工作流](references/workflow.md)
