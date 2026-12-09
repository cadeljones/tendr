---
name: tendr-docs
description: Use when reading or maintaining Tendr domain docs, decision records, glossary, or Docs pointers, and when changing any Tendr workflow, permission, or invariant that needs matching documentation.
---

# Tendr documentation

1. Read the [domain guide](../../../docs/domains/README.md) from the project, then open the relevant behavior page and follow its decision, code, and test links. The [visit workflow](../../../docs/domains/visit.md) is the reference pattern.
2. Identify whether the change affects current behavior, the reason for a decision, shared terminology, or planned scope. Update the appropriate source in the same change. Resolve discrepancies explicitly; don’t take drift between code and docs as approval to change intent.
3. Keep the domain page focused on actors, behavior, invariants, failure cases, and how to verify them. Update existing prose before adding another page. Add focused `Docs:` pointers where the code would otherwise hide the rule.
4. Run the relevant behavior and doc-link checks from the [verification guide](../../../docs/verification.md). In the handoff, link the governing domain page and test. For verification selection and evidence, use `tendr-verify`.
