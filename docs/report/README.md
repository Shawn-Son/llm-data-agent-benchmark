# Team report

`report.pdf` is built from `report.tex` (figures are drawn in the file itself with TikZ; no image files).

    cd docs/report && pdflatex report.tex && pdflatex report.tex

Needs the `fontawesome5` LaTeX package. On Great Lakes (TeX Live 2018) it is not installed: it was unpacked from CTAN
into `~/texmf`, with the `\AddToHook` line of `fontawesome5.sty` commented out (TeX Live 2018 has no hook system).

The numbers come from:

| In the report | Command | Output |
|---|---|---|
| DAB policies (Figures 3-6) | `python experiments/exp_final.py --trials 1 2 3 --agreement results/answer_agreement_runs-derived_probe-silent.json --adj default=runs-adj1/adjudicate high=runs-adjhi/adjudicate` | `experiments/results/final_dab_t123.md` |
| Fresh attempts (Figure 7) | `python experiments/exp_replication.py` | `experiments/results/replication.md` |
| Diverse attempts | `python experiments/exp_final.py --attempts runs-diverse/attempts --agreement results/answer_agreement_runs-diverse_attempts.json --adj diverse=runs-adjdiv/adjudicate --name diverse` | `experiments/results/final_diverse_t123.md` |
| KramaBench (Figure 8) | `DAB_ROOT=<kramabench root> DAB_LIVE=<krama live root> python experiments/exp_final.py --agreement results/answer_agreement_krama.json --adj high=runs-adjhi/adjudicate --name krama` | `experiments/results/final_krama_t123.md` |
| Both benchmarks | `python experiments/exp_pool.py dab=results/final_dab_t123.json krama=results/final_krama_t123.json --policies 'vote over 3' 'adjudication (high)'` | printed |
| Other conditions (Figures 9, 10) | `python experiments/exp_conditions.py runs-check1/checklist runs-style1/sqlfirst ...` | printed |
