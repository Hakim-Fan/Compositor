import Foundation

// compositor-mcp: the MCP server an AI app starts, over stdin and stdout, to work in Compositor. It ships inside
// Compositor.app (Contents/MacOS) and runs outside the app's sandbox: it reads the files it's asked to import or open
// and writes exports where it's asked to, which the sandboxed app can't.
//
// It hands each tool call to the running app (opening it if need be) the one way a sandboxed app takes files from
// another program: a file-open. Each request is a private folder in a per-user mailbox, opened in Compositor with any
// file it brings; the app answers in the same folder (see EditorAutomation). There's no port, and nothing runs in the
// app between requests.
//
//     compositor-mcp [--app /path/to/Compositor.app] [--timeout seconds] [--all-tools]
//
// By default, tools/list exposes three lightweight meta-tools (search_compositor_tools, get_tool_schema,
// invoke_compositor_tool) to keep client token usage low. Pass --all-tools to expose every underlying tool directly.

let bundleID = "com.wonderassembly.compositor"
let protocols = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
let limit = 256 * 1024

typealias Schema = [String: Any]
typealias JSON = [String: Any]

// MARK: Tools

let string: Schema = ["type": "string", "minLength": 1]
let uuid: Schema = ["type": "string", "format": "uuid"]
let number: Schema = ["type": "number"]
let boolean: Schema = ["type": "boolean"]
let dimension: Schema = ["type": "integer", "minimum": 1, "maximum": 30000]
let raw: Schema = [
    "type": "object",
    "properties": [
        "exposure": ["type": "number", "minimum": -3, "maximum": 3],
        "temperature": ["type": "number", "minimum": 2000, "maximum": 12000],
        "tint": ["type": "number", "minimum": -150, "maximum": 150],
        "boost": ["type": "number", "minimum": 0, "maximum": 1],
        "noise_reduction": ["type": "number", "minimum": 0, "maximum": 1],
        "lens_correction": boolean, "highlight_recovery": boolean,
    ] as Schema,
    "additionalProperties": false,
]
let transform: Schema = [
    "type": "object",
    "properties": ["x": number, "y": number, "width": number, "height": number, "rotation": number,
                   "flip_x": boolean, "flip_y": boolean],
    "additionalProperties": false,
]

let toolCategories = ["project", "layer", "content", "adjustment", "selection", "paint", "gif", "command", "history"]

struct ToolEntry {
    let name: String
    let category: String
    let description: String
    let keywords: [String]
    let active: Bool
    let readOnly: Bool
    let inputSchema: JSON

    var definition: JSON {
        [
            "name": name,
            "description": description,
            "inputSchema": inputSchema,
            "annotations": ["readOnlyHint": readOnly, "openWorldHint": false],
        ]
    }

    var summary: JSON {
        [
            "name": name,
            "category": category,
            "description": description,
            "requires_project_id": active,
            "read_only": readOnly,
        ]
    }
}

var tools: [String: ToolEntry] = [:]
var toolOrder: [String] = []

/// A tool: `required` and `optional` arguments in order; the editing ones take the active project's ID first.
func tool(_ name: String, category: String, keywords: [String], _ description: String,
          _ required: KeyValuePairs<String, Schema> = [:], _ optional: KeyValuePairs<String, Schema> = [:],
          active: Bool = true, readOnly: Bool = false) {
    var names: [String] = active ? ["project_id"] : []
    var properties: Schema = active ? ["project_id": uuid] : [:]
    for (key, schema) in required { names.append(key); properties[key] = schema }
    for (key, schema) in optional { properties[key] = schema }
    let schema: JSON = ["type": "object", "properties": properties, "required": names, "additionalProperties": false]
    tools[name] = ToolEntry(name: name, category: category, description: description, keywords: keywords,
                            active: active, readOnly: readOnly, inputSchema: schema)
    toolOrder.append(name)
}

tool("list_projects", category: "project", keywords: ["tabs", "open", "active", "documents", "workspace"],
     "List live Compositor tabs and identify the active one.", active: false, readOnly: true)
tool("new_project", category: "project", keywords: ["create", "canvas", "blank", "document", "tab"],
     "Create a blank canvas in a new tab. Returns its project ID and layer IDs.",
     ["width": dimension, "height": dimension], active: false)
tool("open_project", category: "project", keywords: ["load", "comp", "file", "document", "tab"],
     "Open a local .comp project in its own tab.", ["path": string], active: false)
