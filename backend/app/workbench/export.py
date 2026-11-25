"""Write a combined output to CSV or Excel.

The Excel file carries the audit trail with it: the output sheet, then the
mapping log, reconciliation and join report, so a reviewer can follow how the
sources became the output without opening Sidwell.
"""
import io

import pandas as pd

CSV = "text/csv"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def to_csv(result: dict) -> bytes:
    return result["frame"].to_csv(index=False).encode("utf-8-sig")  # BOM so Excel reads UTF-8


def to_xlsx(result: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        result["frame"].to_excel(xw, sheet_name="Output", index=False)
        pd.DataFrame({"Step": range(1, len(result["log"]) + 1), "What was done": result["log"]}) \
            .to_excel(xw, sheet_name="Mapping log", index=False)
        recon = pd.DataFrame(result["reconciliation"] or [{"stage": "", "column": "", "status": "no numeric columns"}])
        recon.to_excel(xw, sheet_name="Reconciliation", index=False)
        joins = pd.DataFrame([
            {k: v for k, v in j.items() if not isinstance(v, list)} |
            {"left_on": ", ".join(j["left_on"]), "right_on": ", ".join(j["right_on"])}
            for j in result["joins"]
        ] or [{"note": "No joins"}])
        joins.to_excel(xw, sheet_name="Join report", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
                ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 80)
    return buf.getvalue()
