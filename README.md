# SolMonitor v5 — robust DBC monitor

Files:
- solmonitor.py
- requirements.txt
- Procfile
- README.md

Deploy to Railway:
1. Push repository to GitHub.
2. Create a new Railway project and link the GitHub repo.
3. Add ENV variables in Railway:
   - RPC_URL (e.g. wss://mainnet.helius-rpc.com/?api-key=YOUR_KEY)
   - RPC_HTTP (optional, default https://api.mainnet-beta.solana.com)
   - DBC_PROGRAM (optional default provided)
   - ENABLE_TELEGRAM (true/false)
   - TELEGRAM_TOKEN (if ENABLE_TELEGRAM)
   - TELEGRAM_CHAT_ID (if ENABLE_TELEGRAM)
4. Deploy. The service will keep reconnecting on errors with exponential backoff.

