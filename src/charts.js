import {createChart,LineSeries,AreaSeries,CandlestickSeries,LineStyle,ColorType,createSeriesMarkers} from 'lightweight-charts';

const C={bg:'#0d1522',grid:'#1a2636',text:'#8fa1b8',real:'#4fd1c5',pred:'#f6c453',band:'rgba(246,196,83,.55)',up:'#34d399',down:'#f87171'};
const fmtTime=t=>new Date(t*1000).toLocaleTimeString('pt-BR');
function base(el){
 const chart=createChart(el,{autoSize:true,layout:{background:{type:ColorType.Solid,color:C.bg},textColor:C.text,fontFamily:'Inter,system-ui,sans-serif',attributionLogo:false},
  grid:{vertLines:{color:C.grid},horzLines:{color:C.grid}},rightPriceScale:{borderColor:C.grid},
  timeScale:{borderColor:C.grid,timeVisible:true,secondsVisible:true,rightOffset:4,tickMarkFormatter:t=>fmtTime(t).slice(0,5)},
  localization:{timeFormatter:fmtTime,locale:'pt-BR'},crosshair:{mode:0}});
 return chart;
}
// pontos com tempo estritamente crescente (exigência da biblioteca)
const clean=rows=>{const out=[];for(const r of rows){if(!out.length||r.time>out.at(-1).time)out.push(r);else if(r.time===out.at(-1).time)out[out.length-1]=r}return out};

export function realChart(el){
 const chart=base(el);
 const line=chart.addSeries(AreaSeries,{lineColor:C.real,topColor:'rgba(79,209,197,.28)',bottomColor:'rgba(79,209,197,0)',lineWidth:2,priceLineColor:C.real});
 const candles=chart.addSeries(CandlestickSeries,{upColor:C.up,downColor:C.down,borderVisible:false,wickUpColor:C.up,wickDownColor:C.down,visible:false});
 let last=0,lastCandle=0;
 return {
  view(v){line.applyOptions({visible:v==='ticks'});candles.applyOptions({visible:v==='candles'});chart.timeScale().fitContent()},
  setTicks(times,prices){const d=clean(times.map((t,i)=>({time:Number(t),value:Number(prices[i])})));line.setData(d);last=d.at(-1)?.time||0;chart.timeScale().fitContent()},
  tick(t,p){t=Number(t);if(t<last)return;last=t;line.update({time:t,value:Number(p)})},
  setCandles(rows){const d=clean(rows.map(c=>({time:Number(c.epoch),open:+c.open,high:+c.high,low:+c.low,close:+c.close})));candles.setData(d);lastCandle=d.at(-1)?.time||0},
  candle(c){const t=Number(c.open_time??c.epoch);if(t<lastCandle)return;lastCandle=t;candles.update({time:t,open:+c.open,high:+c.high,low:+c.low,close:+c.close})},
  clear(){line.setData([]);candles.setData([]);last=lastCandle=0}
 };
}

export function predictionChart(el){
 const chart=base(el);
 const real=chart.addSeries(LineSeries,{color:C.real,lineWidth:2,priceLineVisible:false});
 const hi=chart.addSeries(LineSeries,{color:C.band,lineWidth:1,lineStyle:LineStyle.Dashed,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
 const lo=chart.addSeries(LineSeries,{color:C.band,lineWidth:1,lineStyle:LineStyle.Dashed,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
 const pred=chart.addSeries(LineSeries,{color:C.pred,lineWidth:3,lineStyle:LineStyle.Solid,priceLineVisible:false,title:'IA'});
 const markers=createSeriesMarkers(real,[]);
 let paused=false;el.addEventListener('pointerdown',()=>{paused=true});el.addEventListener('dblclick',()=>{paused=false});
 return {
  update(s){
   const recent=clean((s.recent||[]).slice(-120).map(r=>({time:r.epoch,value:r.quote})));
   real.setData(recent);
   const lastPt=recent.at(-1);
   if(lastPt&&s.path?.length){
    const p=clean([{time:lastPt.time,value:lastPt.value},...s.path.map(x=>({time:x.epoch,value:x.value}))]);
    pred.setData(p);
    hi.setData(clean([{time:lastPt.time,value:lastPt.value},...s.path.map(x=>({time:x.epoch,value:x.high}))]));
    lo.setData(clean([{time:lastPt.time,value:lastPt.value},...s.path.map(x=>({time:x.epoch,value:x.low}))]));
    pred.applyOptions({color:s.p_up>=.5?C.up:C.down});
   }else{pred.setData([]);hi.setData([]);lo.setData([])}
   const first=recent[0]?.time||0;
   markers.setMarkers((s.results||[]).filter(r=>r.epoch>=first).slice(-30).map(r=>({time:r.epoch,position:r.p_up>=.5?'belowBar':'aboveBar',shape:r.p_up>=.5?'arrowUp':'arrowDown',color:r.hit?C.up:C.down,size:.6})));
   if(recent.length&&!paused)chart.timeScale().fitContent();
  },
  reset(){paused=false;real.setData([]);pred.setData([]);hi.setData([]);lo.setData([]);markers.setMarkers([])}
 };
}
