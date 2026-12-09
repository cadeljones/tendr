# TLRapport project instructions

## Tendr

Start with the [README](README.md), [M1 checklist](docs/milestone-1.md), and [architecture map](docs/architecture.md). The [visit workflow](docs/domains/visit.md) links to the reference code and tests; use the [glossary](docs/glossary.md) and the relevant [access](docs/decisions/0001-access.md) or [workflow and delivery](docs/decisions/0002-workflow-and-delivery.md) record before changing behavior. These files supersede earlier chat proposals.

Follow the reference workflow and shared checks as they land. Update behavior, tests, and canonical docs together. Add a targeted `Docs:` pointer when code depends on a non-obvious invariant. Keep shared guidance here for OpenCode, Codex, and Claude Code.

## OpenRouter budget footer

Before every final user-facing chat response, call the Rapport MCP tool `get_key_details` once. If it reports an active key with a spending limit and remaining balance, end the response with `OpenRouter: $X.XX spent · $Y.YY remaining (of $Z.ZZ)`. Format amounts in USD to two decimal places.

If the key is active but the limit or remaining balance is null, report the spend and say that the limit or remaining balance is not reported, as applicable. If the tool is unavailable, fails, or returns a non-active state, end with `OpenRouter budget: unavailable`. Do not reuse stale figures or reveal credentials.

Only the agent delivering the final response to the user should fetch and display the budget. Skip the lookup and footer for delegated handoffs and interim progress updates. Keep the footer in chat, outside any deliverable files or code blocks.
