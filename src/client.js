export class Client {
  constructor(url, onEvent, onState) {
    this.ws=new WebSocket(url);this.pending=new Map();this.seq=0;
    this.ws.onopen=()=>{this.timer=setInterval(()=>{if(this.ws.readyState===1)this.ws.send(JSON.stringify({ping:1}))},25000);onState(true)};
    this.ws.onmessage=e=>{let m;try{m=JSON.parse(e.data)}catch{return}
      const p=this.pending.get(m.req_id);
      if(p){clearTimeout(p.timer);this.pending.delete(m.req_id);m.error?p.reject(Error(m.error.message||'Erro Deriv')):p.resolve(m)}
      if(!m.error)onEvent(m)
    };
    this.ws.onerror=()=>this.ws.close();
    this.ws.onclose=()=>{clearInterval(this.timer);for(const p of this.pending.values()){clearTimeout(p.timer);p.reject(Error('Conexão encerrada. Confira posições antes de repetir qualquer ordem.'))}this.pending.clear();onState(false)};
  }
  request(payload){if(this.ws.readyState!==1)return Promise.reject(Error('Sem conexão'));const req_id=++this.seq;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.pending.delete(req_id);reject(Error('Tempo esgotado. Consulte posições antes de repetir ordens.'))},15000);this.pending.set(req_id,{resolve,reject,timer});try{this.ws.send(JSON.stringify({...payload,req_id}))}catch(e){clearTimeout(timer);this.pending.delete(req_id);reject(e)}})}
  close(){this.ws.close()}
}
