---
name: tendr-verify
description: Use when choosing, running, or reporting Tendr checks, investigating failing CI, validating a clean clone, or verifying a change to auth, workflows, storage, SSE, or the browser demo.
---

# Tendr verification

1. Read the [verification guide](../../../docs/verification.md). Identify the changed behavior and service boundaries, then use the relevant domain page to find its invariants and tests.
2. Run the smallest check that can fail for the regression. Use the repo’s `just` or `scripts/verify` entry points and add a broader integration or browser check when the change crosses a boundary. Use isolated services and synthetic data; avoid mutating the interactive demo or preview to verify a change.
3. If a check fails, distinguish a code regression from a setup problem using the existing diagnostics. Re-run the affected check after a fix. Skipped checks or an unavailable service are gaps in evidence.
4. Report each command run, its result, and what remains unverified. If the change updates a domain rule, link the rule and test; use `tendr-docs` to maintain those links.
