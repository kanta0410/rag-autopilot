"""揺れの幅（band）と「上がった」の判定（DESIGN 5.2）。標準ライブラリだけ。

per_question: {問 ID: [R 回の点]}（隔離した問は入れない）。分散は標本分散（n-1 で割る）。
  sd_run   = sqrt(Σ var_q) / n
  sd_score = sd_run / sqrt(R)
  band     = max(floor_questions / n, 2 * sqrt(2) * sd_score)
全問が答え直しの周（full_reeval=True）は、回ごとの dev の点（問の平均）の標本の標準偏差 sd_runs も使い、
  band = max(上の band, 2 * sqrt(2) * sd_runs / sqrt(R))
"""
from __future__ import annotations

import math

K = 2 * math.sqrt(2)


def _var(xs) -> float:
    xs = list(xs)
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def run_means(per_question: dict, repeats: int) -> list:
    """回 i（0..R-1）ごとの、全問の点の平均。"""
    out = []
    for i in range(repeats):
        col = [v[i] for v in per_question.values() if len(v) > i]
        if col:
            out.append(sum(col) / len(col))
    return out


def band(per_question: dict, repeats: int, floor_questions: int = 2, full_reeval: bool = False) -> float:
    n = len(per_question)
    if n == 0:
        return 1.0   # 問が無ければ、何も「上がった」にしない
    r = max(1, int(repeats))
    sd_run = math.sqrt(sum(_var(v) for v in per_question.values())) / n
    b = max(floor_questions / n, K * sd_run / math.sqrt(r))
    if full_reeval and r >= 2:
        sd_runs = math.sqrt(_var(run_means(per_question, r)))
        b = max(b, K * sd_runs / math.sqrt(r))
    return b


def improved(new: float, best: float, band_: float) -> bool:
    """「上がった」= 新しい点 - 今の最良 > band。同じ・幅の中は False。"""
    return (new - best) > band_ + 1e-9
