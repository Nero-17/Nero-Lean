"""NeroLean FRS v1.0 — scheduling guidance for a human-assessed paper."""
import argparse
import re

WEIGHTS = (20, 15, 25, 15, 15, 10)
GATES = ("原命题", "依赖无环", "外引识别", "计算验证", "缺口登记", "可信实现路线")


def assess(scores, gates):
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
    blockers = [f"{name}({flag})" for name, flag in zip(GATES, gates) if flag != "Y"]
    if low < 6000:
        plan = "重设计主路线并小规模试验"
    elif low < 7000:
        plan = "优先重构并推进稳定部分"
    elif low < 8000 or blockers:
        plan = "推进上层与稳定分支，优先解决难点"
    elif low < 9000:
        plan = "全面推进并局部优化"
    else:
        plan = "立即全面形式化"
    return low / 100, high / 100, plan, blockers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scores", nargs=6, help="simplicity certificates Lean structure audit cost")
    parser.add_argument("--gates", required=True, help="target DAG inputs computation gaps route (Y/N/U)")
    args = parser.parse_args()
    try:
        low, high, plan, blockers = assess(args.scores, args.gates.upper())
    except ValueError as error:
        parser.error(str(error))
    print("FRS", f"{low:.2f}" if low == high else f"{low:.2f}–{high:.2f}", plan)
    if blockers:
        print("暂缓全面开工", "、".join(blockers))
