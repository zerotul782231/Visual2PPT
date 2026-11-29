# Visual2PPT project input and output contract

The CLI consumes UTF-8 JSON with schema version `1`. A project directory stores checkpoints and earlier versions locally. `prepare`, `build`, and `revise` are the public entry points for agent-authored projects. Use `--help` for file arguments.

## Intake request

For a new concrete `reference` of kind `image` or `video`, the default
`presentation_preferences` are `fidelity_first`, `replicate_only`, and
`none`. A single concrete reference is sufficient. A replica reads its
visible text, content, and layout, and ignores `content` records. Pure
replica mode disables AI illustration generation.

Explicitly set `change_scope` to `preserve_layout`, `within_slide`, or
`restructure` to adapt the reference with new content. The example below
chooses adaptation. A written `style` reference with content uses regular
authoring.

```json
{
  "schema_version": 1,
  "title": "Example deck",
  "presentation_preferences": {"change_scope": "within_slide"},
  "sources": [
    {"id": "facts", "role": "content", "kind": "text", "value": "The content to present."},
    {"id": "reference", "role": "reference", "kind": "image", "value": "reference.png"}
  ]
}
```

Local input paths are relative to the request file; absolute input paths work as well. Video records may include `timestamps` with seconds or timecode. Review the source checkpoint for `evidence`, `frames`, exact locator, source status, and project-relative paths.

## Keyframe sample review

New concrete video projects enable the keyframe gate by default. Video
replicas require the gate. An explicit adaptation may set `keyframe_gate`
to `false` for general authoring. The following example selects a three-page
gated adaptation.

```json
{
  "keyframe_gate": true,
  "presentation_preferences": {
    "priority": "quality_first",
    "change_scope": "within_slide",
    "animation": "explanatory",
    "keyframe_count": 3
  },
  "asset_policy": {
    "allow_source_crops": true,
    "allow_web_images": false,
    "allow_ai_images": false
  }
}
```

