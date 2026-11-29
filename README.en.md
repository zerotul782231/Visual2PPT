# Visual2PPT quickstart

Visual2PPT recreates concrete video or image references as editable PPTX for
WPS Presentation. It preserves visible text, content, and layout by default,
rebuilding recognizable elements as native objects. Choose adaptation
explicitly to incorporate separately supplied content.

[中文完整教程](README.md) · [Static demo](docs/assets/visual2ppt-demo.pptx) · [DFS keyframe sample](docs/assets/dfs-video-sample.pptx) · [DFS full deck](docs/assets/dfs-video-demo.pptx)

## Install and run on Windows

Open PowerShell at the repository root. Use Python 3.11 or 3.12, Codex, and
WPS Presentation. The static example explicitly adapts a brief, a reference
image, and supplied artwork. It runs without an extra API key or Office
stylesheet.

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

> Use $visual-to-ppt and this repository's .venv\Scripts\python.exe. Choose
> adaptation with change_scope set to within_slide. Use demo-run/brief.txt
> for content, style-reference.png for layout, and the supplied illustration.
> Build three editable slides with native chart data and tables and return
> the PPTX path.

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

## Replicate or adapt a visual reference

A concrete image can be the sole source for its replica. Pure replicas ignore
separate target content. A concrete video replica requires keyframe sample
approval before proceeding. Add FFmpeg and ffprobe to PATH. The example clip
generator needs an FFmpeg build with the `libx264` encoder.

These are the defaults for new concrete image or video projects. Optional
settings go alongside `title` and `sources` in the intake request.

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

To incorporate new content, explicitly set `change_scope` to
`preserve_layout`, `within_slide`, or `restructure`. A loose written style
brief with separate content uses the normal authoring workflow.

`keyframe_count` defaults to `"auto"`. It usually selects 3–8 representative
frames and uses the requested slide count for a one- or two-page deck. Enter
an integer from 3 through 8, such as `5`, for a fixed sample length. If
candidates are insufficient, extract more frames or provide extra timestamps.
Omitted asset options allow approved source crops and keep web and AI images
disabled. Pure replica mode disables AI illustration generation.

The English DFS example explicitly uses `quality_first`, `within_slide`, and
`explanatory` to demonstrate adaptation. It associates three editable sample
pages with frames at 1, 4, and 7 seconds from the self-made video. All three
asset options are off, and the deck uses original native slide objects.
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
