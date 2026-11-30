"""Load a registered Dataset into a pandas DataFrame, org-scoped."""
from typing import Optional

import pandas as pd
from sqlalchemy.orm import Session

from app.engine.resolver import get_dataset_context

# Upper bound on rows pulled into memory for one workbench input. Large enough
# for a mid-market GL month; anything bigger should be filtered at the source.
MAX_ROWS = 250_000


class DatasetTooLarge(ValueError):
    pass


def load_frame(db: Session, org_id: int, dataset_id: int, limit: Optional[int] = None) -> pd.DataFrame:
    """Raises ValueError if the dataset isn't this org's."""
    ctx = get_dataset_context(db, org_id, dataset_id)
    cap = limit or MAX_ROWS
    pl_df = ctx.connector.read_table(ctx.dataset.physical_name, limit=cap + 1)
    # Via plain lists: polars' to_pandas() needs pyarrow, which isn't a dependency.
    df = pd.DataFrame(pl_df.to_dict(as_series=False)) if hasattr(pl_df, "to_dict") else pd.DataFrame(pl_df)
    if limit is None and len(df) > MAX_ROWS:
        raise DatasetTooLarge(
            f"'{ctx.dataset.display_name}' has more than {MAX_ROWS:,} rows. "
            "Filter it at the source (e.g. one period) before combining."
        )
    return df


def dataset_label(db: Session, org_id: int, dataset_id: int) -> str:
    return get_dataset_context(db, org_id, dataset_id).dataset.display_name