See the [video workflow](video-template-workflow.md#set-the-project-preferences) for all choices. Existing checkpoints keep their route unless an explicit scope changes it. A project with a saved scope can update individual preferences such as `keyframe_count` while retaining other choices. Gated projects and replicas resolve the default asset policy on preparation. A gated adaptation can prepare visual sources before the target content is ready.

After preparing the sources, select distinct video frame IDs from the source checkpoint. Write them in sample slide order in a manifest such as `{"schema_version":1,"frame_ids":["reference-frame001","reference-frame002","reference-frame003"]}`. A fixed `keyframe_count` requires exactly that many IDs. The video source's `max_frames` controls extraction candidates. A fixed count can report `keyframe_candidates.status: "insufficient"` when the prepared references supply too few frames. Create one finished editable page per frame, then export the exact sample PPTX to a WPS preview folder with the slide PNGs in page order.

For a sample containing pictures, optionally record `asset_origins` in the manifest. Each entry specifies a one-based `slide_index`, native picture `object_id`, `origin` (`user`, `source_crop`, `web_image`, or `ai_image`), and `locator`. The CLI checks each declared picture against the current policy and the file, then records its embedded image hash. Review undeclared pictures in desktop-authored samples and in the final deck.

```powershell
& $visualPython -X utf8 -B $visualCli --project $visualProject register-keyframe-sample sample.pptx frames.json --preview-dir sample-wps
```

The registration command stores an immutable sample, preserves its WPS previews, and returns the sample ID and SHA-256. Give the user the sample PPTX and frame comparison. Once the user explicitly approves that version, use the returned ID and hash.

```powershell
& $visualPython -X utf8 -B $visualCli --project $visualProject approve-keyframe-sample $sampleId --sha256 $sampleSha
& $visualPython -X utf8 -B $visualCli --project $visualProject start-keyframe-adaptation $sampleId
```

Render and register a user-edited sample as a new version before recording
approval. After approval, `start-keyframe-adaptation` returns the saved
PPTX path and a receipt. Its status is `ready_for_replication` for replicas
and `ready_for_adaptation` for adaptations. Reuse the approved editable
pages from that file. Gated projects use this approval path for the full
deck. Changes to the prepared reference, effective preferences, or asset
policy require a new approval. Equivalent defaults preserve it.

## Authoring draft

```json
{
  "schema_version": 1,
  "title": "Example deck",
  "canvas": {"width": 1600, "height": 900},
  "style": {"source_ids": ["reference"], "description": "Cream background, dark green headings, rounded inset card."},
  "slides": [
    {"id": "overview", "title": "Overview", "background": "#F4F4EE", "objects": [
      {"id": "overview-title", "type": "text", "text": "Overview", "box": [80, 80, 720, 90],
       "evidence": ["facts-text"], "style": {"font": "Microsoft YaHei", "font_size": 34, "bold": true}},
      {"id": "cover-illustration", "type": "image", "box": [850, 160, 620, 520], "fit": "cover",
       "label_box": [850, 694, 620, 44], "slot": {"kind": "illustration", "prompt": "Single isolated diagrammatic illustration."}}
    ]}
  ]
}
```

- Use unique stable slide and object IDs, consisting of ASCII letters, digits, hyphen, and underscore. The first character is alphanumeric. Boxes are `[x, y, width, height]` in canvas coordinates. Objects are stacked by array order unless an explicit numeric `z` is present. Keep labels in an independent object. Optionally add speaker `notes` on a slide. Known content evidence IDs are copied into notes with human-readable locators. `style.reference_frames` can record the used frames by `id` and exact source `timestamp_seconds`.
- `text` accepts text and style. Common style fields are `font`, `font_size` in pt, `color`, `bold`, `italic`, `align` and `valign`. `shape` uses a DrawingML `kind` such as `rect`, `roundRect`, `ellipse` or `rightArrow`; use `fill`, `stroke`, `stroke_width` and `radius_px` as appropriate. For continuous paths, use the existing editppt absolute-pixel path command contract.
- `image` resolves its `path` inside the project and supports `fit: "contain"` or `"cover"`. Use `slot.kind: "source"` and an evidence ID for a paper figure, or the default `"user"` for a supplied local picture. Use `slot.kind: "illustration"` and `prompt` to generate a placeholder asset. The compiler links it to an editable label with the suffix `-ai-label`. For an exact label position specify `label_box`; otherwise the compiler reserves room inside the slot.
- `table` takes a rectangular `cells` array of strings or cell objects with `text`, `style` and rectangular span dimensions. `equation` takes entire verified `tex` without delimiters. `chart` takes `chart_type: "column"` or `"line"`, an evidence ID, and `data` with `categories` plus `series` entries each containing `name`, numeric `values`, and optional `color`. Preserve original units and labels in the visible slide, and check each plotted value against its source before compiling.
  - Omit `title` for a chart with no automatic title. Use `category_axis_title` and `value_axis_title` for axis titles. For a compact chart, set `category_axis: {"tick_font_size": 10}`, `value_axis: {"tick_font_size": 10}`, or `legend_font_size: 10` for the legend shown with multiple series. Font sizes are in points.
  - Use `value_axis: {"min": 0, "max": 100, "major_unit": 25}` for a metric with a verified 0–100 range. Each field is optional. The range must include every plotted value, `min` must be below `max` when both are set, and `major_unit` must be positive. The axis uses the units of the stored values. Percent units alone leave the axis automatic.
  - Add `data_labels: {"font_size": 9, "number_format": "0.0", "position": "outside_end"}` to show native values. Every setting inside this object is optional. Column positions are `center`, `inside_base`, `inside_end`, and `outside_end`. Line positions are `above`, `below`, `center`, `left`, and `right`. An Excel number format with a quoted percent sign, `0.0"%"`, displays an already-scaled value such as `7.5` as `7.5%`.
- `style.anchors` records visible reference traits. Each entry uses `source_id`, `trait` (`palette`, `typography`, `grid`, `component`, or `reading_order`), a visible `observation`, and `applied_to` entries with `slide_id` and optional `object_id`. Specify object `role`, `parent_id`, `locked` and `allow_overlap_with` whenever useful to distinguish intentional layering and preserve position. The ordered `slide.reading_order` refers to stable object IDs.
- A successful build records the consumed `source_versions`. Use `bind-sources draft.json pinned.json` for an explicit initial binding. Use `--reviewed` after reviewing updated inputs and approving the replacement. To reconstruct with past evidence, pass `build --from-sources vNNN` with the bound draft and evidence files from the matching release.
- Use `preview_paper_page` for on-demand previews and `materialize_paper_region` for a cited figure or chart image from the local paper. Both are in the Python sources module. The latter returns a receipt for `source_region` and a project-relative `path`; use the same evidence ID in the image object. Cite source snapshots directly when the prepared image evidence already carries the exact image.
- For drafts with `quality_profile: "research"`, each native chart also takes `data_evidence` with `unit` and ordered `series`. Each source series names the native series and lists ordered `points`, each with `category`, `evidence_id`, `quote` from the prepared evidence text, and exact `value_token`. The build compares each token's value with the native chart value. A percentage such as `7.5%` is plotted as `7.5` with percent units. Compare semantic labels and units with the paper during independent review.

## Revision instructions

```json
{
  "schema_version": 1,
  "locked_ids": ["overview-title"],
  "changes": [
    {"op": "replace_image", "slide_id": "overview", "object_id": "cover-illustration",
     "path": "new-picture.png", "fit": "contain", "real": true, "source": "User-provided image"}
  ]
}
```

- Use `slide_id` and `object_id` from the returned file or the checkpoint. A unique 1-based `slide_index` is also accepted when the user points to the current returned slide. The CLI stages the image from a path relative to the changes file. Set `real: true` for the confirmed real replacement to remove the linked temporary label.
- Other operations are `set_text` with `text`, `set_geometry` with `box` and optional `rotation`, and `set_style` with `style`. With `--reflow`, `reorder_slides` takes the ordered list of all current stable `slide_ids`. To resolve a protected-object conflict, revise the plan or issue a separate explicitly approved targeted edit.
- For a text range, `set_text` takes `range: {"start": ..., "end": ..., "expected": "..."}` with zero-based Unicode offsets and an exclusive end. Supply `expected` to catch stale assumptions. If the replacement spans different formatting, specify `inherit_style` as `start` or `end` after choosing the intended style. Existing runs outside the replacement are preserved. Picture geometry accepts `fit: "contain"` or `"cover"` when changing the frame ratio. A contain picture is centered within the requested frame. The release records both the requested frame and visible box.
- The returned deck is the base for each output. Every untouched object's snapshot is checked. Where WPS rewrites slide names, matched aliases are carried forward. User-added objects remain part of the returned deck. The snapshot carries adopted human text, real-picture ownership and locks across versions. When a confirmed update carries literal wording supplied by the user, `set_text` may include `human: true` to retain that ownership. The version keeps the authored design with applied directives and a separate exact WPS object snapshot.
