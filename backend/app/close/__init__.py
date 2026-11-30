"""Month-end close proof of concept (see v1/PROBLEM.md).

collect -> match -> prove -> explain -> approve, for one month of one ledger
source:

- inputs.py   demo bank statement and budget for sources that don't have them
- checks.py   mapping, tie-outs, bank reconciliation, variances (fixed code)
- explain.py  variance explanations: facts in code, wording by the AI, checked
- engine.py   runs a close for a period and persists the results
- evidence.py the evidence pack (xlsx)
"""
