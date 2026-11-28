# Video reference workflow

Use this route for a concrete video reference. If the user asks for loose inspiration, follow the general authoring route with their presentation preferences.

## Set the project preferences

Record the user's choices and save them with the project. Ask about unresolved choices for quality, scope and animation. Apply the documented defaults for sample count and assets unless the user specifies alternatives.

| Project field | Choices |
| --- | --- |
| `priority` | `quality_first` weighs clarity, concision, visual quality and teaching order first. `balanced` preserves characteristic compositions when they support the lesson. `fidelity_first` aims to match the frames closely while keeping the deck legible and correct. |
| `change_scope` | `preserve_layout` keeps regions and relative placement. `within_slide` allows objects and content within a slide to be reorganized. `restructure` also allows chapter and page structure to change within user constraints. |
| `animation` | `none` keeps the deck static. `explanatory` gives selected concepts native, presenter-paced builds. `broad` also adds restrained effects across more pages or slide boundaries. |
| `keyframe_count` | `auto` selects the useful distinct compositions, usually 3–8. Integers from 3 through 8 request exactly that many samples. If a deck has only one or two slides, use that many in auto mode. Check a fixed choice against the requested total before authoring. |

Set the separate `asset_policy` object to control which pictures may enter the slides. `allow_source_crops` defaults to true for original video crops. `allow_web_images` and `allow_ai_images` default to false. The switches are independent. Native diagrams, local plots and directly provided project assets remain available. A comparison of the source and draft may still show the reference frames. Cite web images and preserve a visible label on generated illustrations.

All options preserve the user's fixed requirements and approved wording. Carry declared locks through draft `locked` and revision `locked_ids` where available, and verify them after desktop editing. Set `keyframe_gate` to `true` for this review route in versions of the CLI with the keyframe commands.

## Submit reusable keyframe slides

1. Open the original video. Select legible frames with distinct compositions at the requested count and record source identity, time and useful regions. Prefer stable holds. For a fixed count, inspect the candidate report, increase `max_frames` or provide more explicit timestamps when needed, and ask about a lower count or different source if useful frames remain insufficient. If direct import fails, try verified local media or stills before requesting the source.
2. Produce exactly one finished editable sample page per frame. Use the actual topic and make each page ready to place in the final deck. Establish a consistent layout and map samples to intended final positions. Apply the agreed priority and scope to text, native charts, whole formulas, diagrams and independent picture crops. For close replicas, use `image-to-editable-ppt` when installed or the native compiler. For quality-first samples, keep source features that support the new content and improve the areas allowed by the brief.
3. Render the exact sample PPTX in WPS. Check alignment, spacing, concise reading order, figures and teaching content. For native animations, verify the targets and click order after reopening and check actual slideshow playback. A static preview shows the complete build state. Give the user the editable sample and an original-frame comparison with a version identifier.
4. Wait for explicit approval of that sample before authoring the remaining pages. If the user returns edits, preserve them and use their instruction to proceed as approval of the returned version. A file upload leaves review pending until the user confirms it. Record the approved version, frame order, hash and project choices.

## Continue after approval

Reuse the actual approved slides in the full deck, including native objects and animation. Add the remaining pages around them. Follow the approved scope and asset policy. Prefer native charts and diagrams, with linked data labels for charts. Use Python or Octave for plots as needed. When the corresponding switches are enabled, use sourced web assets or labeled generated illustrations. A quality-first DFS project with permitted source crops can put a suitable original crop on the left, an editable graph or code on the right, and a concise caption below.

Reopen and render the full deck in WPS. Verify reuse of the approved pages and review the remaining pages, native formulas, data editability and playback as applicable. Keep frame and sample mappings with the project.

The [project contract](project-contract.md#keyframe-sample-review) describes the commands that record samples, approvals, asset declarations and the handoff to native slide editing.
