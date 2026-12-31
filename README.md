# 混剪工作台 · mixcut-workbench

文案到竖屏成片的本地工作台：文案 → 口播 → 素材扫描 → 素材描述 → 分镜 → 封面 → 成片。

渲染全部由本地代码完成（Pillow + ffmpeg），不依赖剪映工程。AI 只参与两个环节：
看素材缩略图写语义描述、按描述给分镜配素材，通过 MCP 工具读写。

支持多素材库：木工、酒类各建一个库，索引和标签互不干扰；同一库可以出多条片。

## 环境要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11（依赖系统字体与 Media Foundation 编码） |
| Python | 3.10+ |
| ffmpeg | 需要 `ffmpeg` 和 `ffprobe`，装剪映自带一份，或自行安装完整版并加入 PATH |
| 网络 | 仅「生成口播」需要联网（edge-tts），其余离线 |

ffmpeg 不在 PATH 时用环境变量指定：

```bat
set FFMPEG=C:\ffmpeg\bin\ffmpeg.exe
set FFPROBE=C:\ffmpeg\bin\ffprobe.exe
```

## 安装与启动

```bat
git clone https://github.com/jianghai-q/mixcut-workbench.git
cd mixcut-workbench
pip install -r requirements.txt
python server.py
```

终端打印 `READY http://127.0.0.1:8780` 后打开该地址。8780 被占用会自动顺延。

Windows 也可以直接双击 `启动工作台.bat`：它优先用装了依赖的虚拟环境，没有就用系统 `python`，启动后自动打开浏览器；如果服务已经在跑，只打开页面，不会起第二个。

## 页面流程

| 页签 | 做什么 |
|---|---|
| 1 · 文案与口播 | 贴文案、选音色生成口播，或上传自己的录音；拆短句、算时码 |
| 2 · 素材 | 添加一个或多个素材文件夹，扫描出清单与四宫格缩略图；每个目录可单独重扫或移除 |
| 3 · 素材描述 | 每条素材的 what / fit / note / 五维标签，可搜索、筛选、编辑 |
| 4 · 分镜 | 默认一句一画面；右侧可拆几刀、与下一段共用（合并后可一键拆开）；再配素材（弹窗里可直接上传本地原图）；「修剪片段」可看原片拖入出点 |
| 5 · 封面 | 标题/副标题/角标各有颜色、渐变、描边、背景底板、阴影；拖动或一键居中摆位置；选图可上传本地原图；保存为 `out/cover.png` 或单独导出 PNG |
| 6 · 成片 | 叠字幕、混口播与 BGM、可选封面片头，输出 1080×1920 |

上传的音频没有词级时间戳，算时码只能按停顿估算每句起点（实测中位差 0.15 秒，个别句子可能更大）。
要帧级精确就用「生成口播」，TTS 会返回逐词边界。

## 素材库与标签

- **库** = 一个或多个素材目录 + 一份描述索引 + 一套标签词表；库之间完全隔离
- 素材按 12 位 id（路径 + 大小 + mtime）标识，不同目录的同名文件互不干扰；素材可在页面上手动删除
- **项目** = 一条片子，绑定一个库；同一个库可以出多条片，不用重复扫描和写描述
- 顶栏「＋ 新建库」可建空库，或复制现有库的词表；切库后 4/5/6 页只显示该库的内容
- 标签固定五个维度：场景、主体、动作、景别、质量。词表按库独立，在素材描述页的「标签词表」里增删
- 素材描述页与选素材弹窗支持场景描述检索（输入一句话按相关度排序返回最匹配的 30 条）、文件名搜索、五维筛选、分页加载
- 换素材弹窗按当前画面的 `scene / clue` 抽关键词推荐，并标出「本片用过 N 次」
- AI 写标签时只能选词表里的词，词表外的会记为待确认，不会污染筛选

## MCP

`mcp_server.py` 是标准 MCP 服务，暴露 8 个工具：

