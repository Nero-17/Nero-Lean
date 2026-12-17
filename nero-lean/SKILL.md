---
name: nero-lean
description: Accelerate Lean 4 paper formalization, theorem decomposition, parallel proof writing, incremental checking, and proof audits. Use for Lean proof chains, mathlib build bottlenecks, token reduction, or merging conditional lemmas into a verified theorem.
---

# Nero-Lean

Start from the exact target. Read the source statement and existing Lean definitions. Record quantifiers, parameter ranges, endpoints, external theorems, the pinned environment, and which parts require original proofs.

## Formalization readiness (FRS v1.0)

**Optimize the proof first, run a few targeted trials, then scale up only when ready.** Apply the [readiness standard](references/global-rule.md) and [scoring guide](references/workflow.md). Document all six scores and six hard checks. Use [frs.py](scripts/frs.py) to evaluate the recorded judgments. Full rollout requires all of the following.

- The unrounded lower bound of the weighted score is at least 80.
- All six hard checks pass.
- Core definitions, lemma statements and shared witnesses are frozen.
- A Lean trial on that revision passes with real inputs through the hardest step and at least one downstream use.

Treat missing evidence as unknown. Until ready, use parallel effort for mathematical simplification and alternative proofs. Limit Lean work to a few decisive trials and independent frozen branches. If a shared choice or proof route changes, pause affected downstream expansion, preserve verified work, refreeze and reassess. Track verified coverage separately.

Within the authorized budget prioritize elapsed time over token savings. Plan backward from final acceptance, including trials, failed attempts, integration and replay. Keep strictly checkable computations when further simplification has little value.

## Search for easier proofs

Actively look for mathematically faithful proofs that are easier to formalize, especially on costly or fragile dependencies. Compare reuse, a local rewrite and a fresh design without pricing sunk work. Consider generalization followed by specialization, elementary or analytic arguments, checked finite computation, and reuse of library results. Follow the [route comparison procedure](references/workflow.md#比较证明路线). Keep the full original scope and prove each required link back to the target. Archive superseded work for rollback. Treat automated discovery as a research direction and report which candidates were actually checked.

## NeroLean 2 trials

When a costly dependency has several feasible proofs, follow the [trial guide](references/nero2.md). Use [nero.py](scripts/nero.py) to inspect common witnesses, quantifier order and affected targets. Resolve shared choices first. Give independent writers only the reviewed public contract in fresh.txt. Test a small real application of each route on the approved host. Compare elapsed time, model usage and migration costs with [cost.py](scripts/cost.py). Check the frozen type, consumer and axioms with [join.py](scripts/join.py). Keep unresolved requirements visible and retain the baseline for rollback.

## Execution

1. **Choose the unit of work.** Check an existing short file as a whole. Batch short goals with shared imports. For expensive chains, work backward from the main statement and forward from established lemmas. Freeze shared constructions before proving their properties.
2. **Separate writing from acceptance.** Give each writer only direct predecessor statements as explicit hypotheses. Reject cycles. Assign one owner per file and maintain a ledger with the statement, source location, dependency list, owner, output, and acceptance test. If delegation is authorized, keep leads responsible for follow-up tasks and shared definitions. Otherwise use the same ledger in one session.
3. **Minimize repeated work.** Send relevant signatures, a short proof idea and the first blocking diagnostic. Keep full logs separately. Reuse compatible artifacts and recheck downstream dependents when a statement, definition, import or environment changes. Use the project's authorized execution environment and budget.
4. **Reconnect proofs.** Replace every provisional premise with an actual predecessor or a documented external input allowed by the original statement. Check joint imports, duplicate names, shared witnesses, and typeclass instances. Rebuild a frozen revision and replay it with the project's kernel verifier. Audit axioms and all additional hypotheses. Never count a placeholder or a weakened target as complete.
5. **Report actual coverage.** Separate conditional, merged, verified and blocked items. Track unnumbered arguments and report the numerator and denominator for numbered results. Include retries and merge costs. Separate model usage, tool text, CPU time, and wall time.

Read [the workflow](references/workflow.md) for scheduling, error triage, cache invalidation, and final review. For a simple trusted file, use [the splitter](scripts/lp4.py) as described in the workflow. For complex binders, new unwritten proofs or cross-file edges, specify dependencies manually and verify the Lean statements directly.
