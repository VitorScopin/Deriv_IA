import '@fontsource-variable/inter';
import '@fontsource/jetbrains-mono/500.css';
import './style.css';
import {Client} from './client.js';
import {layout} from './layout.js';
import {realChart,predictionChart} from './charts.js';

document.querySelector('#app').innerHTML=layout;
const $=id=>document.getElementById(id);
const show=(id,text)=>{$(id).textContent=text};
const err=e=>show('notice',e.message||String(e));
const run=fn=>async(...a)=>{try{await fn(...a)}catch(e){err(e)}};
const pct=v=>v==null?'—':(v*100).toFixed(1)+'%';
const real=realChart($('realChart')),forecast=predictionChart($('predChart'));
let firstPrice=null,client,generation=0,mode='public',ready=false,currency='',account='',maxOrder=0,proposal=null,subs=[],symbolRevision=0,executing=false,uncertain=false,contractRows=[];

// ---------- servidor local ----------
async function api(path,options={}){const res=await fetch(path,{...options,headers:{'X-Deriv-Office':'1','Content-Type':'application/json',...(options.headers||{})}});const data=await res.json().catch(()=>({}));if(!res.ok)throw Error(data.detail?.[0]?.msg||data.detail||'Falha no servidor local');return data}

// ---------- estado da interface ----------
function resetProposal(){proposal=null;show('proposal','Nenhuma proposta válida');$('buy').disabled=true}
function ui(){const auth=ready&&mode!=='public';for(const id of ['portfolio','profit','statement'])$(id).disabled=!auth;for(const id of ['symbol','contract','propose'])$(id).disabled=!ready;$('buy').disabled=!auth||!proposal||executing||uncertain;$('status').dataset.on=ready?'1':''}
function clearAccount(){ready=false;currency='';account='';maxOrder=0;subs=[];uncertain=false;executing=false;contractRows=[];$('symbol').replaceChildren();$('contract').replaceChildren();show('balance','—');show('quote','—');show('quoteChg','—');firstPrice=null;show('marketTime','Sem dados');show('account','Sem conta');show('history','');show('positionsList','Conecte uma conta.');resetProposal();real.clear();ui()}
function request(payload){if(!client||!ready)throw Error('Conecte à Deriv');return client.request(payload)}
function options(el,rows,value,label){el.replaceChildren(...rows.map(r=>{const o=document.createElement('option');o.value=value(r);o.textContent=label(r);return o}))}

// ---------- mercado ----------
async function loadSymbols(){const g=generation;const m=await request({active_symbols:'brief'});if(g!==generation)return;const rows=m.active_symbols||[];options($('symbol'),rows,r=>r.underlying_symbol,r=>r.underlying_symbol_name+' · '+r.market);const saved=localStorage.getItem('symbol');if(saved&&rows.some(r=>r.underlying_symbol===saved))$('symbol').value=saved;if(rows.length)await loadSymbol()}
async function loadSymbol(){const rev=++symbolRevision;const g=generation;const symbol=$('symbol').value;localStorage.setItem('symbol',symbol);resetProposal();contractRows=[];$('contract').replaceChildren();real.clear();forecast.reset();
 const old=subs;subs=[];for(const id of old)await request({forget:id}).catch(()=>{});if(!symbol)return;
 api('/api/bot/watch',{method:'POST',body:JSON.stringify({symbol})}).catch(e=>show('predState','IA offline: '+e.message));
 const a=await request({contracts_for:symbol});if(g!==generation||rev!==symbolRevision)return;contractRows=a.contracts_for?.available||[];const types=[...new Set(contractRows.map(r=>r.contract_type).filter(Boolean))];options($('contract'),types,r=>r,r=>r);metadata();
 const h=await request({ticks_history:symbol,end:'latest',count:500,style:'ticks'}).catch(()=>null);if(g!==generation||rev!==symbolRevision)return;real.setTicks(h?.history?.times||[],h?.history?.prices||[]);firstPrice=Number(h?.history?.prices?.[0])||null;
 const c=await request({ticks_history:symbol,end:'latest',count:300,style:'candles',granularity:60,subscribe:1}).catch(()=>null);if(g!==generation||rev!==symbolRevision){if(c?.subscription?.id)void request({forget:c.subscription.id}).catch(()=>{});return}if(c){real.setCandles(c.candles||[]);if(c.subscription?.id)subs.push(c.subscription.id)}
 const t=await request({ticks:symbol,subscribe:1});if(g!==generation||rev!==symbolRevision){if(t.subscription?.id)void request({forget:t.subscription.id}).catch(()=>{});return}if(t.subscription?.id)subs.push(t.subscription.id);
}
function metadata(){show('metadata',JSON.stringify(contractRows.filter(r=>r.contract_type===$('contract').value),null,2))}
function event(m){
 if(m.msg_type==='tick'&&m.tick?.symbol===$('symbol').value){const p=Number(m.tick.quote);if(Number.isFinite(p)){real.tick(m.tick.epoch,p);show('quote',String(p));if(firstPrice){const ch=(p/firstPrice-1)*100;show('quoteChg',(ch>=0?'+':'')+ch.toFixed(3)+'%');$('quoteChg').dataset.dir=ch>=0?'up':'down'}show('marketTime',new Date(Number(m.tick.epoch)*1000).toLocaleTimeString('pt-BR'))}}
 if(m.msg_type==='ohlc'&&m.ohlc?.symbol===$('symbol').value)real.candle(m.ohlc);
 if(m.msg_type==='balance'&&m.balance){currency=m.balance.currency||'';show('balance',String(m.balance.balance)+' '+currency)}
}
for(const b of document.querySelectorAll('.seg button[data-view]'))b.onclick=()=>{for(const x of document.querySelectorAll('.seg button[data-view]'))x.classList.toggle('on',x===b);real.view(b.dataset.view)};
let predDuration=0,tfSynced=false;for(const b of document.querySelectorAll('#predTf button'))b.onclick=()=>{for(const x of document.querySelectorAll('#predTf button'))x.classList.toggle('on',x===b);predDuration=Number(b.dataset.d);forecast.reset();show('predState','Carregando…')};

