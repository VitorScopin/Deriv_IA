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

## Robô automático

No card **Robô automático** você escolhe o perfil, o valor base, a meta de lucro, o stop de perda (opcional; se vazio usa o do perfil) e a conta (demo ou real) e clica em **Iniciar robô**. Ele opera Sobe/Desce (CALL/PUT) no ativo selecionado, com duração igual ao horizonte da previsão, uma operação por vez e valor fixo (sem martingale), até:
- atingir a meta de lucro da sessão;
- atingir o stop de perda;
- ou somar perdas seguidas demais para o perfil.

| Perfil | Quando entra | Histórico exigido | Stop sugerido | Perdas seguidas | Valor |
|---|---|---|---|---|---|
| Conservador | 5% de sinais mais fortes **e** chance e acerto comprovado acima do empate do payout | 300 previsões | 5x base | 3 | fixo |
| Moderado | 15% de sinais mais fortes | 150 previsões | 10x base | 5 | fixo |
| Agressivo | 35% de sinais mais fortes | 50 previsões | 20x base | 8 | até 2x base nos mais fortes |

O mínimo é **relativo**: com 24 métodos votando, a média costuma ficar perto de 50%, então o robô compara o sinal atual com os sinais recentes da própria IA. O card mostra ao vivo o sinal, quanto ele precisa e por que está esperando.

**Duração:** por ticks (horizonte da IA) ou por tempo: 1, 2, 3, 5, 10 ou 15 minutos. Por tempo, a IA usa um previsor separado sobre velas (1 min até 10 min; 5 min para 15 min) e prevê o fechamento daqui a N velas. Ela aprende a cada vela fechada, mas reavalia a cada 5 segundos usando a vela ainda em formação, então o robô pode entrar a qualquer momento.

**No gráfico real:** setas nas entradas do robô (SOBE/DESCE e valor), bolinha verde/vermelha na saída com o resultado, e linha tracejada no preço de entrada da operação em aberto.

**Relatório da sessão:** resultado, acerto, retorno, maior queda, melhor/pior operação, desempenho por direção e a tabela de todas as operações (entrada, saída, preços, resultado e acumulado). Cada sessão encerrada fica salva (tabela `sessions`) e pode ser reaberta, baixada em CSV ou impressa/salva em PDF.

Modo real exige a trava liberada em Configurações, valor dentro do teto por ordem e confirmação digitando REAL. Cada operação do robô fica na tabela `trades` com `source='robo'`.

### Forex (frxEURUSD etc.)

- A Deriv não aceita Sobe/Desce **em ticks** no Forex e exige prazos mínimos maiores que nos sintéticos. O robô consulta `contracts_for` ao iniciar e recusa, com o motivo e os prazos que servem, um prazo que a Deriv não aceita. A tela desabilita esses prazos ao escolher o ativo. Para Forex há também 30 e 60 min.
- Forex fecha à noite de sexta e no fim de semana. Mercado fechado não derruba mais a conexão nem os outros ativos: o ativo fica marcado como "mercado fechado", é tentado de novo a cada 5 min e o robô espera em vez de parar.
- Cotação ou compra recusada pela Deriv (prazo, mercado fechado) não para o robô: ele registra o motivo e tenta de novo depois do intervalo.

## Previsão da IA em tempo real

O painel tem visual de terminal profissional: barra superior com ativo, cotação, sinal, saldo e conexão; gráficos lado a lado; painel do robô à direita; abas embaixo (relatório, métodos da IA, dígitos, operação manual, carteira); configurações numa gaveta lateral (ícone de engrenagem). Mostra lado a lado o **gráfico real** (ticks ou velas de 1 min, direto da Deriv) e a **previsão da IA** (preço real recente, caminho previsto para os próximos `BOT_HORIZON` ticks, faixa de 95% e setas de acerto/erro das previsões já conferidas). Gráficos feitos com TradingView Lightweight Charts.

