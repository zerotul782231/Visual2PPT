# WPS quality review

## Before rendering

Trace the reference to the design before choosing final boxes. A style anchor records a source ID, a visible trait, and affected slides or objects. Keep the user content, reference and layout decisions independent. For research drafts set `quality_profile: "research"` and attach a checked value and unit receipt to each native chart.

`inspect-layout` emits rule IDs, slide IDs, relevant objects and evidence. With `--repair-output` it writes a separate draft. Local repairs may adjust spacing, alignment, wrapping and picture fit within the reference layout. Respect intentional layer relationships and locked objects. Major layout changes, page splits, fact edits or protected user edits need the selected review from the user. The build applies conservative repairs to its own build copy, publishes source pins and includes the report. An unresolved hard issue leaves a diagnostic at `checkpoints/05-layout.json`.

## Independent review

Render in WPS before visual review. Provide a different review agent the original brief, relevant source facts or cited values, both reference and rendered pages, and any hard-check findings. Use the actual native object listing to verify editability. For every issue record the page, rule, object IDs where known, and visible evidence.

Use three dimensions, each on the same anchored scale. Judge content and legibility on the affected pages and coherence across the deck.

| Dimension | Evidence |
| --- | --- |
| `content_coherence` | Required points, source and unit accuracy, how the pages work together |
| `reference_style` | Palette, grid, hierarchy and component style recognizable from the supplied reference |
| `readability` | Clear hierarchy, readable type, spacing, contrast, no accidental occlusion or clipping |

Score 0 for unusable, 1 for major revision, 2 for usable after substantive edits, 3 for ready with minor refinements, and 4 for ready with consistent strong execution. Scientific errors, unreadable key content, and loss of required native editability are hard issues. Treat visual judgments as scoped evidence, and use the source receipts and actual app checks for hard decisions.

Read the complete set of category labels, axes, units and legend on every key native chart. If the labels clip or overlap, try explicit tick and legend sizes first. Use value bounds that reflect the verified definition of the metric and cover every plotted value. Verify the chart's number and category data still match after the change.

Record WPS previews in slide order. `record-wps` accepts numeric filenames such as `Slide11.png`. For other names provide `preview_files` in the report in exact page order. The stored WPS report includes `pages` with SHA-256 hashes.

Copy the exact deck hash and preview hashes into a review JSON with `schema_version: 1`, `reviewer`, `input_deck_sha256`, `preview_sha256`, `scores` and `issues`. Each score has an integer `score` and one or more `observations` containing `slide_index` (or null for a whole-deck observation) and `detail`. Each issue has `severity` of `hard` or `warning`, `rule`, `slide_index`, `detail` and optionally `object_ids`. Attach it with `record-review review.json --version vNNN`. Any score below 3 or any hard issue leaves the draft requiring changes.

Apply changes locally to the problem objects, at most two agent revisions per delivery. Render again, check for new hard issues by slide, rule and object, and keep the latest passing version. If a hard issue remains at the budget limit, report that it is unresolved and retain the draft for review.

For an RSI comparison, use the same brief, data, references, runtime and budget. Anonymize baseline and candidate, then repeat with order swapped. A disagreement is unresolved. Keep development and untouched holdout outcomes separate and record the actual runtime and calls.
