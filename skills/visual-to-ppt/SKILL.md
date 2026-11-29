---
name: visual-to-ppt
description: Recreate concrete image or video references as editable PPTX for WPS, preserving visible text, content, and layout by default. Explicitly adapt references for new content or author from a written style brief. Review video keyframe samples before reusing them, and revise specified objects in user-edited decks.
---

# Visual2PPT

For a concrete image or video, default to `fidelity_first`, `replicate_only`, and `none`. Use its visible text, content, and layout as the source. Ignore separately supplied target content in that mode. Rebuild recognizable text and geometry as editable objects and keep permitted source crops separate. Pure replica mode disables AI illustration generation.

Follow the [keyframe sample workflow](references/video-template-workflow.md) for concrete video. Submit one editable sample page per selected frame, obtain approval for the exact version, and reuse the approved pages. For explicit adaptation, set `preserve_layout`, `within_slide`, or `restructure` and use the user's content. Use the general authoring route for a loose written style brief with content.

## Start

Use the Python environment identified by the user or the active project's `.venv`. The CLI is `scripts/visual2ppt_cli.py` relative to this skill. Run `doctor` before the first build. The native PPTX backend is bundled. Papers, video, equations and image generation have optional prerequisites in the workflow.

1. Identify the requested route and reference. For a concrete replica, a single image or video reference is sufficient. For adaptation or general authoring, identify content and reference roles and ask only for unresolved inputs. Read [workflow and inputs](references/workflow.md).
2. Prepare sources and inspect the actual images, figures, or video frames. Record visible style anchors and link them to slide or object IDs. For replica pages, transcribe the original visible wording and match placement. For adaptation, ask the user before a material change beyond the selected scope.
3. Author an editable scene of native objects and illustration slots using [the project contract](references/project-contract.md). Track source locators at object level. Use a source figure when data are unavailable and a native column or line chart only for complete, verified data. Give compact native charts explicit tick and legend sizes, a meaningful scale for the source metric, and space for complete category labels. Keep structured diagrams editable as nodes, arrows, and labels.
4. For authoring projects that allow image generation, use the configured adapter only for missing illustrative assets. Every generated asset needs a visible label and replaceable picture slot. A failed or unavailable generation leaves an explicit placeholder.
5. Render the actual deck in WPS. Complete the video sample approval path before continuing a gated project. Follow the [quality review](references/quality-review.md) with an evaluator separate from the author. Repair evidenced local findings, up to two agent revisions, and re-export affected changes. Deliver the accepted PPTX and requested review files. Include a preview and hashed handoff archive when the user has left the deliverables open.

## Continue or revise

Use the user's returned PPTX as the working source and the handoff as the checkpoint. Apply only named edits on a copy. For explicit whole-deck reflow, propose changes against current objects, preserve human edits and locks, and ask about each blocking conflict. A real replacement removes the corresponding temporary AI or missing-image label. See [WPS and revision procedure](references/workflow.md#review-in-wps-and-revise).
