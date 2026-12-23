# Compositor MCP

AI apps that speak the Model Context Protocol (MCP), such as ChatGPT, Claude and Claude Code, can work in Compositor: open and make projects, add layers, text and shapes, paint, adjust, mask, preview, export and save. They work in the editor you see, in its normal undo history.

## Connect

1. In **Compositor → Settings → General**, turn on **Allow MCP control**.
2. Under **Add Compositor to your AI app**:
   - **ChatGPT**: click **Connect**, then quit and reopen ChatGPT. Compositor adds MCP to `~/.codex/config.toml` (keeping a backup), installs the bundled skill to `~/.codex/skills/compositor` (and `~/.agents/skills/compositor` when present), and **Disconnect** removes them.
   - **Claude**: click **Connect**, then **Install** in Claude. Compositor bundles the skill in the Claude extension and installs it to `~/.claude/skills/compositor` (and `~/.agents/skills/compositor` when present). To remove the extension from Claude, use Claude's Settings › Plugins.
   - **Claude Code**: click **Copy Setup** and paste it into Terminal to add the MCP server and copy the bundled skill into `~/.claude/skills/compositor`.
   - **Other Agents** (Cursor, Antigravity, OpenCode, etc.): click **Install Skill** to install the bundled skill into `~/.agents/skills/compositor`, and **Copy MCP** to copy the `mcpServers` JSON snippet.
3. Ask your AI app to do something in Compositor.

Each connection starts `compositor-mcp`, a small program inside Compositor.app, and installs the bundled Agent Skill from `Compositor.app/Contents/Resources/skills/compositor`, so nothing else needs downloading. If Compositor moves (into Applications, say), connect again. Claude's extension finds Compositor wherever it is.

If Allow MCP control is off, Compositor asks the first time an AI app tries to use it, and remembers your answer. Turning it off blocks new requests, including from AI apps that are still running.

Compositor runs in macOS's app sandbox, which keeps it out of other apps' files. It makes narrow exceptions for these buttons: it can write ChatGPT's settings/skills folder (`~/.codex`), install the skill into `~/.claude/skills` and `~/.agents/skills`, and read Claude's extensions folder and settings file, nothing else. Claude Code needs a command run in Terminal, which the sandbox doesn't allow, so it takes a pasted line.

## How it works

The AI app starts `compositor-mcp` and talks to it over stdin and stdout. For each tool it uses, `compositor-mcp` writes the request to a private folder that only your macOS account can read (`/private/tmp/compositor-mcp-<your user ID>`) and opens it in Compositor, launching it in the background if need be, followed by any file the request brings, such as an image to import. Compositor answers in the same folder. Opening files in Compositor is how a sandboxed app is allowed to read them, so `compositor-mcp` runs outside the sandbox. It reads files it's asked to import or open and writes exports and copies where it's asked. It never replaces an existing file.

There's no network connection, listening port or background service, and nothing runs in Compositor between requests. Projects hold no MCP data. The setting applies to every AI app under your macOS account, so connect only AI apps you trust with your projects.

## Lightweight tool discovery (3 meta-tools)

Instead of loading all 30 tool schemas into every AI conversation up front, `compositor-mcp` exposes three lightweight meta-tools by default (~90% smaller tool payload):

- `search_compositor_tools(query?, category?)` — search available Compositor tools by keyword or category (or omit `query` to list all 30). Runs locally inside `compositor-mcp` without waking Compositor.
- `get_tool_schema(name)` — fetch the full description and JSON input schema for a specific tool. Also runs locally without waking Compositor.
- `invoke_compositor_tool(name, args?)` — validate `args` against that tool's schema and execute it in Compositor.

Pass `--all-tools` to `compositor-mcp` if a client requires all 30 underlying tools to be listed directly in `tools/list`.

## Agent Skill (`skills/compositor`)

For stronger, faster workflows with coding agents (Claude Code, Codex, Antigravity, Cursor, and any Agent Skills-compatible client), install the bundled skill from `skills/compositor/`:

```sh
# Example: symlink into your global skills directory
ln -s "$(pwd)/skills/compositor" ~/.agents/skills/compositor
# Or for Claude Code:
ln -s "$(pwd)/skills/compositor" ~/.claude/skills/compositor
```

The skill teaches the agent when to use MCP meta-tools versus direct `.comp` editing, enforces visual verification loops (`preview`), and includes two zero-dependency Python helper scripts:

- `skills/compositor/scripts/compositor_mcp_ctl.py` — batch-execute multi-step MCP pipelines in a single stdio session (with `$0.id` / `$prev` reference chaining) and save `preview` PNGs directly to disk.
- `skills/compositor/scripts/comp_tool.py` — inspect and strictly validate `.comp` packages (v1–v25), generate procedural 8-bit PNG gradients and grayscale masks, and atomically apply Layer Effects (`shadow`, `stroke`, `outerGlow`, `innerGlow`, `innerShadow`, `colorOverlay`, `fill`), clipping masks (`maskSourceID`), and alignment guides.

## Typical workflow

1. Call `invoke_compositor_tool` with `name: "list_projects"`. Pick the tab to work in and invoke `select_project` if it isn't active. Use `new_project` for a blank canvas or `open_project` for a saved project.
2. Invoke `get_project` for the canvas size, layer IDs, layer order and current settings. Most tools take the active project's ID. If someone switches tabs midway, later calls are refused until `select_project`.
3. Use `search_compositor_tools` and `get_tool_schema` to discover and inspect tools on demand, then invoke them via `invoke_compositor_tool` to import media, add text or shapes, paint, transform layers, change their appearance, or work with masks and selections. `list_commands` and `run_command` reach the editor's Image, Layer, Select, Filter and View menus and its tools. A command that opens a panel or dialog brings Compositor forward for you to finish it.
4. Invoke `preview` to see the canvas. Use `undo` and `redo`, `export_png` for a flattened image, or `save_project_copy` for a layered copy. `save_project` saves a project that already has a file. To keep working in a new file, save a copy and open it.

GIFs and videos import as animated layers. GIF frames and timing have their own tools. Movies stay linked to their original files. Use the timeline in the app to play and scrub them.

Compositor refuses edits while another tool or dialog is in use. Some imports, such as Photoshop files with conversion choices, need you in the app. If a call times out, check the project before trying again.

## Unattended RAW import

Omit `raw` from `import_media` to choose settings in the usual Develop sheet. Pass `"raw": {}` to skip the sheet and use the camera’s as-shot settings, or override individual controls. For example, these arguments increase exposure by 0.3 EV and set Boost to 0.95.

```json
{
  "project_id": "b9fa0039-c316-414d-a2ce-dafcb968037a",
  "path": "/Users/me/Photos/DSC_1234.NEF",
  "raw": { "exposure": 0.3, "boost": 0.95 }
}
```

Use your active project ID and a local RAW file. The result is a full-resolution 16-bit layer. Call once per file to process a batch.

| Field | Accepted values |
| --- | --- |
| `exposure` | −3 to 3 EV |
| `temperature` | 2000 to 12000 K |
| `tint` | −150 to 150 |
| `boost`, `noise_reduction` | 0 to 1 |
| `lens_correction`, `highlight_recovery` | `true` or `false` |

Noise reduction, lens correction, and highlight recovery depend on camera support. An unsupported or invalid field returns an error naming that field. Supplying `raw` for a non-RAW file also fails.
