# Video reference workflow

Use this route for a concrete video reference. The default replica preserves the original visible text, content, and layout in editable slides and ignores separate target content. For loose inspiration with new content, choose an explicit adaptation scope and use general authoring, or use a written style brief.

## Set the project preferences

Save the user's choices. Apply `fidelity_first`, `replicate_only`, and `none` when those fields are omitted in a new project. Select an adaptation scope only when requested.

| Project field | Choices |
| --- | --- |
| `priority` | `fidelity_first` is the default and matches the source frames closely. `quality_first` favors clarity, concision, and teaching order in adaptation. `balanced` retains characteristic compositions that support the lesson. |
| `change_scope` | `replicate_only` is the default and restores the source's visible content. Adaptation options are `preserve_layout` to reuse regions and relative placement, `within_slide` to reorganize contents on a page, and `restructure` to adjust chapters or page order. |
| `animation` | `none` is the default and keeps the deck static. `explanatory` gives selected concepts native, presenter-paced builds. `broad` adds restrained effects across more pages or slide boundaries. |
| `keyframe_count` | `auto` selects the useful distinct compositions, usually 3–8. Integers from 3 through 8 request exactly that many samples. If a deck has only one or two slides, use that many in auto mode. Check a fixed choice against the requested total before authoring. |

Set the separate `asset_policy` object to control pictures. `allow_source_crops` defaults to true for original crops. `allow_web_images` and `allow_ai_images` default to false. Pure replica mode always disables AI illustration generation. In adaptation, cite sourced web images and label generated illustrations when the project allows them.

All options preserve fixed requirements and approved wording. Carry declared locks through draft `locked` and revision `locked_ids` where available. A video replica requires the keyframe gate. A requested loose adaptation may choose `keyframe_gate: false` with an explicit adaptation scope.

## Submit reusable keyframe slides

1. Open the original video. Select legible frames with distinct compositions at the requested count and record source identity, time and useful regions. Prefer stable holds. For a fixed count, inspect the candidate report, increase `max_frames` or provide more explicit timestamps when needed, and ask about a lower count or different source if useful frames remain insufficient. If direct import fails, try verified local media or stills before requesting the source.
2. Produce exactly one finished editable page per frame and map it to its intended position. In replica mode, transcribe the visible text and rebuild its placement, figures, and diagrams. Use `image-to-editable-ppt` when installed or author native objects for Visual2PPT. In adaptation, use new material within the selected scope.
3. Render the exact PPTX in WPS. Compare source wording and placement for replicas, and check layout and content within the selected scope for adaptations. Verify any native animation in slideshow playback. Give the user the editable sample and original-frame comparison with the version identifier.
4. Obtain explicit approval for the exact sample before continuing. If the user edits it, export and register the returned version, then record approval using its new ID and hash.

## Continue after approval

Use `start-keyframe-adaptation` to retrieve the approved PPTX and its receipt. Replica projects receive `ready_for_replication`. Continue from the approved native pages and restore any remaining pages from the original visible source. Adaptation projects receive `ready_for_adaptation` and can add pages within the approved scope. Reuse the approved slides and preserve their editable objects and animation.

Reopen and render the full deck in WPS. Verify reuse of the approved pages and review the remaining pages, native formulas, data editability and playback as applicable. Keep frame and sample mappings with the project.

The [project contract](project-contract.md#keyframe-sample-review) describes the commands that record samples, approvals, asset declarations and the handoff to native slide editing.
