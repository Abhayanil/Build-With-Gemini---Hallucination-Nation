"""OKF: minimal Open Knowledge Format used by the product-knowledge POC."""
from .schema import (  # noqa: F401
    Entry, EntryType, Status, Fact, Relation, RelationKind, SourceRef, Provenance,
)
from .loader import load_entry, load_corpus, dump_entry, validate_corpus  # noqa: F401
from .serving import eligible  # noqa: F401
