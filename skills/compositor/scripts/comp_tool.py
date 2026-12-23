#!/usr/bin/env python3
"""
Zero-dependency Python 3 toolkit for inspecting, validating, generating assets for,
and atomically editing Compositor `.comp` project packages (format versions 1-25).

Complements Compositor MCP with capabilities MCP does not expose directly:
  - Strict offline `.comp` validation before Compositor silently rejects a bad edit.
  - Layer effects (`stroke`, `shadow`, `innerShadow`, `outerGlow`, `innerGlow`, `colorOverlay`, `fill`).
  - Clipping masks (`maskSourceID`) and alignment guides (`guides`).
  - Procedural 8-bit RGBA PNG generation (solids, linear/radial gradients, checkerboards)
    and 8-bit Grayscale masks (vignette, feathered ellipse, feathered rect, linear gradient).
  - Atomic manifest replacement + stale `QuickLook/` cleanup so open Compositor tabs reload live.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib
from pathlib import Path
from typing import Any


CURRENT_VERSION = 25
SUPPORTED_VERSIONS = set(range(1, CURRENT_VERSION + 1)) | {27}
MAX_SIDE = 30_000
MAX_LAYERS = 10_000
MAX_GUIDES = 1_000
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_ANCESTOR_DEPTH = 64
MAX_MASK_CHAIN = 256

BLEND_MODES = {
    "Normal", "Darken", "Multiply", "Color Burn", "Linear Burn",
    "Lighten", "Screen", "Color Dodge", "Linear Dodge (Add)",
    "Overlay", "Soft Light", "Hard Light", "Vivid Light", "Linear Light", "Pin Light", "Hard Mix",
    "Difference", "Exclusion", "Subtract", "Divide",
    "Hue", "Saturation", "Color", "Luminosity",
}

SAMPLING_MODES = {"High quality", "Smooth", "Nearest"}

ADJUSTMENT_MIN_VERSION = {
    "Hue/Saturation": 7, "Levels": 7, "Curves": 7, "Exposure": 7,
    "Gradient Map": 7, "Grain": 7, "Invert": 7, "Black & White": 7, "Color Balance": 7,
    "Gaussian Blur": 9, "Motion Blur": 9, "Add Noise": 9,
    "Progressive Blur": 16, "Bloom / Glow": 16, "RGB Split": 16,
    "Vignette": 18, "Lens Effects": 18, "Tonal Contrast": 18,
    "Sharpen": 19,
    "Reduce Noise": 21,
}

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")


# ---------------------------------------------------------------------------
# Color & PNG primitives (pure Python standard library, zero pip dependencies)
# ---------------------------------------------------------------------------

def parse_hex_rgba(value: str, default_alpha: int = 255) -> tuple[int, int, int, int]:
    m = HEX_RE.match(value.strip())
    if not m:
        raise ValueError(f"Invalid hex color '{value}'. Expected #RRGGBB or #RRGGBBAA.")
    rgb = int(m.group(1), 16)
    alpha = int(m.group(2), 16) if m.group(2) else default_alpha
    return ((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255, alpha)


def parse_hex_floats(value: str) -> tuple[float, float, float]:
    r, g, b, _ = parse_hex_rgba(value)
    return (round(r / 255.0, 6), round(g / 255.0, 6), round(b / 255.0, 6))


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png(width: int, height: int, rows: list[bytes], color_type: int) -> bytes:
    """Encode 8-bit PNG. color_type: 6 = RGBA, 0 = Grayscale."""
    if width < 1 or height < 1:
        raise ValueError("PNG dimensions must be >= 1.")
    raw = bytearray()
    for row in rows:
        raw.append(0)  # Filter type 0 (None)
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def read_png_info(path: Path) -> dict[str, int]:
    data = path.read_bytes()
    if len(data) < 29 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError(f"{path.name} is not a valid PNG file.")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", data[16:26])
    return {"width": width, "height": height, "bit_depth": bit_depth, "color_type": color_type}


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def generate_rgba_png(
    width: int,
    height: int,
    kind: str,
    color1: tuple[int, int, int, int],
    color2: tuple[int, int, int, int],
    angle: float = 90.0,
    cx: float = 0.5,
    cy: float = 0.5,
    radius: float = 0.7,
    cell: int = 32,
) -> bytes:
    if kind == "solid":
        row = bytes(color1) * width
        return encode_png(width, height, [row] * height, color_type=6)

    if kind == "checkerboard":
        cell = max(1, cell)
        c1, c2 = bytes(color1), bytes(color2)
        row_a = b"".join(c1 if ((x // cell) % 2 == 0) else c2 for x in range(width))
        row_b = b"".join(c2 if ((x // cell) % 2 == 0) else c1 for x in range(width))
        rows = [row_a if ((y // cell) % 2 == 0) else row_b for y in range(height)]
        return encode_png(width, height, rows, color_type=6)

    r1, g1, b1, a1 = color1
    r2, g2, b2, a2 = color2
    dr, dg, db, da = r2 - r1, g2 - g1, b2 - b1, a2 - a1
    rows: list[bytes] = []

    if kind == "linear-gradient":
        rad = math.radians(angle)
        dx, dy = math.cos(rad), math.sin(rad)
        # Project corners onto direction vector to normalize [0, 1] across canvas.
        corners = [0.0, dx, dy, dx + dy]
        lo, hi = min(corners), max(corners)
        span = hi - lo if hi != lo else 1.0
        inv_w = 1.0 / max(1, width - 1)
        inv_h = 1.0 / max(1, height - 1)
        for y in range(height):
            ny = y * inv_h
            row = bytearray(width * 4)
            base_proj = ny * dy
            for x in range(width):
                t = max(0.0, min(1.0, ((x * inv_w) * dx + base_proj - lo) / span))
                o = x * 4
                row[o] = int(round(r1 + dr * t))
                row[o + 1] = int(round(g1 + dg * t))
                row[o + 2] = int(round(b1 + db * t))
                row[o + 3] = int(round(a1 + da * t))
            rows.append(bytes(row))
        return encode_png(width, height, rows, color_type=6)

    if kind == "radial-gradient":
        radius = max(1e-4, radius)
        inv_w = 1.0 / max(1, width - 1)
        inv_h = 1.0 / max(1, height - 1)
        for y in range(height):
            dy_n = y * inv_h - cy
            dy2 = dy_n * dy_n
            row = bytearray(width * 4)
            for x in range(width):
                dx_n = x * inv_w - cx
                t = min(1.0, math.sqrt(dx_n * dx_n + dy2) / radius)
                o = x * 4
                row[o] = int(round(r1 + dr * t))
                row[o + 1] = int(round(g1 + dg * t))
                row[o + 2] = int(round(b1 + db * t))
                row[o + 3] = int(round(a1 + da * t))
            rows.append(bytes(row))
        return encode_png(width, height, rows, color_type=6)

    raise ValueError(f"Unsupported RGBA PNG kind '{kind}'.")


def generate_mask_png(
    width: int,
    height: int,
    kind: str,
    feather: float = 0.15,
    inset: float = 0.05,
    angle: float = 90.0,
    invert: bool = False,
) -> bytes:
    """Generate an 8-bit grayscale mask PNG (255 = reveal, 0 = hide)."""
    feather = max(0.0, min(1.0, feather))
    inset = max(0.0, min(0.49, inset))

    if kind == "solid":
        val = 0 if invert else 255
        return encode_png(width, height, [bytes([val]) * width] * height, color_type=0)

    inv_w = 1.0 / max(1, width - 1)
    inv_h = 1.0 / max(1, height - 1)
    rows: list[bytes] = []

    if kind == "linear-gradient":
        rad = math.radians(angle)
        dx, dy = math.cos(rad), math.sin(rad)
        corners = [0.0, dx, dy, dx + dy]
        lo, hi = min(corners), max(corners)
        span = hi - lo if hi != lo else 1.0
        for y in range(height):
            ny = y * inv_h
            row = bytearray(width)
            for x in range(width):
                t = max(0.0, min(1.0, ((x * inv_w) * dx + ny * dy - lo) / span))
                v = 1.0 - t if invert else t
                row[x] = int(round(v * 255))
            rows.append(bytes(row))
        return encode_png(width, height, rows, color_type=0)

    if kind in ("ellipse-mask", "vignette-mask", "radial-gradient"):
        rx = max(1e-4, 0.5 - inset)
        ry = max(1e-4, 0.5 - inset)
        inner = max(0.0, 1.0 - feather)
        for y in range(height):
            ny = (y * inv_h - 0.5) / ry
            ny2 = ny * ny
            row = bytearray(width)
            for x in range(width):
                nx = (x * inv_w - 0.5) / rx
                dist = math.sqrt(nx * nx + ny2)
                # 1 inside, smoothly falling to 0 at edge 1.0.
                cov = 1.0 - smoothstep(inner, 1.0, dist)
                if invert:
                    cov = 1.0 - cov
                row[x] = int(round(cov * 255))
            rows.append(bytes(row))
        return encode_png(width, height, rows, color_type=0)

    if kind == "rect-mask":
        f = max(0.0, feather * 0.5)
        for y in range(height):
            ny = y * inv_h
            dy_edge = min(ny, 1.0 - ny)
            cy_cov = smoothstep(inset, inset + f, dy_edge) if f > 0 else (1.0 if dy_edge >= inset else 0.0)
            row = bytearray(width)
            for x in range(width):
                nx = x * inv_w
                dx_edge = min(nx, 1.0 - nx)
                cx_cov = smoothstep(inset, inset + f, dx_edge) if f > 0 else (1.0 if dx_edge >= inset else 0.0)
                cov = cx_cov * cy_cov
                if invert:
                    cov = 1.0 - cov
                row[x] = int(round(cov * 255))
            rows.append(bytes(row))
        return encode_png(width, height, rows, color_type=0)

    raise ValueError(f"Unsupported mask kind '{kind}'.")


def convert_to_png_via_sips(src: Path, dest: Path) -> None:
    """Convert any macOS-supported image format to PNG using built-in `sips`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["/usr/bin/sips", "-s", "format", "png", str(src), "--out", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"sips failed to convert {src}: {proc.stderr.strip() or proc.stdout.strip()}")


