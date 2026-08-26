from app.engine.calculations import FinancialAnalysisPlan
from typing import Tuple, Dict, Any

class SQLPushdownCompiler:
    """
    Compiles FinancialAnalysisPlan DSL into native SQL queries for in-warehouse pushdown.
    Ensures zero raw data egress: only aggregated group sums leave the customer's warehouse.
    """
    
    @staticmethod
    def compile_query(plan: FinancialAnalysisPlan, dialect: str = "snowflake") -> str:
        table_name = "TRANSACTIONS" if plan.metric in ["expenses", "revenue", "spend"] else "BUDGETS"
        
        # Base SELECT columns
        group_cols = plan.group_by if plan.group_by else ["department"]
        group_str = ", ".join(group_cols)
        
        # WHERE clauses
        where_clauses = []
        
        if plan.metric == "expenses":
            where_clauses.append("LOWER(account) = 'expenses'")
        elif plan.metric == "revenue":
            where_clauses.append("LOWER(account) = 'revenue'")
            
        if plan.period:
            if plan.period.start:
                where_clauses.append(f"date >= '{plan.period.start}'")
            if plan.period.end:
                where_clauses.append(f"date <= '{plan.period.end}'")
                
        if plan.filters:
            for f in plan.filters:
                if f.value is not None and f.value != "":
                    if f.operator == "equals":
                        where_clauses.append(f"{f.field} = '{f.value}'")
                    elif f.operator == "not_equals":
                        where_clauses.append(f"{f.field} != '{f.value}'")
                    elif f.operator == "contains":
                        where_clauses.append(f"{f.field} LIKE '%{f.value}%'")
                    elif f.operator == "greater_than":
                        where_clauses.append(f"{f.field} > {f.value}")
                    elif f.operator == "less_than":
                        where_clauses.append(f"{f.field} < {f.value}")
                        
        where_str = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        
        # Aggregation SQL
        sql = f"""SELECT 
    {group_str},
    SUM(amount) AS total_amount,
    COUNT(*) AS transaction_count
FROM {table_name}
{where_str}
GROUP BY {group_str}
ORDER BY total_amount DESC"""

        if plan.limit:
            sql += f"\nLIMIT {plan.limit}"
            
        return sql.strip()
