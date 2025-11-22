#!/usr/bin/env python3
"""solmonitor.py - v5
Single-file Meteora DBC monitor with robust reconnect/backoff and eternal run.

Env vars:
  RPC_URL          WebSocket RPC URL (wss://.../?api-key=...)
  RPC_HTTP         HTTP RPC URL (https://.../?) for getAccountInfo (default mainnet)
  DBC_PROGRAM      Meteora DBC program id
  TELEGRAM_TOKEN   (optional)
  TELEGRAM_CHAT_ID (optional)
  ENABLE_TELEGRAM  true/false

Behavior:
 - keeps a persistent loop with exponential backoff on errors
 - subscribes with logsSubscribe to DBC_PROGRAM
 - detects "Instruction: initialize_virtual_pool_with_spl_token"
 - extracts mint from logs
 - fetches Metaplex metadata via HTTP getAccountInfo (computes PDA via solders)
 - filters by team keywords and mint suffixes
 - optional telegram alerts via Bot API (requests)
"""

import os
import re
import json
import time
import base64
import asyncio
import random
import traceback

import requests
import websockets

# solders for PDA computation
try:
    from solders.pubkey import Pubkey
except Exception as e:
    raise SystemExit("solders is required. Install solders==0.18.0") from e

# ===== Configuration =====
RPC_URL = os.getenv("RPC_URL", "wss://rpc.shyft.to/?api_key=YOUR_KEY")
RPC_HTTP = os.getenv("RPC_HTTP", "https://api.mainnet-beta.solana.com")
DBC_PROGRAM = os.getenv("DBC_PROGRAM", "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ENABLE_TELEGRAM = os.getenv("ENABLE_TELEGRAM", "true").lower() in ("1","true","yes")

# ===== Filters =====
TEAM_KEYWORDS = [
"team vitality","team spirit","team falcons","mouz","g2","furia","pain","the mongolz",
"aurora","navi","natus vincere","astralis","3dmax","team liquid","mibr","passion ua",
"tyloo","faze","gamer legion","nip","ninjas","pyjamas","b8","parivision","fnatic",
"legacy","imperial","m80","nrg","fluxo","red canids","lynn vision","the huns","flyquest","rare atom"
]
MINT_SUFFIXES = ["draft","drafted","draftcs2","cs2draft","draftedcs2","cs2drafted"]

def normalize(text: str) -> str:
    if not text:
        return ""
    return re.sub(r'[^a-z0-9]', '', text.lower())

def ticker_matches(ticker: str):
    t = normalize(ticker)
    for kw in TEAM_KEYWORDS:
        if normalize(kw) in t:
            return True, kw
    return False, ""

def mint_suffix_matches(mint: str):
    if not mint:
        return False, ""
    m = mint.lower()
    for s in MINT_SUFFIXES:
        if m.endswith(s):
            return True, s
    return False, ""

# ===== Metadata utils =====
METAPLEX_PROGRAM = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"

def compute_metadata_pda(mint: str):
    program = Pubkey.from_string(METAPLEX_PROGRAM)
    mint_pk = Pubkey.from_string(mint)
    seeds = [b"metadata", bytes(program), bytes(mint_pk)]
    pda, _ = Pubkey.find_program_address(seeds, program)
    return str(pda)

def get_account_info_http(pda: str, rpc_http: str = RPC_HTTP):
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getAccountInfo",
        "params": [pda, {"encoding": "base64"}]
    }
    resp = requests.post(rpc_http, json=payload, timeout=15)
    resp.raise_for_status()
    return resp.json()

async def fetch_metaplex_metadata(mint: str):
    try:
        pda = compute_metadata_pda(mint)
    except Exception as e:
        print("[metadata] PDA compute failed:", e)
        return None
    loop = asyncio.get_event_loop()
    try:
        resp_json = await loop.run_in_executor(None, get_account_info_http, pda, RPC_HTTP)
    except Exception as e:
        print("[metadata] HTTP error:", e)
        return None
    val = resp_json.get("result", {}).get("value")
    if not val:
        return None
    data_b64 = val.get("data", [None])[0]
    if not data_b64:
        return None
    try:
        raw = base64.b64decode(data_b64)
        idx = raw.find(b'{"name"')
        if idx == -1:
            return None
        js = raw[idx:].decode('utf-8', errors='ignore')
        return json.loads(js)
    except Exception as e:
        print("[metadata] parse error:", e)
        return None

# ===== Telegram helper =====
def send_telegram_alert(text: str):
    if not ENABLE_TELEGRAM or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": text}, timeout=10)
        return True
    except Exception as e:
        print("[telegram] send error:", e)
        return False

# ===== Core logic =====
MINT_REGEX = r"[1-9A-HJ-NP-Za-km-z]{32,44}"
TARGET_INSTRUCTION = "Instruction: initialize_virtual_pool_with_spl_token"

async def handle_logs(logs):
    init = False
    mint = None
    for line in logs:
        if TARGET_INSTRUCTION in line:
            init = True
        m = re.search(MINT_REGEX, line)
        if m:
            mint = m.group(0)
    if not (init and mint):
        return
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    print(f"[{ts}] DBC INIT: {mint}")
    meta = await fetch_metaplex_metadata(mint)
    name = meta.get('name') if meta else None
    symbol = meta.get('symbol') if meta else None
    uri = meta.get('uri') if meta else None
    print("  name:", name, "symbol:", symbol, "uri:", uri)
    t_match, kw = ticker_matches(symbol or name or "")
    s_match, suf = mint_suffix_matches(mint)
    reasons = []
    if t_match: reasons.append(f"ticker:{kw}")
    if s_match: reasons.append(f"suffix:{suf}")
    reason_text = ", ".join(reasons) if reasons else None
    if reason_text:
        alert = f"🔥 NEW DBC INIT\nMint: {mint}\nName: {name}\nSymbol: {symbol}\nReason: {reason_text}\nGMGN: https://gmgn.ai/sol/token/{mint}"
        print("  MATCH ->", reason_text)
        if ENABLE_TELEGRAM:
            ok = send_telegram_alert(alert)
            print("  telegram sent?", ok)
    else:
        print("  no match (logged only)")
    return

async def subscribe_and_listen():
    async with websockets.connect(RPC_URL, ping_interval=20, ping_timeout=20) as ws:
        sub = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "logsSubscribe",
            "params": [
                {"mentions": [DBC_PROGRAM]},
                {"commitment": "processed"}
            ]
        }
        await ws.send(json.dumps(sub))
        print("Subscribed to DBC program logs.")
        while True:
            raw = await ws.recv()
            msg = json.loads(raw)
            logs = msg.get("params",{}).get("result",{}).get("value",{}).get("logs",[])
            if logs:
                await handle_logs(logs)

async def run_forever():
    # exponential backoff with jitter
    backoff = 1.0
    max_backoff = 60.0
    while True:
        try:
            print("Connecting to RPC WS:", RPC_URL)
            await subscribe_and_listen()
        except Exception as e:
            print("WebSocket loop error:", e)
            traceback.print_exc()
            # backoff with jitter
            sleep_for = backoff + random.random() * 0.5 * backoff
            sleep_for = min(sleep_for, max_backoff)
            print(f"Reconnecting in {sleep_for:.1f}s...")
            await asyncio.sleep(sleep_for)
            backoff = min(backoff * 2, max_backoff)
        else:
            backoff = 1.0
            await asyncio.sleep(1)

def main():
    try:
        asyncio.run(run_forever())
    except KeyboardInterrupt:
        print("Interrupted - exiting")

if __name__ == '__main__':
    main()
