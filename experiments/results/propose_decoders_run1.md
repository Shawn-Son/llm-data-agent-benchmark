# Decoders written by an LLM from labelled pairs (counterexample-guided)

`experiments/exp_propose_decoders.py`; LLM spend $0.16.

| Problem | train / test pairs | program search (test right / wrong) | claude-opus-5-5 (test right / wrong / none; rounds) | claude-haiku-5-5 (test right / wrong / none; rounds) |
|---|---|---|---|---|
| synthetic | 150 / 90 | 90 / 0 | 90 / 0 / 0; 1 | 18 / 0 / 72; 4 |
| cve | 1061 / 456 | 390 / 28 | none | 2 / 2 / 452; 4 |
