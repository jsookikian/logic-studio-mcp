# Installing and connecting MCP clients

## Install

```bash
uv tool install --python 3.12 "git+https://github.com/jsookikian/logic-studio-mcp"
# or
pipx install --python 3.12 "git+https://github.com/jsookikian/logic-studio-mcp"
```

From a local checkout, replace the git URL with `.`.

Find the installed executable and run diagnostics:

```bash
command -v logic-studio-mcp
logic-studio-mcp doctor
```

Update with `uv tool upgrade logic-studio-mcp` or `pipx upgrade logic-studio-mcp`.

Desktop clients may not inherit the shell's PATH. Replace `/absolute/path/to/logic-studio-mcp` below with the output of `command -v logic-studio-mcp`. Run only one server instance at a time because instances share the `LogicMCP` virtual MIDI port. Grant Accessibility permission to the client application; color verification also needs Screen Recording permission.

## Claude Desktop

Add this to `~/Library/Application Support/Claude/claude_desktop_config.json`, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "logic-studio": {
      "command": "/absolute/path/to/logic-studio-mcp",
      "args": []
    }
  }
}
```

## Claude Code

```bash
claude mcp add --transport stdio logic-studio -- "$(command -v logic-studio-mcp)"
claude mcp list
```

Add `--scope user` before the server name to make it available in every project.

## Cursor

Add this to `~/.cursor/mcp.json` for all projects, or `.cursor/mcp.json` for one project:

```json
{
  "mcpServers": {
    "logic-studio": {
      "command": "/absolute/path/to/logic-studio-mcp",
      "args": []
    }
  }
}
```
