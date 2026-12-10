import {createChart,LineSeries,AreaSeries,CandlestickSeries,LineStyle,ColorType,createSeriesMarkers} from 'lightweight-charts';

const C={bg:'rgba(0,0,0,0)',grid:'rgba(255,255,255,.04)',text:'#6f7a8a',real:'#4c8dff',pred:'#f0b90b',band:'rgba(240,185,11,.55)',up:'#0ecb81',down:'#f6465d'};
const fmtTime=t=>new Date(t*1000).toLocaleTimeString('pt-BR');
function base(el){
 const chart=createChart(el,{autoSize:true,layout:{background:{type:ColorType.Solid,color:C.bg},textColor:C.text,fontFamily:'"JetBrains Mono",ui-monospace,monospace',fontSize:11,attributionLogo:false},
  grid:{vertLines:{color:C.grid},horzLines:{color:C.grid}},rightPriceScale:{borderColor:C.grid},
  timeScale:{borderColor:C.grid,timeVisible:true,secondsVisible:true,rightOffset:4,tickMarkFormatter:t=>fmtTime(t).slice(0,5)},
  localization:{timeFormatter:fmtTime,locale:'pt-BR'},crosshair:{mode:0,vertLine:{color:'rgba(240,185,11,.35)',labelBackgroundColor:'#1b222d'},horzLine:{color:'rgba(240,185,11,.35)',labelBackgroundColor:'#1b222d'}}});
 return chart;
}
// pontos com tempo estritamente crescente (exigência da biblioteca)
const clean=rows=>{const out=[];for(const r of rows){if(!out.length||r.time>out.at(-1).time)out.push(r);else if(r.time===out.at(-1).time)out[out.length-1]=r}return out};

export function realChart(el){
 const chart=base(el);
 const line=chart.addSeries(AreaSeries,{lineColor:C.real,topColor:'rgba(76,141,255,.22)',bottomColor:'rgba(76,141,255,0)',lineWidth:2,priceLineColor:C.real});
 const candles=chart.addSeries(CandlestickSeries,{upColor:C.up,downColor:C.down,borderVisible:false,wickUpColor:C.up,wickDownColor:C.down,visible:false});
 let last=0,lastCandle=0,times=[],ctimes=[],entryLines=[];
 const lineMarks=createSeriesMarkers(line,[]),candleMarks=createSeriesMarkers(candles,[]);
 const snap=(arr,t)=>{if(!arr.length||t==null)return null;let lo=0,hi=arr.length-1;if(t<=arr[0])return arr[0];if(t>=arr[hi])return arr[hi];while(hi-lo>1){const m=(lo+hi)>>1;arr[m]<=t?lo=m:hi=m}return t-arr[lo]<=arr[hi]-t?arr[lo]:arr[hi]};
 let trades=[],open=null;
 function drawTrades(){
  for(const [s,l] of entryLines)s.removePriceLine(l);entryLines=[];
  const build=(arr,g)=>{const m=[];const f=t=>g?Math.floor(t/g)*g:t;
   for(const x of trades){if(x.entry_epoch==null)continue;const up=x.direction==='CALL';const te=snap(arr,f(x.entry_epoch));if(te!=null)m.push({time:te,position:up?'belowBar':'aboveBar',shape:up?'arrowUp':'arrowDown',color:'#a78bfa',text:(up?'▲ ':'▼ ')+x.stake});
    if(x.profit!=null&&x.exit_epoch!=null){const tx=snap(arr,f(x.exit_epoch));if(tx!=null)m.push({time:tx,position:'inBar',shape:'circle',color:x.profit>0?C.up:C.down,text:(x.profit>0?'+':'')+Number(x.profit).toFixed(2)})}}
   return m.sort((a,b)=>a.time-b.time)};
  lineMarks.setMarkers(build(times,0));candleMarks.setMarkers(build(ctimes,60));
  if(open?.entry_spot!=null)for(const s of [line,candles]){const up=open.type==='CALL';entryLines.push([s,s.createPriceLine({price:Number(open.entry_spot),color:'#a78bfa',lineWidth:2,lineStyle:LineStyle.Dashed,axisLabelVisible:true,title:'Robô '+(up?'SOBE':'DESCE')+' em aberto'})])}
 }
 return {
  setTrades(list,openContract){const key=JSON.stringify([list.map(x=>[x.contract_id,x.profit]),openContract?.contract_id]);if(key===this._k)return;this._k=key;trades=list||[];open=openContract;drawTrades()},
  view(v){line.applyOptions({visible:v==='ticks'});candles.applyOptions({visible:v==='candles'});chart.timeScale().fitContent()},
  setTicks(ts,prices){const d=clean(ts.map((t,i)=>({time:Number(t),value:Number(prices[i])})));line.setData(d);times=d.map(x=>x.time);last=d.at(-1)?.time||0;drawTrades();chart.timeScale().fitContent()},
  tick(t,p){t=Number(t);if(t<last)return;if(t>last)times.push(t);last=t;line.update({time:t,value:Number(p)})},
  setCandles(rows){const d=clean(rows.map(c=>({time:Number(c.epoch),open:+c.open,high:+c.high,low:+c.low,close:+c.close})));candles.setData(d);ctimes=d.map(x=>x.time);lastCandle=d.at(-1)?.time||0;drawTrades()},
  candle(c){const t=Number(c.open_time??c.epoch);if(t<lastCandle)return;if(t>lastCandle)ctimes.push(t);lastCandle=t;candles.update({time:t,open:+c.open,high:+c.high,low:+c.low,close:+c.close})},
  clear(){line.setData([]);candles.setData([]);last=lastCandle=0;times=[];ctimes=[];this._k=null;lineMarks.setMarkers([]);candleMarks.setMarkers([])}
 };
}

