---
name: nero-lean
description: Accelerate Lean 4 paper formalization, theorem decomposition, parallel proof writing, incremental checking, and proof audits. Use for Lean proof chains, mathlib build bottlenecks, token reduction, or merging conditional lemmas into a verified theorem.
---

# Nero-Lean

Start from the exact target. Read the source statement and existing Lean definitions. Record quantifiers, parameter ranges, endpoints, external theorems, the pinned environment, and which parts require original proofs.

## Shared 48-hour deadline

Apply [rule 6i](references/global-rule.md) to each paper or standalone theorem. Unless the user specifies another limit, allow 48 consecutive hours from the first proof optimization or rewrite (first formalization preparation if unchanged) through full acceptance. Record the start, deadline and final verification reserve in the task ledger. All agents share that deadline and independently adjust phase budgets while respecting the strict FRS gate. Include queues, retries, integration and replay. Never reset the clock on handoff, restart or redesign. Report projected overruns immediately, replan within budget and report verified scope, gaps and extra time needed at expiry. Preserve every acceptance check.

## NeroLean 6 default model pipeline

Apply [rule 6j](references/global-rule.md) and the [model pipeline guide](references/auto.md) automatically for new and resumed work. After admission and downstream verification, use scripts/auto.py with reviewed templates and approved models. Try inexpensive deterministic proofs, group compatible targets, route difficult or failed goals to the stronger tier when available, overlap generation with isolated checks and repair only failed targets. Keep each private worker pool bounded to one review. Never forward project history or credentials. Retain actual usage, failed attempts and full final verification. Prefer a simpler batch when it consistently finishes earlier.

## Inherited V5 capabilities

Apply [the V5 rule](references/global-rule.md) automatically. Maintain one private knowledge_db per approved sharing boundary. Inspect historical timings, prepare proof_trials for repeated edits and enable public_only only after verifying the entire module boundary. Inspect profile.json, report.json and the actual selected tree before integration. Never send hints to an external service automatically.

Automatically use [auto.py](scripts/auto.py) for new and resumed work. Follow the [unified LeanPilot guide](references/auto.md). Maintain a private reviewed configuration. Run the decision first. In phase one restrict work to paper optimization, scoring and read-only navigation. In phase two verify the approved input and downstream use before scaling. Choose and invoke the appropriate workload without asking the user to select scripts. Preserve project-specific verification, full logs and original failures. Never run an unreviewed adapter or treat a probe as acceptance.

## Formalization readiness (FRS v1.1)

**Keep proof optimization and Lean work strictly separate.** Follow the [global rule](references/global-rule.md) and [scoring guide](references/workflow.md). Use [frs.py](scripts/frs.py) with evidence for the whole requested scope.

1. Improve the mathematical argument on paper. Review existing sources and logs read-only. No new Lean code, probes, builds, replay, or dispatch, even on independent frozen branches. Stop resubmission and preserve existing results. Enter phase two only with an unrounded whole-paper FRS lower bound of at least 80, six passing hard checks and frozen definitions, statements and shared witnesses on paper. Unknowns block entry.
2. Begin Lean with a real input through the hardest step and a downstream use. Scale only after this check passes on the frozen revision. If the route or shared interface needs redesign or readiness lapses, stop all Lean work before returning to phase one. Reassess before resuming. Track coverage separately.

Within the authorized budget prioritize elapsed time over token savings. Plan backward from final acceptance, including trials, failed attempts, integration and replay. Keep strictly checkable computations when further simplification has little value.

## Search for easier proofs

Actively look for mathematically faithful proofs that are easier to formalize, especially on costly or fragile dependencies. Compare reuse, a local rewrite and a fresh design without pricing sunk work. Consider generalization followed by specialization, elementary or analytic arguments, checked finite computation, and reuse of library results. Follow the [route comparison procedure](references/workflow.md#比较证明路线). Keep the full original scope and prove each required link back to the target. Archive superseded work for rollback. Treat automated discovery as a research direction and report which candidates were actually checked.

## NeroLean 3 distributed builds

Read the [DistriLake and replay guide](references/cluster.md) before using [cluster.py](scripts/cluster.py). Use synthetic offline planning in phase one. After the phase two downstream check, use isolated approved GCE peers only. Require matching sources and complete scope. Shard receipts track reported coverage only. Preserve full project replay and all final audits.

## NeroLean 2 trials (phase two only)

When a costly dependency has several feasible proofs, follow the [trial guide](references/nero2.md). Use [nero.py](scripts/nero.py) to inspect common witnesses, quantifier order and affected targets. Resolve shared choices first. Give independent writers only the reviewed public contract in fresh.txt. Test a small real application of each route on the approved host. Compare elapsed time, model usage and migration costs with [cost.py](scripts/cost.py). Check the frozen type, consumer and axioms with [join.py](scripts/join.py). Keep unresolved requirements visible and retain the baseline for rollback.

## Execution

1. **Choose the unit of work.** Check an existing short file as a whole. Batch short goals with shared imports. For expensive chains, work backward from the main statement and forward from established lemmas. Freeze shared constructions before proving their properties.
2. **Separate writing from acceptance.** Give each writer only direct predecessor statements as explicit hypotheses. Reject cycles. Assign one owner per file and maintain a ledger with the statement, source location, dependency list, owner, output, and acceptance test. If delegation is authorized, keep leads responsible for follow-up tasks and shared definitions. Otherwise use the same ledger in one session.
3. **Minimize repeated work.** Send relevant signatures, a short proof idea and the first blocking diagnostic. Keep full logs separately. Reuse compatible artifacts and recheck downstream dependents when a statement, definition, import or environment changes. Use the project's authorized execution environment and budget.
4. **Reconnect proofs.** Replace every provisional premise with an actual predecessor or a documented external input allowed by the original statement. Check joint imports, duplicate names, shared witnesses, and typeclass instances. Rebuild a frozen revision and replay it with the project's kernel verifier. Audit axioms and all additional hypotheses. Never count a placeholder or a weakened target as complete.
5. **Report actual coverage.** Separate conditional, merged, verified and blocked items. Track unnumbered arguments and report the numerator and denominator for numbered results. Include retries and merge costs. Separate model usage, tool text, CPU time, and wall time.

Read [the workflow](references/workflow.md) for scheduling, error triage, cache invalidation, and final review. For a simple trusted file, use [the splitter](scripts/lp4.py) as described in the workflow. For complex binders, new unwritten proofs or cross-file edges, specify dependencies manually and verify the Lean statements directly.
