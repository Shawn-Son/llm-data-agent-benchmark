"""MongoDB field names for intent cards, read from a dataset's bson dump (no server needed)."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Set

from ..dabdata import DABDataset


def _paths(value: Any, prefix: str, out: Set[str], depth: int = 0) -> None:
    if depth > 8: return
    if isinstance(value, dict):
        for k, v in value.items():
            p = f'{prefix}.{k}' if prefix else str(k)
            out.add(p)
            _paths(v, p, out, depth + 1)
    elif isinstance(value, list):
        for v in value[:20]:
            if isinstance(v, (dict, list)): _paths(v, prefix, out, depth + 1)


def mongo_fields(root: Path, dataset: str, sample: int = 200) -> Dict[str, List[str]]:
    """{collection: sorted dotted field paths} from the first `sample` documents of every collection in the
    dataset's mongo dump folders (`db_config.yaml` `dump_folder`). Lists of documents contribute their fields
    under the list's path."""
    import bson
    ds = DABDataset(root, dataset)
    out: Dict[str, Set[str]] = {}
    for alias, c in ds.clients.items():
        if c.get('db_type') != 'mongo': continue
        folder = ds.path(alias)
        for f in sorted(folder.rglob('*.bson')):
            fields = out.setdefault(f.stem, set())
            with open(f, 'rb') as fh:
                for i, doc in enumerate(bson.decode_file_iter(fh)):
                    if i >= sample: break
                    _paths(doc, '', fields)
    return {k: sorted(v) for k, v in out.items()}
