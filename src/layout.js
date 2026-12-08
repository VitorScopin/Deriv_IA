export const layout=`
<aside>
 <div class="brand"><span class="logo">◆</span> DERIV<b>IA</b><small>Robô com previsão em tempo real</small></div>
 <nav><a href="#painel" class="active">Painel</a><a href="#robo">Robô</a><a href="#relatorio">Relatório</a><a href="#ia">Métodos da IA</a><a href="#negociar">Negociar</a><a href="#carteira">Carteira</a><a href="#settings">Configurações</a></nav>
 <div class="aside-foot"><a href="https://app.deriv.com/" target="_blank" rel="noopener noreferrer">Deriv Trader ↗</a><small>Ferramenta independente, sem vínculo oficial. Perdas são possíveis; nenhum retorno é garantido. Use a conta demo.</small></div>
</aside>
<main>
 <header class="topbar">
  <div><div class="eyebrow">CENTRAL DE NEGOCIAÇÃO</div><h1>Painel</h1></div>
  <div class="connection">
   <label class="compact">Ativo<select id="symbol" disabled></select></label>
   <label class="compact">Ambiente<select id="mode"><option value="public">Mercado público</option><option value="demo">Demonstrativo</option><option value="real">REAL (capital em risco)</option></select></label>
   <button id="connect">Conectar</button><button id="disconnect" class="secondary">Desconectar</button>
   <span id="status" class="pill">Offline</span>
  </div>
 </header>
 <div id="notice" role="status">Selecione o ambiente e conecte. Nenhuma ordem é automática.</div>

 <section id="painel">
  <div class="metrics">
   <article><span>AMBIENTE</span><strong id="environment">Público</strong><small id="account">Sem conta</small></article>
   <article><span>SALDO</span><strong id="balance">—</strong><small>Informado pela Deriv</small></article>
   <article><span>COTAÇÃO</span><strong id="quote">—</strong><small id="marketTime">Sem dados</small></article>
   <article class="signal"><span>SINAL DA IA</span><strong id="signal">—</strong><small id="signalInfo">Aguardando o motor</small></article>
  </div>
  <div class="charts">
   <article class="chart-card"><div class="card-head"><h2>Gráfico real</h2><div class="seg"><button data-view="ticks" class="on">Ticks</button><button data-view="candles">Velas 1m</button></div></div><div id="realChart" class="chart"></div><p class="muted">Dados oficiais da Deriv, ao vivo. <span class="k-trade">▲▼</span> entradas do robô <span class="ok">●</span> ganho <span class="bad">●</span> perda</p></article>
   <article class="chart-card"><div class="card-head"><h2>Previsão da IA</h2><div class="seg" id="predTf"><button data-d="0" class="on">Ticks</button><button data-d="1">1m</button><button data-d="5">5m</button><button data-d="15">15m</button></div><span id="predState" class="pill small">Aguardando</span></div><div id="predChart" class="chart"></div><p class="muted"><i class="key k-real"></i>preço real <i class="key k-pred"></i>caminho previsto (verde sobe, vermelho desce) <i class="key k-band"></i>faixa de 95% <span class="ok">▲▼</span> acerto <span class="bad">▲▼</span> erro</p></article>
  </div>
 </section>

 <section id="robo"><article class="robot"><div class="card-head"><h2>Robô automático</h2><span id="botState" class="pill small">Parado</span></div>
  <div class="robot-grid">
   <form id="botForm" autocomplete="off">
    <label>Perfil<select id="botProfile"><option value="conservador">Conservador</option><option value="moderado" selected>Moderado</option><option value="agressivo">Agressivo</option></select></label>
    <small id="botProfileInfo"></small>
    <div class="inline"><label>Valor base<input id="botStake" type="number" min="0.35" step="0.01" value="1"></label><label>Meta de lucro<input id="botTarget" type="number" min="0.01" step="0.01" value="10"></label></div>
    <div class="inline"><label>Stop de perda<input id="botStop" type="number" min="0" step="0.01" placeholder="automático"></label><label>Conta<select id="botMode"><option value="demo">Demo</option><option value="real">REAL</option></select></label></div>
    <label>Duração de cada operação<select id="botDuration"><option value="0">Ticks (horizonte da IA)</option><option value="1">1 minuto</option><option value="2">2 minutos</option><option value="3">3 minutos</option><option value="5">5 minutos</option><option value="10">10 minutos</option><option value="15">15 minutos</option></select></label>
    <button id="botStart" type="submit" class="big">▶ Iniciar robô</button><button id="botStopBtn" type="button" class="big danger" hidden>■ Parar robô</button>
    <small>Opera Sobe/Desce no ativo selecionado. Por tempo, a IA prevê com velas e decide a cada vela fechada. Uma operação por vez, com valor fixo (sem martingale). Para sozinho na meta, no stop ou após perdas seguidas.</small>
   </form>
   <div class="robot-stats"><div><span>RESULTADO</span><strong id="botProfit">0,00</strong></div><div><span>OPERAÇÕES</span><strong id="botTrades">0</strong></div><div><span>ACERTOS</span><strong id="botWins">—</strong></div><div><span>META</span><strong id="botProgress">—</strong></div><div class="progress"><i id="botBar"></i></div><small id="botOpen"></small><div class="bot-signal"><span>SINAL AGORA</span><strong id="botSignal">—</strong><small id="botWhy">Inicie o robô para ver por que ele entra ou espera.</small></div></div>
   <div class="robot-log"><span>REGISTRO</span><ol id="botLog"></ol></div>
  </div></article></section>

 <section id="relatorio"><article><div class="card-head"><h2>Relatório da sessão</h2><div class="row"><select id="repSelect" class="inline-select"></select><button id="repCsv" class="secondary">Baixar CSV</button><button id="repPrint" class="secondary">Imprimir / PDF</button></div></div>
  <div id="repHead" class="muted">Nenhuma sessão ainda.</div>
  <div id="repTiles" class="rep-tiles"></div>
  <div class="table-wrap"><table id="repTable"><thead><tr><th>#</th><th>Entrada</th><th>Direção</th><th>Duração</th><th>Valor</th><th>IA</th><th>Preço entrada</th><th>Saída</th><th>Preço saída</th><th>Resultado</th><th>Acumulado</th></tr></thead><tbody></tbody></table></div>
 </article></section>

 <section id="ia" class="grid-2">
  <article><div class="card-head"><h2>Como a IA está votando</h2><span id="ensembleAcc" class="pill small">—</span></div>
   <div class="gauge"><div class="gauge-bar"><div id="gaugeFill"></div></div><div class="gauge-labels"><span>DESCE</span><span id="gaugeText">50%</span><span>SOBE</span></div></div>
   <div id="context" class="context"></div><div id="methods" class="methods"></div>
   <p class="muted">São 20 métodos em 5 grupos. Cada um dá a chance de o preço estar mais alto ao fim do prazo escolhido (ticks ou minutos); os períodos dos indicadores se ajustam a esse prazo e o regime do mercado (tendência ou lateral) reforça os métodos de tendência ou os de reversão. Os pesos mudam sozinhos: quem acerta mais ganha voz. O acerto é medido em previsões já conferidas. Em índices sintéticos, ficar perto de 50% é o esperado.</p></article>
  <article><h2>Dígitos (últimos 1000 ticks)</h2><div id="digits" class="digits"></div><p class="muted">Frequência do último dígito, útil para contratos de dígitos. Um mercado justo fica perto de 10% em cada.</p></article>
 </section>

 <section id="negociar" class="grid-2">
  <article><h2>Ticket de contrato</h2><label>Contrato<select id="contract" disabled></select></label><div class="inline"><label>Valor<input id="amount" type="number" min="0.01" step="0.01" value="1"></label><label>Base<select id="basis"><option value="stake">Stake</option><option value="payout">Payout</option></select></label></div><div class="inline"><label>Duração (opcional)<input id="duration" type="number" min="1" value="5"></label><label>Unidade<select id="unit"><option value="t">Ticks</option><option value="s">Segundos</option><option value="m">Minutos</option><option value="h">Horas</option><option value="d">Dias</option></select></label></div><details><summary>Parâmetros avançados</summary><p class="muted">JSON opcional: barrier, barrier2, multiplier, growth_rate, limit_order, cancellation, date_expiry. Deixe a duração vazia para contratos sem duração.</p><textarea id="extra" rows="4">{}</textarea><pre id="metadata"></pre></details><div class="row"><button id="propose" disabled>Solicitar cotação</button><button id="buy" disabled>Confirmar compra manual</button></div><div id="proposal">Nenhuma proposta</div></article>
  <article id="carteira"><div class="card-head"><h2>Carteira e histórico</h2><div><button id="portfolio" class="secondary" disabled>Posições</button><button id="profit" class="secondary" disabled>Lucros / perdas</button><button id="statement" class="secondary" disabled>Extrato</button></div></div><div id="positionsList">Conecte uma conta.</div><pre id="history"></pre></article>
 </section>

 <section id="settings"><article><h2>Configurações da Deriv</h2><p class="muted">Crie o App ID e o token (PAT) no portal oficial de desenvolvedores da Deriv. Basta isso: o app descobre sozinho qual conta é demo e qual é real. Os dados ficam só no arquivo .env do seu computador e o token nunca volta inteiro para esta tela. Deixe o token em branco para manter o atual. Comece pela conta demo.</p><form id="configForm" autocomplete="off"><div class="inline"><label>App ID<input id="cfgApp" maxlength="64"></label><label>Token<input id="cfgToken" type="password" maxlength="512" autocomplete="new-password"></label></div><button id="cfgSave" type="submit">Salvar e detectar contas</button><span id="cfgStatus" class="muted"></span><div class="inline"><label>Conta demo<select id="cfgDemo"></select></label><label>Conta real<select id="cfgReal"></select></label></div><details><summary>Modo real (capital em risco)</summary><label>Teto por ordem no modo real<input id="cfgMax" type="number" min="0" step="0.01" value="0"></label><label class="check"><input id="cfgEnableReal" type="checkbox"> Habilitar modo real</label></details></form></article></section>
</main>`;
