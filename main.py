import os
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime

import redis
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, Integer, String, DateTime, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("/app/logs/app.log") if os.path.exists("/app/logs") else logging.StreamHandler(),
    ],
)
logger = logging.getLogger("api")

# ── Config from env ───────────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://user:password@db:5432/appdb")
REDIS_URL    = os.getenv("REDIS_URL", "redis://redis:6379/0")
APP_ENV      = os.getenv("APP_ENV", "production")

# ── Database ──────────────────────────────────────────────────────────────────
Base = declarative_base()

class Item(Base):
    __tablename__ = "items"
    id         = Column(Integer, primary_key=True, index=True)
    name       = Column(String, index=True)
    value      = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args={})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# ── Redis ─────────────────────────────────────────────────────────────────────
redis_client = redis.from_url(REDIS_URL, decode_responses=True)

# ── Lifespan ──────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up — creating DB tables...")
    Base.metadata.create_all(bind=engine)
    logger.info("DB tables ready.")
    yield
    logger.info("Shutting down.")

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Production API",
    description="FastAPI + PostgreSQL + Redis on Docker",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Dependency ────────────────────────────────────────────────────────────────
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ── Schemas ───────────────────────────────────────────────────────────────────
class ItemCreate(BaseModel):
    name:  str
    value: str

class ItemOut(BaseModel):
    id:         int
    name:       str
    value:      str
    created_at: datetime

    class Config:
        from_attributes = True

# ── Routes ────────────────────────────────────────────────────────────────────
@app.get("/health", tags=["ops"])
def health_check():
    """Health check — verifies DB and Redis connectivity."""
    checks = {"status": "ok", "env": APP_ENV, "timestamp": datetime.utcnow().isoformat()}

    # DB check
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"error: {e}"
        checks["status"] = "degraded"

    # Redis check
    try:
        redis_client.ping()
        checks["redis"] = "ok"
    except Exception as e:
        checks["redis"] = f"error: {e}"
        checks["status"] = "degraded"

    status_code = 200 if checks["status"] == "ok" else 503
    return checks if status_code == 200 else HTTPException(status_code=503, detail=checks)


@app.get("/", tags=["ops"])
def root():
    return {"message": "Production API is running 🚀", "docs": "/docs"}


@app.post("/items", response_model=ItemOut, tags=["items"])
def create_item(item: ItemCreate, db: Session = Depends(get_db)):
    db_item = Item(name=item.name, value=item.value)
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    redis_client.setex(f"item:{db_item.id}", 300, db_item.value)   # cache 5 min
    logger.info("Created item id=%s name=%s", db_item.id, db_item.name)
    return db_item


@app.get("/items/{item_id}", response_model=ItemOut, tags=["items"])
def get_item(item_id: int, db: Session = Depends(get_db)):
    cached = redis_client.get(f"item:{item_id}")
    if cached:
        logger.info("Cache hit for item id=%s", item_id)

    item = db.query(Item).filter(Item.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


@app.get("/items", response_model=list[ItemOut], tags=["items"])
def list_items(skip: int = 0, limit: int = 20, db: Session = Depends(get_db)):
    return db.query(Item).offset(skip).limit(limit).all()


@app.delete("/items/{item_id}", tags=["items"])
def delete_item(item_id: int, db: Session = Depends(get_db)):
    item = db.query(Item).filter(Item.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    db.delete(item)
    db.commit()
    redis_client.delete(f"item:{item_id}")
    logger.info("Deleted item id=%s", item_id)
    return {"message": f"Item {item_id} deleted"}
