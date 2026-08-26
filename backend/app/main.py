from fastapi import FastAPI
from app.db.session import engine
from app.db import models
from fastapi.middleware.cors import CORSMiddleware
from app.api import ingestion, analysis, chat, connectors

# Create database tables
models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Sidwell Financial Engine", version="1.0.0")

# CORS middleware for frontend and cloud deployments
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingestion.router)
app.include_router(analysis.router)
app.include_router(chat.router)
app.include_router(connectors.router)

@app.get("/")
def read_root():
    return {"message": "Welcome to Sidwell Financial Engine API"}

@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "sidwell-backend"}