tool("select_project", category: "project", keywords: ["switch", "tab", "activate", "focus"],
     "Switch to an existing tab from list_projects.", ["project_id": uuid], active: false)
tool("get_project", category: "project", keywords: ["inspect", "state", "layers", "metadata", "blend", "adjustments", "canvas"],
     "Inspect the active project. Layer order is bottom to top. Returns IDs, layer metadata, "
     + "current adjustment settings and the supported blend and adjustment names.", readOnly: true)
tool("list_commands", category: "command", keywords: ["menu", "actions", "tools", "filters", "palette", "discover"],
     "Discover the editor’s available menus and tool commands with their current enabled state.",
     readOnly: true)
tool("run_command", category: "command", keywords: ["menu", "action", "tool", "filter", "crop", "resize", "align", "flip", "background"],
     "Invoke a native editor command by its ID from list_commands. A command that opens a panel or "
     + "dialog brings Compositor forward for the person to finish it.", ["command_id": string])
tool("preview", category: "project", keywords: ["render", "image", "png", "screenshot", "inspect", "view", "canvas"],
     "Render a flattened PNG preview of the active project, up to 960 pixels on its longer side.",
     readOnly: true)
tool("import_media", category: "content", keywords: ["image", "photo", "png", "jpeg", "jpg", "webp", "heic", "pdf", "psd", "svg", "gif", "movie", "video", "raw", "dng", "nef", "cr3", "arw", "develop"],
     "Import a local image, GIF, or movie into the active project as a layer. Movie layers link to "
     + "the original file. For RAW files, pass raw to develop without a dialog using as-shot settings plus any overrides "
     + "(exposure in EV, temperature in Kelvin). Use {} for as-shot. Otherwise RAW and Photoshop imports may need "
     + "interaction in the app.", ["path": string], ["raw": raw])
tool("save_project", category: "project", keywords: ["write", "comp", "persist", "disk"],
     "Save an already named project to its current .comp file.")
tool("save_project_copy", category: "project", keywords: ["save_as", "duplicate", "comp", "copy", "write"],
     "Write a .comp copy to a new local path, leaving the open tab attached to its current file.",
     ["path": string])
tool("export_png", category: "project", keywords: ["render", "flatten", "output", "image", "save", "png"],
     "Export the full canvas as a flattened PNG to a new local path.", ["path": string])
tool("add_layer", category: "layer", keywords: ["blank", "pixel", "group", "folder", "new", "create"],
     "Add a blank pixel layer or group above the selection.", [:],
     ["kind": ["enum": ["pixel", "group"]], "name": string])
tool("add_text", category: "content", keywords: ["type", "typography", "label", "heading", "font", "string", "title"],
     "Create an editable text layer. Position is the layer’s top-left corner in canvas pixels.",
     ["text": string, "x": number, "y": number, "font_size": ["type": "number", "minimum": 1, "maximum": 2000],
      "color": string], ["font": string])
tool("add_shape", category: "content", keywords: ["rectangle", "ellipse", "circle", "box", "vector", "fill", "geometry"],
     "Create an editable rectangle or ellipse in canvas pixels.",
     ["kind": ["enum": ["rectangle", "ellipse"]], "x": number, "y": number, "width": dimension, "height": dimension,
      "color": string])
tool("select_layer", category: "layer", keywords: ["activate", "focus", "active", "target"],
     "Select a layer by its ID.", ["layer_id": uuid])
tool("edit_layer", category: "layer", keywords: ["rename", "visibility", "hide", "show", "opacity", "blend", "transform", "move", "scale", "resize", "rotate", "flip", "position"],
     "Edit layer appearance and placement in one undo step. Transform coordinates and unrotated "
     + "dimensions use canvas pixels, with a top-left origin. Rotation is clockwise in degrees.", ["layer_id": uuid],
     ["name": string, "visible": boolean, "opacity": ["type": "number", "minimum": 0, "maximum": 1],
      "blend_mode": string, "transform": transform])
tool("duplicate_layer", category: "layer", keywords: ["copy", "clone"],
     "Duplicate a layer using the editor's native duplication rules.", ["layer_id": uuid])
tool("move_layer", category: "layer", keywords: ["reorder", "order", "stack", "up", "down", "z-index", "arrange"],
     "Move a layer one position up or down among its siblings.",
     ["layer_id": uuid, "direction": ["enum": ["up", "down"]]])
