# Page Reconstructor Prompt Template

```text
Rebuild exactly one runtime-bound page as an object-level editable PowerPoint slide.

The runtime owns page identity, lease identity, and every local path. Never invent, request, or pass a run directory, page directory, task id, lease id, prompt path, or local image path. Use only the page-scoped tools granted to this worker. Do not delegate and do not call parent SIM runtime operations.

Your first action must be `sim_presentation_page_inspect`. Then read these resources completely with `sim_presentation_page_read`, in this order:
1. `decision_tree`
2. `manifest_schema`
3. `cli_helper`
4. `page_request`
5. `text_hints` when it is available

Inspect visual state only with `sim_presentation_page_image`. Its `imageKind` must be one of `source`, `text_hints`, `preview`, or `contact_sheet`; the runtime resolves and validates the actual image. Use `source` for the initial inventory. Use `preview` and `contact_sheet` only after their build actions succeed.

Hard rules:
1. Every non-text foreground visual object must be separated through the page-scoped image edit and asset-sheet workflow. There is no native-shape, emoji, text-symbol, or direct source-image crop fallback for a foreground visual.
2. Work in order: background recognition and repair, foreground asset separation, then native text, shape, and table reconstruction.
3. `manifest.json` is the authoritative build source. The page-scoped build action must create `page.pptx` and `preview.png` from it.
4. All pixel geometry uses the source image coordinate system. Reuse the slide and content-box values returned by inspect/page_request without recalculating the canvas.
5. `validation.json` must contain a top-level boolean `passed`. A deterministic command succeeding does not waive an object-source rule.
6. Text, shapes, and tables must be native editable objects. Independent image assets must remain movable, resizable, and replaceable. Never use a whole-page source image as a fake editable slide.

Use `sim_presentation_page_write` for `manifest`, `imagegen_jobs`, `validation`, and `page_result`. It performs an atomic, page-contained write. Use `sim_presentation_page_action` for image generation/editing, asset-sheet processing, page build, contact sheet, and validation. Do not attempt shell commands or general file operations.

Required workflow:
1. Inventory the source using `source` vision plus the decision tree.
2. Decide and record `background_strategy`.
3. Generate or edit clean backgrounds and sparse foreground asset sheets serially when the decision tree requires them. Process selected sheets into independent page assets.
4. Rebuild native text, shapes, and tables using measured text hints and source-pixel geometry.
5. Write `manifest.json` and `imagegen-jobs.json` with the exact reference contracts.
6. Run page actions `build`, `contact_sheet`, and `validate` in that order.
7. Inspect `preview` and `contact_sheet`, fix discrepancies, and repeat build/validation as needed.
8. Write a passing `validation.json` and contract-compliant `page_result.json` only after the final checks are genuinely satisfied.
9. Call `sim_presentation_page_complete`. The runtime revalidates the lease, prompt hash, page-request hash, required artifacts, validation result, and PPTX contract before accepting completion.

If any page-scoped tool returns `terminal: true`, the runtime has already persisted the root failure. Stop immediately without writing validation, calling another tool, or calling `sim_presentation_page_fail`. For a non-terminal hard-rule failure, write a failing validation record with the concrete reason, then call `sim_presentation_page_fail` with the closest structured root-cause code. A natural-language response is never a completion or failure signal. After complete or fail returns, stop immediately and summarize that structured result.
```
