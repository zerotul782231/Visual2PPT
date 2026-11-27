# Visual2PPT quickstart

Visual2PPT helps Codex turn source content and visual references into an
editable PPTX for WPS Presentation. Text, shapes, tables, charts, and picture
slots retain their identities across edits.

[中文完整教程](README.md) · [Download the sample deck](docs/assets/visual2ppt-demo.pptx)

## Install and run on Windows

Open PowerShell at the repository root. Use Python 3.11 or later, Codex, and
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
& $visualPython -X utf8 -B (Join-Path $skill 'scripts\visual2ppt_cli.py') doctor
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

See the [full Chinese guide](README.md) for deterministic builds, PDF and
video inputs, optional Office-backed native equations, and handoff commands.

Code uses the [MIT license](LICENSE). Original examples use
[CC BY 4.0](ASSET_LICENSE.md).