// ---------- previsão da IA (servidor) ----------
async function pollPrediction(){
 const symbol=$('symbol').value;
 if(symbol){try{const d=predDuration;const s=await api('/api/predict?symbol='+encodeURIComponent(symbol)+'&duration='+d);renderTrader(s.trader);if(symbol===$('symbol').value&&d===predDuration)renderPrediction(s,d)}catch{show('predState','IA offline');show('signalInfo','Inicie o servidor local (iniciar.bat)')}}
 setTimeout(pollPrediction,1000);
}
function renderPrediction(s,dur=0){
 if(!s.ready){show('predState',s.engine==='coletando'||s.engine==='conectando'?'Aquecendo…':'Motor: '+(s.engine||'parado'));show('signal','—');show('signalInfo','Coletando histórico');return}
 forecast.update(s);
 const tg=s.target,dp=s.price<10?5:s.price<1000?3:2,fx=v=>Number(v).toFixed(dp);
 if(tg){show('tgtWhen','Preço previsto '+(dur?'em '+dur+' min':'em '+s.horizon+' ticks')+' · '+new Date(tg.epoch*1000).toLocaleTimeString('pt-BR'));show('tgtPrice',fx(tg.median));$('tgtPrice').dataset.dir=tg.change>=0?'up':'down';show('tgtChg',(tg.change>=0?'+':'')+(tg.change*100).toFixed(3)+'% vs agora');show('tgt50',fx(tg.q25)+' – '+fx(tg.q75));show('tgt80',fx(tg.low)+' – '+fx(tg.high));show('tgtHL',fx(tg.exp_high)+' / '+fx(tg.exp_low))}
 const ps=s.price_stats||{};if(ps.n){show('tgtSkill',(ps.skill>=0?'+':'')+(ps.skill*100).toFixed(1)+'% vs parado');$('tgtSkill').dataset.dir=ps.skill>0?'up':'down';show('tgtCov','faixa 80% acertou '+Math.round(ps.coverage80*100)+'%')}
 const up=s.p_up>=.5;const span=dur?dur+' min':s.horizon+' ticks';
 if(s.abstain){show('predState','IA se abstém: métodos piores que moeda');$('predState').dataset.dir='';show('signal','—');$('signal').dataset.dir='';show('signalInfo','Os métodos (ou o conjunto) erraram mais que jogar moeda. A IA não inventa direção; segue conferindo para se recuperar.')}else{
 show('predState',(up?'▲ SOBE ':'▼ DESCE ')+pct(up?s.p_up:1-s.p_up)+ ' em '+span);$('predState').dataset.dir=up?'up':'down';
 show('signal',s.direction+' '+pct(up?s.p_up:1-s.p_up));$('signal').dataset.dir=up?'up':'down';}
 if(!s.abstain)show('signalInfo','Próximos '+span+' · confiança '+pct(s.confidence)+(s.context?.regime?' · mercado '+s.context.regime:''));
 $('gaugeFill').style.width=(s.p_up*100).toFixed(1)+'%';$('gaugeFill').dataset.dir=up?'up':'down';show('gaugeText','Sobe '+pct(s.p_up));
 show('ensembleAcc','Acerto '+pct(s.ensemble.accuracy)+' · '+s.ensemble.total);
 const cx=s.context||{};const chips=[['Regime',(cx.regime||'—')+(cx.hurst!=null?' (Hurst '+cx.hurst+', ADX '+cx.adx+')':'')],['Velas',(cx.candles&&cx.candles.length)?cx.candles.join(', '):'nenhum padrão agora'],['Suporte',cx.support!=null?Number(cx.support).toFixed(s.price<10?4:2):'—'],['Resistência',cx.resistance!=null?Number(cx.resistance).toFixed(s.price<10?4:2):'—'],['Dissimilaridade',cx.di==null?'treinando árvores…':cx.di+(cx.fora_do_padrao?' · fora do padrão':' · normal')],['Meta-rotulagem',s.meta==null?'—':(s.meta_ready?Math.round(s.meta*100)+'% de chance de acertar':'aprendendo…')],['Chance calibrada',s.p_cal==null?'—':(s.p_cal*100).toFixed(1)+'% de subir'],['Árvores',(cx.arvores_treinos||0)+' treinos'],['Chance de ganhar (Sobe / Desce)',s.p_win_call==null?'—':(s.p_win_call*100).toFixed(1)+'% / '+(s.p_win_put*100).toFixed(1)+'%'],['Chance de empate (perde)',s.p_tie==null?'—':(s.p_tie*100).toFixed(2)+'%'],['Conjunto vs moeda',s.ensemble_skill?.mean==null?'avaliando…':({util:'melhor que o acaso',sem_efeito:'sem diferença comprovada do acaso',prejudicial:'pior que o acaso',avaliando:'avaliando'}[s.ensemble_status]+' ('+s.ensemble_skill.n+')')],['Métodos independentes',s.redundancy?.effective?s.redundancy.effective+' de '+s.redundancy.methods+' (o resto repete informação)':'calculando…'],['Volatilidade (HMM)',cx.volatilidade?cx.volatilidade+' ('+Math.round(cx.p_agitado*100)+'% agitado)':'calculando…'],['Mudança de comportamento',cx.desde_mudanca==null?'nenhuma detectada':'há '+cx.desde_mudanca+' previsões ('+cx.mudancas+' no total)']];
 $('context').replaceChildren(...chips.map(([k,v])=>{const e=document.createElement('div');const a=document.createElement('span');a.textContent=k;const b=document.createElement('strong');b.textContent=v;e.append(a,b);return e}));
 const box=$('methods');let lastGroup='';box.replaceChildren(...s.methods.flatMap(m=>{const els=[];if(m.group&&m.group!==lastGroup){lastGroup=m.group;const g=document.createElement('h4');g.textContent=m.group;els.push(g)}const row=document.createElement('div');row.className='method';
  const name=document.createElement('span');name.textContent=m.label;
  const bar=document.createElement('div');bar.className='mbar';const fill=document.createElement('i');fill.style.width=((m.p_up??.5)*100)+'%';fill.dataset.dir=(m.p_up??.5)>=.5?'up':'down';bar.append(fill);
  const info=document.createElement('small');const sk=m.skill||{};info.textContent='sobe '+pct(m.p_up)+' · peso '+pct(m.weight)+' · acerto '+pct(m.accuracy)+(sk.mean!=null?' · ganho vs moeda '+(sk.mean*1000).toFixed(2)+'±'+(sk.se*2580).toFixed(2)+' mnat':'');
  const st=document.createElement('em');st.className='mstatus';st.dataset.s=m.status||'avaliando';st.textContent={util:'útil',sem_efeito:'sem efeito comprovado',prejudicial:'prejudicial (excluído)',avaliando:'avaliando ('+(sk.n||0)+'/300)'}[m.status||'avaliando'];name.append(' ',st);
  row.append(name,bar,info);els.push(row);return els}));
 const d=s.digits;if(d){const dg=$('digits');dg.replaceChildren(...d.freq.map((f,i)=>{const c=document.createElement('div');c.className='digit'+(i===d.last?' last':'');const b=document.createElement('i');b.style.height=Math.min(100,f*500)+'%';const l=document.createElement('span');l.textContent=i;const v=document.createElement('small');v.textContent=(f*100).toFixed(1)+'%';c.append(v,b,l);return c}));const dt=d.test||{};show('digitTest',dt.p_value==null?'Juntando dígitos para o teste de aleatoriedade…':'Teste qui-quadrado em '+d.total+' dígitos: p = '+dt.p_value.toFixed(3)+'. '+(dt.p_value<0.01?'Há desvio da distribuição uniforme, mas confira com mais dados antes de confiar.':'Os dígitos parecem aleatórios: nenhum número sai mais que os outros de forma confiável.'))}
}