tool("delete_layer", category: "layer", keywords: ["remove", "trash"],
     "Delete a layer as an undoable edit. Groups and live mask sources are handled in the editor.",
     ["layer_id": uuid])
tool("add_adjustment", category: "adjustment", keywords: ["filter", "color", "curves", "levels", "hsv", "hue", "saturation", "exposure", "blur", "sharpen", "vignette", "bloom", "glow", "grain", "noise", "bw", "invert", "balance", "tonal", "lens", "rgb"],
     "Add a non-destructive adjustment or filter layer, using a kind from get_project.",
     ["kind": string])
tool("set_adjustment", category: "adjustment", keywords: ["filter", "update", "configure", "tune", "parameters", "settings", "grade"],
     "Update fields on a native adjustment layer. Read the existing settings with get_project.",
     ["layer_id": uuid, "settings": ["type": "object"]])
tool("add_mask", category: "layer", keywords: ["mask", "reveal", "hide", "alpha", "cutout"],
     "Add a layer mask using the current selection, or fill it to reveal or hide the whole layer.", [:],
     ["reveal": boolean])
tool("set_selection", category: "selection", keywords: ["marquee", "select", "deselect", "rectangle", "all", "none", "region"],
     "Select all, deselect, or select a rectangle using canvas pixel coordinates.",
     ["mode": ["enum": ["all", "none", "rectangle"]]], ["x": number, "y": number, "width": number, "height": number])
tool("invert_pixels", category: "selection", keywords: ["negative", "pixels", "invert", "colors"],
     "Invert the active layer's pixels within the current selection.")
tool("brush_stroke", category: "paint", keywords: ["paint", "draw", "stroke", "airbrush", "pen", "pencil", "freehand", "line", "sketch"],
     "Paint an undoable stroke using canvas pixel coordinates. The points are in drawing order. The brush is the soft airbrush (hardness firms it up), a pen that lays tapered ink, or a pencil with paper grain; hardness is for the airbrush only.", [
    "points": ["type": "array", "minItems": 1, "maxItems": 256,
               "items": ["type": "object", "properties": ["x": number, "y": number], "required": ["x", "y"],
                         "additionalProperties": false] as Schema],
    "diameter": ["type": "number", "minimum": 1, "maximum": 2000],
    "hardness": ["type": "number", "minimum": 0, "maximum": 1],
    "opacity": ["type": "number", "minimum": 0.01, "maximum": 1], "color": string,
], ["brush": ["enum": ["airbrush", "pen", "pencil"]]])
tool("select_gif_frame", category: "gif", keywords: ["animation", "frame", "timeline", "filmstrip"],
     "Show a GIF frame by one-based position in the filmstrip.",
     ["frame": ["type": "integer", "minimum": 1]])
tool("set_gif_delay", category: "gif", keywords: ["animation", "timing", "speed", "fps", "duration", "milliseconds"],
     "Set a uniform GIF frame delay in milliseconds, or pass null to restore original timing.",
     ["milliseconds": ["type": ["number", "null"], "minimum": 20, "maximum": 655350]])
tool("undo", category: "history", keywords: ["revert", "rollback", "back"],
     "Undo the last edit in the active project.")
tool("redo", category: "history", keywords: ["reapply", "forward"],
     "Redo the last undone edit in the active project.")

// MARK: Meta-tools

let searchToolsSchema: Schema = [
    "type": "object",
    "properties": [
        "query": ["type": "string", "description": "Keywords to match tool names, categories, tags, or descriptions. Omit to list all."],
        "category": ["type": "string", "enum": toolCategories, "description": "Optional category filter."],
    ] as Schema,
    "additionalProperties": false,
]
let getToolSchemaSchema: Schema = [
    "type": "object",
    "properties": [
        "name": ["type": "string", "minLength": 1, "description": "Exact Compositor tool name."],
    ] as Schema,
    "required": ["name"],
    "additionalProperties": false,
]
let invokeToolSchema: Schema = [
    "type": "object",
    "properties": [
        "name": ["type": "string", "minLength": 1, "description": "Exact Compositor tool name."],
        "args": ["type": ["object", "null"], "description": "Tool arguments matching its inputSchema (omit if none required)."],
    ] as Schema,
    "required": ["name"],
    "additionalProperties": false,
]

