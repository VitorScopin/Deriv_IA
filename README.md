# DERIV IA — Trading Office

Independent implementation of an OFFICE_AI-inspired workspace for the official Deriv Options API. Local development only; never expose the credential service to the internet.

## Start (Windows / PowerShell)

1. Install Node.js 22+ and Python 3.11+.
2. In the repository root: `python -m venv .venv`; `.venv\Scripts\python -m pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`, then run `.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000`.
4. In another terminal: `npm install`, then `npm run dev`. Open http://127.0.0.1:5173.

Public market data works without credentials. Create an application and personal access token (PAT) with the necessary scopes at the official Deriv developer portal. Configure the account ID and token independently per demo and real mode. Start with demo. Real mode is off by default; no automatic order submission is implemented. Do not commit credentials.

## Implemented
- Public/demo/real connection using the current REST OTP and WebSocket API.
- Active market discovery, contract types returned by contracts_for, tick history and live updates.
- Manual proposal, purchase, portfolio, balance, profit table, statement and position management (sell/cancel/update when supported). No automatic retry of execution.
- Proposal parameter editor: amount, basis, duration, expiry, barriers, multiplier, growth rate, cancellation and limit orders. API validates availability and parameters.
- Original Three.js office with NEXUS, ATLAS, ORION and FORGE; deterministic analytics, not an LLM or validated prediction engine.
- Real mode requires opt-in configuration, explicit order confirmation and a configured per-order purchase ceiling.

## Not implemented / validation needed
No MT5/cTrader execution, payment/wallet operations, autonomous trading, backtesting, cross-asset correlation, OAuth production deployment, or verified execution against live accounts. Real and demo authentication require user credentials and account eligibility. Not every listed contract is available for every account. Test thoroughly in demo before real use. Trade loss is possible; no guaranteed returns.

Docs: https://developers.deriv.com/docs/intro/api-overview/ and https://developers.deriv.com/docs/trading/
