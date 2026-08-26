from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.ingestion.parser import parse_csv_file
import io

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])

@router.post("/upload")
async def upload_financial_data(
    file: UploadFile = File(...), 
    db: Session = Depends(get_db)
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported")
    
    content = await file.read()
    try:
        text = content.decode("utf-8")
        records_inserted = parse_csv_file(text, db)
        return {"message": "Data ingested successfully", "records_inserted": records_inserted}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