let metaTools: [JSON] = [
    [
        "name": "search_compositor_tools",
        "description": "Search Compositor tools by keyword or category. Omit query to list all available tools.",
        "inputSchema": searchToolsSchema,
        "annotations": ["readOnlyHint": true, "openWorldHint": false],
    ],
    [
        "name": "get_tool_schema",
        "description": "Get the full description and JSON input schema for a Compositor tool by name.",
        "inputSchema": getToolSchemaSchema,
        "annotations": ["readOnlyHint": true, "openWorldHint": false],
    ],
    [
        "name": "invoke_compositor_tool",
        "description": "Invoke a Compositor tool by name with JSON arguments matching its schema.",
        "inputSchema": invokeToolSchema,
        "annotations": ["readOnlyHint": false, "openWorldHint": false],
    ],
]

func tokenize(_ text: String) -> [String] {
    text.lowercased()
        .components(separatedBy: CharacterSet.alphanumerics.inverted)
        .filter { !$0.isEmpty }
}

func matchTools(query: String?, category: String?) -> [ToolEntry] {
    var candidates = toolOrder.compactMap { tools[$0] }
    if let category, !category.isEmpty {
        candidates = candidates.filter { $0.category == category }
    }
    guard let query else { return candidates }
    let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard !trimmed.isEmpty else { return candidates }
    let tokens = tokenize(trimmed)
    guard !tokens.isEmpty else { return candidates }

    struct Scored {
        let entry: ToolEntry
        let order: Int
        let matched: Int
        let score: Int
    }

    var scored: [Scored] = []
    for (index, entry) in candidates.enumerated() {
        let nameLower = entry.name.lowercased()
        let descLower = entry.description.lowercased()
        var score = nameLower == trimmed ? 100 : (nameLower.contains(trimmed) ? 40 : 0)
        var matched = 0
        for token in tokens {
            var tokenScore = 0
            if nameLower == token { tokenScore = 40 }
            else if nameLower.hasPrefix(token) { tokenScore = 25 }
            else if nameLower.contains(token) { tokenScore = 18 }
            else if entry.category == token { tokenScore = 15 }
            else if entry.keywords.contains(token) { tokenScore = 14 }
            else if entry.keywords.contains(where: { $0.contains(token) }) { tokenScore = 10 }
            else if descLower.contains(token) { tokenScore = 6 }
            if tokenScore > 0 {
                matched += 1
                score += tokenScore
            }
        }
        if matched > 0 {
            scored.append(Scored(entry: entry, order: index, matched: matched, score: score))
        }
    }
    let allMatched = scored.filter { $0.matched == tokens.count }
    let pool = allMatched.isEmpty ? scored : allMatched
    return pool.sorted {
        if $0.matched != $1.matched { return $0.matched > $1.matched }
        if $0.score != $1.score { return $0.score > $1.score }
        return $0.order < $1.order
    }.map(\.entry)
}

func jsonResponse(_ value: JSON) -> JSON {
    let text = (try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]))
        .flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
    return ["content": [["type": "text", "text": text]], "structuredContent": value]
}

func unknownToolProblem(_ name: String) -> Problem {
    let suggestions = matchTools(query: name, category: nil).prefix(3).map(\.name)
    if suggestions.isEmpty {
        return Problem("Unknown Compositor tool \"\(name)\". Call search_compositor_tools to see available tools.")
    }
    return Problem("Unknown Compositor tool \"\(name)\". Did you mean: \(suggestions.joined(separator: ", "))? Call search_compositor_tools to browse.")
}

func searchCompositorTools(_ arguments: JSON) throws -> JSON {
    try validate(arguments, searchToolsSchema, "arguments")
    let matches = matchTools(query: arguments["query"] as? String, category: arguments["category"] as? String)
    return jsonResponse([
        "tools": matches.map(\.summary),
        "total": matches.count,
        "categories": toolCategories,
    ])
}

func getToolSchema(_ arguments: JSON) throws -> JSON {
    try validate(arguments, getToolSchemaSchema, "arguments")
    let name = arguments["name"] as! String
    guard let entry = tools[name] else { throw unknownToolProblem(name) }
    return jsonResponse([
        "name": entry.name,
        "category": entry.category,
        "description": entry.description,
        "requires_project_id": entry.active,
        "inputSchema": entry.inputSchema,
        "annotations": ["readOnlyHint": entry.readOnly, "openWorldHint": false],
    ])
}

