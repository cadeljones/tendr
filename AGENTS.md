# TLRapport project instructions

## Tendr

Start with the [README](README.md), [M1 checklist](docs/milestone-1.md), and [architecture map](docs/architecture.md). Before changing a workflow, permission, or invariant, use the [domain index](docs/domains/README.md) to read the relevant behavior page and follow its links to the decision, code, and tests. The [glossary](docs/glossary.md) defines shared terms. These files supersede earlier chat proposals.

When a change affects documented behavior, use `tendr-docs` and update the domain page and tests in the same change. Follow the [domain maintenance guide](docs/domains/README.md#maintain-a-domain-page), including targeted `Docs:` pointers and a reference to the governing page and test in the handoff. Use `tendr-verify` and the [verification guide](docs/verification.md) to select checks and report what passed, failed, or was not run.

Shared skills live in `.agents/skills/` for Codex and OpenCode and are linked from `.claude/skills/` for Claude Code. Update the shared source for all three agents.

## OpenRouter budget footer

Before every final user-facing chat response, call the Rapport MCP tool `get_key_details` once. If it reports an active key with a spending limit and remaining balance, end the response with `OpenRouter: $X.XX spent · $Y.YY remaining (of $Z.ZZ)`. Format amounts in USD to two decimal places.

If the key is active but the limit or remaining balance is null, report the spend and say that the limit or remaining balance is not reported, as applicable. If the tool is unavailable, fails, or returns a non-active state, end with `OpenRouter budget: unavailable`. Do not reuse stale figures or reveal credentials.

Only the agent delivering the final response to the user should fetch and display the budget. Skip the lookup and footer for delegated handoffs and interim progress updates. Keep the footer in chat, outside any deliverable files or code blocks.
