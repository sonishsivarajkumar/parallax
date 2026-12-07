# Using Parallax from AI agents (MCP)

`parallax mcp` serves a workspace over the [Model Context Protocol](https://modelcontextprotocol.io) (stdio), so assistants such as Claude Desktop or Claude Code can read rankings, inspect evidence, explore what-ifs and (optionally) launch runs.

```bash
pip install "parallax-reasoning[mcp]"
parallax mcp --db /path/to/parallax.db              # read + write tools
parallax mcp --db /path/to/parallax.db --read-only  # read tools only
```

## Claude Desktop / Claude Code configuration

```json
{
  "mcpServers": {
    "parallax": {
      "command": "parallax",
      "args": ["mcp", "--db", "/path/to/parallax.db", "--read-only"]
    }
  }
}
```

For Claude Code you can also run `claude mcp add parallax -- parallax mcp --db /path/to/parallax.db`.

## Tools

| Tool | Read-only | What it does |
|---|---|---|
| `list_projects`, `list_runs` | ✓ | Browse projects and versions |
| `get_ranking` | ✓ | Ranked candidates with score ranges, P(shortlist), rank intervals, decisions |
| `get_candidate` | ✓ | Scores, rationale, risks, next experiments and strongest cited evidence |
| `get_memo` | ✓ | Markdown decision memo |
| `search_knowledge`, `knowledge_evidence` | ✓ | Cross-run knowledge base |
| `what_if` | ✓ | Re-rank under new criterion weights (nothing saved) |
| `list_playbooks` | ✓ | Built-in decision frameworks |
| `add_note` | | Attach a note to a run, candidate or criterion |
| `save_what_if` | | Save a re-weighted ranking as a new version |
| `run_question` | | Run a question (YAML) end to end; uses `--llm` |

Example prompts once connected:

- "Which candidates in the latest TREM2 run are worth validating, and what is the single most decision-relevant uncertainty for each?"
- "If we care twice as much about safety as about whitespace, does the shortlist change?"
- "Summarise everything the workspace knows about P2RX7, with citations."
