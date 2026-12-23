# Compositor MCP Tool Catalog (Quick Reference)

All 30 tools are invoked through `invoke_compositor_tool(name, args)`.
Always call `get_tool_schema(name)` when you need the exact JSON schema and min/max bounds.

Tools marked **[global]** do not take `project_id`. All other tools require `project_id` matching the **currently active** tab (switch tabs first with `select_project` if needed).

---

## Project & Document (`project`)

| Tool | Required Args | Optional Args | Notes |
| --- | --- | --- | --- |
| `list_projects` **[global]** | — | — | Returns all open tabs (`id`, `title`, `active`, `modified`, `has_document`). Always call first. |
| `new_project` **[global]** | `width`, `height` (int 1–30000) | — | Opens a blank canvas in a new tab; returns full project payload. |
| `open_project` **[global]** | `path` (`.comp` path) | — | Opens an existing local `.comp` package in its own tab. |
| `select_project` **[global]** | `project_id` | — | Activates another open tab before editing it. |
| `get_project` | `project_id` | — | Returns canvas size/resolution, `active_layer_id`, `layers` (bottom → top) with populated `adjustment`/`text_style`/`shape_style`, plus supported `adjustment_kinds` and `blend_modes`. |
| `preview` | `project_id` | — | Renders flattened PNG preview (≤ 960 px on longer side) as an MCP image block. |
| `save_project` | `project_id` | — | Saves an already-named project in place. Fails on untitled tabs (use `save_project_copy`). |
| `save_project_copy` | `project_id`, `path` (`.comp`) | — | Writes a `.comp` copy to a **new** path (refuses to overwrite). Active tab stays on original file. |
| `export_png` | `project_id`, `path` (`.png`) | — | Exports full-resolution flattened PNG to a **new** path (refuses to overwrite). |

---

## Layers & Masks (`layer`)

| Tool | Required Args | Optional Args | Notes |
| --- | --- | --- | --- |
| `add_layer` | `project_id` | `kind` (`"pixel"`\|`"group"`), `name` | Adds blank pixel layer or folder above current selection. |
| `select_layer` | `project_id`, `layer_id` | — | Makes `layer_id` active (required before `add_mask`, `brush_stroke`, `invert_pixels`, GIF tools, or layer-scoped commands). |
| `edit_layer` | `project_id`, `layer_id` | `name`, `visible`, `opacity` (0–1), `blend_mode`, `transform` (`x`, `y`, `width`, `height`, `rotation`, `flip_x`, `flip_y`) | Single undo step. Cannot `transform` groups, adjustment layers, or layers with unlinked masks; cannot set `blend_mode` on groups. |
| `duplicate_layer` | `project_id`, `layer_id` | — | Native duplication preserving masks/metadata. |
| `move_layer` | `project_id`, `layer_id`, `direction` (`"up"`\|`"down"`) | — | Moves one position among siblings (`up` = toward top of stack). |
| `delete_layer` | `project_id`, `layer_id` | — | Undoable delete. Refuses groups and live clipping-mask sources. |
| `add_mask` | `project_id` | `reveal` (bool, default `true`) | Adds raster mask to active layer. Uses active selection if present; otherwise fills white (`reveal: true`) or black (`reveal: false`). |

---

## Content Creation & Import (`content`)

| Tool | Required Args | Optional Args | Notes |
| --- | --- | --- | --- |
| `import_media` | `project_id`, `path` | `raw` (object) | Imports JPEG, PNG, HEIC, TIFF, WebP, SVG, PDF (1 layer/page), GIF, movie (linked), PSD/PSB, or camera RAW. Pass `raw: {}` for unattended as-shot RAW develop or override `exposure` (-3..3), `temperature` (2000..12000), `tint` (-150..150), `boost` (0..1), `noise_reduction` (0..1), `lens_correction` (bool), `highlight_recovery` (bool). |
| `add_text` | `project_id`, `text`, `x`, `y`, `font_size` (1–2000), `color` (`#RRGGBB`) | `font` (PostScript name) | Creates editable text layer at top-left `(x, y)`. |
| `add_shape` | `project_id`, `kind` (`"rectangle"`\|`"ellipse"`), `x`, `y`, `width`, `height`, `color` (`#RRGGBB`) | — | Creates editable vector-backed shape layer. For corner radius, squircle smoothing, inside stroke, or dashed lines, edit `.comp` (`references/comp-format.md`). |

---

## Adjustments & Filter Layers (`adjustment`)

| Tool | Required Args | Optional Args | Notes |
| --- | --- | --- | --- |
| `add_adjustment` | `project_id`, `kind` | — | Non-destructive layer affecting everything below it in its folder. Does not open UI editor. |
| `set_adjustment` | `project_id`, `layer_id`, `settings` (object) | — | Deep-merges `settings` into the layer's current adjustment JSON. Always inspect `get_project` first to get exact field names. |

