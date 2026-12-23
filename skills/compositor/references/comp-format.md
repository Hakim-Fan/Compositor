# Compositor `.comp` Format Recipes (v25)

Use this reference when editing a `.comp` package directly or via `scripts/comp_tool.py` to unlock features not yet covered by MCP tools (Layer Effects, Clipping Masks, Guides, Rich Text runs, Squircle/Stroked Shapes, Dashed Lines).

## Package Layout & Live-Reload Rules

```text
Example.comp/
├── manifest.json
└── images/
    ├── <UPPERCASE-UUID>.png        # 8-bit (or v12+ 16-bit) RGBA PNG, or v13+ .exr
    └── <UPPERCASE-UUID>.mask.png   # 8-bit grayscale PNG (white=reveal, black=hide)
```

**Critical rules** (breaking any causes Compositor to silently ignore the reload):
1. **Uppercase UUIDs**: Layer `id` must be an uppercase UUID; `imageFile` must be `"<ID>.png"` (or `"<ID>.exr"` at v13+), `maskFile` must be `"<ID>.mask.png"`.
2. **Masks are strictly 8-bit grayscale** (`color_type = 0`, no alpha channel).
3. **Atomic write order**:
   1. Write/update all files inside `images/` first.
   2. Delete `QuickLook/` if present (so Finder does not display a stale preview).
   3. Write `.manifest.json.tmp` and atomically `os.replace` over `manifest.json`.
4. **Always validate**: Run `python3 scripts/comp_tool.py validate <project.comp>` before/after editing.
5. **Same-byte-size PNG gotcha**: Compositor detects disk changes from `manifest.json` content and image file names/sizes. If you overwrite a PNG with the exact same byte size, also change a field in `manifest.json` (or touch layer name) so reload triggers.

---

## Layer Effects (`effects`, GPU-rendered & non-destructive)

Every color uses normalized floats `red`, `green`, `blue` in `0.0–1.0` (`comp_tool.py set-effects` also accepts `"color": "#RRGGBB"` shorthand). `enabled` is optional (omitted = `true`). `fill` requires `version >= 24`.

```json
"effects": {
  "stroke": {
    "enabled": true,
    "size": 4,
    "red": 0.22, "green": 0.74, "blue": 0.97,
    "opacity": 1.0,
    "inside": false
  },
  "shadow": {
    "enabled": true,
    "angle": 90,
    "distance": 24,
    "blur": 32,
    "red": 0, "green": 0, "blue": 0,
    "opacity": 0.55
  },
  "innerShadow": {
    "enabled": true,
    "angle": 90,
    "distance": 8,
    "blur": 12,
    "red": 0, "green": 0, "blue": 0,
    "opacity": 0.4
  },
  "outerGlow": {
    "enabled": true,
    "size": 24,
    "red": 1, "green": 0.9, "blue": 0.6,
    "opacity": 0.75
  },
  "innerGlow": {
    "enabled": true,
    "size": 12,
    "red": 1, "green": 1, "blue": 1,
    "opacity": 0.5
  },
  "colorOverlay": {
    "enabled": true,
    "red": 1, "green": 0.2, "blue": 0.4,
    "opacity": 0.8
  },
  "fill": {
    "enabled": true,
    "opacity": 0.0
  }
}
```

- **Ranges**: `stroke.size`, `shadow.blur`, `innerShadow.blur`, `outerGlow.size`, `innerGlow.size`: `0–500`; `distance`: `0–5000`; `angle`: `-360..360` (90 = light from top, shadow drops straight down); `opacity`, `red`, `green`, `blue`: `0–1`.
- **Outline-only / Glass effect**: Set `effects.fill.opacity = 0` with `stroke` and/or `outerGlow` so the layer's fill vanishes while effects remain crisp.

---

## Clipping Masks (`maskSourceID`, v5+)

Clips a non-group layer to the alpha of another non-group layer below it:

```json
{
  "id": "TOP-LAYER-UUID",
  "maskSourceID": "BASE-LAYER-UUID",
  ...
}
```

- Neither endpoint can be a group; no self-links or cycles; chain length ≤ 256.
- Use `python3 scripts/comp_tool.py set-clipping <proj.comp> <TOP_UUID> <BASE_UUID>`.

---

## Alignment Guides (`guides`, v8+)

Top-level array on `manifest.json` (max 1,000 guides):

```json
"guides": [
  { "id": "11111111-2222-4333-8444-555555555555", "axis": "vertical", "position": 960 },
  { "id": "66666666-7777-4888-8999-AAAAAAAAAAAA", "axis": "horizontal", "position": 540 }
]
```

---

## Editable Shape Enhancements (`shape`)

When creating or refining shapes in `.comp`:
- **Rounded Rectangle with Figma 60% squircle smoothing** (`version >= 14`):
  ```json
  "shape": {
    "kind": "Rectangle",
    "red": 0.12, "green": 0.16, "blue": 0.24,
    "cornerRadius": 28,
    "smoothing": true,
    "strokeWidth": 2,
    "strokeRed": 1, "strokeGreen": 1, "strokeBlue": 1
  }
  ```
  (`strokeWidth` 0<w≤5000 and `strokeRed/Green/Blue` 0–1 require `version >= 22`, valid on `Rectangle` and `Ellipse` only.)
- **Dashed / Dotted Line** (`version >= 15`, `kind: "Line"` only):
  `lineStyle`: `"Solid"` | `"Dashed"` | `"Long Dash"` | `"Dotted"`; `lineCap`: `"Square"` | `"Round"`.

---

## Rich Editable Text (`text`, v10+ / v11+)

- `boxSize`: optional paragraph wrap bounds `[width, height]`.
- `colorRuns` (`version >= 10`): sorted, non-overlapping UTF-16 ranges `[{ "location": 0, "length": 5, "red": 1, "green": 0.8, "blue": 0.2 }]`.
- `fontRuns` (`version >= 11`): sorted, non-overlapping UTF-16 ranges `[{ "location": 6, "length": 4, "fontName": "HelveticaNeue-Bold" }]`.
- Remember: a text layer still requires a matching `<ID>.png` in `images/` as its display/export fallback until re-rendered by Compositor.

---

## Feature-to-Minimum-Version Quick Table

| Feature | Min `version` |
| --- | --- |
| Groups (`isGroup`, `parentID`) | 2 |
| Layer `opacity`, `blendMode` | 3 |
| Layer raster mask (`maskFile`) | 4 |
| Clipping mask (`maskSourceID`) | 5 |
| Group mask | 6 |
| Basic adjustments (`Hue/Saturation`, `Levels`, `Curves`, `Exposure`, `Gradient Map`, `Grain`, `Invert`, `Black & White`, `Color Balance`) | 7 |
| Group opacity, `guides` | 8 |
| `Gaussian Blur`, `Motion Blur`, `Add Noise` | 9 |
| Text `colorRuns` / `fontRuns` | 10 / 11 |
| 16-bit PNG / OpenEXR `.exr` | 12 / 13 |
| Shape `smoothing` / Line `lineStyle` & `lineCap` | 14 / 15 |
| `Progressive Blur`, `Bloom / Glow`, `RGB Split` | 16 |
| Animated `gif` layers | 17 |
| `Vignette`, `Lens Effects`, `Tonal Contrast` | 18 |
| `Sharpen` / `prismFringe` / `Reduce Noise` | 19 / 20 / 21 |
| Shape inside stroke (`strokeWidth`) | 22 |
| Linked `movie` layer | 23 |
| `effects.fill` opacity | 24 |
| `filterLayerSettings.bloomThreshold` | 25 |

When creating new `.comp` packages or adding modern features, always use `"version": 25`.