# ---------------------------------------------------------------------------
# .comp package helpers
# ---------------------------------------------------------------------------

def load_manifest(project_dir: Path) -> dict[str, Any]:
    manifest_path = project_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No manifest.json found in {project_dir}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def save_manifest_atomic(project_dir: Path, manifest: dict[str, Any], remove_quicklook: bool = True) -> None:
    """Atomically write manifest.json and clear stale QuickLook preview."""
    if remove_quicklook:
        ql = project_dir / "QuickLook"
        if ql.exists():
            shutil.rmtree(ql, ignore_errors=True)
    payload = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    data = payload.encode("utf-8")
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("Encoded manifest exceeds Compositor's 4 MiB limit.")
    tmp_path = project_dir / ".manifest.json.tmp"
    with open(tmp_path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, project_dir / "manifest.json")


def is_valid_uuid_upper(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return str(parsed).upper() == value


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_transform(t: Any, label: str, errors: list[str]) -> None:
    if not isinstance(t, dict):
        errors.append(f"{label}: missing or non-object transform.")
        return
    origin = t.get("origin")
    size = t.get("size")
    if not (isinstance(origin, list) and len(origin) == 2 and all(is_finite_number(v) for v in origin)):
        errors.append(f"{label}: transform.origin must be [x, y] finite numbers.")
    if not (isinstance(size, list) and len(size) == 2 and all(is_finite_number(v) and v > 0 for v in size)):
        errors.append(f"{label}: transform.size must be [w, h] positive numbers.")
    if not is_finite_number(t.get("rotation", 0)):
        errors.append(f"{label}: transform.rotation must be a finite number.")
    if "sampling" in t and t["sampling"] not in SAMPLING_MODES:
        errors.append(f"{label}: invalid transform.sampling '{t['sampling']}'.")


def find_layer(manifest: dict[str, Any], layer_id: str) -> dict[str, Any]:
    target = layer_id.upper()
    for layer in manifest.get("layers", []):
        if str(layer.get("id", "")).upper() == target:
            return layer
    raise KeyError(f"Layer '{layer_id}' not found in manifest.")


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_inspect(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    images_dir = proj / "images"

    layers = manifest.get("layers", [])
    summary_layers = []
    for idx, layer in enumerate(layers):
        kind = (
            "group" if layer.get("isGroup") else
            "adjustment" if layer.get("adjustment") else
            "video" if layer.get("movie") else
            "gif" if layer.get("gif") else
            "text" if layer.get("text") else
            "shape" if layer.get("shape") else
            "pixel"
        )
        img_info = None
        if layer.get("imageFile"):
            img_path = images_dir / layer["imageFile"]
            if img_path.is_file() and img_path.suffix.lower() == ".png":
                try:
                    img_info = read_png_info(img_path)
                except ValueError:
                    img_info = {"error": "invalid PNG"}
        effects = sorted(k for k, v in (layer.get("effects") or {}).items() if v is not None)
        summary_layers.append({
            "index": idx,
            "id": layer.get("id"),
            "name": layer.get("name"),
            "kind": kind,
            "visible": layer.get("isVisible", True),
            "parentID": layer.get("parentID"),
            "opacity": layer.get("opacity", 1.0),
            "blendMode": layer.get("blendMode", "Normal"),
            "transform": layer.get("transform"),
            "imageFile": layer.get("imageFile"),
            "imageInfo": img_info,
            "maskFile": layer.get("maskFile"),
            "maskEnabled": layer.get("maskEnabled", True) if layer.get("maskFile") else None,
            "maskSourceID": layer.get("maskSourceID"),
            "effects": effects,
            "adjustmentKind": (layer.get("adjustment") or {}).get("kind"),
        })

    out = {
        "project": str(proj.resolve()),
        "version": manifest.get("version"),
        "documentID": manifest.get("documentID"),
        "canvas": {
            "width": manifest.get("width"),
            "height": manifest.get("height"),
            "resolution": manifest.get("resolution", 72),
            "colorSpace": manifest.get("colorSpace"),
        },
        "activeLayerID": manifest.get("activeLayerID"),
        "guides": manifest.get("guides") or [],
        "layerCount": len(summary_layers),
        "layersBottomToTop": summary_layers,
    }

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    c = out["canvas"]
    print(f"Project: {proj.name} (v{out['version']}, {c['width']}x{c['height']} px @ {c['resolution']} dpi, {c['colorSpace']})")
    print(f"Document ID: {out['documentID']}  Active Layer: {out['activeLayerID'] or '-'}")
    if out["guides"]:
        g_str = ", ".join(f"{g['axis'][0].upper()}@{g['position']}" for g in out["guides"])
        print(f"Guides ({len(out['guides'])}): {g_str}")
    print(f"Layers ({len(summary_layers)}, shown top -> bottom):")
    for item in reversed(summary_layers):
        vis = "V" if item["visible"] else "H"
        active = "*" if item["id"] == out["activeLayerID"] else " "
        t = item["transform"] or {}
        orig = t.get("origin", [0, 0])
        size = t.get("size", [0, 0])
        extras = []
        if item["adjustmentKind"]:
            extras.append(f"adj={item['adjustmentKind']}")
        if item["maskFile"]:
            extras.append("mask" if item["maskEnabled"] else "mask(off)")
        if item["maskSourceID"]:
            extras.append(f"clip->{item['maskSourceID'][:8]}")
        if item["effects"]:
            extras.append("fx=" + ",".join(item["effects"]))
        if item["parentID"]:
            extras.append(f"in={item['parentID'][:8]}")
        extra_str = ("  " + " ".join(extras)) if extras else ""
        print(
            f" {active}[{item['index']:>2}] {vis} {item['kind']:<10} {item['name']!r:<22} "
            f"id={item['id']} op={item['opacity']:.2f} {item['blendMode']} "
            f"({orig[0]:.0f},{orig[1]:.0f} {size[0]:.0f}x{size[1]:.0f}){extra_str}"
        )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    errors: list[str] = []
    warnings: list[str] = []

    manifest_path = proj / "manifest.json"
    if not proj.is_dir():
        errors.append(f"Project path is not a directory: {proj}")
    elif not manifest_path.is_file():
        errors.append("Missing manifest.json.")

    if errors:
        print(json.dumps({"valid": False, "errors": errors, "warnings": warnings}, indent=2))
        return 1

    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        errors.append("manifest.json exceeds 4 MiB limit.")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"Invalid JSON in manifest.json: {exc}")
        print(json.dumps({"valid": False, "errors": errors, "warnings": warnings}, indent=2))
        return 1

    if manifest.get("format") != "com.compositor.project":
        errors.append("manifest.format must be 'com.compositor.project'.")
    version = manifest.get("version")
    if not isinstance(version, int) or version not in SUPPORTED_VERSIONS:
        errors.append(f"Unsupported manifest.version '{version}'. Supported: 1..{CURRENT_VERSION} and 27.")
        version = CURRENT_VERSION
    if manifest.get("colorSpace") != "sRGB":
        errors.append("manifest.colorSpace must be 'sRGB'.")

    res = manifest.get("resolution")
    if res is not None and (not is_finite_number(res) or not (1 <= res <= 9600)):
        errors.append("manifest.resolution must be between 1 and 9600.")

    w, h = manifest.get("width"), manifest.get("height")
    if not (isinstance(w, int) and 1 <= w <= MAX_SIDE and isinstance(h, int) and 1 <= h <= MAX_SIDE):
        errors.append(f"Canvas width/height must be integers in 1..{MAX_SIDE}.")

    layers = manifest.get("layers")
    if not isinstance(layers, list):
        errors.append("manifest.layers must be an array.")
        layers = []
    elif len(layers) > MAX_LAYERS:
        errors.append(f"Layer count {len(layers)} exceeds maximum {MAX_LAYERS}.")

    images_dir = proj / "images"
    referenced_files: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}

    for idx, layer in enumerate(layers):
        label = f"layers[{idx}] ({layer.get('name', '?')})"
        lid = layer.get("id")
        if not is_valid_uuid_upper(lid):
            errors.append(f"{label}: id '{lid}' must be a valid uppercase UUID string.")
        elif lid in by_id:
            errors.append(f"{label}: duplicate layer id '{lid}'.")
        else:
            by_id[lid] = layer

        name = layer.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.encode("utf-8")) > 16384:
            errors.append(f"{label}: name must be non-empty (<= 16384 bytes).")

        validate_transform(layer.get("transform"), label, errors)

        is_group = bool(layer.get("isGroup"))
        if is_group and version == 1:
            errors.append(f"{label}: groups require version >= 2.")
        if layer.get("parentID") is not None and version == 1:
            errors.append(f"{label}: parentID requires version >= 2.")

        opacity = layer.get("opacity", 1.0)
        blend = layer.get("blendMode", "Normal")
        if not is_finite_number(opacity) or not (0.0 <= opacity <= 1.0):
            errors.append(f"{label}: opacity must be in 0..1.")
        if blend not in BLEND_MODES:
            errors.append(f"{label}: unsupported blendMode '{blend}'.")
        if version < 3 and (opacity != 1.0 or blend != "Normal"):
            errors.append(f"{label}: non-default opacity/blendMode requires version >= 3.")
        if is_group:
            if blend != "Normal":
                errors.append(f"{label}: group blendMode must be 'Normal'.")
            if opacity != 1.0 and version < 8:
                errors.append(f"{label}: group opacity requires version >= 8.")
            if layer.get("imageFile") is not None:
                errors.append(f"{label}: group layer cannot have imageFile.")

        img_file = layer.get("imageFile")
        if img_file is not None:
            expected_png = f"{lid}.png"
            expected_exr = f"{lid}.exr"
            if img_file == expected_exr:
                if version < 13:
                    errors.append(f"{label}: EXR imageFile requires version >= 13.")
            elif img_file != expected_png:
                errors.append(f"{label}: imageFile '{img_file}' must match '{expected_png}'.")
            referenced_files.add(img_file)
            img_path = images_dir / img_file
            if not img_path.is_file():
                errors.append(f"{label}: missing image file images/{img_file}.")
            elif img_file.endswith(".png"):
                try:
                    info = read_png_info(img_path)
                    if info["bit_depth"] == 16 and version < 12:
                        errors.append(f"{label}: 16-bit PNG requires version >= 12.")
                except ValueError as exc:
                    errors.append(f"{label}: {exc}")

        mask_file = layer.get("maskFile")
        if mask_file is not None:
            min_v = 6 if is_group else 4
            if version < min_v:
                errors.append(f"{label}: maskFile requires version >= {min_v}.")
            if mask_file != f"{lid}.mask.png":
                errors.append(f"{label}: maskFile '{mask_file}' must match '{lid}.mask.png'.")
            referenced_files.add(mask_file)
            mask_path = images_dir / mask_file
            if not mask_path.is_file():
                errors.append(f"{label}: missing mask file images/{mask_file}.")
            else:
                try:
                    minfo = read_png_info(mask_path)
                    if minfo["bit_depth"] != 8 or minfo["color_type"] != 0:
                        errors.append(
                            f"{label}: mask {mask_file} must be 8-bit grayscale (color_type=0), "
                            f"found bit_depth={minfo['bit_depth']} color_type={minfo['color_type']}."
                        )
                except ValueError as exc:
                    errors.append(f"{label}: {exc}")
        elif layer.get("maskEnabled") is not None or layer.get("maskPlacement") is not None:
            errors.append(f"{label}: maskEnabled/maskPlacement require maskFile.")

        adj = layer.get("adjustment")
        if adj is not None:
            if is_group or img_file is not None:
                errors.append(f"{label}: adjustment layer cannot be a group or have imageFile.")
            kind = adj.get("kind")
            min_v = ADJUSTMENT_MIN_VERSION.get(kind)
            if min_v is None:
                errors.append(f"{label}: unknown adjustment kind '{kind}'.")
            elif version < min_v:
                errors.append(f"{label}: adjustment '{kind}' requires version >= {min_v}.")
            fl = adj.get("filterLayerSettings")
            if isinstance(fl, dict) and fl.get("bloomThreshold") is not None and version < 25:
                errors.append(f"{label}: filterLayerSettings.bloomThreshold requires version >= 25.")

        shape = layer.get("shape")
        if isinstance(shape, dict):
            if shape.get("smoothing") is True and version < 14:
                errors.append(f"{label}: shape.smoothing requires version >= 14.")
            if (shape.get("lineStyle") is not None or shape.get("lineCap") is not None):
                if version < 15 or shape.get("kind") != "Line":
                    errors.append(f"{label}: lineStyle/lineCap require version >= 15 and shape.kind == 'Line'.")
            stroke_keys = ("strokeWidth", "strokeRed", "strokeGreen", "strokeBlue")
            if any(shape.get(k) is not None for k in stroke_keys):
                if version < 22 or shape.get("kind") not in ("Rectangle", "Ellipse"):
                    errors.append(f"{label}: shape inside stroke requires version >= 22 and Rectangle/Ellipse.")

        text = layer.get("text")
        if isinstance(text, dict):
            if img_file is None or is_group or adj is not None:
                errors.append(f"{label}: text layer must have imageFile and cannot be a group or adjustment.")
            if text.get("colorRuns") is not None and version < 10:
                errors.append(f"{label}: text.colorRuns requires version >= 10.")
            if text.get("fontRuns") is not None and version < 11:
                errors.append(f"{label}: text.fontRuns requires version >= 11.")

        effects = layer.get("effects")
        if isinstance(effects, dict) and effects.get("fill") is not None and version < 24:
            errors.append(f"{label}: effects.fill requires version >= 24.")

        gif = layer.get("gif")
        if isinstance(gif, dict):
            if version < 17:
                errors.append(f"{label}: gif requires version >= 17.")
            sf = gif.get("sourceFile")
            if sf:
                referenced_files.add(sf)
                if not (images_dir / sf).is_file():
                    errors.append(f"{label}: missing GIF source images/{sf}.")
            for fp in gif.get("framePixels") or []:
                if isinstance(fp, dict) and fp.get("imageFile"):
                    referenced_files.add(fp["imageFile"])

    # Validate activeLayerID, parentID hierarchy, and maskSourceID graph.
    active_id = manifest.get("activeLayerID")
    if active_id is not None and active_id not in by_id:
        errors.append(f"activeLayerID '{active_id}' does not match any layer.")

    for lid, layer in by_id.items():
        pid = layer.get("parentID")
        if pid is not None:
            seen = {lid}
            cur = pid
            depth = 0
            while cur is not None:
                if cur in seen:
                    errors.append(f"Layer '{lid}' has a parentID cycle.")
                    break
                parent = by_id.get(cur)
                if parent is None:
                    errors.append(f"Layer '{lid}' references missing parentID '{cur}'.")
                    break
                if not parent.get("isGroup"):
                    errors.append(f"Layer '{lid}' parentID '{cur}' is not a group.")
                    break
                seen.add(cur)
                depth += 1
                if depth > MAX_ANCESTOR_DEPTH:
                    errors.append(f"Layer '{lid}' exceeds max group nesting depth {MAX_ANCESTOR_DEPTH}.")
                    break
                cur = parent.get("parentID")

        msrc = layer.get("maskSourceID")
        if msrc is not None:
            if version < 5:
                errors.append(f"Layer '{lid}' maskSourceID requires version >= 5.")
            if layer.get("isGroup"):
                errors.append(f"Group layer '{lid}' cannot carry maskSourceID.")
            seen = {lid}
            cur = msrc
            chain = 0
            while cur is not None:
                if cur in seen:
                    errors.append(f"Layer '{lid}' has a maskSourceID cycle or self-link.")
                    break
                src = by_id.get(cur)
                if src is None:
                    errors.append(f"Layer '{lid}' references missing maskSourceID '{cur}'.")
                    break
                if src.get("isGroup"):
                    errors.append(f"Layer '{lid}' maskSourceID '{cur}' cannot be a group.")
                    break
                seen.add(cur)
                chain += 1
                if chain > MAX_MASK_CHAIN:
                    errors.append(f"Layer '{lid}' maskSourceID chain exceeds {MAX_MASK_CHAIN}.")
                    break
                cur = src.get("maskSourceID")

    guides = manifest.get("guides") or []
    if guides:
        if version < 8:
            errors.append("guides require version >= 8.")
        if len(guides) > MAX_GUIDES:
            errors.append(f"Too many guides ({len(guides)} > {MAX_GUIDES}).")
        seen_guides: set[str] = set()
        for g in guides:
            gid = g.get("id")
            if not is_valid_uuid_upper(gid) or gid in seen_guides:
                errors.append(f"Invalid or duplicate guide id '{gid}'.")
            else:
                seen_guides.add(gid)
            if g.get("axis") not in ("horizontal", "vertical"):
                errors.append(f"Guide '{gid}' has invalid axis '{g.get('axis')}'.")
            if not is_finite_number(g.get("position")) or abs(g["position"]) > 1_000_000:
                errors.append(f"Guide '{gid}' has invalid position '{g.get('position')}'.")

    # Non-fatal hygiene warnings.
    if images_dir.is_dir():
        on_disk = {p.name for p in images_dir.iterdir() if p.is_file()}
        orphans = sorted(on_disk - referenced_files)
        if orphans:
            warnings.append(f"Unreferenced files in images/: {', '.join(orphans[:10])}")
    if (proj / "QuickLook").exists():
        warnings.append("QuickLook/ folder is present (remove it after external edits so Finder preview refreshes).")

    valid = len(errors) == 0
    print(json.dumps({"valid": valid, "errors": errors, "warnings": warnings}, indent=2))
    return 0 if valid else 1