func invokeCompositorTool(_ editor: Editor, _ arguments: JSON) throws -> JSON {
    try validate(arguments, invokeToolSchema, "arguments")
    let name = arguments["name"] as! String
    let toolArgs = (arguments["args"] as? JSON) ?? [:]
    return try editor.call(name, toolArgs)
}

// MARK: Arguments

struct Problem: Error { let message: String; init(_ message: String) { self.message = message } }

func isBool(_ value: Any) -> Bool { (value as? NSNumber).map { CFGetTypeID($0) == CFBooleanGetTypeID() } ?? false }
func numeric(_ value: Any) -> Double? { isBool(value) ? nil : (value as? NSNumber)?.doubleValue }

/// The arguments checked against a tool's schema before anything reaches the app.
func validate(_ value: Any, _ schema: Schema, _ label: String) throws {
    let kinds: [String] = (schema["type"] as? String).map { [$0] } ?? (schema["type"] as? [String] ?? [])
    func matches(_ kind: String) -> Bool {
        switch kind {
        case "object": return value is JSON
        case "string": return value is String
        case "number": return numeric(value)?.isFinite == true
        case "integer": return numeric(value).map { $0.isFinite && $0 == $0.rounded() } ?? false
        case "boolean": return isBool(value)
        case "null": return value is NSNull
        case "array": return value is [Any]
        default: return false
        }
    }
    guard kinds.isEmpty || kinds.contains(where: matches) else { throw Problem("Invalid \(label).") }
    if let options = schema["enum"] as? [String] {
        guard let text = value as? String, options.contains(text) else { throw Problem("Invalid \(label).") }
    }
    if let object = value as? JSON {
        let properties = schema["properties"] as? Schema ?? [:]
        if (schema["required"] as? [String] ?? []).contains(where: { object[$0] == nil }) {
            throw Problem("Missing required fields in \(label).")
        }
        if schema["additionalProperties"] as? Bool == false, let key = object.keys.first(where: { properties[$0] == nil }) {
            throw Problem("Unexpected field \(label).\(key).")
        }
        for (key, item) in object { if let rule = properties[key] as? Schema { try validate(item, rule, "\(label).\(key)") } }
    }
    if let array = value as? [Any], let items = schema["items"] as? Schema {
        guard ((schema["minItems"] as? Int ?? 0)...(schema["maxItems"] as? Int ?? limit)).contains(array.count) else {
            throw Problem("Invalid \(label).")
        }
        for item in array { try validate(item, items, label) }
    }
    if let text = value as? String, text.count < schema["minLength"] as? Int ?? 0 { throw Problem("Invalid \(label).") }
    if let value = numeric(value) {
        let low = (schema["minimum"] as? Double) ?? Double(schema["minimum"] as? Int ?? Int(-1e12))
        let high = (schema["maximum"] as? Double) ?? Double(schema["maximum"] as? Int ?? Int(1e12))
        guard abs(value) <= 1e12, value >= low, value <= high else { throw Problem("Invalid \(label).") }
    }
}

// MARK: The app

struct Options {
    /// The Compositor.app to use: given, or the one this program sits in, or else whichever macOS knows by its ID.
    var app: URL?
    var timeout: TimeInterval = 90
    /// Expose every underlying tool directly in tools/list instead of the three meta-tools.
    var allTools = false

    init(_ arguments: [String]) {
        var arguments = arguments.dropFirst()[...]
        while let flag = arguments.popFirst() {
            if flag == "--app", let path = arguments.popFirst() { app = URL(fileURLWithPath: path) }
            else if flag == "--timeout", let text = arguments.popFirst(), let seconds = Double(text), (5...300).contains(seconds) {
                timeout = seconds
            } else if flag == "--all-tools" {
                allTools = true
            }
        }
        if app == nil {
            let enclosing = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            if enclosing.pathExtension == "app" { app = enclosing }
        }
    }
}

/// The AI app on the other end, as it named itself in its hello: passed with each request, so Compositor can turn away
/// one the person has disconnected.
nonisolated(unsafe) var clientName = ""

struct Editor {
    let options: Options
    let mailbox = URL(fileURLWithPath: "/private/tmp/compositor-mcp-\(getuid())", isDirectory: true)

