import os
import sqlite3
import asyncio
import secrets
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from playwright.async_api import async_playwright

STATE = Path(os.getenv("STATE_DIR", "./state"))
STATE.mkdir(parents=True, exist_ok=True)
TOKEN = os.getenv("AGENT_TOKEN", "")
TARGET = "https://transit.hastenload.com"
security = HTTPBearer()

def authorize(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not TOKEN or not secrets.compare_digest(credentials.credentials, TOKEN):
        raise HTTPException(401, "Unauthorized")

def db():
    return sqlite3.connect(STATE / "agent.db")

def initialize():
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS inspections (id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, status TEXT, detail TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT OR IGNORE INTO settings VALUES ('paused','1')")

async def inspect():
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page(viewport={"width":1280,"height":800})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)[:300]))
                response = await page.goto(TARGET, wait_until="domcontentloaded", timeout=30000)
                await page.screenshot(path=str(STATE / "latest.png"))
                status = "observed" if response and response.ok and not errors else "issue"
                detail = f"HTTP {response.status if response else 'unknown'}; page errors: {len(errors)}"
            finally:
                await browser.close()
    except Exception as e:
        status, detail = "failed", type(e).__name__
    with db() as conn:
        conn.execute("INSERT INTO inspections(status,detail) VALUES (?,?)",(status,detail))

async def worker():
    while True:
        with db() as conn:
            paused = conn.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0]
        if paused == "0":
            await inspect()
        await asyncio.sleep(max(30,int(os.getenv("INSPECTION_INTERVAL","3600"))))

@asynccontextmanager
async def lifespan(app):
    initialize()
    task = asyncio.create_task(worker())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

app = FastAPI(title="TPMCS Autopilot Agent", lifespan=lifespan)

@app.get("/health")
def health():
    return {"status":"online","capability":"read-only inspection"}

@app.get("/status", dependencies=[Depends(authorize)])
def status():
    with db() as conn:
        paused = conn.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0]
        rows = conn.execute("SELECT id,created,status,detail FROM inspections ORDER BY id DESC LIMIT 50").fetchall()
    return {"paused":paused=="1","mode":"Inspection Only","inspections":rows}

@app.post("/monitor/{action}", dependencies=[Depends(authorize)])
def monitor(action: str):
    if action not in ("start","pause"):
        raise HTTPException(400,"Invalid action")
    with db() as conn:
        conn.execute("UPDATE settings SET value=? WHERE key='paused'",("0" if action=="start" else "1",))
    return {"action":action,"note":"Applied at next scheduler cycle"}
