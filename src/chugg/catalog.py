"""The bundled, immutable catalog, shared by native and browser Python."""

import json
from pathlib import Path
from typing import cast

from chugg.models import Catalog

catalog = cast(Catalog, json.loads((Path(__file__).parent / "data/catalog.json").read_text()))
openings = catalog["openings"]
metadata = catalog["metadata"]
# Opening families as (familyId, family) pairs, alphabetical by display name.
families = sorted(
    {row["familyId"]: row["family"] for row in openings}.items(), key=lambda pair: pair[1]
)
