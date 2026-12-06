#!/usr/bin/env python
"""Write REPORT.md, the text version of report.tex.

The text, the tables and the captions come from report.tex, so the two cannot drift apart. A figure becomes its
image (figures/figNN-<label>.png, written by make_figures.py) with its caption. Under it comes the block of
figure_text.md for that figure: the numbers behind the chart, or the diagram in words. The script stops when a
number in such a block is not in the source of its figure, or when a LaTeX command is left in the output.

    python docs/report/make_figures.py
    python docs/report/make_md.py
"""
import re
import sys
from pathlib import Path

from make_figures import figures, name

HERE = Path(__file__).resolve().parent
NUMBER = r'\d+(?:\.\d+)?'


def group(s, i):
    """The text of the brace group that opens at s[i], and the index after its closing brace."""
    if s[i] != '{':
        raise ValueError(f'no group at: {s[i:i + 40]!r}')
    depth, j = 0, i
    while True:
        c = s[j]
        if c == '\\':
            j += 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1


def slug(heading):
    """The anchor GitHub gives to a heading."""
    return re.sub(r'\s', '-', re.sub(r'[^\w\s-]', '', heading.lower()))


class Converter:
    def __init__(self, tex, notes):
        preamble, body = tex.split(r'\begin{document}', 1)
        self.macros = dict(re.findall(r'\\newcommand\{\\(rep[A-Za-z]+)\}\{([^{}]*)\}', preamble))
        body = self.expand(body.split(r'\end{document}')[0])
        self.head, body = body.split(r'\section*{The short version}', 1)
        self.body = r'\section*{The short version}' + body
        self.figs = figures(self.body)
        self.fig_no = {label: n for n, (label, _, _) in enumerate(self.figs, 1)}
        self.notes = self.read_notes(self.expand(notes))
        self.blocks, self.refs, self.sections, self.problems = [], [], {}, []

    def expand(self, text):
        return re.sub(r'\\(rep[A-Za-z]+)(?:\{\})?', lambda m: self.macros[m.group(1)], text)

    # ------------------------------------------------------------------ inline text
    def inline(self, t):
        keep = []

        def hold(text):
            keep.append(text)
            return f'\x01{len(keep) - 1}\x01'

        def code(text):
            for a, b in [(r'\_', '_'), (r'\%', '%'), (r'\$', '$'), (r'\#', '#'), (r'\textvisiblespace', '␣')]:
                text = text.replace(a, b)
            return hold(f'`{text.strip()}`')

        for opener in (r'\code{', r'{\scriptsize\ttfamily '):
            while opener in t:
                i = t.index(opener)
                start = i + len(opener) - 1 if opener.endswith('{') else i
                inner, end = group(t, start)
                if not opener.endswith('{'):
                    inner = inner[len(opener) - 1:]
                t = t[:i] + code(inner) + t[end:]
        t = re.sub(r'(Figures?|Sections?)~\\ref\{([\w:-]+)\}', lambda m: hold(self.ref(m.group(2), m.group(1))), t)
        t = re.sub(r'\\ref\{([\w:-]+)\}', lambda m: hold(self.ref(m.group(1))), t)
        t = t.replace(r'\$', hold(r'\$')).replace('*', hold(r'\*')).replace('|', hold(r'\|'))
        t = re.sub(r'\$([^$]*)\$', self.math, t)
        wrap = {r'\textbf{': '**', r'\emph{': '*', r'\textcolor{sub}{': '*', r'\mbox{': ''}
        while True:
            hits = [(t.index(k), k) for k in wrap if k in t]
            if not hits:
                break
            i, k = max(hits)                        # the last one first, so inner groups are done before outer ones
            inner, end = group(t, i + len(k) - 1)
            t = t[:i] + wrap[k] + inner.strip() + wrap[k] + t[end:]
        t = re.sub(r'\\\\(\[[^\]]*\])?', ' ', t)
        for a, b in [('``', '“'), ("''", '”'), ('---', '—'), ('--', '–'), (r'\textminus', '−'),
                     (r'\textperiodcentered{}', '·'), (r'\textperiodcentered', '·'), (r'\textvisiblespace', '␣'),
                     (r'\mkGood', '▲'), (r'\mkPos', '△'), (r'\mkFlat', '–'), (r'\mkBad', '▽'),
                     (r'\quad', ' · '), (r'\,', ''), (r'\ ', ' '), ('~', ' '), (r'\%', '%'), (r'\&', '&'),
                     (r'\#', '#'), (r'\_', '_'), ('{}', '')]:
            t = t.replace(a, b)
        t = re.sub(r'\x01(\d+)\x01', lambda m: keep[int(m.group(1))], t)
        return re.sub(r'\s+', ' ', t).strip()

    @staticmethod
    def math(m):
        t = m.group(1).strip()
        bold = re.fullmatch(r'\\mathbf\{(.*)\}', t)
        if bold:
            t = bold.group(1)
        for a, b in [(r'\leftrightarrow', '↔'), (r'\rightarrow', '→'), (r'\times', '×'), (r'\pm', '±'), ('-', '−')]:
            t = t.replace(a, b)
        t = re.sub(r'^p(?=$|[=<>])', '*p*', t)
        t = re.sub(r'\s*([=<>])\s*', r' \1 ', t)
        return f'**{t}**' if bold else t

    def ref(self, label, word=''):
        kind, key = label.split(':')
        if kind == 'fig':
            number, target = self.fig_no[key], f'fig-{key}'
        else:
            number, target = self.sections[label]
        text = f'{word} {number}' if word else str(number)
        return f'[{text}](#{target})'

    # ------------------------------------------------------------------ blocks
    def block(self, md):
        self.blocks.append(md)
        return f'\n\n\x00{len(self.blocks) - 1}\x00\n\n'

    def figure(self, m):
        label = re.search(r'\\label\{fig:([\w-]+)\}', m.group(0)).group(1)
        number = self.fig_no[label]
        _, picture, caption = self.figs[number - 1]
        md = [f'<a id="fig-{label}"></a>', '', f'![Figure {number}](figures/{name(number, label)}.png)', '',
              f'**Figure {number}.** {self.inline(caption)}']
        note = self.notes.get(label)
        if note is None:
            self.problems.append(f'figure_text.md has no block for "{label}"')
        else:
            known = set(re.findall(NUMBER, picture + caption))
            text = re.sub(r'^ok:(.*)$', lambda k: known.update(k.group(1).split()) or '', note, flags=re.M).strip()
            missing = sorted(set(re.findall(NUMBER, text)) - known, key=float)
            if missing:
                self.problems.append(f'figure_text.md, "{label}": not in the figure source: {" ".join(missing)}')
            md += ['', '<details>', f'<summary>Figure {number} as text</summary>', '', self.minus(text), '',
                   '</details>']
        return self.block('\n'.join(md))

    @staticmethod
    def minus(text):
        """A real minus sign in front of numbers, outside code blocks."""
        parts = re.split(r'(```.*?```)', text, flags=re.S)
        return ''.join(p if p.startswith('```') else re.sub(r'(?<![\w.,-])-(?=\d)', '−', p) for p in parts)

    @staticmethod
    def read_notes(text):
        text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
        parts = re.split(r'^## ([\w-]+)[ \t]*$', text, flags=re.M)
        return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts), 2)}

    def table(self, m):
        s, i = m.string, m.end()
        if m.group(1) == 'tabularx':
            _, i = group(s, i)
        spec, i = group(s, i)
        end = s.index(f'\\end{{{m.group(1)}}}', i)
        self.cut = end + len(f'\\end{{{m.group(1)}}}')
        aligns = self.columns(spec)
        body = re.sub(r'\\(toprule|bottomrule|addlinespace|endhead|endfoot)(\[[^\]]*\])?', '', s[i:end])
        body = re.sub(r'\\grp\{([^{}]*)\}', r'@@GRP@@\1 \\\\', body.replace(r'\midrule', r'@@MID@@ \\'))
        rows = [r.strip() for r in re.split(r'\\\\(?:\*?\[[^\]]*\])?', body) if r.strip()]
        header = None
        if len(rows) > 1 and rows[1] == '@@MID@@':
            header = [re.sub(r'^\*\*(.*)\*\*$', r'\1', c) for c in self.cells(rows[0], len(aligns))]
            rows = rows[2:]
        title = []
        if header and rows and not any(header[1:]) and r'\multicolumn' in s[i:end].split(r'\midrule')[0]:
            title, header = [f'**{header[0]}**', ''], None
        header = header or [' '] * len(aligns)
        rule = '|' + '|'.join({'l': '---', 'r': '--:', 'c': ':-:'}[a] for a in aligns) + '|'
        out, open_table = title, False
        for row in rows:
            if row == '@@MID@@':
                continue
            if row.startswith('@@GRP@@'):
                out += ['', f'**{self.inline(row[7:])}**', '']
                open_table = False
                continue
            if not open_table:
                out += ['| ' + ' | '.join(header) + ' |', rule]
                open_table = True
            out.append('| ' + ' | '.join(self.cells(row, len(aligns))) + ' |')
        return '\n'.join(out).strip()

    def cells(self, row, width):
        out = []
        for c in re.split(r'(?<!\\)&', row):
            c = c.strip()
            if c.startswith(r'\multicolumn'):
                span, i = group(c, len(r'\multicolumn'))
                _, i = group(c, i)
                text, _ = group(c, i)
                out += [self.inline(text)] + [''] * (int(span) - 1)
            else:
                out.append(self.inline(re.sub(r'^\\quad\s*', '↳ ', c)))
        return (out + [''] * width)[:width]

    @staticmethod
    def columns(spec):
        out, i = [], 0
        while i < len(spec):
            ch = spec[i]
            if ch in '@><!pmb':
                _, i = group(spec, i + 1)
                if ch in 'pmb':
                    out.append('l')
                continue
            if ch in 'lXrc':
                out.append('l' if ch in 'lX' else ch)
            i += 1
        return out

    def quote(self, content):
        out, was_item = [], None
        for piece in re.split(r'\\\\(?:\[[^\]]*\])?', content):
            piece = ' '.join(piece.split())
            if not piece:
                continue
            numbered = re.match(r'(\d+)\.(?:\\ )+', piece)
            if piece.startswith('-- '):
                line, item = '- ' + self.inline(piece[3:]), True
            elif numbered:
                line, item = f'{numbered.group(1)}. ' + self.inline(piece[numbered.end():]), True
            else:
                line, item = self.inline(piece), False
            if was_item is not None and not (was_item and item):
                out.append('>')
            out.append('> ' + line)
            was_item = item
        return '\n'.join(out)

    def items(self, m):
        pieces = [' '.join(p.split()) for p in re.split(r'\\item\b', m.group(2))[1:]]
        mark = (lambda n: f'{n}. ') if m.group(1) == 'enumerate' else (lambda n: '- ')
        return self.block('\n'.join(mark(n) + self.inline(p) for n, p in enumerate(pieces, 1)))

    def heading(self, m):
        level, starred, title = m.group(1), m.group(2), self.inline(m.group(3))
        if level == 'section' and not starred:
            self.section_no += 1
            title = f'{self.section_no}. {title}'
            if m.group(4):
                self.sections[m.group(4)] = (self.section_no, slug(title))
        return self.block(('## ' if level == 'section' else '### ') + title)

    # ------------------------------------------------------------------ the document
    def strip_size_groups(self, s):
        opener = re.compile(r'\{\\(?:small|footnotesize)(?:\\sffamily)?(?:\\color\{sub\})?[ \t]*\n')
        while True:
            m = opener.search(s)
            if not m:
                return s
            _, end = group(s, m.start())
            s = s[:m.start()] + s[m.end():end - 1] + s[end:]

    def title(self):
        heading = re.search(r'\\selectfont\\bfseries (.*?)\}\\\\\[', self.head, re.S).group(1)
        byline, _ = group(self.head, self.head.index(r'{\small\color{sub}'))
        kicker = re.search(r'\\bfseries ([A-Z ]+)\}', self.head).group(1).capitalize()
        return [f'# {self.inline(heading)}', '',
                f'**{kicker}** · {self.inline(byline.replace(chr(92) + "small" + chr(92) + "color{sub}", ""))}', '',
                '> This is the text version of [report.pdf](report.pdf). The content is the same. It is written by '
                '`make_md.py` from `report.tex`, so please change the `.tex` file and run the script again. The '
                'figures are in [figures/](figures/) as PNG and as PDF. Under each figure, “Figure N as text” '
                'opens the numbers behind it.']

    def convert(self):
        s = re.sub(r'(?<!\\)%.*', '', self.body)
        self.section_no = 0
        for n, m in enumerate(re.finditer(r'\\section\{(.*)\}\s*\\label\{(sec:[\w-]+)\}', s), 1):
            self.sections[m.group(2)] = (n, slug(f'{n}. {self.inline(m.group(1))}'))
        s = re.sub(r'\\begin\{figure\}.*?\\end\{figure\}', self.figure, s, flags=re.S)
        s = self.strip_size_groups(s)
        while True:
            m = re.search(r'\\begin\{(tabularx|longtable|tabular)\}', s)
            if not m:
                break
            md = self.table(m)
            s = s[:m.start()] + self.block(md) + s[self.cut:]
        while r'\quotebox{' in s:
            i = s.index(r'\quotebox{')
            content, end = group(s, i + len(r'\quotebox'))
            s = s[:i] + self.block(self.quote(content)) + s[end:]
        s = re.sub(r'\\begin\{(itemize|enumerate)\}(.*?)\\end\{\1\}', self.items, s, flags=re.S)
        s = re.sub(r'\\(section|subsection)(\*?)\{(.*)\}(?:\s*\\label\{(sec:[\w-]+)\})?', self.heading, s)
        s = re.sub(r'\\(smallskip|medskip|bigskip|par|newpage)\b|\\(vspace|enlargethispage)\{[^{}]*\}'
                   r'|\\renewcommand\{\\arraystretch\}\{[^{}]*\}|\\setlength\{\\tabcolsep\}\{[^{}]*\}', '', s)
        out = self.title()
        for para in re.split(r'\n\s*\n', s):
            para = para.strip()
            if not para:
                continue
            whole = re.fullmatch(r'\x00(\d+)\x00', para)
            out += ['', self.blocks[int(whole.group(1))] if whole else self.inline(para)]
        md = '\n'.join(out) + '\n'
        plain = re.sub(r'```.*?```|`[^`\n]*`', '', md, flags=re.S)
        left = sorted(set(re.findall(r'\\[A-Za-z]+|\\(?![$*|])|[{}\x00\x01]', plain)))
        if left:
            self.problems.append('left in the output: ' + ' '.join(left))
        return md


def main():
    converter = Converter((HERE / 'report.tex').read_text(), (HERE / 'figure_text.md').read_text())
    md = converter.convert()
    if converter.problems:
        sys.exit('REPORT.md not written:\n  ' + '\n  '.join(converter.problems))
    missing = [name(n, label) for n, (label, _, _) in enumerate(converter.figs, 1)
               if not (HERE / 'figures' / (name(n, label) + '.png')).exists()]
    if missing:
        sys.exit('run make_figures.py first; no image for: ' + ' '.join(missing))
    (HERE / 'REPORT.md').write_text(md)
    print(f'REPORT.md: {len(md.splitlines())} lines, {len(converter.figs)} figures')


if __name__ == '__main__':
    main()
