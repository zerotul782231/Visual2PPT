# Visual2PPT quickstart

Visual2PPT helps Codex turn source content and visual references into an
editable PPTX for WPS Presentation. Text, shapes, tables, charts, and picture
slots retain their identities across edits.

[中文完整教程](README.md) · [Static demo](docs/assets/visual2ppt-demo.pptx) · [DFS keyframe sample](docs/assets/dfs-video-sample.pptx) · [DFS full deck](docs/assets/dfs-video-demo.pptx)

## Install and run on Windows

Open PowerShell at the repository root. Use Python 3.11 or 3.12, Codex, and
WPS Presentation. The base quickstart uses supplied artwork and no extra API
key or Office stylesheet.

```powershell
python -m venv .venv
$visualPython = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$skillParent = Join-Path (Get-Location) '.agents\skills'
if (Test-Path -LiteralPath (Join-Path $skillParent 'visual-to-ppt')) {
    throw 'Move or back up the existing visual-to-ppt skill first.'
}
New-Item -ItemType Directory -Path $skillParent -Force | Out-Null
Copy-Item -LiteralPath '.\skills\visual-to-ppt' -Destination $skillParent -Recurse
$skill = Join-Path $skillParent 'visual-to-ppt'
& $visualPython -m pip install -r (Join-Path $skill 'requirements.txt')
$visualCli = Join-Path $skill 'scripts\visual2ppt_cli.py'
& $visualPython -X utf8 -B $visualCli doctor
& $visualPython '.\examples\make_demo.py' '.\demo-run' --inputs-only
```

You can extract the versioned skill ZIP into `.agents/skills/` in place of the
copy step. Open Codex from this repository and select `$visual-to-ppt`.
[Codex skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

> Use $visual-to-ppt and this repository's .venv\Scripts\python.exe. Create
> a 3-slide editable deck from demo-run/brief.txt, style-reference.png and
> illustration.png. Keep the native chart data and table editable. Use the
> supplied artwork. Return the actual PPTX path.

Open the returned `versions/vNNN/deck.pptx` in WPS. Save your changes to a
copy before asking Codex to make a targeted revision. Keep the release
version and handoff ZIP with the editable deck when moving it to a new chat.

### Rebuild the static demo

Use a fresh project directory and the supplied draft to check the native
object structure.

```powershell
& $visualPython '.\examples\make_demo.py' '.\demo-fixed'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' prepare '.\demo-fixed\request.json'
& $visualPython -X utf8 -B $visualCli --project '.\demo-fixed' build '.\demo-fixed\draft.json'
```

## Adapt a video reference

Add FFmpeg and ffprobe to PATH. The demo clip generator requires an FFmpeg
build with the `libx264` encoder. For your own concrete video reference,
keep these settings at the top level of the intake request, alongside its
`title` and `sources`.

```json
{
  "keyframe_gate": true,
  "presentation_preferences": {
    "priority": "quality_first",
    "change_scope": "within_slide",
    "animation": "explanatory",
    "keyframe_count": "auto"
  },
  "asset_policy": {
    "allow_source_crops": true,
    "allow_web_images": false,
    "allow_ai_images": false
  }
}
```

`keyframe_count` defaults to `"auto"`. It usually selects 3–8 representative
frames and uses the requested slide count for a one- or two-page deck. Enter
an integer from 3 through 8, such as `5`, for a fixed sample length. If
candidates are insufficient, extract more frames or provide extra timestamps.
Omitted asset options allow approved crops from the source and keep
web images and AI-generated images disabled.

The English DFS example uses a self-made reference video and associates three
editable sample pages with frames at 1, 4, and 7 seconds. The example turns
all three asset options off and uses original native slide objects.
[Watch the reference video](docs/assets/dfs-reference.mp4)

1. Generate the reference video and sample from the repository root.

   ```powershell
   $videoProject = '.\video-run'
   & $visualPython '.\examples\make_video_demo.py' sample $videoProject
   ```

   This writes `dfs-reference.mp4`, `request.json`, `keyframes.json`,
   and `dfs-sample.pptx`, and prepares the source records.

2. Open `video-run/dfs-sample.pptx` in WPS. Compare the page layouts and
   editable objects with the source frames. In slideshow mode, click once
   on slide 2 to reveal `Next visit: E`. Export that sample as ordered PNGs to
   `video-run/sample-wps/`.

   ```powershell
   $sample = & $visualPython -X utf8 -B $visualCli --project $videoProject register-keyframe-sample (Join-Path $videoProject 'dfs-sample.pptx') (Join-Path $videoProject 'keyframes.json') --preview-dir (Join-Path $videoProject 'sample-wps') | ConvertFrom-Json
   $sample | Select-Object sample_id, deck_sha256, pages
   ```

3. After reviewing the exact PPTX, record explicit approval with its
   returned sample ID and SHA-256. If you edit the sample, export and register
   the edited version first.

   ```powershell
   & $visualPython -X utf8 -B $visualCli --project $videoProject approve-keyframe-sample $sample.sample_id --sha256 $sample.deck_sha256
   & $visualPython '.\examples\make_video_demo.py' adapt $videoProject $sample.sample_id
   ```

   The full deck, `video-run/dfs-final.pptx`, reuses the three approved
   slides and appends two. `video-run/reuse-report.json` records the checks.
   Reopen the full deck in WPS to check layout, native editing, and playback.
   For your own projects, use `start-keyframe-adaptation <sample-id>` to
   retrieve the approved PPTX path and receipt, and continue with a copy.
   Changes to the reference version, presentation preferences, or asset
   policy need a newly registered and approved sample. [Video workflow](skills/visual-to-ppt/references/video-template-workflow.md)

## Preview the website

```powershell
& $visualPython -X utf8 -B -m http.server 8000 --bind 127.0.0.1 --directory docs
```

Open `http://127.0.0.1:8000/` locally and stop the server with Ctrl+C.
After pushing the repository to GitHub, enable Pages with **Deploy from a
branch**, `main`, and `/docs`. See the [full Chinese guide](README.md) for
release packaging, PDF inputs, optional Office-backed native equations,
and handoff commands.

Code uses the [MIT license](LICENSE). Original examples use
[CC BY 4.0](ASSET_LICENSE.md).
