/* Standalone Home Assistant card. No external requests or dependencies. */
const TAG = 'huawei-battery-monitor-card';
const labels = {available:'Verfügbar',partial:'Teilweise verfügbar',identity_unconfirmed:'Identität offen',no_data:'Keine Daten',sources_disabled:'Quellen deaktiviert',no_sources:'Keine Quellen'};
const good = s => s && !['unknown','unavailable',''].includes(s.state);
const value = s => good(s) ? `${s.state}${s.attributes.unit_of_measurement ? ' '+s.attributes.unit_of_measurement : ''}` : '–';
function collect(states) {
  const groups = new Map(), archive = new Map();
  for (const s of Object.values(states)) {
    const a = s.attributes || {};
    if (a.huawei_bat_metric === 'historical_delta' && a.historical === true && a.serial_number) archive.set(a.serial_number,s);
    if (!a.huawei_bat_slot || !a.huawei_bat_metric) continue;
    if (!groups.has(a.huawei_bat_slot)) groups.set(a.huawei_bat_slot,{key:a.huawei_bat_slot,inverter:a.inverter,tower:a.tower,pack:a.pack,metrics:{}});
    groups.get(a.huawei_bat_slot).metrics[a.huawei_bat_metric]=s;
  }
  return {packs:[...groups.values()].sort((a,b)=>String(a.inverter).localeCompare(String(b.inverter)) || a.tower-b.tower || a.pack-b.pack),archive};
}
class HuaweiBatteryMonitorCard extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});this.selected=null;}
  setConfig(config){this.config={title:'Huawei LUNA – Batterie Monitor',show_archive:true,...config};this.render();}
  set hass(hass){
    const relevant=Object.values(hass.states).filter(s=>s.attributes?.huawei_bat_slot||s.attributes?.huawei_bat_metric==='historical_delta');
    const changed=!this._relevant||relevant.length!==this._relevant.length||relevant.some((s,i)=>s!==this._relevant[i]);
    this._hass=hass;this._relevant=relevant;if(changed)this.render();
  }
  static getStubConfig(){return {title:'Huawei LUNA – Batterie Monitor',show_archive:true};}
  static getConfigElement(){return document.createElement('huawei-battery-monitor-card-editor');}
  getCardSize(){return 8;}
  getGridOptions(){return {columns:12,min_columns:6,rows:'auto'};}
  render(){
    if(!this.config||!this._hass)return;
    const {packs,archive}=collect(this._hass.states);
    const root=this.shadowRoot;
    const el=(tag,txt,cls,parent)=>{const n=document.createElement(tag);if(txt!==undefined)n.textContent=txt;if(cls)n.className=cls;if(parent)parent.append(n);return n;};
    root.replaceChildren();const style=el('style',undefined,'',root);style.textContent=`
      ha-card{display:block;padding:18px;color:var(--primary-text-color);box-sizing:border-box} h2,h3,p{margin:0 0 10px} h2{font-size:21px} h3{font-size:15px} .sub{color:var(--secondary-text-color);font-size:12px} .towers{display:grid;grid-template-columns:repeat(auto-fit,minmax(176px,1fr));gap:12px;margin:15px 0}.tower,.detail{border:1px solid var(--divider-color);border-radius:12px;padding:12px;min-width:0} .pack{width:100%;text-align:left;padding:10px;margin:5px 0;background:var(--secondary-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:8px;cursor:pointer;font:inherit}.pack.selected{border:2px solid var(--primary-color);padding:9px}.line{display:flex;justify-content:space-between;gap:4px;flex-wrap:wrap}.bar{height:8px;background:var(--divider-color);border-radius:6px;overflow:hidden;margin:6px 0}.fill{height:100%;background:var(--primary-color)}.ok{color:var(--success-color,#29966c)}.warn{color:var(--warning-color,#d99025)}.details{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:12px 0}.metric{padding:8px;background:var(--secondary-background-color);border-radius:7px;overflow-wrap:anywhere}.metric strong{display:block;margin-top:4px}.cells{display:grid;grid-template-columns:repeat(auto-fit,minmax(61px,1fr));gap:5px}.cell{border:1px solid var(--divider-color);border-radius:6px;padding:7px;text-align:center;font-size:12px}.cell strong{display:block}.empty{color:var(--secondary-text-color)} button:focus-visible{outline:2px solid var(--primary-color)} .section{margin-top:15px} .arch{background:var(--secondary-background-color);padding:10px;border-radius:8px;margin-top:12px}.click{cursor:pointer;border:0;background:none;color:var(--primary-color);text-align:left;padding:0;font:inherit}`;
    const card=el('ha-card',undefined,'',root);el('h2',this.config.title,'',card);
    const online=packs.filter(p=>good(p.metrics.serial_number)).length;
    el('p',`${packs.length} Batteriepositionen · ${online} mit aktuell bestätigter Seriennummer`, 'sub',card);
    if(!packs.length){el('p','Keine Batteriepositionen erkannt. Integration Huawei Battery Monitor prüfen.','warn',card);return;}
    if(!packs.some(p=>p.key===this.selected))this.selected=packs[0].key;
    const towers=el('div',undefined,'towers',card), towerMap=new Map();
    for(const p of packs){
      const tk=`${p.inverter}|${p.tower}`;let t=towerMap.get(tk);
      if(!t){t=el('section',undefined,'tower',towers);el('h3',`Turm ${p.tower}`,'',t);el('p',p.inverter,'sub',t);towerMap.set(tk,t);}
      const m=p.metrics, b=el('button',undefined,'pack'+(p.key===this.selected?' selected':''),t);b.type='button';b.setAttribute('aria-pressed',String(p.key===this.selected));b.onclick=()=>{this.selected=p.key;this.render();};
      const l=el('div',undefined,'line',b);el('strong',`Pack ${p.pack}`,'',l);el('strong',value(m.soc),'',l);
      const n=good(m.soc)?Number(m.soc.state):NaN;const bar=el('div',undefined,'bar',b);const fill=el('div',undefined,'fill',bar);fill.style.width=`${Number.isFinite(n)?Math.max(0,Math.min(100,n)):0}%`;
      el('div',`${value(m.voltage)} · ${value(m.power)}`,'sub',b);el('div',labels[m.source_status?.state]||'Keine Daten',m.source_status?.state==='available'?'ok':'warn',b);
    }
    const p=packs.find(x=>x.key===this.selected),m=p.metrics,d=el('section',undefined,'detail',card);
    el('h3',`Turm ${p.tower} · Pack ${p.pack} · ${p.inverter}`,'',d);el('p',`Seriennummer: ${value(m.serial_number)}`,'sub',d);
    const details=el('div',undefined,'details',d);
    for(const [k,label] of Object.entries({soc:'Ladezustand',voltage:'Packspannung',current:'Packstrom',power:'Packleistung',temperature_min:'Temperatur min.',temperature_max:'Temperatur max.',temperature_spread:'Temperaturdifferenz',firmware_version:'Firmware',working_status:'Betriebsstatus',total_charge:'Ladeenergie',total_discharge:'Entladeenergie',soh_calibration_status:'SOH-Kalibrierstatus'})){
      const box=el('div',undefined,'metric',details);el('span',label,'sub',box);const s=m[k];if(s){const b=el('button',value(s),'click',box);b.type='button';b.onclick=()=>this.dispatchEvent(new CustomEvent('hass-more-info',{detail:{entityId:s.entity_id},bubbles:true,composed:true}));}else el('strong','–','empty',box);
    }
    el('h3','Einzelzellspannungen – live','section',d);
    el('p','Noch kein bestätigter Modbus-Datenzugriff für die 16 Einzelzellen.','warn',d);
    const grid=el('div',undefined,'cells',d);for(let i=1;i<=16;i++){const c=el('div',undefined,'cell empty',grid);el('span',`Z${String(i).padStart(2,'0')}`,'',c);el('strong','–','',c);}
    const sn=good(m.serial_number)?m.serial_number.state:null, a=sn?archive.get(sn):null;
    if(this.config.show_archive&&a){const hist=el('div',undefined,'arch',d);el('h3','Historische Zellmessung – nicht live','',hist);el('p',a.attributes.sample_time_utc||'Zeit unbekannt','sub',hist);const cells=a.attributes.cells_mv;if(Array.isArray(cells)&&cells.length===16){el('p',`Differenz: ${value(a)}`,'',hist);const g=el('div',undefined,'cells',hist);cells.forEach((v,i)=>{const c=el('div',undefined,'cell',g);el('span',`Z${i+1}`,'',c);el('strong',`${v} mV`,'',c);});}else el('p','Keine eindeutige letzte Archivmessung.','warn',hist);}
    else if(this.config.show_archive)el('p','Kein zugeordnetes Zellarchiv für dieses Modul.','sub section',d);
  }
}
class HuaweiBatteryMonitorCardEditor extends HTMLElement{
  constructor(){super();this.attachShadow({mode:'open'});}
  setConfig(c){this.config={...c};this.render();}
  set hass(h){this._hass=h;}
  render(){if(!this.config)return;const r=this.shadowRoot;r.replaceChildren();const l=document.createElement('label');l.textContent='Titel ';const i=document.createElement('input');i.value=this.config.title||'Huawei LUNA – Batterie Monitor';i.onchange=()=>this.change('title',i.value);l.append(i);r.append(l,document.createElement('br'));const l2=document.createElement('label');const ch=document.createElement('input');ch.type='checkbox';ch.checked=this.config.show_archive!==false;ch.onchange=()=>this.change('show_archive',ch.checked);l2.append(ch,document.createTextNode(' Historisches Zellarchiv anzeigen'));r.append(l2);}
  change(k,v){this.config={...this.config,[k]:v};this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:this.config},bubbles:true,composed:true}));}
}
if(!customElements.get(TAG))customElements.define(TAG,HuaweiBatteryMonitorCard);
if(!customElements.get(TAG+'-editor'))customElements.define(TAG+'-editor',HuaweiBatteryMonitorCardEditor);
window.customCards=window.customCards||[];
if(!window.customCards.some(c=>c.type===TAG))window.customCards.push({type:TAG,name:'Huawei Battery Monitor',description:'Automatische Batterieübersicht mit Packdaten und Zellarchiv',preview:true});