// ---------- robô automático ----------
const money=v=>(v>=0?'+':'')+Number(v||0).toFixed(2);
const STATES={parado:'Parado',preparando:'Preparando…',operando:'Operando',aguardando:'Em operação',meta:'Meta atingida',stop:'Parado pelo stop',erro:'Erro'};
let profiles=[],botFormTouched=false,cfgSkip=false;
function profileInfo(){const p=profiles.find(x=>x.id===$('botProfile').value);if(!p)return;show('botProfileInfo',p.description+' Para após '+p.max_losses+' perdas seguidas.');$('botStop').placeholder='automático: '+(Number($('botStake').value||0)*p.stop_mult).toFixed(2)}
function renderTrader(tr){
 if(!tr)return;if(!profiles.length&&tr.profiles){profiles=tr.profiles;profileInfo()}
 const s=tr.state;show('botState',STATES[s]||s);$('botState').dataset.s=s;
 $('botStart').hidden=tr.active;$('botStopBtn').hidden=!tr.active;for(const id of ['botProfile','botStake','botTarget','botStop','botMode','botDuration','botRecovery','botRecLevels','botPractice','botNoProof'])$(id).disabled=tr.active;for(const r of document.querySelectorAll('input[name=prof],input[name=acct]'))r.disabled=tr.active;
 if(tr.active&&!botFormTouched){const c=tr.config;$('botProfile').value=c.profile;$('botStake').value=c.stake;$('botTarget').value=c.target;$('botStop').value=c.stop_loss;$('botMode').value=c.mode;$('botDuration').value=String(c.duration||0);$('botRecovery').value=c.recovery||'nenhuma';$('botRecLevels').value=String(c.recovery_levels||2);syncRadios()}
 show('botProfit',money(tr.profit)+' '+(tr.currency||''));$('botProfit').dataset.dir=tr.profit>0?'up':tr.profit<0?'down':'';
 show('botTrades',String(tr.trades));show('botWins',tr.trades?tr.wins+' ('+Math.round(tr.wins/tr.trades*100)+'%)':'—');
 const goal=tr.config?.target||0;show('botProgress',goal?Math.max(0,Math.round(tr.profit/goal*100))+'%':'—');$('botBar').style.width=Math.max(0,Math.min(100,goal?tr.profit/goal*100:0))+'%';
 const oc=tr.open_contract;show('botOpenShort',oc?(oc.type==='CALL'?'▲ ':'▼ ')+oc.stake:'—');$('botOpenShort').dataset.dir=oc?(oc.type==='CALL'?'up':'down'):'';show('botOpen',oc?'Em aberto: '+(oc.type==='CALL'?'SOBE':'DESCE')+' '+oc.stake+' (IA '+Math.round(oc.p*100)+'%)':(tr.reason||''));
 const cn=tr.connection||{};if(cn.state==='reconectando'){const off=cn.offline_since?Math.round(Date.now()/1000-cn.offline_since):0;const nx=cn.next_retry_at?Math.max(0,Math.round(cn.next_retry_at-Date.now()/1000)):0;show('notice','Conexão com a Deriv caiu há '+off+' s. Reconectando sozinho (próxima tentativa em '+nx+' s). O robô não abre operações até voltar.');$('notice').dataset.warn='1'}else if(cn.state==='erro'&&cn.error){show('notice','Não dá para reconectar: '+cn.error+'. Confira o App ID e o token nas Configurações.');$('notice').dataset.warn='1'}else if($('notice').dataset.warn){show('notice','Conectado'+(cn.reconnects?' (reconectou '+cn.reconnects+'× sozinho nesta execução)':'')+'.');delete $('notice').dataset.warn}
 const sg=tr.signal||{};if(tr.active&&sg.p!=null){show('botSignal',(sg.source?'['+sg.source+'] ':'')+sg.direction+' '+(sg.p*100).toFixed(1)+'%'+(sg.p_win!=null?' · ganhar '+(sg.p_win*100).toFixed(1)+'% vs empate '+(sg.breakeven*100).toFixed(1)+'%':'')+(sg.need!=null?' · força mín. '+(sg.need*100).toFixed(1)+'%':'')+' · mais forte que '+Math.round((sg.rank||0)*100)+'% dos recentes'+(sg.meta_ready&&sg.meta!=null?' · meta '+Math.round(sg.meta*100)+'%':'')+(sg.ood?' · fora do padrão':'')+(tr.proof?(tr.proof.ok?' · vantagem comprovada':' · sem vantagem comprovada'):''));$('botSignal').dataset.dir=sg.direction==='SOBE'?'up':'down';show('botWhy',sg.reason||'')}else if(!tr.active){show('botSignal','—');$('botSignal').dataset.dir='';show('botWhy','Inicie o robô para ver por que ele entra ou espera.')}
 {const b=tr.blocks||{};const tot=Object.values(b).reduce((x,y)=>x+y,0);const el=$('botBlocks');if(el){el.hidden=false;el.textContent=(tot?'Por que não entrou nesta sessão ('+tot+' sinais): '+Object.entries(b).map(([k,v])=>k+' '+Math.round(v/tot*100)+'%').join(' · ')+' · ':'')+'versão do servidor '+(tr.version||'?')}}
 if(tr.active&&tr.market)show('botWhy',tr.market+'. O robô espera o mercado voltar a cotar.');
 if(tr.active&&tr.config&&!tfSynced){tfSynced=true;const d=Number(tr.config.duration||0);const btn=document.querySelector('#predTf button[data-d="'+d+'"]');if(btn&&predDuration!==d)btn.click()}if(!tr.active)tfSynced=false;
 real.setTrades(tr.config?.symbol===$('symbol').value?(tr.history||[]):[],tr.config?.symbol===$('symbol').value?tr.open_contract:null);
 reportTick(tr);
 const ol=$('botLog');ol.replaceChildren(...[...(tr.log||[])].map(e=>{const li=document.createElement('li');const tm=document.createElement('time');tm.textContent=new Date(e.t*1000).toLocaleTimeString('pt-BR');li.append(tm,document.createTextNode(e.msg));return li}));
}
$('botProfile').onchange=()=>{botFormTouched=true;profileInfo()};$('botStake').oninput=()=>{botFormTouched=true;profileInfo()};
$('botForm').onsubmit=run(async ev=>{ev?.preventDefault?.();const body={mode:$('botMode').value,symbol:$('symbol').value,profile:$('botProfile').value,stake:Number($('botStake').value),target:Number($('botTarget').value),stop_loss:Number($('botStop').value)||0,duration:Number($('botDuration').value),recovery:$('botRecovery').value,recovery_levels:Number($('botRecLevels').value),practice:$('botPractice').checked&&$('botMode').value==='demo'};if(body.practice===false&&$('botPractice').checked&&body.mode!=='demo')$('botPractice').checked=false;
 if(body.recovery==='martingale_curto'&&!confirm('Martingale curto aumenta o valor depois de perdas (até 4x a base). Ele não cria vantagem: sem vantagem real, troca várias perdas pequenas por algumas grandes. O stop de perda continua valendo. Continuar?'))return;
 if(!body.symbol)throw Error('Conecte e escolha um ativo antes de iniciar o robô');
 const msg='Iniciar o robô na conta '+(body.mode==='real'?'REAL (dinheiro de verdade)':'DEMO')+'?\nAtivo: '+body.symbol+'\nPerfil: '+body.profile+'\nValor base: '+body.stake+'\nMeta: +'+body.target+'\nStop: '+(body.stop_loss||'automático')+'\nDuração: '+(body.duration?body.duration+' min':'ticks')+'\n\nO robô compra sozinho até a meta ou o stop.';
 if(!confirm(msg))return;
 body.accept_unproven=false;if($('botNoProof').checked&&body.mode==='demo')body.accept_unproven=true;
 if(body.mode==='real'&&$('botNoProof').checked&&!cfgSkip)throw Error('Para desligar a prova no real, marque antes "Operar sem vantagem comprovada" e a perda máxima por dia nas Configurações');
 if(body.mode==='real'&&cfgSkip&&$('botNoProof').checked){const v=prompt('Se a validação ainda não demonstrou vantagem, o robô só opera no real com sua confirmação.\nDigite SEM PROVA para operar mesmo assim, ou deixe vazio para exigir a prova.');if(v===null)return;body.accept_unproven=v.trim().toUpperCase()==='SEM PROVA'}
 if(body.mode==='real'&&prompt('Para confirmar o modo REAL, digite REAL')!=='REAL')return;
 botFormTouched=false;renderTrader(await api('/api/trader/start',{method:'POST',body:JSON.stringify(body)}));show('notice','Robô iniciado. Acompanhe o registro no painel.')});
