"""The bundled, immutable catalog, shared by native and browser Python."""

import json
from pathlib import Path
from typing import cast

from chugg.feed import opening_item
from chugg.models import Catalog, FeedItem

catalog = cast(Catalog, json.loads((Path(__file__).parent / "data/catalog.json").read_text()))
openings = catalog["openings"]
metadata = catalog["metadata"]
# Opening families as (familyId, family) pairs, alphabetical by display name.
families = sorted(
    {row["familyId"]: row["family"] for row in openings}.items(), key=lambda pair: pair[1]
)
# Everything the feed can serve, in catalog order; IDs are the catalog's stable line IDs.
items: list[FeedItem] = [opening_item(row) for row in openings]
items_by_id: dict[str, FeedItem] = {item["id"]: item for item in items}
