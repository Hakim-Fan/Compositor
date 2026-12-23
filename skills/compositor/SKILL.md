---
name: compositor
description: >
  Operate the Compositor macOS image editor via its lightweight 3-tool MCP server
  (`search_compositor_tools`, `get_tool_schema`, `invoke_compositor_tool`) and local
  Python helper scripts. Use whenever creating, inspecting, compositing, retouching,
  color-grading, masking, painting, animating GIFs, developing RAW photos, adding
  layer effects, or exporting images in Compositor or `.comp` projects.
---

# Compositor Agent Skill

Compositor is a macOS GPU-accelerated image editor for compositing and photo work.
Its MCP server intentionally exposes only **3 meta-tools** to minimize token overhead:

1. `search_compositor_tools(query?, category?)` — discover tool names and summaries (local, instant, does not wake the app).
2. `get_tool_schema(name)` — fetch exact JSON input schema and constraints before calling a tool (local, instant).
3. `invoke_compositor_tool(name, args?)` — execute any of the 30 underlying Compositor tools in the live app.

When your environment also supports running local shell/Python commands, the bundled scripts in `scripts/` make multi-step editing faster and unlock `.comp` features that MCP alone does not expose.

---

## 1. Choose the Right Execution Path

Pick the path that fits the task (and combine them in **Hybrid** mode when needed):

| Scenario | Recommended Path | Why |
| --- | --- | --- |
| Live edits on an open/unsaved tab where **undo history** must be preserved | **MCP meta-tools** | Every edit enters Compositor's native undo stack (`⌘Z`). |
| Native menus/filters (Remove Background, Select Subject, Auto Levels, Crop, Align, Flip) | **MCP** (`list_commands` → `run_command`) | Reaches Compositor's native menu & tool commands directly. |
| Unattended 16-bit camera RAW develop, GIF timeline, linked movies | **MCP** (`import_media` with `raw`, `select_gif_frame`, `set_gif_delay`) | Handled natively by Compositor's RAW/GIF engines. |
| Visual inspection or final flattened GPU export | **MCP** (`preview`, `export_png`) | Exact GPU render including blend modes, adjustments, masks, effects. |
| Multi-step MCP workflow (4+ edits) with shell access | **`scripts/compositor_mcp_ctl.py batch`** | Runs all steps in one stdio session with `$0.id` / `$prev.active_layer_id` chaining in a single turn. |
| **Layer Effects** (Drop Shadow, Stroke, Glow, Inner Shadow, Color Overlay, Fill), **Clipping Masks**, **Alignment Guides**, **Rich Text runs**, **Squircle/Stroked Shapes** | **`scripts/comp_tool.py`** (or direct `.comp` edit) | Not exposed by individual MCP tools; live-reloads in open Compositor within ~0.3s. |
| Procedural gradients, solid plates, soft vignette/feathered masks, offline `.comp` inspection/validation | **`scripts/comp_tool.py`** | Zero external Python deps; catches schema errors before Compositor silently rejects a `.comp`. |

> **Hybrid Power Pattern**: Generate procedural assets/masks with `comp_tool.py gen-png` → import or assemble via MCP (keeps undo) OR apply Layer Effects / Clipping Masks via `comp_tool.py` → `comp_tool.py validate` → wait ~0.5s for live reload → verify visually with MCP `preview` → deliver via `export_png`.

---

## 2. MCP Meta-Tool Workflow

Always follow this exact progression:

1. **Discover** (if you don't know the tool name):
   Call `search_compositor_tools` with keywords (e.g. `{"query": "blur"}` or `{"category": "layer"}`).
2. **Inspect Schema** (before first use of any unfamiliar tool):
   Call `get_tool_schema` with `{"name": "<tool_name>"}` so every field name, type, enum, and range is exact. Never guess parameter names.
3. **Establish Session Context**:
   - Call `invoke_compositor_tool` with `{"name": "list_projects"}` (no `args` needed).
   - Pick the active tab (or call `select_project`, `new_project`, or `open_project`).
   - Call `invoke_compositor_tool` with `{"name": "get_project", "args": {"project_id": "<uuid>"}}` to inspect canvas dimensions, layer stack, active layer ID, supported `blend_modes`, and `adjustment_kinds`.
4. **Edit & Visually Verify**:
   - Apply edits via `invoke_compositor_tool` (passing `project_id` on all active-project tools).
   - After layout, typography, masking, or color-grading edits, call `preview` to inspect the rendered result and refine until visually clean.

### Quick Tool Routing Map (30 Tools)

Read `references/mcp-tools.md` for full parameter notes and gotchas, or call `get_tool_schema(name)`.

| Category | Tools (`*` = no `project_id` required) | When to Use |
| --- | --- | --- |
| **project** | `list_projects`* · `new_project`* · `open_project`* · `select_project`* · `get_project` · `preview` · `save_project` · `save_project_copy` · `export_png` | Manage tabs, inspect state, visually preview canvas, save `.comp`, or export flattened PNG. |
| **layer** | `add_layer` · `select_layer` · `edit_layer` · `duplicate_layer` · `move_layer` · `delete_layer` · `add_mask` | Create pixel layers/groups, rename, toggle visibility, set opacity/blend/transform, reorder, mask. |
| **content** | `import_media` · `add_text` · `add_shape` | Import images/RAW/GIF/movie/PDF/PSD/SVG; create editable text, rectangle, or ellipse layers. |
| **adjustment** | `add_adjustment` · `set_adjustment` | Add & tune non-destructive color/filter layers (Curves, Levels, HSV, Exposure, Blur, Bloom, Vignette, Sharpen, etc.). |
| **selection** | `set_selection` · `invert_pixels` | Select all/none/rectangle; invert pixels inside selection; build selection before `add_mask`. |
| **paint** | `brush_stroke` | Paint undoable strokes with `airbrush`, `pen`, or `pencil` (1–256 points). |
| **gif** | `select_gif_frame` · `set_gif_delay` | Switch active GIF frame (1-based) or set uniform frame delay (20–655350 ms, or `null` for original). |
| **command** | `list_commands` · `run_command` | Discover and invoke native editor menu actions and tools. |
| **history** | `undo` · `redo` | Reverse or reapply edits in the active project's undo history. |

---

## 3. Local Script Accelerators (`scripts/`)

Both scripts use **Python 3 standard library only** (plus macOS built-in `sips`). Resolve paths relative to this skill's directory.

### A. `scripts/compositor_mcp_ctl.py` — Batch MCP & Preview-to-Disk

```bash
# Locate the installed compositor-mcp binary
python3 scripts/compositor_mcp_ctl.py locate

# Search tools or inspect a schema from shell
python3 scripts/compositor_mcp_ctl.py search "adjustment"
python3 scripts/compositor_mcp_ctl.py schema edit_layer

# Save a live canvas preview directly to a PNG file (for vision inspection or diffing)
python3 scripts/compositor_mcp_ctl.py preview <PROJECT_UUID> --out /tmp/preview.png

# Run a multi-step pipeline in ONE MCP session using $N and $prev references
python3 scripts/compositor_mcp_ctl.py batch <<'EOF'
[
  {"name": "new_project", "args": {"width": 1600, "height": 900}},
  {"name": "add_shape", "args": {"project_id": "$0.id", "kind": "rectangle", "x": 0, "y": 0, "width": 1600, "height": 900, "color": "#0F172A"}},
  {"name": "add_text", "args": {"project_id": "$0.id", "text": "Compositor", "x": 120, "y": 360, "font_size": 128, "color": "#F8FAFC"}},
  {"name": "preview", "args": {"project_id": "$0.id"}, "save_preview": "/tmp/banner-preview.png"}
]
EOF
```

### B. `scripts/comp_tool.py` — `.comp` Package Toolkit & Effects

```bash
# Inspect layer tree, IDs, masks, clipping links, effects, guides
python3 scripts/comp_tool.py inspect ~/Desktop/demo.comp

# Strictly validate all v1-v25 rules BEFORE Compositor silently rejects an edit
python3 scripts/comp_tool.py validate ~/Desktop/demo.comp

# Create a new v25 project with background fill
python3 scripts/comp_tool.py create ~/Desktop/poster.comp --width 1920 --height 1080 --bg "#0B1020"

# Generate procedural 8-bit RGBA PNGs (gradients, solids, checkerboards) or grayscale masks
python3 scripts/comp_tool.py gen-png /tmp/bg.png --width 1920 --height 1080 --kind linear-gradient --color "#0F172A" --color2 "#312E81" --angle 135

# Add any local image (auto-converts JPEG/WebP/HEIC via sips) atomically
python3 scripts/comp_tool.py add-image ~/Desktop/poster.comp /tmp/bg.png --name "Gradient BG" --position bottom

# Attach a soft procedural 8-bit grayscale mask (vignette-mask, ellipse-mask, rect-mask, linear-gradient)
python3 scripts/comp_tool.py add-mask ~/Desktop/poster.comp <LAYER_UUID> --kind ellipse-mask --feather 0.25 --inset 0.08

# Apply Layer Effects (supports convenient "#RRGGBB" color shorthand -> 0-1 RGB floats)
python3 scripts/comp_tool.py set-effects ~/Desktop/poster.comp <LAYER_UUID> --json '{
  "shadow": {"angle": 90, "distance": 24, "blur": 32, "color": "#000000", "opacity": 0.55},
  "stroke": {"size": 4, "color": "#38BDF8", "opacity": 1.0, "inside": false}
}'

# Set or clear a Clipping Mask (maskSourceID)
python3 scripts/comp_tool.py set-clipping ~/Desktop/poster.comp <TOP_LAYER_UUID> <BASE_LAYER_UUID>

# Add alignment guides / clean orphaned images & stale QuickLook preview
python3 scripts/comp_tool.py add-guide ~/Desktop/poster.comp --axis vertical --position 960
python3 scripts/comp_tool.py cleanup ~/Desktop/poster.comp
```

For full `.comp` v25 JSON recipes (rich text `colorRuns`/`fontRuns`, squircle shapes, dashed lines, adjustment JSON), read `references/comp-format.md`.

---

## 4. Operational Standards & Guardrails

Follow these rules on every Compositor task to avoid silent failures and produce crisp visual output:

### Coordinates, Stack Order, and Color Formats
- **Coordinate System**: Origin `(0, 0)` is the **top-left** corner of the canvas in document pixels. `x` grows right, `y` grows down. `rotation` is **clockwise in degrees**.
- **Layer Order**: `layers` runs **bottom to top** — index `0` is the bottom-most background, the last element draws on top.
- **Color Format Trap**:
  - **MCP tools** (`add_text`, `add_shape`, `brush_stroke`): hex string `"#RRGGBB"` (6 hex digits with leading `#`).
  - **`.comp` manifest JSON** (effects, shapes, text): normalized floats `red`, `green`, `blue` in `0.0–1.0` (note: `comp_tool.py set-effects` accepts `"color": "#RRGGBB"` shorthand and converts automatically).
- **Opacity**: Always `0.0` to `1.0` (never `0–100`).

### Non-Destructive Editing Priority
- Prefer **adjustment/filter layers** (`add_adjustment` + `set_adjustment`) over destructive pixel filters so settings stay tweakable.
- Prefer **layer masks** (`add_mask` or `comp_tool.py add-mask`) over erasing pixels.
- Organize multi-element compositions into named **groups** (`add_layer(kind="group", name="...")`) and give every layer a clear semantic name.
- **Adjustment Tuning Rule**: Always call `get_project` right after `add_adjustment` to inspect the exact populated settings object for that `kind`, then pass only the nested fields you want to change to `set_adjustment` (it performs a deep merge).

### Visual Verification Loop (Mandatory for Visual Work)
- Never stop blindly after creating a layout, poster, photo composite, or color grade.
- Call `preview` (or `compositor_mcp_ctl.py preview ... --out ...`), inspect the actual image for:
  - Text clipping, awkward line wraps, or weak contrast against the background
  - Misaligned margins, overlapping elements, or clipped edges
  - Harsh mask seams, blown highlights, or overly strong effects
- Fix issues using `edit_layer` / `set_adjustment` / `undo` and re-preview before declaring completion.

### File Safety, Live-Reload & Error Handling
- **Protect Unsaved Work**: Before modifying a `.comp` package on disk with `comp_tool.py`, check `modified` via `list_projects`/`get_project`. If `modified: true`, save first via `save_project` (or work via MCP instead) so Compositor does not prompt with a revert conflict.
- **Undo Awareness**: Disk reloads of `.comp` clear Compositor's session undo stack; keep edits in MCP when the user expects `⌘Z` history.
- **Atomic `.comp` Writes**: Always write new/changed PNGs into `images/` first, remove `QuickLook/`, validate with `comp_tool.py validate`, and atomically rename `.manifest.json.tmp` → `manifest.json`. (`comp_tool.py` handles this automatically.)
- **No Overwrites on Export**: `export_png` and `save_project_copy` intentionally refuse to overwrite existing files. Always choose a fresh output path.
- **Native Command Dialogs**: If `run_command` returns `{"waiting_for_person": true}`, Compositor opened a panel/dialog for the user. Inform the user and wait — do not spam further edits while a dialog is open.
- **Timeout Recovery**: If an MCP call times out, call `get_project` first to check whether the edit already landed before retrying (prevents duplicate layers).
- **Group & Clipping Deletion**: MCP `delete_layer` intentionally refuses deleting groups or live clipping-mask sources; inform the user or release the link first.

---

## 5. Common Playbooks

### Poster / Banner / UI Graphic
1. Create canvas (`new_project` or `comp_tool.py create`) with clear visual hierarchy (safe margins ≥ 6–8% of canvas width).
2. Lay down a clean background (gradient PNG via `comp_tool.py gen-png` + `import_media`, or base shape).
3. Add focal imagery/shapes, position with `edit_layer`, and enhance separation using subtle `shadow` / `outerGlow` / `stroke` via `comp_tool.py set-effects` or dark scrim layers.
4. Add headline, subheadline, and metadata text layers (`add_text`) with clear size contrast (e.g. 2.5×–3× ratio between title and body).
5. Run `preview`, critique alignment & readability, refine, then `export_png`.

### Unattended Camera RAW Batch Develop
1. Ensure a project tab is active (`new_project` or `select_project`).
2. Call `import_media` with `path` to the `.NEF`/`.CR3`/`.ARW`/`.DNG` file and `"raw": {}` (as-shot) or overrides like `{"exposure": 0.35, "temperature": 5400, "boost": 0.9}`.
3. Remember `noise_reduction`, `lens_correction`, and `highlight_recovery` depend on camera support; if an error names an unsupported field, omit it and retry.
4. Layer non-destructive `Curves`, `Exposure`, `Color Balance`, `Sharpen`, or `Vignette` adjustments on top, inspect via `preview`, and `export_png`.

### Compositing Cutouts with Seamless Color Matching
1. Import background and foreground subject (`import_media`).
2. If subject needs background removal, check `list_commands` for the native Remove Background / Select Subject command or attach a soft feathered mask (`comp_tool.py add-mask`).
3. Match lighting and color temperature by placing a `Curves` or `Color Balance` adjustment above the subject and clipping it (`comp_tool.py set-clipping`) so it affects only the subject.
4. Add subtle grounding shadow (`brush_stroke` with low-opacity soft `airbrush` on a layer underneath, or `shadow` effect) and unify both layers with a top-level `Vignette` or `Grain` adjustment.
5. Verify with `preview` and export.