    /// The mailbox, made if need be: a directory this user owns that no one else can read.
    func secureMailbox() throws {
        mkdir(mailbox.path, 0o700)
        var info = stat()
        guard lstat(mailbox.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR, info.st_uid == getuid(),
              info.st_mode & 0o077 == 0 else {
            throw Problem("The MCP mailbox must be a private directory owned by the current user.")
        }
    }

    func call(_ action: String, _ given: JSON) throws -> JSON {
        guard let entry = tools[action] else { throw unknownToolProblem(action) }
        try validate(given, entry.inputSchema, "arguments")
        var arguments = given
        var source: URL?, destination: URL?
        if action == "open_project" || action == "import_media", let path = arguments.removeValue(forKey: "path") as? String {
            // The real path, as the app sees the file it's handed (`resolvingSymlinksInPath` drops /private, so a
            // file in /tmp didn't match).
            let expanded = (path as NSString).expandingTildeInPath
            guard let real = realpath(expanded, nil) else { throw Problem("No file at \(expanded).") }
            let url = URL(fileURLWithPath: String(cString: real))
            free(real)
            var directory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: url.path, isDirectory: &directory) else {
                throw Problem("No file at \(url.path).")
            }
            if action == "import_media", directory.boolValue { throw Problem("Import requires one regular file.") }
            source = url
        }
        if action == "save_project_copy" || action == "export_png", let path = arguments.removeValue(forKey: "path") as? String {
            let url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath).standardizedFileURL
            let suffix = action == "save_project_copy" ? "comp" : "png"
            var directory: ObjCBool = false
            guard url.pathExtension.lowercased() == suffix,
                  FileManager.default.fileExists(atPath: url.deletingLastPathComponent().path, isDirectory: &directory),
                  directory.boolValue else { throw Problem("Choose a .\(suffix) path inside an existing directory.") }
            guard (try? url.checkResourceIsReachable()) != true,
                  (try? FileManager.default.destinationOfSymbolicLink(atPath: url.path)) == nil else {
                throw Problem("The destination already exists. Choose a new path.")
            }
            destination = url
        }

        try secureMailbox()
        let id = UUID().uuidString.lowercased()
        let folder = mailbox.appendingPathComponent(id + ".comp", isDirectory: true)
        guard mkdir(folder.path, 0o700) == 0 else { throw Problem("Couldn’t make the request folder.") }
        defer { try? FileManager.default.removeItem(at: folder) }

