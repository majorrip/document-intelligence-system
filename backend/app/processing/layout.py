"""Rebuild reading-order text lines from positioned words, keeping column gaps.

Words far apart on the same line are joined with 3 spaces, so downstream logic can
split a line into "cells" (e.g. a line-item row, or 'From: ...   Bill To: ...').
"""
from statistics import median

Word = tuple[float, float, float, float, str]  # x0, y0, x1, y1, text


def words_to_lines(words: list[Word]) -> str:
    words = [w for w in words if w[4].strip()]
    if not words:
        return ""
    heights = [w[3] - w[1] for w in words]
    h = median(heights) or 10
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list[Word]] = []
    centres: list[float] = []
    for w in words:
        c = (w[1] + w[3]) / 2
        if lines and abs(c - centres[-1]) <= h * 0.5:
            lines[-1].append(w)
            centres[-1] = (centres[-1] * (len(lines[-1]) - 1) + c) / len(lines[-1])
        else:
            lines.append([w])
            centres.append(c)
    out = []
    for line in lines:
        line.sort(key=lambda w: w[0])
        parts = [line[0][4]]
        for prev, cur in zip(line, line[1:]):
            gap = cur[0] - prev[2]
            parts.append("   " if gap > h * 1.2 else " ")
            parts.append(cur[4])
        out.append("".join(parts))
    return "\n".join(out)
