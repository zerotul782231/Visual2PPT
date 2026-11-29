> [前排提醒]：该项目及以下内容，为我大学生某项大作业，本人实力有限且很菜，不足之处还请多多海涵，也欢迎各位大佬们提issues和pr喵。

<img src="docs/assets/readme-illustration.jpg" alt="前排提醒插图" width="300">

# Visual2PPT

用视觉参考制作可在 WPS 二次编辑的 PPTX。提供具体视频或图片时，默认复刻原画面中的文字、内容和版式。文字和可识别的几何、表格、图表尽量重建成原生对象，复杂图像可作为独立裁图。也可以明确选择改编，用新内容制作幻灯片。

[English quickstart](README.en.md) · [项目文档站](docs/index.html) · [静态样稿](docs/assets/visual2ppt-demo.pptx) · [DFS 关键帧样稿](docs/assets/dfs-video-sample.pptx) · [DFS 全稿](docs/assets/dfs-video-demo.pptx)

## 快速开始

准备 Windows、Python 3.11 或 3.12、Codex 和 WPS 演示。下面的静态示例以明确指定的资料和参考图进行改编。安装依赖时需要下载 Python 包，构建基础示例可使用本地素材。

1. 在本地仓库根目录打开 PowerShell，创建 Python 环境并安装一个仓库级技能。

   ```powershell
   python --version
   python -m venv .venv
   $visualPython = (Resolve-Path '.\.venv\Scripts\python.exe').Path
   $skillParent = Join-Path (Get-Location) '.agents\skills'
   $visualSkill = Join-Path $skillParent 'visual-to-ppt'
   if (Test-Path -LiteralPath $visualSkill) { throw '请先备份或移出同名技能。' }
   New-Item -ItemType Directory -Path $skillParent -Force | Out-Null
   Copy-Item -LiteralPath '.\skills\visual-to-ppt' -Destination $skillParent -Recurse
   & $visualPython -m pip install -r (Join-Path $visualSkill 'requirements.txt')
   $visualCli = Join-Path $visualSkill 'scripts\visual2ppt_cli.py'
   & $visualPython -X utf8 -B $visualCli doctor
   ```

   也可以将版本化技能 ZIP 解压到同一个 `.agents/skills/` 目录，代替复制步骤。目录结构应为 `.agents/skills/visual-to-ppt/SKILL.md`。在该仓库打开 Codex 后用 `$visual-to-ppt` 选择技能。[Codex 技能发现路径](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

2. 生成课程演示素材。用尚不存在的目录名保存每次演示。

   ```powershell
   & $visualPython '.\examples\make_demo.py' '.\demo-run' --inputs-only
   ```

3. 在 Codex 中发送以下提示。

   > 用 $visual-to-ppt，使用本仓库 .venv\Scripts\python.exe。明确采用改编模式，设置 change_scope 为 within_slide。以 demo-run/brief.txt 为内容，参考 style-reference.png，使用 illustration.png 制作三页可编辑 PPTX。保留原生文字、形状、两类图表和表格。把文件保存到 demo-run 并给我实际路径。

   打开 Codex 返回的 `versions/vNNN/deck.pptx`。在 WPS 试改文字、表格单元格和图表数据。文件显示 `needs_wps` 时，表示已完成结构检查，待 WPS 实看。

## 用固定草稿复现

用同一个 CLI 编译附带草稿，适合检查安装及复现对象结构。

```powershell
& $visualPython '.\examples\make_demo.py' '.\demo-fixed'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' prepare '.\demo-fixed\request.json'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' build '.\demo-fixed\draft.json'
```

固定稿输出为 `demo-fixed/versions/v001/deck.pptx`。每次成功构建写入新版本。对首次运行或不同草稿，可以用 `inspect-layout` 检查几何，以 `status` 查看发布状态。

## 复刻或改编视觉参考

具体图片可以直接作为复刻来源。在新建纯复刻项目中，另给的目标资料不会进入成稿。具体视频须先制作可编辑的关键帧样稿，再批准对应版本才能继续。将 FFmpeg 和 ffprobe 加入 PATH。生成下面的参考视频还需要带 `libx264` 编码器的 FFmpeg。

### 项目设置

新建具体图片或视频项目默认采用以下偏好和素材设置。可将这些字段写在 `request.json` 顶层，与 `title`、`sources` 同级。视频复刻须保留关键帧审批。

```json
{
  "presentation_preferences": {
    "priority": "fidelity_first",
    "change_scope": "replicate_only",
    "animation": "none",
    "keyframe_count": "auto"
  },
  "asset_policy": {
    "allow_source_crops": true,
    "allow_web_images": false,
    "allow_ai_images": false
  }
}
```

需要用新资料时，显式设置 `change_scope`。可选 `preserve_layout` 保留布局、`within_slide` 调整页内对象，或 `restructure` 调整页序和章节。以文字描述风格时，可继续配合内容资料走常规创作流程。

`keyframe_count` 默认为 `"auto"`，通常选 3–8 个有代表性的画面，总稿只有一两页时按总页数选。需要固定页数时，可设为 3–8 之间的整数，例如 `"keyframe_count": 5`。每个选中的画面对应一张样稿。候选画面不足时，可以补抽或指定更多时间点。

三个素材开关均可省略。获准的源画面裁图可以使用，网页图片与 AI 生图默认关闭。纯复刻流程禁用 AI 生图。改编时可按项目开启，在使用前核对来源和许可，对生成图保留可见标记。[视频工作流](skills/visual-to-ppt/references/video-template-workflow.md)

### 复现公开 DFS 课件

英文 DFS 课件是显式改编示例，使用 `quality_first`、`within_slide` 和 `explanatory`。自制参考视频第 1、4、7 秒对应三个样稿页面。三个素材开关均显式关闭，教学内容由原创原生对象组成。可按以下步骤重建。[参考视频](docs/assets/dfs-reference.mp4)

1. 从仓库根目录创建一个新的项目目录。

   ```powershell
   $videoProject = '.\video-run'
   & $visualPython '.\examples\make_video_demo.py' sample $videoProject
   ```

   此命令生成 `dfs-reference.mp4`、`request.json`、`keyframes.json` 和 `dfs-sample.pptx`，并准备来源记录。

2. 用 WPS 打开 `video-run/dfs-sample.pptx`。比对参考视频和三张样页，检查版式和原生对象。放映时核对第 2 页经一次点击显示 `Next visit: E`。把同一个版本按页导出为 PNG，例如 `video-run/sample-wps/Slide1.png` 至 `Slide3.png`。

   ```powershell
   $sample = & $visualPython -X utf8 -B $visualCli --project $videoProject register-keyframe-sample (Join-Path $videoProject 'dfs-sample.pptx') (Join-Path $videoProject 'keyframes.json') --preview-dir (Join-Path $videoProject 'sample-wps') | ConvertFrom-Json
   $sample | Select-Object sample_id, deck_sha256, pages
   ```

   登记记录包含原始帧 ID、时间、对应样稿页及哈希。发给确认者的样稿应与登记的版本一致。已编辑的副本需要重新导出并登记。

3. 明确确认这一版本后，用登记返回的样稿 ID 和 SHA-256 执行批准，再运行适配。

   ```powershell
   & $visualPython -X utf8 -B $visualCli --project $videoProject approve-keyframe-sample $sample.sample_id --sha256 $sample.deck_sha256
   & $visualPython '.\examples\make_video_demo.py' adapt $videoProject $sample.sample_id
   ```

   `video-run/dfs-final.pptx` 原样复用三张批准页并追加两页，`video-run/reuse-report.json` 保存复用核对结果。用 WPS 重新打开全稿，核对原生对象、版式和演示播放。自有视频项目可用 `start-keyframe-adaptation <sample-id>` 取回批准样稿的路径和回执，再从副本接续制稿。视觉参考、展示偏好或素材许可发生变化时，先登记并确认新的样稿。[关键帧项目契约](skills/visual-to-ppt/references/project-contract.md#keyframe-sample-review)

## 编辑、回传与交接

1. 在 WPS 打开成稿，用「另存为」保存自己的编辑副本，保留原始成稿。选择需要 Codex 再改的页和对象，并把副本路径告诉它。
2. 在原项目或解包的交接项目中查对应版本的 `snapshot.json`。回传修改使用这里的页和对象 ID。下例对应固定示例，在第 2 页修改底部提示文字。

   ```json
   {"schema_version":1,"changes":[{"op":"set_text","slide_id":"method","object_id":"method-note","text":"合成数据用于课堂演示。"}]}
   ```

   将 JSON 保存为 `changes.json`，在仓库根目录执行。

   ```powershell
   & $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' revise '.\returned.pptx' '.\changes.json' --from-version v001
   ```

   命令成功后查看新版本。若报告 `revision_conflict`，核对列出的页或对象，调整指令后重试。需要重排版式时，由用户明确选择再用 `--reflow`。
3. 换聊天或换机器时，把要交接的版本连同来源和对象快照打包。下面以一次成功回传生成 `v002` 为例。

   ```powershell
   & $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' handoff '.\demo-handoff.zip' --version v002
   & $visualPython -X utf8 -B $visualCli verify-handoff '.\demo-handoff.zip'
   ```

   校验通过后解压到新目录，再将它作为 `--project` 使用。若交接涉及未附带的原始长视频或论文链接，准备好原始来源以便重新取证。完整语法见 [项目契约](skills/visual-to-ppt/references/project-contract.md)。

## 来源与进阶功能

| 想做什么 | 输入与配置 |
| --- | --- |
| 使用文字或图片 | 具体图片默认复刻。明确改编或使用书面风格时，分别提供内容和视觉参考。 |
| 使用论文 | 安装 `requirements-paper.txt`。支持本地 PDF、公开 PDF、arXiv 链接或能定位公开 PDF 的出版页。请复核图表原值、单位和段落出处。 |
| 按视频画面制作 | 将 FFmpeg 和 ffprobe 加入 PATH。访问可取得的公开 B 站来源还需 `requirements-video.txt`。若来源不可直接访问，可提供获准使用的本地视频或截图。[视频工作流](skills/visual-to-ppt/references/video-template-workflow.md) |
| 插入原生公式 | 安装 `requirements-formula.txt`。使用本机合法安装的 Microsoft Office 转换资源。必要时把 `MML2OMML_XSL` 指向该文件，按 `doctor` 的公式状态确认。 |
| 生成缺失示意图 | 在 Codex 配置可用的 `gpt-image-2-6` 适配器，或把 `VISUAL2PPT_IMAGE_SKILL` 指向该技能。生成图保留为独立图片，附可编辑标注。 |

可选依赖沿用同一个虚拟环境。例如：

```powershell
& $visualPython -m pip install -r (Join-Path $visualSkill 'requirements-paper.txt')
& $visualPython -m pip install -r (Join-Path $visualSkill 'requirements-formula.txt')
# 仅在 Office 文件没有被自动找到时设置为本机的实际路径。
$env:MML2OMML_XSL = 'C:\path\to\MML2OMML.XSL'
& $visualPython -X utf8 -B $visualCli doctor
```

Windows 上的 WPS 是本版本的实机验收目标。查看 [工作流](skills/visual-to-ppt/references/workflow.md) 和 [质量评审](skills/visual-to-ppt/references/quality-review.md)，了解预览登记、来源绑定与独立评审。通用网页输入和视频转写列在后续范围内。

## 常见故障

- **Codex 看不到技能。** 确认从本仓库开始会话，检查 `.agents/skills/visual-to-ppt/SKILL.md`，关闭重开会话后再用 `$visual-to-ppt` 选择。
- **缺少 Python 模块。** 确认 Codex 调用本仓库的 `.venv/Scripts/python.exe`，然后从对应的依赖文件安装。桌面会话可在提示中明确指定解释器路径。
- **公式、PDF 或视频显示未配置。** 普通文字、图片和图表使用基础依赖。选择上表对应功能，安装所需组件后再运行 `doctor`。
- **两份稿件版本对不上。** 从保留的原版读取版本号和快照，确认正在回传的 WPS 副本源自该版，随后按对象 ID 重试。

## 开发与本地预览

源码按用途分为 `skills/visual-to-ppt/`（技能与 CLI）、`examples/`（复现示例）、`tests/`（回归测试）和 `docs/`（双语网站与演示文件）。

持续集成使用 Windows 上的 Python 3.11 和 3.12，覆盖编译、来源、关键帧登记和回传。用 WPS 检查真实的排版、可编辑对象和视频课件放映。站点展示两个自制示例及其 WPS 预览。

```powershell
& $visualPython -m pip install -r '.\requirements-dev.txt'
& $visualPython -X utf8 -B -m unittest discover -s tests -v
& $visualPython -X utf8 -B -m http.server 8000 --bind 127.0.0.1 --directory docs
```

打开 `http://127.0.0.1:8000/`，用 Ctrl+C 停止本地服务。安装公式依赖和本机 Office 转换资源后可运行原生公式测试。视频测试在 FFmpeg 和 ffprobe 可用时运行。

用 `python package_skill.py dist/visual-to-ppt.zip` 构建技能 ZIP。若收到的是本地 Git bundle，可设置 `$bundlePath` 为实际文件路径，再用 `git clone $bundlePath Visual2PPT` 取出仓库。候选交付包含 Git bundle、技能 ZIP、离线站点 ZIP 和 SHA-256 校验清单，两套演示文件随站点提供。

向 GitHub 推送后，在仓库 Settings → Pages 选择 **Deploy from a branch**、`main` 与 `/docs`，保存并等待部署。站点地址以 Pages 设置页的结果为准。[GitHub Pages 发布来源说明](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

## 许可

代码采用 [MIT](LICENSE)，原创演示素材采用 [CC BY 4.0](ASSET_LICENSE.md)。署名为 **Visual2PPT Contributors**。第三方依赖见 [第三方声明](THIRD_PARTY_NOTICES.md)。
