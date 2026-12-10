"""The form of the final answer (optional, off by default; DABCHECK_ANSWER_FORM=1 in the hook).

The probes look at how a result was computed. An answer can be computed correctly and still be lost in how it is
written. One form is checked here, readable from the final message alone, with no knowledge of the expected answer:

  share     a proportion given only as a percentage ('1 of 3, or about 33%'): a reader, or a grader, that expects the
            proportion as a number between 0 and 1 does not find it

A second rule (an answer that offers another result for another reading: "if 'closing' means CloseDate instead, the
answer would be ...") was tried in the live test and removed: asked to keep one reading, the agents kept the wrong one as
often as the right one, and the graders that accept an answer naming both then rejected it.

This is a check of presentation, kept apart from the probes: it never says whether the answer is right.
"""
from __future__ import annotations
import re
from typing import List

from .check import Finding

_PERCENT = re.compile(r'(?<![\w.])(\d{1,3}(?:\.\d+)?)\s?%')
_DECIMAL = re.compile(r'(?<![\w.,])(0?\.\d+|[01]\.\d+)(?![\w%]|\.\d)')


def answer_form_findings(answer: str) -> List[Finding]:
    text = answer or ''
    out: List[Finding] = []
    shares = [float(m.group(1)) for m in _PERCENT.finditer(text) if float(m.group(1)) <= 100]
    if shares:
        decimals = [float(m.group(1)) for m in _DECIMAL.finditer(text)]
        lone = [p for p in shares if not any(abs(d - p / 100) < 0.006 for d in decimals)]
        if lone and len(shares) <= 3:                                # a table of many percentages is not one answer
            p = lone[0]
            out.append(Finding('output', f'Your answer gives the share only as a percentage ({p:g}%)', '',
                               f'State it as a decimal as well ({p / 100:.2f}), in the same sentence as the answer.', key='answer:share', kind='form'))
    return out