### Supported `kind` Values & Key Settings Paths
- **Image Adjustments**:
  - `Hue/Saturation`: `hsvSettings` (or top-level `hue`, `saturation`, `lightness`, `colorize`)
  - `Levels`: `levels` (`channel`, `ranges` array of 4: RGB, R, G, B)
  - `Curves`: `curves` (`channel`, `channels` array of 4 point lists `[{x, y}]` from 0 to 255)
  - `Exposure`: `exposureSettings` (`exposure`, `offset`, `gamma`)
  - `Gradient Map`: `gradientMapSettings` (`shadows`, `highlights`, `reversed`)
  - `Grain`: `grainSettings`
  - `Invert`: no tunable fields
  - `Black & White`: `blackWhiteSettings`
  - `Color Balance`: `colorBalanceSettings` (`shadowCyanRed`, `shadowMagentaGreen`, `shadowYellowBlue`, `mid*`, `highlight*`, `preserveLuminosity`)
- **Filter Layers**:
  - `Gaussian Blur`: `blurRadius` (0.1–250)
  - `Motion Blur`: `motionAngle` (-90..90), `motionDistance` (1–2000)
  - `Add Noise`: `noiseAmount` (0.1–400), `noiseGaussian`, `noiseMonochromatic`, `noiseSeed`
  - `Progressive Blur`: `filterLayerSettings` (`progressiveFrom`, `progressiveTo`, `progressiveStart`, `progressiveEnd`, `progressiveRadial`, `progressiveInverted`)
  - `Bloom / Glow`: `filterLayerSettings` (`bloomAmount` 0–100, `bloomRadius` 1–150, `bloomThreshold` 0–100)
  - `RGB Split`: `filterLayerSettings` (`rgbSplitDistance`, `rgbSplitBlur`, `rgbSplitAngle`, `rgbSplitRadial`, `rgbSplitCenter`, `rgbSplitReach`)
  - `Vignette`: `filterLayerSettings.vignette` (`amount`, `color`, `midpoint`, `roundness`, `feather`, `highlights`)
  - `Lens Effects`: `filterLayerSettings.lens` (`effect`: `Anamorphic Flare`\|`Starburst`\|`Mist`\|`Prism`\|`Bokeh`, plus effect-specific params)
  - `Tonal Contrast`: `filterLayerSettings.tonal` (`amount`, `radius`, `shadows`, `midtones`, `highlights`)
  - `Sharpen`: `filterLayerSettings.sharpen` (`amount` 0–300, `radius` 0.1–20)
  - `Reduce Noise`: `filterLayerSettings.reduceNoise` (`strength`, `details`, `color`, each 0–100)

Example partial update for Sharpen:
```json
{
  "name": "set_adjustment",
  "args": {
    "project_id": "<PROJECT_UUID>",
    "layer_id": "<LAYER_UUID>",
    "settings": { "filterLayerSettings": { "sharpen": { "amount": 140, "radius": 1.6 } } }
  }
}
```

---

## Selection, Paint, GIF, Native Commands & History

| Tool | Required Args | Optional Args | Notes |
| --- | --- | --- | --- |
| `set_selection` | `project_id`, `mode` (`"all"`\|`"none"`\|`"rectangle"`) | `x`, `y`, `width`, `height` (required for `rectangle`) | Rectangle must have positive size and overlap canvas. |
| `invert_pixels` | `project_id` | — | Inverts active pixel layer within current selection (or whole layer). |
| `brush_stroke` | `project_id`, `points` (1–256 `{x, y}`), `diameter` (1–2000), `hardness` (0–1), `opacity` (0.01–1), `color` (`#RRGGBB`) | `brush` (`"airbrush"`\|`"pen"`\|`"pencil"`) | Paints on active paintable layer or mask; restores previous user brush settings afterward. |
| `select_gif_frame` | `project_id`, `frame` (int ≥ 1, 1-based) | — | Active layer must be a GIF layer; stops playback and switches frame. |
| `set_gif_delay` | `project_id`, `milliseconds` (20–655350 or `null`) | — | Sets uniform delay across GIF frames; `null` restores per-frame timing. |
| `list_commands` | `project_id` | — | Lists Image, Layer, Select, Filter, View menu commands + tools with `id`, `title`, `enabled`. |
| `run_command` | `project_id`, `command_id` | — | Runs an enabled command from `list_commands`. Returns `waiting_for_person: true` if a sheet/panel opened. |
| `undo` / `redo` | `project_id` | — | Steps document undo history backward or forward. |

---

## Valid `blend_mode` Values

`Normal`, `Darken`, `Multiply`, `Color Burn`, `Linear Burn`, `Lighten`, `Screen`, `Color Dodge`, `Linear Dodge (Add)`, `Overlay`, `Soft Light`, `Hard Light`, `Vivid Light`, `Linear Light`, `Pin Light`, `Hard Mix`, `Difference`, `Exclusion`, `Subtract`, `Divide`, `Hue`, `Saturation`, `Color`, `Luminosity`.
