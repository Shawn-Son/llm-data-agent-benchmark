"""DER, derived tables (final30 spec Sec. 2.3): per-dataset preprocessing that finds messy text columns, has the LLM
write a reader program per column, checks the reader on the data and serves the accepted outputs to the agent as a
read-only sqlite database with a README. Build: `python -m dabcheck.derived --out DIR ...`; staging: stage_derived."""
from .profile import Candidate, candidates
from .sandbox import run_reader
from .search import Reader, search_reader
from .build import build_dataset, stage_derived

__all__ = ['Candidate', 'candidates', 'Reader', 'search_reader', 'run_reader', 'build_dataset', 'stage_derived']
