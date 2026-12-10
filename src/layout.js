const ic={
 gear:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/></svg>',
 close:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 6l12 12M18 6 6 18"/></svg>',
 bolt:'<svg viewBox="0 0 24 24" fill="currentColor"><path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z"/></svg>',
};
export const layout=`
<div class="shell">
 <header class="topbar">
  <div class="brand"><span class="mark">${ic.bolt}</span><div><b>DERIV<em>IA</em></b><small>Trading Intelligence</small></div></div>
  <div class="instrument">
   <select id="symbol" disabled aria-label="Ativo"></select>
   <div class="px"><strong id="quote" class="num">—</strong><span id="quoteChg" class="num chg">—</span></div>
   <div class="kv"><span>Horário</span><b id="marketTime" class="num">—</b></div>
  </div>
  <div class="kv sig"><span>Sinal da IA</span><b id="signal">—</b></div>
  <div class="spacer"></div>
  <div class="kv"><span>Saldo</span><b id="balance" class="num">—</b></div>
  <div class="kv"><span id="environment">Público</span><b id="account">Sem conta</b></div>
  <div class="conn">
   <select id="mode" aria-label="Ambiente"><option value="public">Mercado público</option><option value="demo">Conta demo</option><option value="real">Conta REAL</option></select>
   <button id="connect" class="btn primary">Conectar</button><button id="disconnect" class="btn ghost">Sair</button>
   <span id="status" class="status">Offline</span>
  </div>
  <button id="openSettings" class="icon-btn" title="Configurações">${ic.gear}</button>
 </header>
 <div id="notice" class="notice" role="status">Selecione o ambiente e conecte. Nenhuma ordem é automática sem você iniciar o robô.</div>

 <main class="workspace">
  <section class="panel chart-panel">
   <div class="panel-head"><h2>Mercado</h2><span class="tag">Ao vivo</span><div class="spacer"></div><div class="seg"><button data-view="ticks" class="on">Ticks</button><button data-view="candles">Velas 1m</button></div></div>
   <div id="realChart" class="chart"></div>
   <div class="legend"><span><i class="sw sw-real"></i>Preço</span><span><i class="sw sw-entry"></i>Entrada do robô</span><span><i class="dot up"></i>Ganho</span><span><i class="dot down"></i>Perda</span></div>
  </section>

  <section class="panel chart-panel">
   <div class="panel-head"><h2>Previsão da IA</h2><span id="predState" class="tag">Aguardando</span><div class="spacer"></div><div class="seg" id="predTf"><button data-d="0" class="on">Ticks</button><button data-d="1">1m</button><button data-d="2">2m</button><button data-d="3">3m</button><button data-d="5">5m</button><button data-d="10">10m</button><button data-d="15">15m</button><button data-d="30">30m</button><button data-d="60">1h</button></div></div>
   <div id="predChart" class="chart"></div>
   <div class="target-strip">
    <div><span id="tgtWhen">No fim do prazo</span><strong id="tgtPrice" class="num">—</strong><small id="tgtChg" class="num">—</small></div>
    <div><span>Faixa provável 50%</span><strong id="tgt50" class="num">—</strong></div>
    <div><span>Faixa ampla 80%</span><strong id="tgt80" class="num">—</strong></div>
    <div><span>Máx. / mín. esperadas</span><strong id="tgtHL" class="num">—</strong></div>
    <div><span>Precisão do preço</span><strong id="tgtSkill" class="num">—</strong><small id="tgtCov">—</small></div>
   </div>
   <div class="legend"><span><i class="sw sw-real"></i>Preço</span><span><i class="sw sw-pred"></i>Caminho mais provável</span><span><i class="sw sw-q50"></i>Faixa 50%</span><span><i class="sw sw-band"></i>Faixa 80%</span><span><i class="sw sw-entry"></i>Cenários parecidos do histórico</span><span><i class="dot up"></i>Acertou</span><span><i class="dot down"></i>Errou</span></div>
  </section>

  <aside class="side">
   <section class="panel" id="robo">
    <div class="panel-head"><h2>Robô automático</h2><div class="spacer"></div><span id="botState" class="pill">Parado</span></div>
    <form id="botForm" class="panel-body" autocomplete="off">
     <div class="profiles" role="radiogroup"><label><input type="radio" name="prof" value="conservador"><span>Conservador</span></label><label><input type="radio" name="prof" value="moderado" checked><span>Moderado</span></label><label><input type="radio" name="prof" value="agressivo"><span>Agressivo</span></label></div>
     <select id="botProfile" hidden><option value="conservador">Conservador</option><option value="moderado" selected>Moderado</option><option value="agressivo">Agressivo</option></select>
     <p id="botProfileInfo" class="hint"></p>
     <div class="fields">
      <label class="field"><span>Valor base</span><input id="botStake" class="num" type="number" min="0.35" step="0.01" value="1"></label>
      <label class="field"><span>Meta de lucro</span><input id="botTarget" class="num" type="number" min="0.01" step="0.01" value="10"></label>
      <label class="field"><span>Stop de perda</span><input id="botStop" class="num" type="number" min="0" step="0.01" placeholder="auto"></label>
      <label class="field"><span>Recuperação</span><select id="botRecovery"><option value="nenhuma">Nenhuma (valor fixo)</option><option value="soros">Soros (reinveste ganhos)</option><option value="martingale_curto">Martingale curto (até 4x)</option><option value="parcial">Parcial (até 2x, em 3 operações)</option></select></label>
      <label class="field"><span>Níveis</span><select id="botRecLevels"><option value="1">1</option><option value="2" selected>2</option><option value="3">3</option></select></label>
      <label class="field"><span>Duração</span><select id="botDuration"><option value="0">Ticks (IA)</option><option value="1">1 min</option><option value="2">2 min</option><option value="3">3 min</option><option value="5">5 min</option><option value="10">10 min</option><option value="15">15 min</option><option value="30">30 min</option><option value="60">60 min</option></select></label>
     </div>
     <p id="botDurHint" class="hint" hidden></p>
     <label class="check"><input type="checkbox" id="botNoProof"><span>Não exigir prova de vantagem (livro de sinais e backtest). No real também precisa da opção nas Configurações e de digitar SEM PROVA.</span></label>
     <label class="check"><input type="checkbox" id="botPractice"><span>Modo treino (só demo): opera mesmo sem vantagem, para testar o robô. Na média perde.</span></label>
     <div class="acct" role="radiogroup"><label><input type="radio" name="acct" value="demo" checked><span>Demo</span></label><label class="real"><input type="radio" name="acct" value="real"><span>Real</span></label></div>
     <select id="botMode" hidden><option value="demo">Demo</option><option value="real">REAL</option></select>
     <button id="botStart" type="submit" class="btn go">Iniciar robô</button><button id="botStopBtn" type="button" class="btn stop" hidden>Parar robô</button>
    </form>
    <div class="session">
     <div class="stat big"><span>Resultado da sessão</span><strong id="botProfit" class="num">0.00</strong></div>
     <div class="meter"><div class="meter-bar"><i id="botBar"></i></div><div class="meter-l"><span>Meta</span><b id="botProgress" class="num">—</b></div></div>
     <div class="stats3"><div class="stat"><span>Operações</span><strong id="botTrades" class="num">0</strong></div><div class="stat"><span>Acertos</span><strong id="botWins" class="num">—</strong></div><div class="stat"><span>Aberta</span><strong id="botOpenShort" class="num">—</strong></div></div>
     <p id="botOpen" class="hint"></p>
     <div class="bot-signal"><span>Sinal agora</span><strong id="botSignal">—</strong><small id="botWhy">Inicie o robô para ver por que ele entra ou espera.</small><p id="botBlocks" class="hint" hidden></p></div>
    </div>
   </section>

   <section class="panel">
    <div class="panel-head"><h2>Consenso da IA</h2><div class="spacer"></div><span id="ensembleAcc" class="tag">—</span></div>
    <div class="panel-body">
     <div class="gauge"><div class="gauge-bar"><div id="gaugeFill"></div><i class="mid"></i></div><div class="gauge-labels"><span>Desce</span><b id="gaugeText" class="num">50%</b><span>Sobe</span></div></div>
     <p id="signalInfo" class="hint">Aguardando o motor</p>
    </div>
   </section>

   <section class="panel log-panel">
    <div class="panel-head"><h2>Registro do robô</h2></div>
    <ol id="botLog" class="log"></ol>
   </section>
  </aside>

  <section class="panel dock">
   <div class="tabs" role="tablist"><button class="tab on" data-tab="relatorio">Relatório da sessão</button><button class="tab" data-tab="ia">Métodos da IA</button><button class="tab" data-tab="digitos">Dígitos</button><button class="tab" data-tab="negociar">Operação manual</button><button class="tab" data-tab="carteira">Carteira</button></div>

   <div class="tab-pane on" data-pane="relatorio" id="relatorio">
    <div class="pane-tools"><select id="repSelect"></select><button id="repCsv" class="btn ghost sm">Baixar CSV</button><button id="repPrint" class="btn ghost sm">Imprimir / PDF</button></div>
    <p id="repHead" class="hint">Nenhuma sessão ainda.</p>
    <div id="repTiles" class="tiles"></div>
    <div class="backtest"><div class="pane-tools"><strong class="bt-title">Validação prospectiva</strong><span class="hint">Cada previsão é registrada antes do resultado e conferida pelas regras do Rise/Fall (entrada no tick seguinte, empate perde, um sinal por vez). É a única prova que não usa o passado.</span></div>
     <p id="ledVerdict" class="verdict">Carregando…</p><div id="ledTiles" class="tiles"></div>
     <div class="table-wrap"><table id="ledCal" hidden><thead><tr><th>Chance prevista de ganhar</th><th class="r">Sinais</th><th class="r">Média prevista</th><th class="r">Acerto real</th><th class="r">Intervalo 95%</th><th>Calibração</th></tr></thead><tbody></tbody></table></div></div>
    <div class="backtest"><div class="pane-tools"><strong class="bt-title">Backtest</strong><span class="hint">Repassa o histórico salvo pela IA com o perfil e o prazo escolhidos no robô.</span><label class="hint">Payout <input id="btPayout" type="number" min="10" max="200" step="1" placeholder="auto" class="sm-num">%</label><button id="btRun" class="btn ghost sm">Rodar backtest</button></div>
     <p id="btHead" class="hint"></p><div id="btTiles" class="tiles"></div><svg id="btCurve" class="bt-curve" viewBox="0 0 600 90" preserveAspectRatio="none"></svg><div id="btCalib" class="hint"></div><div class="table-wrap"><table id="btRec" hidden><thead><tr><th>Recuperação (mesmas operações)</th><th class="r">Resultado</th><th class="r">Maior queda</th><th class="r">Maior valor</th><th class="r">Pior operação</th><th class="r">Ciclos perdidos</th></tr></thead><tbody></tbody></table></div><p id="btRecNote" class="hint"></p></div>
    <div class="backtest"><div class="pane-tools"><strong class="bt-title">Busca de vantagem</strong><span class="hint">Roda o backtest em cada ativo salvo, por ticks, 1 min e 5 min, e mostra só o que passa na prova: lucro, chance de sorte abaixo de 5% (corrigida pelo número de testes) e lucro em 3 de 4 blocos de tempo.</span><button id="scanRun" class="btn ghost sm">Procurar vantagem</button></div>
     <p id="scanHead" class="hint"></p><div class="table-wrap"><table id="scanTable" hidden><thead><tr><th>Ativo</th><th>Prazo</th><th class="r">Operações</th><th class="r">Acerto</th><th class="r">Lucro</th><th class="r">Chance de sorte</th><th class="r">Blocos +</th><th>Prova</th><th></th></tr></thead><tbody></tbody></table></div></div>
    <div class="table-wrap"><table id="repTable"><thead><tr><th>#</th><th>Entrada</th><th>Direção</th><th>Duração</th><th class="r">Valor</th><th class="r">IA</th><th class="r">Preço entrada</th><th>Saída</th><th class="r">Preço saída</th><th class="r">Resultado</th><th class="r">Acumulado</th></tr></thead><tbody></tbody></table></div>
   </div>

   <div class="tab-pane" data-pane="ia" id="ia">
    <div id="context" class="context"></div>
    <div id="methods" class="methods"></div>
    <p class="hint">24 métodos em 6 grupos. As árvores só opinam depois de 600 resultados conferidos; a meta-rotulagem e o índice de dissimilaridade aparecem no quadro acima. Cada um dá a chance de alta ao fim do prazo escolhido (ticks ou minutos); os períodos se ajustam ao prazo e o regime do mercado reforça os métodos de tendência ou de reversão. Os pesos mudam sozinhos conforme o acerto. Em índices sintéticos, perto de 50% é o esperado.</p>
   </div>

   <div class="tab-pane" data-pane="digitos">
    <div id="digits" class="digits"></div>
    <p id="digitTest" class="hint"></p>
    <p class="hint">Frequência do último dígito nos últimos 1000 ticks. Num mercado justo, cada dígito fica perto de 10%.</p>
   </div>

   <div class="tab-pane" data-pane="negociar" id="negociar">
    <div class="manual">
     <div class="fields">
      <label class="field"><span>Contrato</span><select id="contract" disabled></select></label>
      <label class="field"><span>Valor</span><input id="amount" class="num" type="number" min="0.01" step="0.01" value="1"></label>
      <label class="field"><span>Base</span><select id="basis"><option value="stake">Stake</option><option value="payout">Payout</option></select></label>
      <label class="field"><span>Duração</span><input id="duration" class="num" type="number" min="1" value="5"></label>
      <label class="field"><span>Unidade</span><select id="unit"><option value="t">Ticks</option><option value="s">Segundos</option><option value="m">Minutos</option><option value="h">Horas</option><option value="d">Dias</option></select></label>
     </div>
     <details><summary>Parâmetros avançados</summary><p class="hint">JSON opcional: barrier, barrier2, multiplier, growth_rate, limit_order, cancellation, date_expiry.</p><textarea id="extra" rows="3">{}</textarea><pre id="metadata"></pre></details>
     <div class="row"><button id="propose" class="btn ghost" disabled>Solicitar cotação</button><button id="buy" class="btn primary" disabled>Confirmar compra</button></div>
     <div id="proposal" class="quote-box">Nenhuma proposta</div>
    </div>
   </div>

   <div class="tab-pane" data-pane="carteira" id="carteira">
    <div class="pane-tools"><button id="portfolio" class="btn ghost sm" disabled>Posições</button><button id="profit" class="btn ghost sm" disabled>Lucros / perdas</button><button id="statement" class="btn ghost sm" disabled>Extrato</button></div>
    <div id="positionsList" class="hint">Conecte uma conta.</div><pre id="history"></pre>
   </div>
  </section>
 </main>

 <footer class="statusbar"><span>DERIV IA · ferramenta independente, sem vínculo oficial com a Deriv</span><span>Negociar envolve risco de perda. Nenhum retorno é garantido. Use a conta demo.</span><a href="https://app.deriv.com/" target="_blank" rel="noopener noreferrer">Abrir Deriv Trader ↗</a></footer>

 <div id="drawer" class="drawer" hidden>
  <div class="drawer-card" id="settings">
   <div class="panel-head"><h2>Configurações da Deriv</h2><div class="spacer"></div><button id="closeSettings" class="icon-btn" title="Fechar">${ic.close}</button></div>
   <form id="configForm" class="panel-body" autocomplete="off">
    <p class="hint">Crie o App ID e o token (PAT) no portal oficial de desenvolvedores da Deriv. O app descobre sozinho qual conta é demo e qual é real. Tudo fica só no arquivo .env do seu computador e o token nunca volta inteiro para a tela. Deixe o token em branco para manter o atual.</p>
    <label class="field"><span>App ID</span><input id="cfgApp" maxlength="64"></label>
    <label class="field"><span>Token</span><input id="cfgToken" type="password" maxlength="512" autocomplete="new-password"></label>
    <button id="cfgSave" type="submit" class="btn primary wide">Salvar e detectar contas</button>
    <p id="cfgStatus" class="hint"></p>
    <label class="field"><span>Conta demo</span><select id="cfgDemo"></select></label>
    <label class="field"><span>Conta real</span><select id="cfgReal"></select></label>
    <details><summary>Modo real (capital em risco)</summary><label class="field"><span>Teto por ordem</span><input id="cfgMax" class="num" type="number" min="0" step="0.01" value="0"></label><label class="check"><input id="cfgEnableReal" type="checkbox"> Habilitar modo real</label><label class="field"><span>Perda máxima por dia (robô + manual)</span><input id="cfgDaily" class="num" type="number" min="0" step="0.01" value="0"></label><label class="check"><input id="cfgSkipProof" type="checkbox"> Permitir o robô no real SEM vantagem comprovada</label><p class="hint">Sem vantagem comprovada, a expectativa de cada operação é negativa (em média perde o que o payout desconta). Exige perda máxima por dia e uma confirmação digitada a cada início. Martingale e recuperação parcial ficam bloqueados nesse modo.</p></details>
   </form>
  </div>
 </div>
</div>`;