Métodos que votam (em `bot/predict/methods.py`), 20 no total:
- **Padrões e estatística**: busca de padrões no histórico (vizinhos mais próximos), cadeia de Markov das sequências de alta/baixa.
- **Tendência**: regressão linear, EMA rápida/lenta, MACD, ADX/DMI, Ichimoku, Parabolic SAR, Heikin-Ashi, múltiplos tempos (o tempo 5x maior confirma), rompimento de canal Donchian.
- **Osciladores (reversão)**: RSI, Bollinger, Estocástico, Williams %R, CCI, z-score.
- **Velas e níveis**: padrões de candlestick (engolfo, martelo, estrela cadente, doji, três soldados/corvos, estrela da manhã/noite) e suporte/resistência por pivôs.
- **Aprendizado online**: regressão logística sobre os sinais de todos os outros.

**Adaptado ao tempo da operação:** em ticks, os indicadores usam micro-velas de alguns ticks proporcionais ao prazo; por tempo (1 a 15 min), usam velas reais de 1 ou 5 min com máxima e mínima, e prazos mais longos alongam os períodos. Cada prazo tem seu próprio previsor, com pesos e aprendizado separados. O **regime de mercado** (expoente de Hurst + ADX) reforça os métodos de tendência quando o mercado tende e os de reversão quando está lateral. No painel, a previsão pode ser vista em Ticks, 1m, 5m ou 15m.

**Como o gráfico vai estar no fim do prazo:** além de sobe/desce, a IA projeta o caminho do preço passo a passo até o fim do prazo escolhido (ticks, 1, 5 ou 15 min): linha do caminho mais provável, faixa provável de 50% e faixa ampla de 80%, e três cenários tirados dos trechos mais parecidos do histórico. O ponto final segue a probabilidade do conjunto e o formato vem dos trechos parecidos; a largura das faixas mistura a volatilidade recente com a dispersão desses trechos. Embaixo do gráfico aparecem o preço previsto no fim (com horário), as faixas, a máxima e a mínima esperadas no período e a precisão: quanto o erro do preço previsto é menor que o de simplesmente repetir o preço atual, e quantas vezes o resultado caiu dentro da faixa de 80%. A largura das faixas se recalibra sozinha para acertar perto de 80%.

Cada previsão é conferida depois do prazo e gravada na tabela `predictions`; os pesos e o modelo ficam em `model_state` e continuam de onde pararam ao reiniciar. Também mostra a frequência dos dígitos (para contratos de dígitos). Em índices sintéticos, acerto perto de 50% é o esperado: a previsão é informativa, não garantia.

## O que veio de outros projetos do GitHub

Ideias estudadas em projetos abertos de IA para trading e reescritas do zero aqui (nenhum código copiado):

