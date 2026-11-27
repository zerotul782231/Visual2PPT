# Visual2PPT

用内容素材和视觉参考制作可在 WPS 二次编辑的 PPTX。Codex 根据参考设计幻灯片，Visual2PPT 将文字、形状、表格和图表编译成原生对象。图片可以单独替换，交接包保存来源、对象 ID 及版本。

[English quickstart](README.en.md) · [项目文档站](docs/index.html) · [下载可编辑样稿](docs/assets/visual2ppt-demo.pptx)

## 快速开始

需要 Windows、Codex、Python 3.11 或更新版本。使用 WPS 演示查看和编辑成稿。基础示例使用附带的原创示意图。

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

   > 用 $visual-to-ppt，使用本仓库 .venv\Scripts\python.exe。根据 demo-run 里的 brief.txt、style-reference.png 和 illustration.png 制作三页编辑型 PPTX。保留原生文字、形状、两类图表和表格，使用已有示意图。把可编辑文件保存到 demo-run 并给我实际路径。

   打开 Codex 返回的 `versions/vNNN/deck.pptx`。在 WPS 试改文字、表格单元格和图表数据。文件显示 `needs_wps` 时，表示已完成结构检查，待 WPS 实看。

## 用固定草稿复现

用同一个 CLI 编译附带草稿，适合检查安装及复现对象结构。

```powershell
& $visualPython '.\examples\make_demo.py' '.\demo-fixed'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' prepare '.\demo-fixed\request.json'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' build '.\demo-fixed\draft.json'
```

固定稿输出为 `demo-fixed/versions/v001/deck.pptx`。每次成功构建写入新版本。对首次运行或不同草稿，可以用 `inspect-layout` 检查几何，以 `status` 查看发布状态。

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
| 使用文字或图片 | 将内容与视觉参考分别提供。可以使用本地图片、UTF-8 文本或书面参考。 |
| 使用论文 | 安装 `requirements-paper.txt`。支持本地 PDF、公开 PDF、arXiv 链接或能定位公开 PDF 的出版页。请复核图表原值、单位和段落出处。 |
| 把视频作为风格参考 | 将 FFmpeg 和 ffprobe 加入 PATH。公开 B 站还需 `requirements-video.txt`。视频提供参考帧与时间位置。 |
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

首发在 Windows、Python 3.12 和 WPS 上验收。54 项测试覆盖构建、来源、原生公式及回传。网站样稿使用合成数据，三张预览为同一 PPTX 的 WPS 实际导出。

```powershell
& $visualPython -m pip install -r '.\requirements-dev.txt'
& $visualPython -X utf8 -B -m unittest discover -s tests -v
& $visualPython -X utf8 -B -m http.server 8000 --bind 127.0.0.1 --directory docs
```

打开 `http://127.0.0.1:8000/`，用 Ctrl+C 停止本地服务。公式测试会按本机转换资源启用。视频测试在 FFmpeg 和 ffprobe 可用时运行。

用 `python package_skill.py dist/visual-to-ppt-v0.1.0.zip` 构建技能 ZIP。若收到的是本地 Git bundle，可先用 `git clone Visual2PPT-v0.1.0.bundle Visual2PPT` 取出仓库。以后发布到 GitHub 时，在仓库 Settings → Pages 选择 **Deploy from a branch**、`main` 与 `/docs`。发布附件包括技能包、样稿、交接包和 SHA-256 校验值。

## 许可

代码采用 [MIT](LICENSE)，原创演示素材采用 [CC BY 4.0](ASSET_LICENSE.md)。署名为 **Visual2PPT Contributors**。第三方依赖见 [第三方声明](THIRD_PARTY_NOTICES.md)。
