# DERIV IA — Trading Office

Independent implementation of an OFFICE_AI-inspired workspace for the official Deriv Options API. Local development only; never expose the credential service to the internet.

## Jeito rápido

Windows: dê dois cliques em `iniciar.bat`. Linux/macOS: `./iniciar.sh`. Ele confere Python e Node.js, instala as dependências na primeira vez, cria o `.env`, liga o servidor com o robô coletando dados (modo público) e abre a interface no navegador.

Depois de abrir, vá em **Configurações** (menu lateral) e preencha só o App ID e o token. O app descobre sozinho qual conta é demo e qual é real (pela lista de contas da Deriv) e grava tudo só no `.env` local.

## Start (Windows / PowerShell)

1. Install Node.js 22+ and Python 3.11+.
2. In the repository root: `python -m venv .venv`; `.venv\Scripts\python -m pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`, then run `.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000`.
4. In another terminal: `npm install`, then `npm run dev`. Open http://127.0.0.1:5173.

Public market data works without credentials. Create an application and personal access token (PAT) with the necessary scopes at the official Deriv developer portal. Configure the account ID and token independently per demo and real mode. Start with demo. Real mode is off by default; no automatic order submission is implemented. Do not commit credentials.

## Previsão da IA em tempo real

O painel mostra lado a lado o **gráfico real** (ticks ou velas de 1 min, direto da Deriv) e a **previsão da IA** (preço real recente, caminho previsto para os próximos `BOT_HORIZON` ticks, faixa de 95% e setas de acerto/erro das previsões já conferidas). Gráficos feitos com TradingView Lightweight Charts.

Métodos que votam (em `bot/predict/`):
- **Busca de padrões**: procura no histórico os trechos mais parecidos com o momento atual (vizinhos mais próximos sobre retornos normalizados) e olha o que veio depois deles.
- **Indicadores clássicos**: tendência por médias EMA 9/21, MACD, RSI, Bandas de Bollinger e Estocástico.
- **Aprendizado online**: regressão logística treinada a cada resultado conferido.
- **Conjunto**: os pesos de cada método são ajustados pelo histórico de acerto (método Hedge). Volatilidade EWMA define a faixa prevista.

Cada previsão é conferida depois do prazo e gravada na tabela `predictions`; os pesos e o modelo ficam em `model_state` e continuam de onde pararam ao reiniciar. Também mostra a frequência dos dígitos (para contratos de dígitos). Em índices sintéticos, acerto perto de 50% é o esperado: a previsão é informativa, não garantia.

## Motor do robô (etapa 1)

O motor roda no servidor Python, não no navegador. Ele **só observa, prevê e registra**: não envia nenhuma ordem.

- Coleta histórico e ticks ao vivo dos ativos em `BOT_SYMBOLS` e monta velas de 1 e 5 minutos.
- Em modo demo (ou real, se habilitado), sincroniza as operações fechadas da conta (profit table), inclusive as feitas à mão na interface.
- Tudo fica em SQLite (`BOT_DB_PATH`, padrão `data/deriv_ia.db`): tabelas `ticks`, `candles` e `trades`. É a base de onde o robô vai aprender.
- Reconecta sozinho com espera crescente se a conexão cair.

Rodar só o motor: `.venv\Scripts\python -m bot`. Ou, com o servidor no ar, usar a API local: `POST /api/bot/start` (`{"mode": "demo", "symbols": ["R_100"]}`), `POST /api/bot/stop`, `GET /api/bot/status`, `GET /api/data/candles?symbol=R_100&granularity=60`, `GET /api/data/ticks`, `GET /api/data/trades`, `GET /api/data/stats`. `BOT_AUTOSTART=true` liga o motor junto com o servidor.

Testes: `pip install -r requirements-dev.txt` e `python -m pytest tests`.

## Implemented
- Public/demo/real connection using the current REST OTP and WebSocket API.
- Active market discovery, contract types returned by contracts_for, tick history and live updates.
- Manual proposal, purchase, portfolio, balance, profit table, statement and position management (sell/cancel/update when supported). No automatic retry of execution.
- Proposal parameter editor: amount, basis, duration, expiry, barriers, multiplier, growth rate, cancellation and limit orders. API validates availability and parameters.
- Real mode requires opt-in configuration, explicit order confirmation and a configured per-order purchase ceiling.

## Not implemented / validation needed
No MT5/cTrader execution, payment/wallet operations, autonomous trading, backtesting, cross-asset correlation, OAuth production deployment, or verified execution against live accounts. Real and demo authentication require user credentials and account eligibility. Not every listed contract is available for every account. Test thoroughly in demo before real use. Trade loss is possible; no guaranteed returns.

Docs: https://developers.deriv.com/docs/intro/api-overview/ and https://developers.deriv.com/docs/trading/