- **Fatores de preço** no estilo do Alpha158 do [microsoft/qlib](https://github.com/microsoft/qlib) (MIT): formato da vela, retorno, médias, desvio, inclinação, R², resíduo, máximos/mínimos, quantis, posição no canal e contagem de altas em 5 janelas.
- **Árvores com gradiente retreinadas em segundo plano** e **índice de dissimilaridade**, ideias do FreqAI do [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) (GPL-3.0, só a ideia): quando o mercado atual não se parece com o treino, os perfis Conservador e Moderado não operam.
- **Modelos estatísticos** Theta, Holt amortecido e AR(5), como no [Nixtla/statsforecast](https://github.com/Nixtla/statsforecast) e no [unit8co/darts](https://github.com/unit8co/darts) (Apache-2.0). Entram como métodos e dão forma ao caminho previsto.
- **Faixas adaptativas** que miram 80% de cobertura, ideia da previsão conformal para séries temporais ([aangelopoulos/conformal-time-series](https://github.com/aangelopoulos/conformal-time-series), MIT).
- **Meta-rotulagem** (López de Prado): um segundo modelo aprende quando o sinal do conjunto costuma acertar e filtra as entradas.
- **Calibração de Platt** da probabilidade, usada no teste de empate do payout.
- **Backtest** com o histórico salvo, como em freqtrade, pybroker e Qlib: aba Relatório > Rodar backtest (`POST /api/backtest`).

- **Detector de mudança de comportamento** (ADWIN), como no [online-ml/river](https://github.com/online-ml/river) (BSD-3): quando o acerto da IA muda de nível, os pesos voltam meio caminho ao equilíbrio e os perfis Conservador e Moderado esperam a IA reaprender.
- **Regime de volatilidade calmo/agitado** por modelo oculto de Markov, ideia do [hmmlearn](https://github.com/hmmlearn/hmmlearn) (BSD-3), usado na meta-rotulagem.
- **Métricas de risco** como no [empyrical](https://github.com/quantopian/empyrical)/[pyfolio](https://github.com/quantopian/pyfolio) (Apache-2.0): fator de lucro, expectativa, perdas seguidas e critério de Kelly, no relatório e no backtest.
- **Chance de ser sorte e validação em blocos**, ideia de [eslazarev/purged-cross-validation](https://github.com/eslazarev/purged-cross-validation) (MIT) e de Bailey & López de Prado: teste binomial contra o empate do payout e resultado separado em 4 blocos de tempo.
- **Teste de aleatoriedade dos dígitos** (qui-quadrado) na aba Dígitos, útil para os contratos de dígitos do [binary-com/binary-bot](https://github.com/binary-com/binary-bot) (MIT).

- **Prova de vantagem antes de operar:** os perfis Conservador e Moderado rodam o backtest com o histórico salvo ao iniciar e a cada 30 min, e só operam se houver lucro, chance de sorte abaixo de 5% e lucro em 3 de 4 blocos de tempo. O Agressivo opera sem essa prova.
- **Busca de vantagem** (aba Relatório): testa cada ativo salvo por ticks, 1 min e 5 min, com a chance de sorte corrigida pelo número de testes (Bonferroni), e mostra só o que passa na prova.

### Correções da auditoria (dez/2026)

- **Stop-loss nunca é ultrapassado:** o valor da entrada fica limitado ao que falta até o stop; se faltar menos que 0,35, o robô para. Limite diário opcional `BOT_DAILY_MAX_LOSS` soma robô e operações manuais sincronizadas.
- **Sessões não se misturam:** cada contrato é liquidado na sessão que o comprou; parar com contrato aberto espera a liquidação para fechar o relatório; não dá para reiniciar com contrato aberto.
- **Contratos pendentes persistidos** (tabela `open_contracts`) e conferidos ao iniciar.
- **Sem aprendizado duplicado:** o modelo salvo guarda `trained_until` e não reaprende ticks já vistos.
- **Conta real exige prova de vantagem em todos os perfis**; no Agressivo, o aumento do valor só vale com vantagem comprovada.
- **Botão "Não exigir prova de vantagem"** (formulário do robô): desliga o livro de sinais e o backtest como trava, em qualquer perfil. Na demo basta o botão; no real também precisa de "Operar sem vantagem comprovada", da perda máxima por dia nas Configurações e de digitar SEM PROVA ao iniciar. O filtro de valor esperado (chance de ganhar acima do empate do payout) continua sempre ligado, e martingale/parcial seguem bloqueados no real sem prova.
- **Backtest fiel ao Rise/Fall:** entrada no tick (ou vela) seguinte ao sinal, empate perde, treino determinístico, payout pela mediana das cotações reais salvas, comparação com direção aleatória nas mesmas entradas e tabela de calibração. A prova também exige ganhar do aleatório.
- Cotações e latência registradas (tabela `quotes`); o campo `trading` do status agora reflete o robô.

### Recuperação controlada

No painel do robô, campo **Recuperação** (com 1 a 3 níveis):
- **Soros:** reinveste o lucro dos ganhos seguidos; uma perda volta à base. Só arrisca dinheiro ganho.
- **Martingale curto:** depois de uma perda, sobe o valor para recuperar a perda + uma base, por no máximo N tentativas e no máximo 4x a base; depois aceita a perda e volta à base.
- **Parcial:** divide a perda pelas próximas 3 operações, no máximo 2x a base.

Todas passam pelo gerente de risco: o valor nunca passa do que falta até o stop da sessão nem do limite diário, e no modo real o teto por ordem considera o maior valor possível. O backtest repete as mesmas operações com cada técnica para comparar resultado, maior queda e maior valor. Recuperação não cria vantagem: sem vantagem da IA, ela só troca muitas perdas pequenas por poucas grandes.

### Reconexão automática

Se a conexão com a Deriv cair (internet, servidor, ou conexão "muda" sem ticks por 45 s), o motor reconecta sozinho, para sempre, esperando 2 s, 4 s, 8 s... até 60 s entre tentativas. Só desiste se o App ID ou o token forem recusados. Enquanto estiver fora do ar, o robô não abre operações e não para: retoma sozinho quando voltar. Os ticks perdidos são baixados e passados para a IA. Contratos abertos continuam sendo acompanhados; se a conexão cair no meio de uma compra, o robô confere a carteira depois de reconectar.

## Metodologia Rise/Fall (revisão de dez/2026)

O software é especializado em Rise/Fall. Tudo que a IA aprende e mede segue as regras do contrato:

- **Alvo igual ao contrato:** entrada no tick seguinte à decisão; saída no N-ésimo tick depois da entrada (por ticks) ou no tick do vencimento (por minutos, conferido pelos ticks reais, não por velas); **empate perde**. A chance de empate é estimada à parte e a decisão usa a **chance de ganhar** = P(sobe | mexe) × (1 − P(empate)).
- **Decisão por valor esperado:** nenhum perfil aposta se a chance de ganhar não superar o empate do payout (payout real das cotações salvas) mais a folga do perfil.
- **Calibração por método:** cada indicador passa por uma calibração online (Platt) que começa encolhida; um indicador só ganha voz quando os resultados mostram quanto vale cada nível dele. A calibração final não pode inverter o conjunto e tem intercepto travado.
- **Avaliação contra o acaso:** cada método tem ganho de log-loss contra a moeda, com intervalo de 99% (corrigido pela sobreposição das previsões). Métodos "prejudiciais" saem do conjunto. A tela mostra quantos métodos são de fato independentes (no teste, ~5 de 22: Bollinger, z-score e CCI, por exemplo, têm correlação 0,98 a 1,0).
- **Livro de sinais prospectivo** (`signals`): cada previsão é registrada antes do resultado, um sinal por vez por ativo e prazo (sem sobreposição), e conferida pelas regras acima. Mede calibração com intervalos de confiança, acerto acima do empate, valor esperado com intervalo e chance de ser sorte corrigida pelo número de ativos/prazos olhados. Veredito "vantagem demonstrada" exige 200+ sinais acima do empate, p < 1% e valor esperado com intervalo todo positivo.
- **Proteções:** conta real (qualquer perfil) e perfil Conservador só operam com vantagem demonstrada no livro prospectivo. O robô por minutos decide no fechamento da vela, o mesmo estado em que foi treinado.
- **Persistência e desempenho:** árvores, HMM, detector de mudança e calibrações são salvos; o processamento da IA roda fora do laço da conexão, por ativo, e alcança atrasos sem prever cada tick velho.

**Real sem vantagem comprovada (opcional):** em Configurações > Modo real, marque "Permitir o robô no real SEM vantagem comprovada" e defina a perda máxima por dia (obrigatória). A cada início no real, o robô pede para digitar `SEM PROVA`; sem isso, continua exigindo a prova. Nesse modo, martingale e recuperação parcial ficam bloqueados, e o teto por ordem, o stop e o limite diário continuam valendo. O robô ainda só entra quando o próprio modelo vê chance de ganhar acima do empate do payout.

### Teste de poder (`python -m scripts.avaliar_poder`)

Mercados sintéticos com sementes fixas, 12 mil ticks cada, payout 95% (empate do payout 51,3%):

| Mercado | Sinais acima do empate | Acerto neles | Valor esperado / 1 | p | Veredito |
|---|---|---|---|---|---|
| Aleatório (semente 11) | 326 | 49,1% | −0,043 | 0,80 | sem vantagem |
| Aleatório (semente 12) | 318 | 45,0% | −0,123 | 0,99 | sem vantagem |
| Aleatório (semente 13) | 294 | 51,4% | +0,002 | 0,51 | sem vantagem |
| Memória fraca (φ = 0,3) | 400 | 51,3% | −0,001 | 0,53 | sem vantagem |
| Memória forte (φ = 0,5) | 1150 | 55,4% | +0,080 | 0,003 | **vantagem demonstrada** |

Leitura: o sistema não inventou vantagem em nenhum mercado aleatório e encontrou a vantagem forte. A memória fraca não sobrevive à regra de entrada no tick seguinte (o melhor previsor possível acerta 51,5%, praticamente o empate do payout), então "sem vantagem" é a resposta correta.

Aviso honesto: índices sintéticos da Deriv são gerados aleatoriamente, e estudos como o [dukepsk-lab/OPX](https://github.com/dukepsk-lab/OPX) concluem que IA não vence opções binárias de 1 minuto. Esses recursos servem para o robô **evitar** entradas ruins, não para garantir lucro. Use a conta demo.

## Auditoria 2 (09/12/2026): defeitos encontrados e corrigidos

Cada item tem um teste que reproduz o defeito em `tests/test_audit2.py`.

| Defeito | Efeito | Correção |
|---|---|---|
| Todos os métodos "prejudiciais": média de lista vazia virava 0 | previsão falsa de DESCE com 99% | a IA se abstém (50%), o robô e o livro ignoram; o conjunto "sombra" segue sendo conferido para se recuperar |
| Previsão entregue depois que o mercado já andou (fila em outra thread) | compra com sinal velho; livro com entrada atrasada | por ticks só vale a previsão do tick mais recente; por tempo, até 5 s; atrasadas são descartadas no robô e no livro |
| Direção pela chance bruta, valor esperado pela calibrada | robô podia comprar CALL com chance de ganhar menor que a de PUT | direção = maior chance de GANHAR (calibrada, com empate), igual no robô, livro e backtest |
| Decisão com a última cotação; livro com a mediana | IA, robô e livro com empates do payout diferentes | todos usam a mediana das cotações reais; a cotação do momento é conferida de novo antes de comprar, em todos os perfis |
| Calibração do backtest pelo preço do sinal | calibração otimista, fora das regras do contrato | entrada no tick seguinte, saída no N-ésimo, empate perde, com a chance de ganhar |
| Ticks repetidos ou fora de ordem após reconexão | tick contado duas vezes na saída por ticks | descartados no motor, no previsor e no livro; velas fechadas durante a queda entram nos previsores por tempo |
| Contrato pendente de outra conta | robô travado em "não consegui conferir" | ignorado nesta conta; contrato ainda aberto é aguardado em vez de exigir reinício; entradas só depois da conferência |
| Compra interrompida pela queda | podia "achar" contrato manual de outro ativo | confere ativo, direção, valor e se já não é da sessão |
| Motor em erro definitivo (token) | robô ficava "operando" sem nunca operar | o robô para com o motivo |
| Navegar por ativos | cada ativo aberto ficava rodando a IA para sempre | no máximo 4 ativos acompanhados (o do robô nunca sai); o aprendizado é salvo |
| Previsores por tempo só salvos ao parar | queda do app perdia o aprendizado | salvos a cada 10 min; leitura do estado sob o cadeado da thread |
| SQLite com fsync a cada tick | lentidão no Windows | `synchronous=NORMAL` com WAL |

Ausência de vantagem não é defeito: quando a chance de ganhar fica abaixo do empate do payout, o robô não entra, e isso é o comportamento correto.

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
