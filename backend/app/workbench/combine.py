"""Combine several sources into one output, reconciling at every step.

Rules this module enforces (from the Sidwell system prompt §5):
- Joins are explicit: the spec names the key on each side.
- Unmatched rows are reported on both sides, never dropped silently. A "left"
  join keeps every primary row; rows only on the other side are listed in the
  report. An inner join isn't offered.
- If a join changes the primary source's totals (because the key repeats on
  the other side), the reconciliation fails and says why.
- Every transformation is written to the mapping log.
"""
from typing import Any, Dict, List, Literal, Optional

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from app.workbench.profile import TOLERANCE, measure_columns

PREVIEW_ROWS = 200
UNMATCHED_SAMPLE = 25


class SourceRef(BaseModel):
    alias: str = Field(..., min_length=1, max_length=64)
    dataset_id: Optional[int] = None  # filled in at run time for recipes
    label: Optional[str] = None


class JoinSpec(BaseModel):
    right: str  # alias of the source joined onto the running result
    left_on: List[str] = Field(..., min_length=1)
    right_on: List[str] = Field(..., min_length=1)
    how: Literal["left", "outer"] = "left"

    @field_validator("right_on")
    @classmethod
    def _same_len(cls, v, info):
        left = info.data.get("left_on")
        if left is not None and len(left) != len(v):
            raise ValueError("left_on and right_on must have the same number of columns")
        return v


