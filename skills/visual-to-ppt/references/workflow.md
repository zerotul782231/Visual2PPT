# Visual2PPT workflow

## Start from the two source roles

The content role supplies what to say. The reference role supplies how the pages look. Use two records when a confirmed image fills both roles. When a role is missing, ask the user for it or for approval to use a written style brief. The initial interview only needs blocking choices. Use the `grilling` skill for materially conflicting layout, a page split, an omission, or unclear scientific meaning.

| Kind | Accepted input | Use |
| --- | --- | --- |
| `text` | Inline user text, or local UTF-8 file with `file: true` | Content |
| `image` | A local, readable raster image | Content or reference |
| `paper` | An open HTTPS PDF, arXiv abstract link, or publisher page exposing its open PDF | Content with evidence |
| `video` | Local file, single public Bilibili video or b23 share URL, or public HTTPS media file | Visual reference |
| `style` | Written guidance, inline or local UTF-8 | Reference |

Use available browsing tools for public source discovery or original paper context. Open the source material and verify details before placing them in a slide. Private, paid, or unavailable materials can be supplied as local files where supported. The video adapter stores still frames and actual frame times. Audio transcription and general HTML source import are roadmap items.

For a concrete video reference, follow the [keyframe sample workflow](video-template-workflow.md). Save the project preferences, show finished editable samples and their original frames, then obtain explicit approval before continuing the full deck.

## Run the checkpoints

Run the CLI with Python 3.11+ and this skill's `requirements.txt`. The package includes its native build backend. Add `requirements-paper.txt` for PDF extraction and rendering. Video needs FFmpeg and ffprobe on PATH, plus `requirements-video.txt` for the Bilibili downloader. Whole equations use `requirements-formula.txt` and the optional `MML2OMML_XSL` path to the Microsoft Office conversion resource installed on the user's computer. The optional image adapter uses the configured image skill's own credential and retry handling. Set `VISUAL2PPT_IMAGE_SKILL` to its skill directory if necessary.

```powershell
& $visualPython -X utf8 -B $visualCli doctor
& $visualPython -X utf8 -B $visualCli --project $visualProject prepare $visualRequest
& $visualPython -X utf8 -B $visualCli --project $visualProject generate-assets $visualDraft --id cover-illustration
& $visualPython -X utf8 -B $visualCli --project $visualProject build $visualDraft
```

- `prepare` exit 2 means the corresponding source or role needs input. Read `checkpoints/01-sources.json`. Confirm roles and inspect files at listed paths. Source identity includes the local file hash. `--refresh` rechecks the active inputs explicitly.
- Create the draft after inspecting the reference. Record a short style explanation and exact evidence locations. Match the source palette, typography, density, component language, and layout. For a paper, check the textual claim, original label, unit, data, and figure/table mapping.
- The draft is a description of the intended objects. Keep adjacent text, containers, and illustrations independently editable. Use a separate picture for real source media. If exact original figure art is useful, crop only the documented figure region from the original PDF and place the citation separately. The adapter exposes `extract_paper_region` for a verified page and coordinate box in PDF points.
- With a generated-asset slot, send only the actual illustration requirements. Use the source style description and slot aspect in the prompt. Consult the image skill for supported sizes. `--dry-run` validates the request locally. Reuse successful results for unchanged prompts. Inspect the actual image and logs if the provider fails or returns an uncertain result before starting a new request. A placeholder stays visibly marked as missing until replaced.
- Each build creates a version under `versions/vNNN`. It publishes only after structural validation. `needs_wps` means WPS inspection is still pending.

## Review in WPS and revise

Open the exact project deck in WPS. Use the desktop application directly, or use WPS MCP if connected. Validate slide count and appearance and export one PNG per slide. Inspect all pages and fix clipping, overcrowding, contrast, unintended overlaps and incorrect scientific details before delivery. Use a disposable copy for edits. When a formula needs verification, use the actual WPS formula editor and check whether the saved, reopened file still contains the edited math object. WPS may expose the chart data workbook only for the first chart inspected in a session. If a second chart fails at workbook access, save or discard as appropriate, reopen the specific copy, and verify the other chart there.

Write the WPS evidence JSON with `application: "WPS"`, `input_deck_sha256`, `rendered_slides`, the app version, and the checks actually performed. Then attach the full export and package that version.

```powershell
& $visualPython -X utf8 -B $visualCli --project $visualProject record-wps --version v001 --preview-dir $visualPages --report $visualReport
& $visualPython -X utf8 -B $visualCli --project $visualProject handoff $visualArchive --version v001
& $visualPython -X utf8 -B $visualCli verify-handoff $visualArchive
```

For a handoff, verify and extract the archive into a new directory. Read its README, version record, and actual object snapshot. Use the extracted directory as `--project` and edit a copy of the user-returned PPTX. Translate the user's request into named changes and run:

```powershell
& $visualPython -X utf8 -B $visualCli --project $visualProject revise $visualReturned $visualChanges --from-version v001
```

Use `--reflow` only for explicit whole-deck requests. Compare against the saved snapshot to preserve human text, supplied pictures, deleted objects, and locks. Ask about a protected change or ambiguous object, then adjust the requested changes. Inspect the revised copy in WPS and attach a new preview and handoff. Keep the user-returned file as the input of record.
