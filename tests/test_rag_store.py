from __future__ import annotations

import os
import tempfile
from pathlib import Path

from analytics import rag_store, srm_store


def test_rag_cosine_ranking():
    with tempfile.TemporaryDirectory() as d:
        dbfile = Path(d) / "test.sqlite"
        os.environ["SRM_SQLITE_PATH"] = str(dbfile)
        root = Path(d)
        srm_store.init_db(root)
        rag_store.rag_replace_chunks(
            root,
            "unit",
            [
                ("a", "alpha", [1.0, 0.0, 0.0]),
                ("b", "beta", [0.0, 1.0, 0.0]),
            ],
        )
        hits = rag_store.rag_search(root, [1.0, 0.0, 0.0], top_k=2)
        assert len(hits) == 2
        assert hits[0]["chunk_key"] == "a"
        assert hits[0]["score"] > hits[1]["score"]
    del os.environ["SRM_SQLITE_PATH"]