class FilterSpec(BaseModel):
    column: str
    op: Literal["eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "contains", "is_null", "not_null"]
    value: Any = None


class Aggregate(BaseModel):
    column: str
    agg: Literal["sum", "count", "mean", "min", "max"] = "sum"
    as_name: Optional[str] = None


class CombineSpec(BaseModel):
    sources: List[SourceRef] = Field(..., min_length=1, max_length=10)
    joins: List[JoinSpec] = []
    filters: List[FilterSpec] = []
    rename: Dict[str, str] = {}
    group_by: List[str] = []
    aggregates: List[Aggregate] = []
    columns: Optional[List[str]] = None  # output order; None keeps everything

    def referenced_names(self) -> set:
        """Every column name the spec mentions, before renames."""
        names = set()
        for j in self.joins:
            names.update(j.left_on)
            names.update(j.right_on)
        names.update(f.column for f in self.filters)
        names.update(self.rename.keys())
        names.update(self.group_by)
        names.update(a.column for a in self.aggregates)
        names.update(self.columns or [])
        return names


class CombineError(ValueError):
    pass


def _norm_key(s: pd.Series) -> pd.Series:
    """Compare keys as trimmed text so 4000, 4000.0 and ' 4000' all match."""
    def one(v):
        if pd.isna(v):
            return None
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return str(v).strip()
    return s.map(one)


def _restore_ints(df: pd.DataFrame, int_cols: set) -> pd.DataFrame:
    """A join that leaves blanks turns integer columns into floats, so account
    6100 would export as 6100.0. Put whole-number columns back to integers
    (nullable, so blanks stay blank)."""
    for c in df.columns:
        base = c
        if c not in int_cols and "_" in str(c):
            base = str(c).rsplit("_", 1)[0]  # clash-renamed copy, e.g. account_coa
        if (c in int_cols or base in int_cols) and pd.api.types.is_float_dtype(df[c]):
            vals = df[c].dropna()
            if (vals == vals.round()).all():
                df[c] = df[c].astype("Int64")
    return df


def _records(df: pd.DataFrame) -> List[dict]:
    """JSON-safe rows: blanks become None, everything else text."""
    return [{str(k): (None if pd.isna(v) else str(v)) for k, v in row.items()}
            for row in df.to_dict(orient="records")]


def _money(x: float) -> float:
    return round(float(x), 2)


def _apply_filter(df: pd.DataFrame, f: FilterSpec) -> pd.Series:
    if f.column not in df.columns:
        raise CombineError(f"Filter column '{f.column}' isn't in the data.")
    s = df[f.column]
    v = f.value
    if f.op == "eq":
        return s.astype(str) == str(v) if s.dtype == object else s == v
    if f.op == "ne":
        return s.astype(str) != str(v) if s.dtype == object else s != v
    if f.op == "in":
        return s.astype(str).isin([str(x) for x in (v or [])])
    if f.op == "not_in":
        return ~s.astype(str).isin([str(x) for x in (v or [])])
    if f.op == "contains":
        return s.astype(str).str.contains(str(v), case=False, na=False, regex=False)
    if f.op == "is_null":
        return s.isna()
    if f.op == "not_null":
        return s.notna()
    num = pd.to_numeric(s, errors="coerce")
    return {"gt": num > v, "gte": num >= v, "lt": num < v, "lte": num <= v}[f.op]


def run(spec: CombineSpec, frames: Dict[str, pd.DataFrame], labels: Optional[Dict[str, str]] = None) -> dict:
    """Execute a spec against already-loaded frames keyed by alias.

    Returns {"frame", "log", "joins", "reconciliation", "status"}; `frame` is
    the full output DataFrame (callers decide how much of it to send).
    """
    labels = labels or {}
    aliases = [s.alias for s in spec.sources]
    if len(set(aliases)) != len(aliases):
        raise CombineError("Each source needs a different alias.")
    missing = [a for a in aliases if a not in frames]
    if missing:
        raise CombineError(f"No data loaded for: {', '.join(missing)}.")

    log: List[str] = []
    recon: List[dict] = []
    join_reports: List[dict] = []

    primary = aliases[0]
    out = frames[primary].copy()
    log.append(f"Loaded {labels.get(primary, primary)} as the primary source: {len(out):,} rows.")
    primary_numeric = measure_columns(out)
    int_cols = {c for f in frames.values() for c in f.columns if pd.api.types.is_integer_dtype(f[c])}
    source_totals = {c: _money(out[c].fillna(0).sum()) for c in primary_numeric}

    # ---- joins -------------------------------------------------------
    for j in spec.joins:
        if j.right not in frames:
            raise CombineError(f"Join refers to unknown source '{j.right}'.")
        right = frames[j.right].copy()
        rlabel = labels.get(j.right, j.right)
        for c in j.left_on:
            if c not in out.columns:
                raise CombineError(f"Join key '{c}' isn't in the data being joined onto.")
        for c in j.right_on:
            if c not in right.columns:
                raise CombineError(f"Join key '{c}' isn't in {rlabel}.")

        lk = [f"__lk{i}" for i in range(len(j.left_on))]
        rk = [f"__rk{i}" for i in range(len(j.right_on))]
        for tmp, c in zip(lk, j.left_on):
            out[tmp] = _norm_key(out[c])
        for tmp, c in zip(rk, j.right_on):
            right[tmp] = _norm_key(right[c])

        dup_right = right[right.duplicated(subset=rk, keep=False) & right[rk].notna().all(axis=1)]
        dup_keys = dup_right[rk].drop_duplicates().head(UNMATCHED_SAMPLE)

        left_keyset = set(out[lk].itertuples(index=False, name=None))
        right_unmatched_mask = ~pd.Series(
            [t in left_keyset for t in right[rk].itertuples(index=False, name=None)], index=right.index)
        right_unmatched_sample = frames[j.right].loc[right_unmatched_mask].head(UNMATCHED_SAMPLE)

        # The key is carried by the primary's key columns. Keep the other
        # side's raw key values so rows that exist only there (outer join)
        # still show their key instead of a blank.
        rv = [f"__rv{i}" for i in range(len(j.right_on))]
        for tmp, c in zip(rv, j.right_on):
            right[tmp] = right[c]
        right = right.drop(columns=list(j.right_on))

        # Columns from the other side that would collide get its alias as suffix.
        rename_right = {c: f"{c}_{j.right}" for c in right.columns
                        if c not in rk and c not in rv and c in out.columns}
        right = right.rename(columns=rename_right)

        merged = out.merge(right, left_on=lk, right_on=rk, how="outer", indicator=True, sort=False)
        left_only = merged[merged["_merge"] == "left_only"]
        right_only_mask = merged["_merge"] == "right_only"
        right_only = merged[right_only_mask]
        matched_rows = int((merged["_merge"] == "both").sum())
        for tmp, c in zip(rv, j.left_on):
            merged.loc[right_only_mask, c] = merged.loc[right_only_mask, tmp]
        merged = merged.drop(columns=rv)

        if j.how == "left":
            merged = merged[~right_only_mask]

        report = {
            "right": j.right,
            "right_label": rlabel,
            "left_on": j.left_on,
            "right_on": j.right_on,
            "how": j.how,
            "matched_rows": matched_rows,
            "unmatched_primary_rows": int(len(left_only)),
            "unmatched_primary_keys": _records(left_only[j.left_on].drop_duplicates().head(UNMATCHED_SAMPLE)),
            "unmatched_other_rows": int(len(right_only)),
            "unmatched_other_sample": _records(right_unmatched_sample),
            "duplicate_keys_on_other_side": int(len(dup_keys)),
            "duplicate_key_sample": _records(dup_keys.rename(columns=dict(zip(rk, j.right_on)))),
        }
        join_reports.append(report)

        out = _restore_ints(merged.drop(columns=lk + rk + ["_merge"], errors="ignore"), int_cols)
        keys = ", ".join(f"{a} = {rlabel}.{b}" for a, b in zip(j.left_on, j.right_on))
        msg = (f"Joined {rlabel} on {keys} ({j.how} join, keys compared as trimmed text): "
               f"{matched_rows:,} rows matched, {len(left_only):,} primary rows had no match "
               f"(kept, with blank {rlabel} columns), {len(right_only):,} {rlabel} rows had no match")
        msg += " (kept)." if j.how == "outer" else " (not in output; listed in the join report)."
        if rename_right:
            msg += " Renamed clashing columns: " + ", ".join(f"{a} → {b}" for a, b in rename_right.items()) + "."
        log.append(msg)

    after_join = {c: _money(out[c].fillna(0).sum()) for c in primary_numeric if c in out.columns}
    for c, before in source_totals.items():
        if c not in after_join:
            continue
        diff = _money(after_join[c] - before)
        ok = abs(diff) <= TOLERANCE
        recon.append({
            "stage": "after joins", "column": c, "expected": before, "actual": after_join[c],
            "difference": diff, "status": "ok" if ok else "fail",
            "explanation": "Primary total unchanged by the joins." if ok else
            "The joins changed this total. A join key repeats on the other side, so primary rows "
            "were duplicated. Fix the key or de-duplicate the other source before using this output.",
        })

    # ---- filters -----------------------------------------------------
    pre_filter = out
    for f in spec.filters:
        mask = _apply_filter(out, f)
        removed = out[~mask]
        out = out[mask]
        desc = f"{f.column} {f.op}" + ("" if f.value is None else f" {f.value!r}")
        log.append(f"Filtered {desc}: removed {len(removed):,} rows, {len(out):,} remain.")
    if spec.filters:
        for c in after_join:
            filtered_out = _money(pre_filter[c].fillna(0).sum() - out[c].fillna(0).sum())
            actual = _money(out[c].fillna(0).sum())
            expected = _money(after_join[c] - filtered_out)
            recon.append({
                "stage": "after filters", "column": c, "expected": expected, "actual": actual,
                "difference": _money(actual - expected), "status": "ok",
                "explanation": f"{filtered_out:,.2f} removed by filters; the rest carries through.",
                "filtered_out": filtered_out,
            })

    # ---- rename ------------------------------------------------------
    if spec.rename:
        unknown = [k for k in spec.rename if k not in out.columns]
        if unknown:
            raise CombineError(f"Can't rename missing columns: {', '.join(unknown)}.")
        out = out.rename(columns=spec.rename)
        log.append("Renamed " + ", ".join(f"{a} → {b}" for a, b in spec.rename.items()) + ".")

    # ---- group / aggregate --------------------------------------------
    if spec.group_by or spec.aggregates:
        for c in spec.group_by + [a.column for a in spec.aggregates]:
            if c not in out.columns:
                raise CombineError(f"Column '{c}' isn't in the data at the summarise step.")
        if not spec.aggregates:
            raise CombineError("Add at least one value to summarise when grouping.")
        pre_agg = out
        if spec.group_by:
            named = {(a.as_name or a.column): pd.NamedAgg(column=a.column, aggfunc=a.agg)
                     for a in spec.aggregates}
            # dropna=False keeps rows with a blank group key (e.g. unmatched
            # cost centres) as their own line instead of silently losing them.
            out = pre_agg.groupby(spec.group_by, dropna=False, sort=True).agg(**named).reset_index()
        else:
            out = pd.DataFrame({(a.as_name or a.column): [pre_agg[a.column].agg(a.agg)]
                                for a in spec.aggregates})
        blank_groups = 0
        if spec.group_by:
            blank_groups = int(out[spec.group_by].isna().any(axis=1).sum())
        log.append(
            "Summarised " + ", ".join(f"{a.agg}({a.column})" + (f" as {a.as_name}" if a.as_name else "")
                                      for a in spec.aggregates)
            + (f" by {', '.join(spec.group_by)}" if spec.group_by else "")
            + f": {len(out):,} output rows."
            + (f" {blank_groups} group(s) have a blank key and are kept as their own line." if blank_groups else "")
        )
        for a in spec.aggregates:
            if a.agg != "sum":
                continue
            name = a.as_name or a.column
            expected = _money(pd.to_numeric(pre_agg[a.column], errors="coerce").fillna(0).sum())
            actual = _money(out[name].fillna(0).sum())
            diff = _money(actual - expected)
            recon.append({
                "stage": "after summarising", "column": name, "expected": expected, "actual": actual,
                "difference": diff, "status": "ok" if abs(diff) <= TOLERANCE else "fail",
                "explanation": "Summary lines add back to the detail." if abs(diff) <= TOLERANCE
                else "Summary doesn't add back to the detail.",
            })

    # ---- column order -------------------------------------------------
    if spec.columns:
        unknown = [c for c in spec.columns if c not in out.columns]
        if unknown:
            raise CombineError(f"Output columns not found: {', '.join(unknown)}.")
        dropped = [c for c in out.columns if c not in spec.columns]
        out = out[spec.columns]
        log.append(f"Output columns in order: {', '.join(spec.columns)}."
                   + (f" Left out: {', '.join(map(str, dropped))}." if dropped else ""))

    status = "fail" if any(r["status"] == "fail" for r in recon) else (
        "warn" if any(r["unmatched_primary_rows"] or r["unmatched_other_rows"] for r in join_reports) else "ok")
    return {
        "frame": out.reset_index(drop=True),
        "log": log,
        "joins": join_reports,
        "reconciliation": recon,
        "status": status,
    }


def preview_payload(result: dict, rows: int = PREVIEW_ROWS) -> dict:
    df: pd.DataFrame = result["frame"]
    head = df.head(rows).astype(object).where(df.head(rows).notna(), None)
    return {
        "columns": [str(c) for c in df.columns],
        "rows": head.to_dict(orient="records"),
        "total_rows": int(len(df)),
        "log": result["log"],
        "joins": result["joins"],
        "reconciliation": result["reconciliation"],
        "status": result["status"],
    }


def suggest_joins(left: pd.DataFrame, right: pd.DataFrame, left_keys: List[str], right_keys: List[str]) -> List[dict]:
    """Rank key pairs by how many of the primary's key values appear on the other side."""
    out = []
    for lc in left_keys:
        lvals = set(_norm_key(left[lc]).dropna())
        if not lvals:
            continue
        for rc in right_keys:
            rvals = set(_norm_key(right[rc]).dropna())
            if not rvals:
                continue
            overlap = len(lvals & rvals)
            if overlap == 0:
                continue
            out.append({
                "left_on": lc,
                "right_on": rc,
                "primary_values_matched_pct": round(100 * overlap / len(lvals), 1),
                "other_values_matched_pct": round(100 * overlap / len(rvals), 1),
                "other_side_unique": bool(_norm_key(right[rc]).dropna().is_unique),
                "same_name": str(lc).lower() == str(rc).lower(),
            })
    out.sort(key=lambda r: (r["primary_values_matched_pct"], r["other_side_unique"], r["same_name"]), reverse=True)
    return out[:5]