| 工具 | 作用 |
|---|---|
| `read_workbench` | 读文案与逐句表 |
| `fill_scenes` | 批量写每句的画面内容与素材线索 |
| `read_media` | 列出素材与四宫格缩略图路径，`only_missing` 只取未写的 |
| `write_media_desc` | 写素材描述 `{id, what, fit, note, tags}`，tags 受当前库词表约束 |
| `read_shots` | 读分镜表与素材索引；`only_shot=n` 只看单个画面（不附索引） |
| `fill_shots` | 给分镜配素材 `{n, media, src_in, note, trans}` |
| `search_media` | 按场景描述纯词级召回素材（返回 id / what / 四帧拼图路径），供 agent 看图筛选 |
| `set_shot_candidates` | 把筛选出的候选写进某画面；用户在工作台「更换素材」顶部「AI 候选」里点选 |

换素材时直接对 agent 说，例如「分镜 5 换成孩子们围在一起做木工的场景」：agent 会 `search_media` 多轮换词召回、看四帧拼图挑 3–6 条，再 `set_shot_candidates` 写入；分镜表该画面出现「有候选 N」，点「更换素材」顶部即可点选替换。

配置示例（Claude Desktop `claude_desktop_config.json`，WorkBuddy 写 `~/.workbuddy/mcp.json`）：

```json
{
  "mcpServers": {
    "mixcut-workbench": {
      "command": "python",
      "args": ["C:/path/to/mixcut-workbench/mcp_server.py"]
    }
  }
}
```

## 数据与代码分离

仓库只含代码。运行时数据全部在 `libraries/` 和 `projects/`，已写入 `.gitignore`：

```
libraries/<库 id>/
  library.json      名称、素材目录、词表、别名
  scan_result.json  素材清单
  media_index.json  描述与标签
  sheets/           四宫格缩略图
projects/<项目 id>/
  project.json      绑定的库
  doc.txt  sentences.json  shots.json
  cover_config.json  subtitle_style.json
  out/  audio/  clips/  segs/  subs_png/
```

换机器时把这两个目录一起拷过去，文案、分镜、描述、标签和成片都在。

## 更新

```bat
git pull --ff-only
pip install -r requirements.txt
```

重启 `server.py` 生效。或直接运行 `python update.py`，它做同样两件事，不触碰数据文件。

## 版本

版本见 `VERSION`，变更见 `CHANGELOG.md`。语义化版本：

- 修 bug、不动数据结构：`0.1.x`
- 加功能、结构向后兼容：`0.x.0`
- 结构不兼容：升主版本，`CHANGELOG.md` 写迁移说明

## 目录结构

```
server.py        本地 HTTP 服务与页面接口
index.html       全部前端（单文件）
store.py         素材库与项目目录、当前上下文、旧数据迁移
render.py        成片合成：单趟 filter_complex + 字幕 + 混音
media.py         素材扫描、探测、抽帧、分镜切分与校验
subs.py          句子断行与时间轴
subimg.py        字幕渲染（颜色/描边/阴影/背景）
cover.py         封面渲染（文字元素：渐变/描边/底板/阴影、自由定位）
mcp_server.py    MCP 服务
update.py        拉取更新并检查依赖
启动工作台.bat   Windows 双击启动，自动开浏览器
```

## 常见问题

**提示「没找到 ffmpeg / ffprobe」**
装完整版 ffmpeg 并加入 PATH，或设 `FFMPEG` / `FFPROBE`。

**编码器报错**
`render.py` 启动时实测 `h264_nvenc → qsv → amf → libx264 → h264_mf`，用第一个可用的。
全都失败就换带 libx264 的完整版 ffmpeg。

**竖拍视频被当成横屏**
依赖 `pymediainfo` 读旋转角；装不上时用完整版 ffprobe，或先把素材转正。

## 许可

暂未声明开源许可证，公开可读，使用前请联系作者。
