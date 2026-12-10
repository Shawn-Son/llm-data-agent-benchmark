#!/usr/bin/env python
"""Export every figure of report.tex as an image: figures/figNN-<label>.png and .pdf.

Each figure is set alone on a page with the preamble of the report, and the page is cut to the ink with
Ghostscript. So the images are always the figures of the PDF. Needs pdflatex and gs.

    python docs/report/make_figures.py
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'figures'
DPI = 200
MARGIN = 5          # points of white around the ink


def figures(tex):
    """[(label, picture source, caption source)] in the order of the document."""
    found = []
    for m in re.finditer(r'\\begin\{figure\}\[[^\]]*\](.*?)\\end\{figure\}', tex, re.S):
        block = m.group(1)
        cap = block.index(r'\caption{')
        picture = block[:cap].replace(r'\centering', '', 1).strip()
        label = re.search(r'\\label\{fig:([\w-]+)\}', block).group(1)
        caption = block[cap + len(r'\caption{'):block.rindex('}', 0, block.index(r'\label{'))]
        found.append((label, picture, caption.strip()))
    return found


def name(number, label):
    return f'fig{number:02d}-{label}'


def run(cmd, **kw):
    done = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', **kw)
    if done.returncode:
        sys.exit(f'{cmd[0]} failed:\n{done.stdout[-3000:]}')
    return done.stdout


def main():
    tex = (HERE / 'report.tex').read_text()
    preamble, body = tex.split(r'\begin{document}', 1)
    figs = figures(body)
    pages = '\n\\newpage\n'.join(
        '\\noindent\\begin{minipage}{\\linewidth}\\centering\n' + picture + '\n\\end{minipage}'
        for _, picture, _ in figs)
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / 'figs.tex').write_text(preamble + '\\begin{document}\n\\pagestyle{empty}\n' + pages
                                      + '\n\\end{document}\n')
        run(['pdflatex', '-interaction=nonstopmode', '-halt-on-error', 'figs.tex'], cwd=tmp)
        pdf = str(tmp / 'figs.pdf')
        boxes = re.findall(r'%%HiResBoundingBox: ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+)',
                           run(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-sDEVICE=bbox', pdf]))
        if len(boxes) != len(figs):
            sys.exit(f'{len(figs)} figures but {len(boxes)} pages')
        keep = set()
        for number, ((label, _, _), box) in enumerate(zip(figs, boxes), 1):
            x0, y0, x1, y1 = map(float, box)
            width, height = x1 - x0 + 2 * MARGIN, y1 - y0 + 2 * MARGIN
            stem = name(number, label)
            cut = str(OUT / (stem + '.pdf'))
            # the page offset works for the PDF device only, so the PNG is drawn from the cut PDF
            run(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-sDEVICE=pdfwrite', f'-dFirstPage={number}',
                 f'-dLastPage={number}', f'-dDEVICEWIDTHPOINTS={width:.2f}', f'-dDEVICEHEIGHTPOINTS={height:.2f}',
                 '-dFIXEDMEDIA', f'-sOutputFile={cut}',
                 '-c', f'<</PageOffset [{MARGIN - x0:.2f} {MARGIN - y0:.2f}]>> setpagedevice', '-f', pdf])
            run(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-sDEVICE=png16m', f'-r{DPI}', '-dTextAlphaBits=4',
                 '-dGraphicsAlphaBits=4', f'-sOutputFile={OUT / (stem + ".png")}', cut])
            keep.update({stem + '.png', stem + '.pdf'})
    for old in OUT.glob('fig[0-9][0-9]-*'):       # a figure that was renamed or removed
        if old.name not in keep:
            old.unlink()
    print(f'{len(figs)} figures written to {OUT}')


if __name__ == '__main__':
    main()
