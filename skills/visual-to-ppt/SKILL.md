---
name: visual-to-ppt
description: Create editable PPTX from separate content and visual design references. Turn text, images, and public papers into a WPS-editable presentation following the style of an image, local video, public Bilibili video, direct HTTPS video, or written style brief. Reuse native slide objects, fill missing illustration slots with labeled AI art, and revise only specified parts of a user-edited PPTX or explicitly reflow it. Use image-to-editable-ppt for strict page replicas.
---

# Visual2PPT

Use the user's material for claims and data, and their visual reference for layout and styling. Deliver a deck that opens in WPS with editable text, tables, suitable charts, whole formulas, and independent picture slots.

For a concrete video reference, follow the [keyframe sample workflow](references/video-template-workflow.md). Save the user's quality, scope, animation, keyframe count and asset choices. Ask only for unresolved decisions without defaults. Submit one finished editable sample page per selected frame. After approval of that exact sample version, reuse its pages in the full deck. Use the general route for loose inspiration.

## Start

Use the Python environment identified by the user or the active project's `.venv`. The CLI is `scripts/visual2ppt_cli.py` relative to this skill. Run `doctor` before the first build. The native PPTX backend is bundled. Papers, video, equations and image generation have optional prerequisites in the workflow.

1. Identify the content and visual reference explicitly. For a missing or ambiguous role, ask one concise Grill round. An image may have both roles if the user confirms. Local video, public Bilibili, and direct HTTPS video supply visual evidence only. A paper supplies source content. Read [workflow and inputs](references/workflow.md).
2. Prepare the sources and inspect actual page images, figures, or extracted video frames. Record style anchors for palette, typography, grid and reusable components, with a visible observation and applied slide/object IDs. Start from the reference skeleton where the new content fits. Ask the user through a focused review when a major layout change, split, or omission is needed.
3. Author an editable scene of native objects and illustration slots using [the project contract](references/project-contract.md). Track source locators at object level. Use a source figure when data are unavailable and a native column or line chart only for complete, verified data. Give compact native charts explicit tick and legend sizes, a meaningful scale for the source metric, and space for complete category labels. Keep structured diagrams editable as nodes, arrows, and labels.
4. Where the project allows generated images and a configured adapter is available, generate only missing illustrative assets. Use supplied images directly. Every generated asset needs a separate visible label and replaceable picture slot. A failed or unavailable generation leaves an explicit placeholder.
5. Build and render the actual deck in WPS. Follow the [quality review](references/quality-review.md) with an evaluator separate from the author. Repair only evidenced local findings, up to two agent revisions, and re-export affected changes. Deliver the accepted PPTX and requested review files. Include a preview and hashed handoff archive when the user has left the deliverables open.

## Continue or revise

Use the user's returned PPTX as the working source and the handoff as the checkpoint. Apply only named edits on a copy. For explicit whole-deck reflow, propose changes against current objects, preserve human edits and locks, and ask about each blocking conflict. A real replacement removes the corresponding temporary AI or missing-image label. See [WPS and revision procedure](references/workflow.md#review-in-wps-and-revise).