$('botStopBtn').onclick=run(async()=>{renderTrader(await api('/api/trader/stop',{method:'POST'}))});
api('/api/trader/status').then(renderTrader).catch(()=>{});

// ---------- relatório da sessão ----------
let currentReport=null,lastReportKey='',lastReportId=null;
const dt=e=>e?new Date(e*1000).toLocaleString('pt-BR'):'—';
const hms=e=>e?new Date(e*1000).toLocaleTimeString('pt-BR'):'—';
const dur=s=>{s=Math.max(0,Math.round(s||0));const h=Math.floor(s/3600),m=Math.floor(s%3600/60);return (h?h+'h ':'')+m+'min '+(s%60)+'s'};
async function loadSessions(select){try{const rows=await api('/api/trader/sessions');const sel=$('repSelect');const keep=select??sel.value;sel.replaceChildren(new Option('Sessão atual (ao vivo)',''),...rows.map(r=>new Option('#'+r.id+' · '+dt(r.started_at)+' · '+r.mode+' · '+money(r.profit),String(r.id))));sel.value=keep??'';await loadReport()}catch{}}
async function loadReport(){const id=$('repSelect').value;try{renderReport(await api('/api/trader/report'+(id?'?session_id='+id:'')))}catch(e){show('repHead',e.message)}}
function renderReport(r){currentReport=r;if(!r||!r.summary){show('repHead','Nenhuma sessão ainda.');return}
 const s=r.summary,c=r.config,cur=r.currency||'';
 const end={meta:'meta atingida',stop:'parou pelo stop',erro:'parou por erro',parado:'parado por você'}[r.end_state]||'em andamento';
 show('repHead',(r.id?'Sessão #'+r.id+' · ':'Sessão atual · ')+dt(r.started_at)+' até '+dt(r.ended_at)+' ('+dur(r.duration_s)+') · conta '+(r.account||'—')+' ('+c.mode+') · '+c.symbol+' · perfil '+c.profile_label+' · base '+c.stake+' · meta +'+c.target+' · stop -'+c.stop_loss+' · '+c.duration_label+' · '+end+(r.end_reason?' ('+r.end_reason+')':''));
 const tiles=[['RESULTADO',money(s.profit)+' '+cur,s.profit>0?'up':s.profit<0?'down':''],['OPERAÇÕES',String(s.trades)],['ACERTO',s.win_rate==null?'—':Math.round(s.win_rate*100)+'% ('+s.wins+'/'+s.trades+')'],['RETORNO',s.roi==null?'—':(s.roi*100).toFixed(1)+'%'],['MAIOR QUEDA','-'+Number(s.max_drawdown||0).toFixed(2)],['CONFIANÇA MÉDIA',s.avg_confidence==null?'—':Math.round(s.avg_confidence*100)+'%'],['MELHOR',s.best==null?'—':money(s.best)],['PIOR',s.worst==null?'—':money(s.worst)],['TOTAL APOSTADO',Number(s.staked||0).toFixed(2)],['SOBE',s.by_direction.SOBE.wins+'/'+s.by_direction.SOBE.trades+' · '+money(s.by_direction.SOBE.profit)],['DESCE',s.by_direction.DESCE.wins+'/'+s.by_direction.DESCE.trades+' · '+money(s.by_direction.DESCE.profit)],['META',s.target_reached?'Atingida':'Não atingida',s.target_reached?'up':''],['COM VALOR FIXO',s.flat_profit==null?'—':money(s.flat_profit)],['EFEITO DA RECUPERAÇÃO',s.recovery_effect==null?'—':money(s.recovery_effect),s.recovery_effect>0?'up':s.recovery_effect<0?'down':''],['CHANCE PREVISTA × EMPATE',s.avg_p_win==null?'—':(s.avg_p_win*100).toFixed(1)+'% × '+((s.avg_breakeven||0)*100).toFixed(1)+'%']];
 $('repTiles').replaceChildren(...tileEls([...tiles,...riskTiles(s.risk)]));
 let acc=0;$('repTable').tBodies[0].replaceChildren(...r.trades.map((x,i)=>{acc+=x.profit;const tr=document.createElement('tr');const cells=[i+1,hms(x.entry_epoch||x.buy_time),x.direction==='CALL'?'▲ SOBE':'▼ DESCE',x.duration,Number(x.stake).toFixed(2),Math.round(x.p*100)+'%',x.entry_spot??'—',hms(x.exit_epoch),x.exit_spot??'—',money(x.profit),money(acc)];cells.forEach((v,j)=>{const td=document.createElement('td');td.textContent=v;if(j===9||j===10)td.className=(j===9?x.profit:acc)>0?'up':'down';if(j===2)td.className=x.direction==='CALL'?'up':'down';tr.append(td)});return tr}));
}
function reportTick(tr){
 if(tr.report_id&&tr.report_id!==lastReportId){const first=lastReportId===null;lastReportId=tr.report_id;loadSessions(first?undefined:String(tr.report_id));if(!first){show('notice','Sessão encerrada: '+(tr.reason||'')+'. Veja o relatório.');openTab('relatorio')}return}
 if(lastReportId===null)lastReportId=tr.report_id||0;
 const key=JSON.stringify([tr.trades,tr.profit,tr.state]);if($('repSelect').value===''&&key!==lastReportKey){lastReportKey=key;loadReport()}
}
$('repSelect').onchange=()=>loadReport();
$('repCsv').onclick=()=>{const r=currentReport;if(!r?.trades)return;const head=['n','entrada','direcao','duracao','valor','prob_ia','preco_entrada','saida','preco_saida','resultado'];const rows=r.trades.map((x,i)=>[i+1,new Date((x.entry_epoch||x.buy_time)*1000).toISOString(),x.direction,x.duration,x.stake,x.p,x.entry_spot??'',x.exit_epoch?new Date(x.exit_epoch*1000).toISOString():'',x.exit_spot??'',x.profit]);const csv=[head,...rows].map(l=>l.join(';')).join('\n');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\ufeff'+csv],{type:'text/csv'}));a.download='relatorio-sessao'+(r.id?'-'+r.id:'')+'.csv';a.click();URL.revokeObjectURL(a.href)};
$('repPrint').onclick=()=>window.print();
loadSessions();

// ---------- conexão ----------
async function connect(){if(executing)throw Error('Aguarde a resposta da ordem');const g=++generation;client?.close();clearAccount();mode=$('mode').value;show('environment',mode==='public'?'Público':mode==='demo'?'Demonstrativo':'REAL');document.body.dataset.mode=mode;show('status','Conectando');let url='wss://api.derivws.com/trading/v1/options/ws/public';
 if(mode!=='public'){const data=await api('/api/session/'+mode,{method:'POST'}).catch(e=>{show('status','Offline');throw Error(e.message||'Falha de autenticação')});if(g!==generation)return;url=data.url;account=data.account;maxOrder=data.max_order;show('account',account)}
 if(g!==generation)return;client=new Client(url,m=>{if(g===generation)event(m)},async online=>{if(g!==generation)return;ready=online;show('status',online?'Conectado':'Offline');if(!online){resetProposal();ui();return}ui();try{if(mode!=='public'){await request({balance:1,subscribe:1});await portfolio()}await loadSymbols();show('notice','Sessão '+(mode==='public'?'pública':mode)+' conectada.')}catch(e){err(e)}});
}
$('connect').onclick=run(connect);
$('disconnect').onclick=()=>{if(executing)return;generation++;client?.close();clearAccount();show('status','Offline')};
$('mode').onchange=()=>{if(executing){$('mode').value=mode;return}$('disconnect').click();show('environment','Desconectado');document.body.dataset.mode='public'};
$('symbol').onchange=run(loadSymbol);$('contract').onchange=()=>{metadata();resetProposal()};
for(const id of ['amount','basis','duration','unit','extra'])$(id).oninput=resetProposal;

// ---------- negociação manual ----------
const fingerprint=()=>JSON.stringify(['amount','basis','contract','duration','unit','extra'].map(id=>$(id).value));
$('propose').onclick=run(async()=>{resetProposal();const g=generation;const revision=symbolRevision;const amount=Number($('amount').value);if(!Number.isFinite(amount)||amount<=0)throw Error('Valor inválido');const extras=JSON.parse($('extra').value);const allowed=['barrier','barrier2','multiplier','growth_rate','limit_order','cancellation','date_expiry'];if(!extras||Array.isArray(extras)||typeof extras!=='object'||Object.keys(extras).some(k=>!allowed.includes(k)))throw Error('Parâmetro avançado não permitido');
 if(mode!=='public'&&!currency)throw Error('Moeda da conta indisponível');const payload={proposal:1,amount,basis:$('basis').value,contract_type:$('contract').value,currency:currency||'USD',underlying_symbol:$('symbol').value,...extras};if($('duration').value){payload.duration=Number($('duration').value);payload.duration_unit=$('unit').value}
 const fp=fingerprint();const r=await request(payload);if(g!==generation||revision!==symbolRevision||fp!==fingerprint())return;
 proposal={...r.proposal,at:Date.now(),g,description:r.proposal?.longcode||payload.contract_type};show('proposal',proposal.description+' | Custo: '+proposal.ask_price+' | Payout: '+proposal.payout+' '+payload.currency);ui();
});
$('buy').onclick=run(async()=>{if(!proposal||mode==='public'||executing||uncertain||proposal.g!==generation||Date.now()-proposal.at>15000){resetProposal();throw Error('Solicite nova cotação')}const p=proposal,price=Number(p.ask_price);if(!p.id||!Number.isFinite(price)||price<=0)throw Error('Cotação inválida');if(mode==='real'&&price>maxOrder)throw Error('Compra excede teto configurado');if(!confirm('Conta '+mode.toUpperCase()+' '+account+'\n'+p.description+'\nCusto máximo: '+price+' '+currency+'\nConfirmar compra?'))return;resetProposal();await execute({buy:p.id,price})});
async function execute(payload){if(executing||uncertain||mode==='public')throw Error('Execução bloqueada');executing=true;ui();try{const r=await request(payload);show('notice','Resposta Deriv: '+JSON.stringify(r[r.msg_type]||r));await portfolio()}catch(e){uncertain=true;throw Error(e.message+' | Execução bloqueada até verificar a carteira e reconectar.')}finally{executing=false;ui()}}
async function portfolio(){const r=await request({portfolio:1});const rows=r.portfolio?.contracts||[];const target=$('positionsList');target.replaceChildren();if(!rows.length)target.textContent='Nenhuma posição aberta.';for(const c of rows){const row=document.createElement('div');row.className='position';const info=document.createElement('span');info.textContent=(c.underlying_symbol||'Contrato')+' #'+c.contract_id+' · '+(c.contract_type||'')+' · '+(c.buy_price??'');row.append(info);for(const [name,action] of [['Detalhes','details'],['Vender','sell'],['Cancelar','cancel'],['Atualizar limites','update']]){const b=document.createElement('button');b.className='secondary';b.textContent=name;b.onclick=run(async()=>{if(action==='details'){const m=await request({proposal_open_contract:1,contract_id:c.contract_id});show('history',JSON.stringify(m.proposal_open_contract,null,2));return}let payload;if(action==='sell')payload={sell:c.contract_id,price:0};if(action==='cancel')payload={cancel:c.contract_id};if(action==='update'){const text=prompt('JSON de limit_order (stop_loss, take_profit)');if(text===null)return;const limits=JSON.parse(text);if(!limits||typeof limits!=='object'||Object.keys(limits).some(k=>!['stop_loss','take_profit'].includes(k)))throw Error('Limites inválidos');payload={contract_update:1,contract_id:c.contract_id,limit_order:limits}}if(confirm(mode.toUpperCase()+' '+account+' — '+name+' contrato #'+c.contract_id+'?'))await execute(payload)});row.append(b)}target.append(row)}}
$('portfolio').onclick=run(portfolio);$('profit').onclick=run(async()=>show('history',JSON.stringify((await request({profit_table:1,limit:50})).profit_table,null,2)));$('statement').onclick=run(async()=>show('history',JSON.stringify((await request({statement:1,limit:50})).statement,null,2)));

// ---------- configurações ----------
let cfgLoaded=false;
function accountOptions(el,accounts,type,current){const rows=accounts.filter(a=>a.account_type===type);if(current&&!rows.some(a=>a.account_id===current))rows.unshift({account_id:current,currency:'',balance:null,status:''});el.replaceChildren(...(rows.length?rows:[{account_id:'',none:true}]).map(a=>{const o=document.createElement('option');o.value=a.account_id;o.textContent=a.none?'Nenhuma encontrada':a.account_id+(a.currency?' · '+a.currency:'')+(a.balance!=null?' · saldo '+a.balance:'')+(a.status&&a.status!=='active'?' · inativa':'');return o}));el.value=current||(rows[0]?.account_id??'')}
function fillConfig(c){$('cfgApp').value=c.app_id||'';$('cfgToken').value='';$('cfgToken').placeholder=c.token?'Salvo ('+c.token+')':'Não configurado';$('cfgMax').value=c.real_max_order||0;$('cfgEnableReal').checked=!!c.enable_real;$('cfgDaily').value=c.daily_max_loss||0;$('cfgSkipProof').checked=!!c.real_skip_proof;cfgSkip=!!c.real_skip_proof;accountOptions($('cfgDemo'),c.accounts||[],'demo',c.demo_account);accountOptions($('cfgReal'),c.accounts||[],'real',c.real_account);cfgLoaded=true;show('cfgStatus',c.detect_error||(c.accounts?.length?'Contas detectadas: '+c.accounts.length+'.':''))}
async function loadConfig(){try{let c=await api('/api/config');if(c.app_id&&c.token)c=await api('/api/config/detect',{method:'POST'});fillConfig(c)}catch(e){show('cfgStatus','Servidor local indisponível: '+e.message)}}
async function saveConfig(extra={}){$('cfgSave').disabled=true;show('cfgStatus','Salvando e consultando a Deriv...');try{const c=await api('/api/config',{method:'POST',body:JSON.stringify({app_id:$('cfgApp').value,token:$('cfgToken').value,enable_real:$('cfgEnableReal').checked,real_max_order:Number($('cfgMax').value)||0,real_skip_proof:$('cfgSkipProof').checked,daily_max_loss:Number($('cfgDaily').value)||0,...extra})});fillConfig(c);if(!c.detect_error)show('cfgStatus','Salvo. '+(c.accounts?.length?'Contas detectadas: '+c.accounts.length+'. ':'')+'Conecte de novo para usar os novos dados.')}catch(e){show('cfgStatus',e.message)}finally{$('cfgSave').disabled=false}}
$('configForm').onsubmit=ev=>{ev.preventDefault();if($('cfgEnableReal').checked&&!confirm('Habilitar o modo REAL? Ordens reais podem gerar perdas.'))return;if($('cfgSkipProof').checked&&!cfgSkip&&!confirm('Permitir o robô na conta REAL sem vantagem comprovada? A validação ainda não mostrou que a IA ganha do payout: o esperado é perder dinheiro aos poucos.'))return;saveConfig()};
$('cfgDemo').onchange=()=>cfgLoaded&&saveConfig({demo_account:$('cfgDemo').value});
$('cfgReal').onchange=()=>cfgLoaded&&saveConfig({real_account:$('cfgReal').value});

// ---------- navegação: abas, configurações, seletores ----------
for(const b of document.querySelectorAll('.tab'))b.onclick=()=>{for(const x of document.querySelectorAll('.tab'))x.classList.toggle('on',x===b);for(const p of document.querySelectorAll('.tab-pane'))p.classList.toggle('on',p.dataset.pane===b.dataset.tab)};
const openTab=name=>document.querySelector('.tab[data-tab="'+name+'"]')?.click();
const drawer=$('drawer');$('openSettings').onclick=()=>{drawer.hidden=false};$('closeSettings').onclick=()=>{drawer.hidden=true};drawer.onclick=e=>{if(e.target===drawer)drawer.hidden=true};document.addEventListener('keydown',e=>{if(e.key==='Escape')drawer.hidden=true});
function syncRadios(){for(const r of document.querySelectorAll('input[name=prof]'))r.checked=r.value===$('botProfile').value;for(const r of document.querySelectorAll('input[name=acct]'))r.checked=r.value===$('botMode').value}
for(const r of document.querySelectorAll('input[name=prof]'))r.onchange=()=>{$('botProfile').value=r.value;$('botProfile').onchange()};
for(const r of document.querySelectorAll('input[name=acct]'))r.onchange=()=>{$('botMode').value=r.value};

loadConfig();ui();pollPrediction();
connect().catch(err); // abre já no mercado público

// ---- backtest com o histórico salvo ----
function btRender(r){const cur=currency||'';const tiles=[['RESULTADO',money(r.profit)+' '+cur,r.profit>0?'up':r.profit<0?'down':''],['OPERAÇÕES',String(r.trades)],['ACERTO',r.win_rate==null?'—':Math.round(r.win_rate*100)+'% ('+r.wins+'/'+(r.wins+r.losses)+')'],['EMPATE DO PAYOUT',Math.round(r.breakeven*1000)/10+'%'],['MAIOR QUEDA','-'+Number(r.max_drawdown||0).toFixed(2)],['ACERTO DA IA',r.ensemble_accuracy==null?'—':(r.ensemble_accuracy*100).toFixed(1)+'% em '+r.predictions]];
 const rnd=r.random||{};tiles.push(['ALEATÓRIO (MESMAS ENTRADAS)',money(rnd.profit)+(rnd.win_rate==null?'':' · '+Math.round(rnd.win_rate*100)+'%'),rnd.profit>0?'up':rnd.profit<0?'down':'']);
 $('btTiles').replaceChildren(...tileEls([...tiles,...riskTiles(r.risk)]));
 const rec=r.recovery||[];$('btRec').hidden=!rec.length||!r.trades;$('btRec').querySelector('tbody').replaceChildren(...rec.map(x=>{const tr=document.createElement('tr');[x.label,money(x.profit),'-'+x.max_drawdown.toFixed(2),x.max_stake.toFixed(2),money(x.worst_trade),String(x.cycles_lost)].forEach((v,i)=>{const td=document.createElement('td');td.textContent=v;if(i)td.className='r';if(i===1)td.dataset.dir=x.profit>0?'up':x.profit<0?'down':'';tr.append(td)});return tr}));
 if(rec.length&&r.trades){const base=rec[0];const better=rec.slice(1).filter(x=>x.profit>base.profit);show('btRecNote','Repete as mesmas '+r.trades+' operações com cada técnica (sem stop). '+(better.length?'Aqui '+better.map(x=>x.label.split(':')[0]).join(', ')+' terminou melhor, mas com quedas maiores; ':'Nenhuma técnica melhorou o resultado aqui; ')+'sem vantagem da IA, recuperação não muda a expectativa, só o tamanho das perdas.')}else show('btRecNote','');
 const cal=r.calibration||{};$('btCalib').textContent=cal.n?('Calibração em '+cal.n+' previsões (a chance prevista bate com o acerto real?): '+(cal.bins||[]).map(b=>b.range+': previu '+(b.predicted*100).toFixed(1)+'%, acertou '+(b.actual*100).toFixed(1)+'% ('+b.n+')').join(' · ')+'. Brier '+cal.brier.toFixed(4)+' (moeda: 0,25). '):'';$('btCalib').textContent+=(r.rules||'')+(r.payout_source?' Payout: '+r.payout_source+'.':'');
 const eq=r.equity||[];const svg=$('btCurve');svg.replaceChildren();if(eq.length>1){const vs=eq.map(p=>p.value);const lo=Math.min(0,...vs),hi=Math.max(0,...vs),W=600,H=90;const y=v=>H-4-(v-lo)/((hi-lo)||1)*(H-8);const pts=vs.map((v,i)=>(i/(vs.length-1)*W).toFixed(1)+','+y(v).toFixed(1)).join(' ');const ns='http://www.w3.org/2000/svg';const z=document.createElementNS(ns,'line');z.setAttribute('x1',0);z.setAttribute('x2',W);z.setAttribute('y1',y(0));z.setAttribute('y2',y(0));z.setAttribute('class','zero');const pl=document.createElementNS(ns,'polyline');pl.setAttribute('points',pts);pl.dataset.dir=r.profit>=0?'up':'down';svg.append(z,pl)}
 const sk=Object.entries(r.skipped||{}).map(([k,v])=>v+'× '+k).join(' · ');
 show('btHead',(r.timeframe==='velas'?'Operações de '+r.horizon+' vela(s)':'Operações de '+r.horizon+' ticks')+' em '+r.points+' pontos do histórico, perfil '+r.profile+', payout '+Math.round(r.payout*100)+'% ('+r.seconds+' s). '+(r.trades?'':'Nenhuma entrada: o perfil não achou sinal forte o bastante. ')+(sk?'Mais esperou por: '+sk+'.':'')+riskVerdict(r.risk))}
$('btRun').onclick=async()=>{const b=$('btRun');b.disabled=true;show('btHead','Rodando o backtest com o histórico salvo… pode levar até um minuto.');try{const r=await api('/api/backtest',{method:'POST',body:JSON.stringify({symbol:$('symbol').value||'R_100',profile:$('botProfile').value,recovery_levels:Number($('botRecLevels').value),duration:Number($('botDuration').value),stake:Number($('botStake').value)||1,payout:$('btPayout').value?Number($('btPayout').value)/100:null})});btRender(r)}catch(e){show('btHead',e.message)}finally{b.disabled=false}};

function riskTiles(r){if(!r||!r.n)return[];const pv=r.p_value;return[['FATOR DE LUCRO',r.profit_factor==null?'—':r.profit_factor.toFixed(2)],['EXPECTATIVA / OP.',money(r.expectancy)],['PERDAS SEGUIDAS (MÁX.)',String(r.max_loss_streak)],['KELLY',r.kelly==null?'—':(r.kelly<=0?'0% (não apostar)':(pv!=null&&pv>=0.05?'0% (vantagem não comprovada)':(r.kelly*100/2).toFixed(1)+'% da banca (meio Kelly)'))],['CHANCE DE SER SORTE',pv==null?'—':(pv*100).toFixed(1)+'%',pv!=null&&pv<0.05?'up':''],['BLOCOS POSITIVOS',r.folds?r.folds_positive+' de '+r.folds.length:'poucas operações',r.folds?(r.folds_positive===r.folds.length?'up':r.folds_positive<=r.folds.length/2?'down':''):'']]}
function riskVerdict(r){if(!r||!r.n)return'';const pv=r.p_value;if(pv==null)return'';if(pv>=0.05)return' Veredito: o resultado é compatível com sorte (chance de ser sorte '+(pv*100).toFixed(0)+'%). Não há vantagem comprovada.';return' Veredito: acerto acima do empate com só '+(pv*100).toFixed(1)+'% de chance de ser sorte'+(r.folds&&r.folds_positive<r.folds.length?', mas nem todos os blocos de tempo foram positivos':'')+'. Ainda assim, confirme na demo.'}
function tileEls(list){return list.map(([k,v,d])=>{const e=document.createElement('div');const a=document.createElement('span');a.textContent=k;const b=document.createElement('strong');b.textContent=v;if(d)b.dataset.dir=d;e.append(a,b);return e})}

// ---- busca de vantagem em todos os ativos e prazos ----
let scanTimer=null;
function scanRender(s){const done=s.done||0,total=s.total||0;
 if(s.running)show('scanHead','Testando '+done+' de '+total+' combinações… cada uma leva uns 30 s.');
 else if(!total)show('scanHead','');
 else{const ok=(s.results||[]).filter(r=>r.proof?.ok).length;show('scanHead',ok?ok+' combinação(ões) passaram na prova, no perfil '+s.profile+'. Confirme na conta demo antes de qualquer coisa.':'Nenhuma combinação passou na prova. A IA não encontrou vantagem real nesses ativos e prazos, então o mais seguro é não operar com dinheiro real.')}
 const tb=$('scanTable');tb.hidden=!(s.results||[]).length;const body=tb.querySelector('tbody');
 body.replaceChildren(...(s.results||[]).map(r=>{const tr=document.createElement('tr');const pf=r.proof||{};const cells=[r.symbol,r.duration?r.duration+' min':'ticks',r.skipped?'—':String(r.trades),r.win_rate==null?'—':Math.round(r.win_rate*100)+'%',r.skipped?'—':money(r.profit),pf.p_adjusted==null?'—':(pf.p_adjusted*100).toFixed(1)+'%',pf.folds_positive==null?'—':pf.folds_positive+'/4',r.skipped?r.skipped:(pf.ok?'✓ comprovada':'✗ não')];
  cells.forEach((v,i)=>{const td=document.createElement('td');td.textContent=v;if(i>=2&&i<=6)td.className='r';if(i===7)td.dataset.dir=pf.ok?'up':'down';if(i===4&&!r.skipped)td.dataset.dir=r.profit>0?'up':r.profit<0?'down':'';tr.append(td)});
  const td=document.createElement('td');if(pf.ok){const b=document.createElement('button');b.className='btn ghost sm';b.textContent='Usar';b.onclick=()=>{if([...$('symbol').options].some(o=>o.value===r.symbol)){$('symbol').value=r.symbol;$('symbol').dispatchEvent(new Event('change'))}$('botDuration').value=String(r.duration);botFormTouched=true};td.append(b)}tr.append(td);return tr}))}
async function scanPoll(){try{const s=await api('/api/scan');scanRender(s);$('scanRun').disabled=s.running;if(!s.running){clearInterval(scanTimer);scanTimer=null}}catch{}}
$('scanRun').onclick=async()=>{try{const s=await api('/api/scan',{method:'POST',body:JSON.stringify({profile:$('botProfile').value,payout:$('btPayout').value?Number($('btPayout').value)/100:null})});scanRender(s);$('scanRun').disabled=true;if(!scanTimer)scanTimer=setInterval(scanPoll,2000)}catch(e){show('scanHead',e.message)}};
scanPoll();

// ---- livro de sinais prospectivo ----
async function pollLedger(){const sym=$('symbol').value;if(!sym)return;const dur=Number($('botDuration').value);try{const r=await api('/api/ledger?symbol='+encodeURIComponent(sym)+'&duration='+dur);renderLedger(r)}catch{}}
function renderLedger(r){const q=r.qualified||{};const lab=r.spec?.startsWith('m')?r.spec.slice(1)+' min':r.spec?.slice(1)+' ticks';
 show('ledVerdict',(r.verdict_text||'Sem dados')+' — '+r.symbol+', '+lab);$('ledVerdict').dataset.v=r.verdict||'sem_dados';
 const tiles=[['SINAIS CONFERIDOS',String(r.n||0)],['ACERTO (TODOS)',r.win_rate==null?'—':(r.win_rate*100).toFixed(1)+'%'],['EMPATES',String(r.ties??0)],['BRIER (MODELO / BASE)',r.brier==null?'—':r.brier.toFixed(4)+' / '+r.brier_base.toFixed(4),r.brier!=null&&r.brier<r.brier_base?'up':''],['ACIMA DO EMPATE',String(q.n||0)],['ACERTO NELES',q.win_rate==null?'—':(q.win_rate*100).toFixed(1)+'% ['+(q.win_ci[0]*100).toFixed(1)+'–'+(q.win_ci[1]*100).toFixed(1)+']'],['EMPATE DO PAYOUT',q.breakeven==null?'—':(q.breakeven*100).toFixed(1)+'%'],['VALOR ESPERADO / 1',q.ev_per_unit==null?'—':money(q.ev_per_unit)+(q.ev_ci?' ['+q.ev_ci[0].toFixed(3)+'; '+q.ev_ci[1].toFixed(3)+']':''),q.ev_per_unit>0?'up':q.ev_per_unit<0?'down':''],['CHANCE DE SER SORTE',q.p_adjusted==null?'—':(q.p_adjusted*100).toFixed(2)+'% (corrigida por '+r.tests+' teste(s))']];
 $('ledTiles').replaceChildren(...tileEls(tiles));
 const body=$('ledCal').querySelector('tbody');body.replaceChildren(...(r.calibration||[]).map(b=>{const tr=document.createElement('tr');[b.range,String(b.n),(b.predicted*100).toFixed(1)+'%',(b.actual*100).toFixed(1)+'%','['+(b.ci[0]*100).toFixed(1)+'–'+(b.ci[1]*100).toFixed(1)+']',(b.predicted>=b.ci[0]&&b.predicted<=b.ci[1])?'calibrado':'fora do intervalo'].forEach((v,i)=>{const td=document.createElement('td');td.textContent=v;if(i&&i<5)td.className='r';if(i===5)td.dataset.dir=v==='calibrado'?'up':'down';tr.append(td)});return tr}));$('ledCal').hidden=!(r.calibration||[]).length}
setInterval(pollLedger,30000);setTimeout(pollLedger,3000);$('botDuration').addEventListener('change',pollLedger);

// ---------- prazos aceitos pela Deriv no ativo (Forex não aceita ticks, por exemplo) ----------
let limitsFor='',limitsTimer=0;
async function loadLimits(){const sym=$('symbol').value;clearTimeout(limitsTimer);if(!sym)return;let r;try{r=await api('/api/limits?symbol='+encodeURIComponent(sym))}catch{r=null}
 if(sym!==$('symbol').value)return;const ok=r?.allowed;const hint=$('botDurHint');
 if(!Array.isArray(ok)){limitsFor='';for(const o of $('botDuration').options)o.disabled=false;limitsTimer=setTimeout(loadLimits,20000);hint.hidden=true;return}
 limitsFor=sym;for(const o of $('botDuration').options)o.disabled=!ok.includes(Number(o.value));
 const cur=Number($('botDuration').value);if(!ok.includes(cur)&&ok.length&&!$('botDuration').disabled){$('botDuration').value=String(ok.includes(15)&&cur>0?15:ok[0]);pollLedger()}
 const msgs=[];if(!ok.length)msgs.push(r.limits?.error||'A Deriv não oferece Sobe/Desce com os prazos do robô neste ativo.');else if(!ok.includes(0))msgs.push('Este ativo não aceita prazo em ticks na Deriv. Prazos aceitos: '+ok.map(d=>d+' min').join(', ')+'.');
 if(r.market)msgs.push(r.market+'.');hint.textContent=msgs.join(' ');hint.hidden=!msgs.length}
$('symbol').addEventListener('change',()=>setTimeout(loadLimits,1500));setTimeout(loadLimits,4000);setInterval(()=>{if(!limitsFor||limitsFor!==$('symbol').value)loadLimits()},30000);