export function predictionChart(el){
 const chart=base(el);
 const real=chart.addSeries(LineSeries,{color:C.real,lineWidth:2,priceLineVisible:false});
 const opt=(color,style,width=1)=>({color,lineWidth:width,lineStyle:style,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
 const hi=chart.addSeries(LineSeries,opt('rgba(240,185,11,.35)',LineStyle.Dashed));
 const lo=chart.addSeries(LineSeries,opt('rgba(240,185,11,.35)',LineStyle.Dashed));
 const q75=chart.addSeries(LineSeries,opt('rgba(240,185,11,.7)',LineStyle.Dotted,2));
 const q25=chart.addSeries(LineSeries,opt('rgba(240,185,11,.7)',LineStyle.Dotted,2));
 const scen=[0,1,2].map(()=>chart.addSeries(LineSeries,opt('rgba(167,139,250,.45)',LineStyle.Solid)));
 const pred=chart.addSeries(LineSeries,{color:C.pred,lineWidth:3,priceLineVisible:false,lastValueVisible:false});
 const markers=createSeriesMarkers(real,[]);
 let paused=false,targetLine=null;el.addEventListener('pointerdown',()=>{paused=true});el.addEventListener('dblclick',()=>{paused=false});
 const all=[pred,hi,lo,q25,q75,...scen];
 return {
  update(s){
   const recent=clean((s.recent||[]).slice(-120).map(r=>({time:r.epoch,value:r.quote})));
   real.setData(recent);
   const lastPt=recent.at(-1);
   if(targetLine){pred.removePriceLine(targetLine);targetLine=null}
   if(lastPt&&s.path?.length){
    const from=[{time:lastPt.time,value:lastPt.value}];
    const line=k=>clean([...from,...s.path.map(x=>({time:x.epoch,value:x[k]}))]);
    pred.setData(line('value'));hi.setData(line('high'));lo.setData(line('low'));q75.setData(line('q75'));q25.setData(line('q25'));
    scen.forEach((ser,i)=>{const sc=s.scenarios?.[i];ser.setData(sc?clean([...from,...sc.map(x=>({time:x.epoch,value:x.value}))]):[])});
    const up=s.target?s.target.median>=lastPt.value:s.p_up>=.5;
    pred.applyOptions({color:up?C.up:C.down});
    if(s.target)targetLine=pred.createPriceLine({price:s.target.median,color:up?C.up:C.down,lineWidth:1,lineStyle:LineStyle.SparseDotted,axisLabelVisible:true,title:'alvo'});
   }else for(const x of all)x.setData([]);
   const first=recent[0]?.time||0;
   markers.setMarkers((s.results||[]).filter(r=>r.epoch>=first).slice(-30).map(r=>({time:r.epoch,position:r.p_up>=.5?'belowBar':'aboveBar',shape:r.p_up>=.5?'arrowUp':'arrowDown',color:r.hit?C.up:C.down,size:.6})));
   if(recent.length&&!paused){const endT=s.path?.at(-1)?.epoch||lastPt.time;const span=Math.max(1,endT-lastPt.time);const back=recent[Math.max(0,recent.length-16)].time;const from=Math.min(back,lastPt.time-span*3);const fromPt=recent.find(r=>r.time>=from)?.time??recent[0].time;try{chart.timeScale().setVisibleRange({from:fromPt,to:endT})}catch{chart.timeScale().fitContent()}}
  },
  reset(){paused=false;real.setData([]);for(const x of all)x.setData([]);markers.setMarkers([]);if(targetLine){pred.removePriceLine(targetLine);targetLine=null}}
 };
}
