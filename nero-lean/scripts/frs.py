"""NeroLean FRS v1.1 — scheduling guidance for a human-assessed paper."""
import argparse
import re

WEIGHTS = (20, 15, 25, 15, 15, 10)
GATES = ("原命题", "依赖无环", "外引识别", "计算验证", "缺口登记", "可信实现路线")


def assess(scores, gates, *, frozen="U", trial="U"):
    """Evaluate human judgments. Missing rollout evidence defaults to unknown."""
    if any(flag not in ("Y", "N", "U") for flag in (frozen, trial)):
        raise ValueError("Expected Y/N/U for frozen and trial")
    if len(scores) != 6 or not re.fullmatch("[YNU]{6}", gates):
        raise ValueError("Supply six scores and six Y/N/U gate results")
    low = high = 0
    for raw, weight in zip(scores, WEIGHTS):
        if not re.fullmatch(r"[0-9]{1,3}(-[0-9]{1,3})?", raw):
            raise ValueError("Expected integer or interval, e.g. 60-80")
        nums = list(map(int, raw.split("-")))
        if not 0 <= nums[0] <= nums[-1] <= 100:
            raise ValueError("Require 0 <= lower <= upper <= 100")
        low += weight * nums[0]
        high += weight * nums[-1]
    checks = list(zip(GATES, gates))
    checks.extend([("核心定义、声明和共同见证冻结", frozen), ("真实输入经最难步骤到下游调用", trial)])
    blockers = [f"{name}({flag})" for name, flag in checks if flag != "Y"]
    if low < 8000:
        blockers.insert(0, "FRS下界不足80")
    if not blockers:
        plan = "全面形式化"
    elif low >= 8000 and gates == "YYYYYY" and frozen == "Y":
        plan = "第二阶段，仅限Lean关键验算与修复，贯通下游后再批量并行"
    else:
        if low < 6000:
            focus = "重设计主路线"
        elif low < 7000:
            focus = "优先重构与压缩"
        elif low < 8000:
            focus = "集中解决剩余难点"
        else:
            focus = "补齐准入条件"
        blockers = [item for item in blockers if not item.startswith("真实输入")]
        plan = f"第一阶段，仅纸面优化，{focus}，禁止所有Lean工作"
    return low / 100, high / 100, plan, blockers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scores", nargs=6, help="simplicity certificates Lean structure audit cost")
    parser.add_argument("--gates", required=True, help="target DAG inputs computation gaps route (Y/N/U)")
    parser.add_argument("--frozen", choices=("Y", "N", "U"), type=str.upper, default="U",
                        help="Core definitions, statements and witnesses frozen (default U)")
    parser.add_argument("--trial", choices=("Y", "N", "U"), type=str.upper, default="U",
                        help="Real input through hardest step to downstream use passed in Lean (default U)")
    args = parser.parse_args()
    try:
        low, high, plan, blockers = assess(
            args.scores, args.gates.upper(), frozen=args.frozen, trial=args.trial
        )
    except ValueError as error:
        parser.error(str(error))
    print("FRS", f"{low:.2f}" if low == high else f"{low:.2f}–{high:.2f}", plan)
    if blockers:
        print("暂缓全面开工", "、".join(blockers))
