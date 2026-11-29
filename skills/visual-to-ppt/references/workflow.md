# Visual2PPT workflow

## Choose the source route

New concrete image or video references default to `fidelity_first`, `replicate_only`, and `none`. The reference supplies its own visible wording, content, and layout. The replica ignores separate target content. Rebuild text and recognizable elements as editable objects where possible. Keep permitted source crops as independent pictures.

Choose `preserve_layout`, `within_slide`, or `restructure` explicitly to adapt a concrete reference with new content. For these routes and general authoring from a written style brief, provide content and reference roles. Ask only for missing inputs and blocking choices. Use the `grilling` skill for a material layout conflict, split, omission, or unclear scientific meaning.

| Kind | Accepted input | Use |
| --- | --- | --- |
| `text` | Inline user text, or local UTF-8 file with `file: true` | Content |
| `image` | A local, readable raster image | Replica reference, or content or visual reference in authoring |
| `paper` | An open HTTPS PDF, arXiv abstract link, or publisher page exposing its open PDF | Content with evidence |
| `video` | Local file, single public Bilibili video or b23 share URL, or public HTTPS media file | Replica reference or adaptation reference |
| `style` | Written guidance, inline or local UTF-8 | Reference |

Use available browsing tools for public source discovery or original paper context. Open the source material and verify details before placing them in a slide. Private, paid, or unavailable materials can be supplied as local files where supported. The video adapter stores still frames and actual frame times. Audio transcription and general HTML source import are roadmap items.

Video replicas require the [keyframe sample workflow](video-template-workflow.md). Show the finished editable samples beside their original frames and obtain approval for that exact PPTX before continuing. A standalone image replica can use `image-to-editable-ppt` or a checked editable draft compiled by Visual2PPT.

## Run the checkpoints

Run the CLI with Python 3.11+ and this skill's `requirements.txt`. The package includes its native build backend. Add `requirements-paper.txt` for PDF extraction and rendering. Video needs FFmpeg and ffprobe on PATH, plus `requirements-video.txt` for the Bilibili downloader. Whole equations use `requirements-formula.txt` and the optional `MML2OMML_XSL` path to the Microsoft Office conversion resource installed on the user's computer. The optional image adapter uses the configured image skill's own credential and retry handling. Set `VISUAL2PPT_IMAGE_SKILL` to its skill directory if necessary.

```powershell
& $visualPython -X utf8 -B $visualCli doctor
& $visualPython -X utf8 -B $visualCli --project $visualProject prepare $visualRequest
& $visualPython -X utf8 -B $visualCli --project $visualProject build $visualDraft
```

- Use `build` for image replicas and ungated authoring. It compiles the editable draft inspected and written by the author. Gated video uses the registration and approval commands in the [project contract](project-contract.md#keyframe-sample-review).
- `prepare` exit 2 means the corresponding source or role needs input. Read `checkpoints/01-sources.json`. Confirm roles and inspect files at listed paths. Source identity includes the local file hash. `--refresh` rechecks the active inputs explicitly.
- Create the draft after inspecting the reference. Record a short style explanation and exact evidence locations. Match the source palette, typography, density, component language, and layout. For a paper, check the textual claim, original label, unit, data, and figure/table mapping.
- The draft is a description of the intended objects. Keep adjacent text, containers, and illustrations independently editable. Use a separate picture for real source media. If exact original figure art is useful, crop only the documented figure region from the original PDF and place the citation separately. The adapter exposes `extract_paper_region` for a verified page and coordinate box in PDF points.
- When an authoring project allows generated images, use `generate-assets $visualDraft --id cover-illustration` for a missing illustration slot. Include the source style and slot aspect in the prompt. `--dry-run` validates the request locally. Reuse successful results for unchanged prompts and inspect failures before retrying. A placeholder stays visibly marked as missing until replaced.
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