def cmd_create(args: argparse.Namespace) -> int:
    dest = Path(args.output).expanduser()
    if dest.suffix.lower() != ".comp":
        raise ValueError("Output path must end with .comp")
    if dest.exists() and not args.overwrite:
        raise FileExistsError(f"{dest} already exists. Pass --overwrite to replace it.")
    if not (1 <= args.width <= MAX_SIDE and 1 <= args.height <= MAX_SIDE):
        raise ValueError(f"Width and height must be in 1..{MAX_SIDE}.")

    images_dir = dest / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    layers: list[dict[str, Any]] = []
    active_id: str | None = None
    if args.bg:
        lid = str(uuid.uuid4()).upper()
        rgba = parse_hex_rgba(args.bg)
        png = generate_rgba_png(args.width, args.height, "solid", rgba, rgba)
        (images_dir / f"{lid}.png").write_bytes(png)
        layers.append({
            "id": lid,
            "name": args.name,
            "imageFile": f"{lid}.png",
            "isVisible": True,
            "isGroup": False,
            "opacity": 1.0,
            "blendMode": "Normal",
            "transform": {
                "origin": [0, 0],
                "size": [args.width, args.height],
                "rotation": 0,
                "flipX": False,
                "flipY": False,
                "sampling": "High quality",
            },
        })
        active_id = lid

    manifest: dict[str, Any] = {
        "format": "com.compositor.project",
        "version": CURRENT_VERSION,
        "colorSpace": "sRGB",
        "documentID": str(uuid.uuid4()).upper(),
        "width": args.width,
        "height": args.height,
        "resolution": args.resolution,
        "layers": layers,
    }
    if active_id:
        manifest["activeLayerID"] = active_id

    save_manifest_atomic(dest, manifest)
    print(json.dumps({"project": str(dest.resolve()), "documentID": manifest["documentID"], "activeLayerID": active_id}, indent=2))
    return 0