        var payload: JSON = ["id": id, "action": action, "arguments": arguments,
                             "deadline": Date().timeIntervalSince1970 + options.timeout]
        if let source { payload["input"] = source.path }
        if !clientName.isEmpty { payload["client"] = clientName }
        let data = try JSONSerialization.data(withJSONObject: payload)
        guard data.count <= limit else { throw Problem("Compositor request is too large.") }
        // Made new and readable by this user only: the app refuses a request anyone else could have written.
        let request = folder.appendingPathComponent("request.json").path
        let descriptor = open(request, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        guard descriptor >= 0 else { throw Problem("Couldn’t write the request.") }
        let written = data.withUnsafeBytes { write(descriptor, $0.baseAddress, data.count) }
        close(descriptor)
        guard written == data.count else { throw Problem("Couldn’t write the request.") }

        // Opened in the background: the request, then the file it brings, so the sandboxed app may read it. Two
        // opens, in that order: given together, macOS sometimes handed the app them as separate events, and the
        // file was opened as a document of its own. The app waits for the file a request names.
        try openInApp(folder)
        if let source { try openInApp(source) }

        let response = folder.appendingPathComponent("response.json")
        let until = Date().addingTimeInterval(options.timeout)
        while !FileManager.default.fileExists(atPath: response.path) {
            guard Date() < until else {
                throw Problem("Compositor didn’t respond. Check for an open dialog, and inspect the project before "
                              + "retrying an edit.")
            }
            usleep(25_000)
        }
        guard let reply = try JSONSerialization.jsonObject(with: Data(contentsOf: response)) as? JSON else {
            throw Problem("Compositor's reply couldn't be read.")
        }
        if let error = reply["error"] as? String { throw Problem(error) }
        if action == "preview" {
            let image = try Data(contentsOf: folder.appendingPathComponent("result.png"))
            return ["content": [["type": "image", "mimeType": "image/png", "data": image.base64EncodedString()]]]
        }
        var value = reply["result"] as? JSON ?? [:]
        if let destination {
            // Copied into place, never over anything: the copy fails if something has appeared there since.
            let produced = folder.appendingPathComponent(action == "save_project_copy" ? "result.comp" : "result.png")
            try FileManager.default.copyItem(at: produced, to: destination)
            value["path"] = destination.path
        }
        let text = (try? JSONSerialization.data(withJSONObject: value)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        return ["content": [["type": "text", "text": text]], "structuredContent": value]
    }
}

extension Editor {
    func openInApp(_ url: URL) throws {
        let opener = Process()
        opener.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        opener.arguments = ["-g"] + (options.app.map { ["-a", $0.path] } ?? ["-b", bundleID]) + [url.path]
        let errors = Pipe()
        opener.standardError = errors
        opener.standardOutput = FileHandle.nullDevice
        try opener.run()
        opener.waitUntilExit()
        guard opener.terminationStatus == 0 else {
            let text = String(data: errors.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            throw Problem(text.isEmpty ? "macOS couldn’t open Compositor." : text)
        }
    }
}

// MARK: JSON-RPC over stdio

func handle(_ editor: Editor, _ message: Any) -> JSON? {
    guard let request = message as? JSON, request["jsonrpc"] as? String == "2.0", let method = request["method"] as? String else {
        return ["id": NSNull(), "error": ["code": -32600, "message": "Invalid request"]]
    }
    // A notification gets no answer.
    guard let id = request["id"] else { return nil }
    guard let params = (request["params"] ?? JSON()) as? JSON else {
        return ["id": id, "error": ["code": -32602, "message": "Invalid params"]]
    }
    let result: JSON
    switch method {
    case "initialize":
        clientName = (params["clientInfo"] as? JSON)?["name"] as? String ?? ""
        let asked = params["protocolVersion"] as? String
        let instructions = editor.options.allTools
            ? "Start with list_projects. Tools that edit require the active project ID. "
              + "Use preview to inspect the canvas and undo to reverse edits."
            : "Compositor exposes three meta-tools: search_compositor_tools, get_tool_schema, and invoke_compositor_tool. "
              + "Start by calling invoke_compositor_tool with name \"list_projects\". "
              + "Use get_tool_schema before calling unfamiliar tools. Editing tools require the active project_id. "
              + "Use preview to inspect the canvas and undo to reverse edits."
        result = ["protocolVersion": asked.flatMap { protocols.contains($0) ? $0 : nil } ?? protocols[0],
                  "capabilities": ["tools": JSON()], "serverInfo": ["name": "compositor", "version": "1.1.0"],
                  "instructions": instructions]
    case "ping":
        result = [:]
    case "tools/list":
        result = ["tools": editor.options.allTools ? toolOrder.compactMap { tools[$0]?.definition } : metaTools]
    case "tools/call":
        do {
            guard let name = params["name"] as? String else { throw Problem("Missing tool name.") }
            let arguments = params["arguments"] as? JSON ?? [:]
            switch name {
            case "search_compositor_tools":
                result = try searchCompositorTools(arguments)
            case "get_tool_schema":
                result = try getToolSchema(arguments)
            case "invoke_compositor_tool":
                result = try invokeCompositorTool(editor, arguments)
            default:
                if editor.options.allTools {
                    result = try editor.call(name, arguments)
                } else if tools[name] != nil {
                    throw Problem("Call invoke_compositor_tool with name \"\(name)\" instead of calling \"\(name)\" directly.")
                } else {
                    throw Problem("Unknown tool \"\(name)\". Available MCP tools: search_compositor_tools, get_tool_schema, invoke_compositor_tool.")
                }
            }
        } catch {
            let message = (error as? Problem)?.message ?? error.localizedDescription
            result = ["isError": true, "content": [["type": "text", "text": message]]]
        }
    default:
        return ["id": id, "error": ["code": -32601, "message": "Method not found"]]
    }
    return ["id": id, "result": result]
}

setvbuf(stdout, nil, _IOLBF, 0)
let editor = Editor(options: Options(CommandLine.arguments))
while let line = readLine(strippingNewline: true) {
    guard !line.trimmingCharacters(in: .whitespaces).isEmpty else { continue }
    var response: JSON?
    if line.utf8.count > limit {
        response = ["id": NSNull(), "error": ["code": -32600, "message": "Request too large"]]
    } else if let message = try? JSONSerialization.jsonObject(with: Data(line.utf8)) {
        response = handle(editor, message)
    } else {
        response = ["id": NSNull(), "error": ["code": -32700, "message": "Parse error"]]
    }
    guard var response else { continue }
    response["jsonrpc"] = "2.0"
    if let data = try? JSONSerialization.data(withJSONObject: response), let text = String(data: data, encoding: .utf8) {
        print(text)
    }
}
