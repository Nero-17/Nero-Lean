---
name: nero-lean
description: Accelerate Lean 4 paper formalization, theorem decomposition, parallel proof writing, incremental checking, and proof audits. Use for Lean proof chains, mathlib build bottlenecks, token reduction, or merging conditional lemmas into a verified theorem.
---

# Nero-Lean

Start from the exact target. Read the source statement and existing Lean definitions. Record quantifiers, parameter ranges, endpoints, external theorems, the pinned environment, and which parts require original proofs.

1. **Choose the unit of work.** Check an existing short file as a whole. Batch short goals with shared imports. For expensive chains, work backward from the main statement and forward from established lemmas. Freeze shared constructions before proving their properties.
2. **Separate writing from acceptance.** Give each writer only direct predecessor statements as explicit hypotheses. Reject cycles. Assign one owner per file and maintain a ledger with the statement, source location, dependency list, owner, output, and acceptance test. If delegation is authorized, keep leads responsible for follow-up tasks and shared definitions. Otherwise use the same ledger in one session.
3. **Minimize repeated work.** Send relevant signatures, a short proof idea and the first blocking diagnostic. Keep full logs separately. Reuse compatible artifacts and recheck downstream dependents when a statement, definition, import or environment changes. Use the project's authorized execution environment and budget.
4. **Reconnect proofs.** Replace every provisional premise with an actual predecessor or a documented external input allowed by the original statement. Check joint imports, duplicate names, shared witnesses, and typeclass instances. Rebuild a frozen revision and replay it with the project's kernel verifier. Audit axioms and all additional hypotheses. Never count a placeholder or a weakened target as complete.
5. **Report actual coverage.** Separate conditional, merged, verified and blocked items. Track unnumbered arguments and report the numerator and denominator for numbered results. Include retries and merge costs. Separate model usage, tool text, CPU time, and wall time.

Read [the workflow](references/workflow.md) for scheduling, error triage, cache invalidation, and final review. For a simple trusted file, use [the splitter](scripts/lp4.py) as described in the workflow. For complex binders, new unwritten proofs or cross-file edges, specify dependencies manually and verify the Lean statements directly.