def cmd_gen_png(args: argparse.Namespace) -> int:
    dest = Path(args.output).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if args.grayscale or args.kind.endswith("-mask"):
        data = generate_mask_png(
            args.width,
            args.height,
            args.kind,
            feather=args.feather,
            inset=args.inset,
            angle=args.angle,
            invert=args.invert,
        )
    else:
        c1 = parse_hex_rgba(args.color, default_alpha=args.alpha)
        c2 = parse_hex_rgba(args.color2, default_alpha=args.alpha2)
        data = generate_rgba_png(
            args.width,
            args.height,
            args.kind,
            c1,
            c2,
            angle=args.angle,
            cx=args.cx,
            cy=args.cy,
            radius=args.radius,
            cell=args.cell,
        )
    dest.write_bytes(data)
    print(json.dumps({"path": str(dest.resolve()), "width": args.width, "height": args.height, "bytes": len(data)}, indent=2))
    return 0


def cmd_add_image(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    src = Path(args.image).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"Source image not found: {src}")
    manifest = load_manifest(proj)
    images_dir = proj / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    lid = str(uuid.uuid4()).upper()
    dest_png = images_dir / f"{lid}.png"
    if src.suffix.lower() == ".png":
        shutil.copy2(src, dest_png)
        info = read_png_info(dest_png)
    else:
        convert_to_png_via_sips(src, dest_png)
        info = read_png_info(dest_png)

    if args.blend not in BLEND_MODES:
        dest_png.unlink(missing_ok=True)
        raise ValueError(f"Invalid blend mode '{args.blend}'.")
    if not (0.0 <= args.opacity <= 1.0):
        dest_png.unlink(missing_ok=True)
        raise ValueError("Opacity must be in 0..1.")

    width = args.width if args.width is not None else info["width"]
    height = args.height if args.height is not None else info["height"]
    record: dict[str, Any] = {
        "id": lid,
        "name": args.name or src.stem,
        "imageFile": f"{lid}.png",
        "isVisible": not args.hidden,
        "isGroup": False,
        "opacity": args.opacity,
        "blendMode": args.blend,
        "transform": {
            "origin": [args.x, args.y],
            "size": [width, height],
            "rotation": args.rotation,
            "flipX": args.flip_x,
            "flipY": args.flip_y,
            "sampling": "High quality",
        },
    }
    if args.parent:
        parent = find_layer(manifest, args.parent)
        if not parent.get("isGroup"):
            dest_png.unlink(missing_ok=True)
            raise ValueError(f"Parent '{args.parent}' is not a group layer.")
        record["parentID"] = parent["id"]
        manifest["version"] = max(manifest.get("version", 1), 2)

    if args.opacity != 1.0 or args.blend != "Normal":
        manifest["version"] = max(manifest.get("version", 1), 3)
    if info["bit_depth"] == 16:
        manifest["version"] = max(manifest.get("version", 1), 12)

    layers = manifest.setdefault("layers", [])
    if args.position == "bottom":
        layers.insert(0, record)
    elif args.position == "top":
        layers.append(record)
    else:
        idx = max(0, min(len(layers), int(args.position)))
        layers.insert(idx, record)
    manifest["activeLayerID"] = lid

    save_manifest_atomic(proj, manifest)
    print(json.dumps({"layer_id": lid, "name": record["name"], "imageFile": record["imageFile"], "size": [width, height]}, indent=2))
    return 0


