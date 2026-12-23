import Foundation
import Testing
@testable import Compositor

/// End-to-end JSON-RPC checks against the bundled `compositor-mcp` binary: lightweight 3-meta-tool discovery,
/// local schema inspection, argument validation without waking the editor, and optional `--all-tools` mode.
@MainActor
struct CompositorMCPTests {
    private func exchange(_ requests: [[String: Any]], arguments: [String] = []) throws -> [[String: Any]] {
        let helper = MCPConnect.helper
        #expect(FileManager.default.isExecutableFile(atPath: helper), "compositor-mcp binary should be embedded in the app")

        let process = Process()
        process.executableURL = URL(fileURLWithPath: helper)
        process.arguments = arguments
        let stdinPipe = Pipe()
        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe
        try process.run()

        var payload = Data()
        for req in requests {
            var line = req
            line["jsonrpc"] = "2.0"
            payload.append(try JSONSerialization.data(withJSONObject: line))
            payload.append(0x0A)
        }
        stdinPipe.fileHandleForWriting.write(payload)
        stdinPipe.fileHandleForWriting.closeFile()

        let output = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let stderrText = String(decoding: stderrPipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        #expect(process.terminationStatus == 0, "\(stderrText)")

        let lines = String(decoding: output, as: UTF8.self)
            .split(separator: "\n", omittingEmptySubsequences: true)
        return try lines.map { line in
            let obj = try JSONSerialization.jsonObject(with: Data(line.utf8))
            return try #require(obj as? [String: Any])
        }
    }

    @Test func defaultModeExposesOnlyThreeLightweightMetaTools() throws {
        let replies = try exchange([
            ["id": 1, "method": "initialize", "params": ["protocolVersion": "2025-11-25", "clientInfo": ["name": "test"]]],
            ["id": 2, "method": "tools/list"],
        ])
        #expect(replies.count == 2)

        let initResult = try #require(replies[0]["result"] as? [String: Any])
        let instructions = try #require(initResult["instructions"] as? String)
        #expect(instructions.contains("search_compositor_tools"))
        #expect(instructions.contains("get_tool_schema"))
        #expect(instructions.contains("invoke_compositor_tool"))

        let listResult = try #require(replies[1]["result"] as? [String: Any])
        let listed = try #require(listResult["tools"] as? [[String: Any]])
        let names = listed.compactMap { $0["name"] as? String }
        #expect(names == ["search_compositor_tools", "get_tool_schema", "invoke_compositor_tool"])

        let serialized = try JSONSerialization.data(withJSONObject: listResult)
        #expect(serialized.count < 2500, "meta-tool listing should stay compact (was \(serialized.count) bytes)")
    }

    @Test func searchAndGetToolSchemaWorkLocally() throws {
        let replies = try exchange([
            ["id": 1, "method": "tools/call", "params": ["name": "search_compositor_tools", "arguments": [:]]],
            ["id": 2, "method": "tools/call", "params": ["name": "search_compositor_tools", "arguments": ["query": "raw develop"]]],
            ["id": 3, "method": "tools/call", "params": ["name": "search_compositor_tools", "arguments": ["category": "gif"]]],
            ["id": 4, "method": "tools/call", "params": ["name": "get_tool_schema", "arguments": ["name": "edit_layer"]]],
            ["id": 5, "method": "tools/call", "params": ["name": "get_tool_schema", "arguments": ["name": "unknown_blur_tool"]]],
        ])
        #expect(replies.count == 5)

        // All 30 tools returned when query is omitted.
        let allContent = try #require((replies[0]["result"] as? [String: Any])?["structuredContent"] as? [String: Any])
        #expect(allContent["total"] as? Int == 30)

        // Keyword search finds import_media first.
        let rawContent = try #require((replies[1]["result"] as? [String: Any])?["structuredContent"] as? [String: Any])
        let rawTools = try #require(rawContent["tools"] as? [[String: Any]])
        #expect(rawTools.first?["name"] as? String == "import_media")

        // Category filter returns only GIF tools.
        let gifContent = try #require((replies[2]["result"] as? [String: Any])?["structuredContent"] as? [String: Any])
        let gifNames = (gifContent["tools"] as? [[String: Any]] ?? []).compactMap { $0["name"] as? String }
        #expect(gifNames == ["select_gif_frame", "set_gif_delay"])

        // Schema inspection returns full inputSchema and metadata.
        let schemaContent = try #require((replies[3]["result"] as? [String: Any])?["structuredContent"] as? [String: Any])
        #expect(schemaContent["name"] as? String == "edit_layer")
        #expect(schemaContent["requires_project_id"] as? Bool == true)
        let inputSchema = try #require(schemaContent["inputSchema"] as? [String: Any])
        let props = try #require(inputSchema["properties"] as? [String: Any])
        #expect(props["transform"] != nil && props["blend_mode"] != nil)

        // Unknown tool returns isError with suggestions.
        let unknownResult = try #require(replies[4]["result"] as? [String: Any])
        #expect(unknownResult["isError"] as? Bool == true)
        let errText = try #require((unknownResult["content"] as? [[String: Any]])?.first?["text"] as? String)
        #expect(errText.contains("Unknown Compositor tool"))
    }

    @Test func invokeValidatesArgumentsLocallyAndDirectCallsAreGuided() throws {
        let replies = try exchange([
            ["id": 1, "method": "tools/call", "params": ["name": "list_projects", "arguments": [:]]],
            ["id": 2, "method": "tools/call", "params": ["name": "invoke_compositor_tool", "arguments": ["name": "edit_layer", "args": [:]]]],
            ["id": 3, "method": "tools/call", "params": ["name": "invoke_compositor_tool", "arguments": ["name": "nonexistent_tool"]]],
        ])
        #expect(replies.count == 3)

        // Calling an underlying tool directly in default mode guides the client to invoke_compositor_tool.
        let direct = try #require(replies[0]["result"] as? [String: Any])
        #expect(direct["isError"] as? Bool == true)
        let directText = try #require((direct["content"] as? [[String: Any]])?.first?["text"] as? String)
        #expect(directText.contains("invoke_compositor_tool"))

        // Missing required fields fail local schema validation before touching the app.
        let missing = try #require(replies[1]["result"] as? [String: Any])
        #expect(missing["isError"] as? Bool == true)
        let missingText = try #require((missing["content"] as? [[String: Any]])?.first?["text"] as? String)
        #expect(missingText.contains("Missing required fields"))

        // Unknown target tool fails cleanly.
        let unknown = try #require(replies[2]["result"] as? [String: Any])
        #expect(unknown["isError"] as? Bool == true)
    }

    @Test func allToolsFlagExposesLegacyFlatList() throws {
        let replies = try exchange([
            ["id": 1, "method": "tools/list"],
        ], arguments: ["--all-tools"])
        let listResult = try #require(replies[0]["result"] as? [String: Any])
        let listed = try #require(listResult["tools"] as? [[String: Any]])
        #expect(listed.count == 30)
        #expect(listed.contains { ($0["name"] as? String) == "list_projects" })
    }
}
