# Decoders written by an LLM from labelled pairs (counterexample-guided)

`experiments/exp_propose_decoders.py`; LLM spend $0.01; requests a safety classifier declined and a fallback model served: 0.

| Problem | train / test pairs | program search (test right / wrong) | claude-opus-5-5 (test right / wrong / none; rounds) | claude-haiku-5-5 (test right / wrong / none; rounds) |
|---|---|---|---|---|
| cve | 1061 / 456 | 390 / 28 | none | 0 / 0 / 456; 4 |