def cmd_add_mask(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    layer = find_layer(manifest, args.layer_id)
    lid = layer["id"]
    images_dir = proj / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    # Determine target mask dimensions (layer pixel size if present, else canvas size).
    width, height = manifest["width"], manifest["height"]
    if layer.get("imageFile"):
        img_path = images_dir / layer["imageFile"]
        if img_path.is_file() and img_path.suffix.lower() == ".png":
            info = read_png_info(img_path)
            width, height = info["width"], info["height"]

    mask_path = images_dir / f"{lid}.mask.png"
    if args.file:
        src = Path(args.file).expanduser()
        if not src.is_file():
            raise FileNotFoundError(f"Mask file not found: {src}")
        shutil.copy2(src, mask_path)
        info = read_png_info(mask_path)
        if info["bit_depth"] != 8 or info["color_type"] != 0:
            mask_path.unlink(missing_ok=True)
            raise ValueError("Provided mask PNG must be 8-bit grayscale (color_type=0).")
    else:
        png = generate_mask_png(
            width,
            height,
            args.kind,
            feather=args.feather,
            inset=args.inset,
            angle=args.angle,
            invert=args.invert,
        )
        mask_path.write_bytes(png)

    min_v = 6 if layer.get("isGroup") else 4
    manifest["version"] = max(manifest.get("version", 1), min_v)
    layer["maskFile"] = f"{lid}.mask.png"
    layer["maskEnabled"] = not args.disabled

    save_manifest_atomic(proj, manifest)
    print(json.dumps({"layer_id": lid, "maskFile": layer["maskFile"], "maskEnabled": layer["maskEnabled"], "size": [width, height]}, indent=2))
    return 0


def _normalize_effect(effect: dict[str, Any]) -> dict[str, Any]:
    out = dict(effect)
    if "color" in out:
        r, g, b = parse_hex_floats(str(out.pop("color")))
        out["red"], out["green"], out["blue"] = r, g, b
    return out


def cmd_set_effects(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    layer = find_layer(manifest, args.layer_id)

    valid_keys = {"stroke", "shadow", "colorOverlay", "innerShadow", "outerGlow", "innerGlow", "fill"}
    if args.clear:
        layer.pop("effects", None)
    elif args.remove:
        if args.remove not in valid_keys:
            raise ValueError(f"Unknown effect '{args.remove}'. Choose from: {sorted(valid_keys)}")
        effects = layer.get("effects")
        if isinstance(effects, dict):
            effects.pop(args.remove, None)
            if not effects:
                layer.pop("effects", None)
    else:
        if not args.json:
            raise ValueError("Provide --json, --remove, or --clear.")
        patch = json.loads(args.json)
        if not isinstance(patch, dict):
            raise ValueError("--json must be an object mapping effect names to settings.")
        unknown = set(patch.keys()) - valid_keys
        if unknown:
            raise ValueError(f"Unknown effect key(s): {sorted(unknown)}. Valid: {sorted(valid_keys)}")
        effects = dict(layer.get("effects") or {})
        for key, val in patch.items():
            if val is None:
                effects.pop(key, None)
            elif isinstance(val, dict):
                effects[key] = _normalize_effect(val)
            else:
                raise ValueError(f"Effect '{key}' must be an object or null.")
        if effects:
            layer["effects"] = effects
            if "fill" in effects:
                manifest["version"] = max(manifest.get("version", 1), 24)
        else:
            layer.pop("effects", None)

    save_manifest_atomic(proj, manifest)
    print(json.dumps({"layer_id": layer["id"], "effects": layer.get("effects")}, indent=2))
    return 0


def cmd_set_clipping(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    layer = find_layer(manifest, args.layer_id)
    if layer.get("isGroup"):
        raise ValueError("Group layers cannot carry a clipping mask (maskSourceID).")

    if args.source_id.lower() in ("none", "null", "clear"):
        layer.pop("maskSourceID", None)
    else:
        src = find_layer(manifest, args.source_id)
        if src.get("isGroup"):
            raise ValueError("A group layer cannot be a clipping mask source.")
        if src["id"] == layer["id"]:
            raise ValueError("A layer cannot clip to itself.")
        layer["maskSourceID"] = src["id"]
        manifest["version"] = max(manifest.get("version", 1), 5)

    save_manifest_atomic(proj, manifest)
    print(json.dumps({"layer_id": layer["id"], "maskSourceID": layer.get("maskSourceID")}, indent=2))
    return 0


def cmd_add_guide(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    guides = list(manifest.get("guides") or [])
    if len(guides) >= MAX_GUIDES:
        raise ValueError(f"Maximum of {MAX_GUIDES} guides reached.")
    guide = {"id": str(uuid.uuid4()).upper(), "axis": args.axis, "position": args.position}
    guides.append(guide)
    manifest["guides"] = guides
    manifest["version"] = max(manifest.get("version", 1), 8)
    save_manifest_atomic(proj, manifest)
    print(json.dumps(guide, indent=2))
    return 0


def cmd_clear_guides(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    removed = len(manifest.get("guides") or [])
    manifest.pop("guides", None)
    save_manifest_atomic(proj, manifest)
    print(json.dumps({"removed": removed}, indent=2))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    layer = find_layer(manifest, args.layer_id)
    filename = layer.get("maskFile") if args.mask else layer.get("imageFile")
    if not filename:
        kind = "maskFile" if args.mask else "imageFile"
        raise ValueError(f"Layer '{layer['id']}' has no {kind}.")
    src = proj / "images" / filename
    if not src.is_file():
        raise FileNotFoundError(f"Missing asset {src}")
    dest = Path(args.output).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    print(json.dumps({"layer_id": layer["id"], "source": str(src), "output": str(dest.resolve())}, indent=2))
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    proj = Path(args.project).expanduser()
    manifest = load_manifest(proj)
    referenced: set[str] = set()
    for layer in manifest.get("layers", []):
        if layer.get("imageFile"):
            referenced.add(layer["imageFile"])
        if layer.get("maskFile"):
            referenced.add(layer["maskFile"])
        gif = layer.get("gif")
        if isinstance(gif, dict):
            if gif.get("sourceFile"):
                referenced.add(gif["sourceFile"])
            for fp in gif.get("framePixels") or []:
                if isinstance(fp, dict) and fp.get("imageFile"):
                    referenced.add(fp["imageFile"])

    removed_images: list[str] = []
    images_dir = proj / "images"
    if images_dir.is_dir():
        for item in sorted(images_dir.iterdir()):
            if item.is_file() and item.name not in referenced:
                removed_images.append(item.name)
                if not args.dry_run:
                    item.unlink()

    ql = proj / "QuickLook"
    removed_quicklook = ql.exists()
    if removed_quicklook and not args.dry_run:
        shutil.rmtree(ql, ignore_errors=True)

    print(json.dumps({
        "dryRun": args.dry_run,
        "removedImages": removed_images,
        "removedQuickLook": removed_quicklook,
    }, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Inspect, validate, and atomically edit Compositor .comp projects.")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("inspect", help="Print project metadata and layer stack.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("--json", action="store_true", help="Output structured JSON.")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("validate", help="Validate a .comp package against Compositor v1-v25 rules.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("create", help="Create a new v25 .comp project package.")
    sp.add_argument("output", help="Destination .comp path.")
    sp.add_argument("--width", type=int, required=True)
    sp.add_argument("--height", type=int, required=True)
    sp.add_argument("--resolution", type=float, default=72.0)
    sp.add_argument("--bg", help="Optional background hex color (#RRGGBB or #RRGGBBAA).")
    sp.add_argument("--name", default="Background", help="Name for optional background layer.")
    sp.add_argument("--overwrite", action="store_true")
    sp.set_defaults(func=cmd_create)

    sp = sub.add_parser("gen-png", help="Generate a procedural 8-bit RGBA PNG or grayscale mask.")
    sp.add_argument("output", help="Destination .png path.")
    sp.add_argument("--width", type=int, required=True)
    sp.add_argument("--height", type=int, required=True)
    sp.add_argument(
        "--kind",
        choices=["solid", "linear-gradient", "radial-gradient", "checkerboard", "vignette-mask", "ellipse-mask", "rect-mask"],
        default="solid",
    )
    sp.add_argument("--color", default="#000000", help="Primary hex color (#RRGGBB or #RRGGBBAA).")
    sp.add_argument("--color2", default="#FFFFFF", help="Secondary hex color for gradients/checkerboard.")
    sp.add_argument("--alpha", type=int, default=255, help="Default alpha (0-255) for --color if omitted in hex.")
    sp.add_argument("--alpha2", type=int, default=255, help="Default alpha (0-255) for --color2 if omitted in hex.")
    sp.add_argument("--angle", type=float, default=90.0, help="Linear gradient angle in degrees.")
    sp.add_argument("--cx", type=float, default=0.5, help="Radial center X (0..1).")
    sp.add_argument("--cy", type=float, default=0.5, help="Radial center Y (0..1).")
    sp.add_argument("--radius", type=float, default=0.7, help="Radial radius in normalized units.")
    sp.add_argument("--cell", type=int, default=32, help="Checkerboard tile size in pixels.")
    sp.add_argument("--feather", type=float, default=0.15, help="Mask edge feather (0..1).")
    sp.add_argument("--inset", type=float, default=0.05, help="Mask inset from edges (0..0.49).")
    sp.add_argument("--invert", action="store_true", help="Invert grayscale mask values.")
    sp.add_argument("--grayscale", action="store_true", help="Write 8-bit grayscale PNG instead of RGBA.")
    sp.set_defaults(func=cmd_gen_png)

    sp = sub.add_parser("add-image", help="Add an image file as a layer into a .comp package.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("image", help="Path to source image (PNG, JPEG, WebP, HEIC, TIFF, etc.).")
    sp.add_argument("--name", help="Layer name (defaults to file stem).")
    sp.add_argument("--x", type=float, default=0.0)
    sp.add_argument("--y", type=float, default=0.0)
    sp.add_argument("--width", type=float, help="Target width in document pixels.")
    sp.add_argument("--height", type=float, help="Target height in document pixels.")
    sp.add_argument("--rotation", type=float, default=0.0)
    sp.add_argument("--flip-x", action="store_true")
    sp.add_argument("--flip-y", action="store_true")
    sp.add_argument("--opacity", type=float, default=1.0)
    sp.add_argument("--blend", default="Normal")
    sp.add_argument("--hidden", action="store_true")
    sp.add_argument("--parent", help="Optional parent group UUID.")
    sp.add_argument("--position", default="top", help="top, bottom, or numeric 0-based index.")
    sp.set_defaults(func=cmd_add_image)

    sp = sub.add_parser("add-mask", help="Attach a procedural or file-based 8-bit grayscale mask to a layer.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("layer_id", help="Target layer UUID.")
    sp.add_argument("--file", help="Path to an existing 8-bit grayscale PNG mask.")
    sp.add_argument("--kind", choices=["solid", "linear-gradient", "radial-gradient", "vignette-mask", "ellipse-mask", "rect-mask"], default="vignette-mask")
    sp.add_argument("--feather", type=float, default=0.2)
    sp.add_argument("--inset", type=float, default=0.05)
    sp.add_argument("--angle", type=float, default=90.0)
    sp.add_argument("--invert", action="store_true")
    sp.add_argument("--disabled", action="store_true")
    sp.set_defaults(func=cmd_add_mask)

    sp = sub.add_parser("set-effects", help="Set, merge, remove, or clear Layer Effects on a layer.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("layer_id", help="Target layer UUID.")
    sp.add_argument("--json", help="JSON object of effects (supports hex 'color' shorthand).")
    sp.add_argument("--remove", help="Remove one effect key (e.g., shadow, stroke, fill).")
    sp.add_argument("--clear", action="store_true", help="Remove all effects from the layer.")
    sp.set_defaults(func=cmd_set_effects)

    sp = sub.add_parser("set-clipping", help="Set or clear clipping mask (maskSourceID) on a layer.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("layer_id", help="Target layer UUID.")
    sp.add_argument("source_id", help="Source layer UUID, or 'none' to clear.")
    sp.set_defaults(func=cmd_set_clipping)

    sp = sub.add_parser("add-guide", help="Add a horizontal or vertical alignment guide.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("--axis", choices=["horizontal", "vertical"], required=True)
    sp.add_argument("--position", type=float, required=True)
    sp.set_defaults(func=cmd_add_guide)

    sp = sub.add_parser("clear-guides", help="Remove all alignment guides from a project.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.set_defaults(func=cmd_clear_guides)

    sp = sub.add_parser("extract", help="Extract a layer's image or mask PNG out of a .comp package.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("layer_id", help="Target layer UUID.")
    sp.add_argument("output", help="Destination PNG path.")
    sp.add_argument("--mask", action="store_true", help="Extract the layer's mask instead of its image.")
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("cleanup", help="Remove unreferenced files in images/ and stale QuickLook/ preview.")
    sp.add_argument("project", help="Path to .comp package.")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_cleanup)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
