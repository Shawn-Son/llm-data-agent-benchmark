# Team report

Three forms of the same report:

| File | What it is |
|---|---|
| `report.pdf` | The report, 24 pages, 28 figures. Built from `report.tex`. |
| `REPORT.md` | The same content as text, for reading on GitHub. Each figure is shown as an image, and under it the numbers of the figure as a table. |
| `figures/figNN-<label>.png` and `.pdf` | Each figure alone. The PNG is for slides and Markdown. The PDF is a vector image for the final LaTeX report (`\includegraphics{fig10-gains.pdf}`). |

`report.tex` is the only source. The figures are drawn in it with TikZ. Do not edit `REPORT.md` or the files in
`figures/` by hand: they are written by the two scripts below.

## Build

    cd docs/report
    pdflatex report.tex && pdflatex report.tex     # report.pdf
    python make_figures.py                         # figures/*.png and *.pdf
    python make_md.py                              # REPORT.md

- `make_figures.py` sets each figure alone on a page with the preamble of the report, and cuts the page to the
  figure with Ghostscript. It needs `pdflatex` and `gs`.
- `make_md.py` turns the text, the tables and the captions of `report.tex` into Markdown. The text under each
  figure comes from `figure_text.md` (one block for each figure label). The script stops if a number in such a
  block is not in the source of its figure, so the two cannot drift apart. After a change to a figure, change
  its block in `figure_text.md` too.
- LaTeX needs the `fontawesome5` package. On Great Lakes (TeX Live 2018) it is not installed: it was unpacked
  from CTAN into `~/texmf`, with the `\AddToHook` line of `fontawesome5.sty` commented out (TeX Live 2018 has no
  hook system).

## Where the numbers come from

All commands run from the repository root. The outputs are in `experiments/results/`.

| In the report | Command | Output |
|---|---|---|
| DAB policies (Figures 2, 9, 10, 13, 14; the cost table) | `python experiments/exp_final.py --trials 1 2 3 --agreement results/answer_agreement_runs-derived_probe-silent.json --adj default=runs-adj1/adjudicate high=runs-adjhi/adjudicate` | `final_dab_t123.md` |
| By dataset and by kind of split (Figures 11, 12; the table of KramaBench domains) | `python experiments/exp_breakdown.py --name dab --agreement results/answer_agreement_runs-derived_probe-silent.json`; the same with `--name krama --agreement results/answer_agreement_krama.json` | `breakdown_dab.md`, `breakdown_krama.md` |
| Five baseline runs (Figure 3) | pass rate of each trial of `runs-derived/probe-silent`, trials 1 to 5 | recorded in `docs/EXPERIMENT_PLAN.md` |
| Card warnings (Figure 4, first two pairs) | `python experiments/exp_stepcheck_replay.py --pilot <runs dir>` (offline, 162 recorded runs; add `--llm-check` for the LLM judge) | `stepcheck_replay_pilot.md`; see also `docs/PROGRESS_NOTES.md` |
| Failure groups (Figure 5) | `python experiments/failure_taxonomy.py` | `failure_taxonomy.md` |
| Agreement as an alarm (Figure 6; Figure 4, last pair) | the rows "attempts agree" and "attempts disagree" of the `exp_final.py` tables; for Sonnet, the same with `results/answer_agreement_runs-sonnet_probe-silent.json` | `final_dab_t123.md`, `final_krama_t123.md`, `stability_adj1.md` |
| Alarm as a ranking, AUROC (Figure 7) | `python experiments/exp_alarm.py --name dab` (and `--name krama`) | `alarm_dab.md`, `alarm_krama.md` |
| Worked example (Figure 8) | read from the sessions of DEPS_DEV_V1 query 2 | `<DAB_LIVE>/runs-derived/probe-silent/DEPS_DEV_V1/query2/trial{1,2,3}` (attempts), `<DAB_LIVE>/runs-adjhi/adjudicate/DEPS_DEV_V1/query2/trial1` (adjudicator: `answer.txt`, `stepcheck/steps.jsonl`) |
| Fresh attempts (Figure 15) | `python experiments/exp_replication.py` | `replication.md` |
| Diverse attempts (Section 7, last paragraph) | `python experiments/exp_final.py --attempts runs-diverse/attempts --agreement results/answer_agreement_runs-diverse_attempts.json --adj diverse=runs-adjdiv/adjudicate --name diverse` | `final_diverse_t123.md` |
| KramaBench (Figure 16) | `DAB_ROOT=<kramabench root> DAB_LIVE=<krama live root> python experiments/exp_final.py --agreement results/answer_agreement_krama.json --adj high=runs-adjhi/adjudicate --name krama` | `final_krama_t123.md` |
| Both benchmarks (Figures 2, 16, 26) | `python experiments/exp_pool.py dab=results/final_dab_t123.json krama=results/final_krama_t123.json --policies 'vote over 3' 'adjudication (high)'` | printed |
| Differential report (Figures 17 to 21), row-level vote (Figure 22), second alarm (Figure 23), all parts together (Figure 26) | `python experiments/diff_evidence.py --name dab` (reports and row-level vote from the `evidence` sessions), then `python experiments/exp_resolve.py --name dab --doubt <list of doubted questions>`; the same with the KramaBench roots and `--name krama --agreement results/answer_agreement_krama.json` | `resolve_dab.md`, `resolve_krama.md`, `diff_evidence_*.json` |
| Metamorphic test (Figures 24, 25; the table of rewritten columns) | `python experiments/exp_metamorph.py build`, then `replay`, then `score` | `metamorph_dab.md` |
| Notes from the splits (Section 9, Part 5) | `python experiments/make_witness_notes.py --name dab`, then `live_probe.py --conditions notes` with `DAB_NOTES=notes-witness` | `witness_notes_dab.json`, `witness_notes_krama.json` |
| Other conditions (Figures 27, 28) | `python experiments/exp_conditions.py runs-check1/checklist runs-style1/sqlfirst ...` | printed |
| Appendix table | the commands above, plus `docs/PROGRESS_NOTES.md` for the early experiments | |
