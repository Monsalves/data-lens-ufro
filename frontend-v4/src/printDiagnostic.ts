import {orientationLabel} from './orientation.ts';
import {CATALOG,PILLARS,STATES,RECOMMENDATION_TYPE_LABELS,EVIDENCE_CONFIDENCE_LABELS,counts,fmt,type Report,type Recommendation,type Scan} from './model.ts';
import {type RecommendationResult} from './services.ts';
import {metricView} from './metrics.ts';
import {morrisOpazoLogo} from './assets/morrisOpazoLogo.ts';

const esc=(v:unknown)=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]??c));
const tones=['#0972d3','#d8a54d','#8495ab','#d7e0ea'];
const stateTone:Record<string,string>={MEASURED:'measured',PARTIALLY_MEASURED:'partial',NOT_MEASURED:'missing',NOT_APPLICABLE:'na'};
const priorityName={high:'Alta',medium:'Media',low:'Baja',undetermined:'Sin determinar'};
const number=(n:number)=>fmt(n);
const section=(n:string,title:string,subtitle:string)=>'<div class="section-heading"><span>'+n+'</span><div><h2>'+esc(title)+'</h2><p>'+esc(subtitle)+'</p></div></div>';
const segments=(c:ReturnType<typeof counts>)=>[c.measured,c.partial,c.missing,c.na];
const stacked=(c:ReturnType<typeof counts>)=>'<svg class="stacked" viewBox="0 0 300 10" preserveAspectRatio="none" role="img" aria-label="'+esc(segments(c).join(' / '))+'"><rect width="300" height="10" fill="#edf1f5"/>'+segments(c).map((n,i)=>'<rect x="'+(c.total?segments(c).slice(0,i).reduce((a,b)=>a+b,0)/c.total*300:0)+'" width="'+(c.total?n/c.total*300:0)+'" height="10" fill="'+tones[i]+'"/>').join('')+'</svg>';
const dateText=(s:string)=>{const d=new Date(s);return Number.isNaN(d.getTime())?s:new Intl.DateTimeFormat('es-CL',{dateStyle:'medium',timeStyle:'short',timeZone:'UTC'}).format(d)+' UTC'};
export function renderDiagnostic(report:Report,recs:Recommendation[],name:string,source:string,scope:string,aiStatus:Scan['aiStatus'],recommendationLimitations:string[]=[],execution?:RecommendationResult){
 const c=counts(report.measurements);
 const states=['Medidas','Parciales','No medidas','No aplican'];
 const observed=c.measured+c.partial;
 const sorted=[...recs].sort((a,b)=>['high','medium','low','undetermined'].indexOf(a.priority)-['high','medium','low','undetermined'].indexOf(b.priority));
 const pillars=PILLARS.map((pillar,i)=>({pillar,ms:report.measurements.filter(m=>CATALOG.find(x=>x[0]===m.measurement_id)?.[1]===i)}));
 const ringLength=2*Math.PI*48;
 let offset=0;
 const ring=segments(c).map((n,i)=>{const len=c.total?n/c.total*ringLength:0;const pos=offset;offset+=len;return len>0?'<circle cx="60" cy="60" r="48" fill="none" stroke="'+tones[i]+'" stroke-width="12" stroke-dasharray="'+len+' '+ringLength+'" stroke-dashoffset="'+(-pos)+'" transform="rotate(-90 60 60)"/>':''}).join('');
 const donut='<svg viewBox="0 0 120 120" class="donut" role="img" aria-label="Mediciones con evidencia total o parcial"><circle cx="60" cy="60" r="48" fill="none" stroke="#edf1f5" stroke-width="12"/>'+ring+'<text x="60" y="58" text-anchor="middle" fill="#0f141a" font-size="24" font-weight="700">'+number(observed)+'/'+number(c.total)+'</text><text x="60" y="74" text-anchor="middle" fill="#4e6074" font-size="9">con evidencia</text></svg>';
 const legend=states.map((s,i)=>'<div class="legend-item"><svg width="10" height="10"><rect width="10" height="10" rx="2" fill="'+tones[i]+'"/></svg><span>'+s+'</span><b>'+number(segments(c)[i])+'</b></div>').join('');
 const pillarChart=pillars.map(({pillar,ms})=>{const pc=counts(ms);return '<div class="pillar-row"><span>'+esc(pillar)+'</span>'+stacked(pc)+'<b>'+pc.measured+'/'+pc.total+'</b></div>'}).join('');
 const priorityChart=['high','medium','low','undetermined'].map(p=>{const n=sorted.filter(r=>r.priority===p).length;return '<div class="priority-line"><span>'+priorityName[p as keyof typeof priorityName]+'</span><svg viewBox="0 0 180 8" preserveAspectRatio="none" role="img" aria-label="'+n+'"><rect width="180" height="8" fill="#edf1f5"/><rect width="'+(recs.length?n/recs.length*180:0)+'" height="8" fill="'+({high:'#b3261e',medium:'#d8a54d',low:'#8495ab'}[p]??'#b7c4d2')+'"/></svg><b>'+n+'</b></div>'}).join('');
 const reportStatus=execution?.status==='partial'?'Parcial':execution?.status==='cancelled'?'Cancelada':execution?.status==='limit_reached'?'Límite alcanzado':({disabled:'No generada',pending:'Pendiente o en curso',completed:'Completada',error:'Fallida'})[aiStatus];
 const statusMessage=execution?.status==='cancelled'?'La generación fue cancelada.':execution?.status==='limit_reached'?'La generación alcanzó un límite.':aiStatus==='completed'?'No se generaron recomendaciones para el alcance. Esto no acredita cumplimiento.':aiStatus==='pending'?'Generación pendiente o en curso.':aiStatus==='error'?'No fue posible finalizar la generación.':'No se han generado recomendaciones.';
 const highlights=sorted.slice(0,3).map((r,i)=>'<div class="highlight"><span class="highlight-no">'+String(i+1).padStart(2,'0')+'</span><div><b>'+esc(r.action)+'</b><small>'+esc(priorityName[r.priority])+' · '+esc(r.measurement_refs.join(', '))+'</small></div></div>').join('');
 const rows=pillars.map(({pillar,ms})=>{if(!ms.length)return '';const pc=counts(ms);return '<div class="pillar-heading"><h3>'+esc(pillar)+'</h3><span>'+pc.measured+' medidas · '+pc.total+' consideradas</span></div><table><thead><tr><th style="width:34%">Medición</th><th style="width:19%">Estado</th><th>Resultados observados</th></tr></thead><tbody>'+ms.map(m=>{const view=metricView(m,report);return '<tr><td><b>'+esc(CATALOG.find(x=>x[0]===m.measurement_id)?.[2]??m.title)+'</b><small>'+esc(m.measurement_id)+'</small></td><td><span class="state '+(stateTone[m.status]??'missing')+'">'+esc(STATES[m.status])+'</span></td><td><dl class="facts">'+view.stats.map(s=>'<div><dt>'+esc(s.label)+'</dt><dd>'+esc(s.value==null?'No disponible':fmt(s.value))+'</dd></div>').join('')+'</dl>'+(!view.stats.length?'<small>Sin valores resumidos.</small>':'')+'</td></tr>'}).join('')+'</tbody></table>'}).join('');
 const actions=sorted.map((r,i)=>'<article class="recommendation"><div class="rec-top"><span class="rec-number">R'+String(i+1).padStart(2,'0')+'</span><span class="priority '+r.priority+'">Prioridad '+esc(priorityName[r.priority])+'</span><small>'+esc(r.origin==='illustrative'?'Ilustrativa':'IA')+(r.type?' · '+esc(RECOMMENDATION_TYPE_LABELS[r.type]):'')+(r.evidence_confidence?' · Evidencia: '+esc(EVIDENCE_CONFIDENCE_LABELS[r.evidence_confidence]):'')+' · '+esc(r.measurement_refs.join(', '))+'</small></div><h3>'+esc(r.action)+'</h3><div class="rec-columns"><div><h4>Hallazgo</h4><p>'+esc(r.finding)+'</p></div><div><h4>Fundamento</h4><p>'+esc(r.rationale??r.reason)+'</p></div></div>'+(r.expected_benefit?'<h4>Beneficio esperado</h4><p>'+esc(r.expected_benefit)+'</p>':'')+(r.conditions?.length?'<h4>Condiciones</h4><ul>'+r.conditions.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'')+(r.limitations?.length?'<h4>Limitaciones de la recomendación</h4><ul>'+r.limitations.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'')+'<p class="rec-assets"><b>Activos vinculados:</b> '+esc(r.resource_refs.map(id=>report.resources.find(x=>x.resource_id===id)?.name??id).join(', ')||'Sin referencias')+'</p>'+((r.practices??[]).length?'<div class="references"><h4>Referencias documentales</h4>'+(r.practices??[]).map(p=>'<small>'+esc(p.title)+'<br>'+esc(p.url)+'</small>').join('')+'</div>':'')+'</article>').join('');
 const ledger=execution?.evidence_ledger;
 const ledgerSummary=ledger?{models:ledger.models,stages:ledger.stages,coverage:ledger.coverage,verification:ledger.verification,synthesis:ledger.synthesis,document_selection:ledger.document_selection,exclusions:ledger.exclusions}:null;
 const ledgerHtml=ledgerSummary?'<section class="ledger"><h2>Trazabilidad Evidence-First</h2><p>Configuración y resultados de etapas registrados en el Evidence Ledger.</p><pre>'+esc(JSON.stringify(ledgerSummary,null,2))+'</pre></section>':'';
 const configuredModels=execution?.orientation==='evidence_first'?'<div><dt>Modelos por etapa</dt><dd>Investigador: '+esc(execution.investigator_model_id??execution.model_id??'No informado')+' · Sintetizador: '+esc(execution.synthesizer_model_id??ledger?.models?.synthesizer??'Predeterminado del servicio')+' · Verificador: '+esc(execution.verifier_model_id??ledger?.models?.verifier??'Predeterminado del servicio')+'</dd></div>':'';
 const css=`
  @page {
   size:A4; margin:13mm 14mm 16mm;
   @bottom-right { content:counter(page) "/" counter(pages); color:#5d7188; font:9pt Arial,sans-serif; }
  }
  :root {
   --ink:#0f141a; --muted:#4e6074; --line:#d7e0ea; --surface:#f6f8fb;
   --nav:#161d26; --blue:#0972d3; --blue-ink:#075aaa; --blue-tint:#eef5fd;
   --amber:#85560f; --amber-tint:#fff4e2; --red:#b3261e; --red-tint:#fdf1f0; --radius:8px;
  }
  *{box-sizing:border-box}html{background:#eef2f6}
  body{font:11px/1.5 "Open Sans",Arial,sans-serif;color:var(--ink);max-width:900px;margin:20px auto;padding:28px 34px;background:#fff}
  h1,h2,h3,h4,p{margin:0}
  h1{font-size:28px;line-height:1.2;letter-spacing:-.02em;overflow-wrap:anywhere}
  h2{font-size:17px;line-height:1.3}h3{font-size:13px}h4{font-size:11px;margin-bottom:3px}
  p{margin:4px 0}small{display:block;font-size:10px;line-height:1.45;color:var(--muted);overflow-wrap:anywhere}
  .toolbar{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:16px;color:var(--muted)}
  .toolbar button{border:1px solid var(--blue);border-radius:20px;padding:7px 12px;background:var(--blue);color:#fff;font:inherit;font-weight:600;cursor:pointer}
  .toolbar .secondary{background:#fff;color:var(--blue-ink)}
  .masthead{display:flex;align-items:center;justify-content:space-between;gap:16px;background:var(--nav);color:#fff;padding:12px 16px;border-radius:var(--radius)}
  .brand{display:flex;gap:14px;align-items:center;flex-wrap:wrap}.brand img{display:block;width:145px;height:auto}
  .brand-name{padding-inline-start:14px;border-inline-start:1px solid #667383;font-size:15px;font-weight:700}
  .eyebrow{font-size:9px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:var(--blue-ink)}
  .masthead .eyebrow,.masthead small{color:#e0e7ef}.doc-type{text-align:right}
  .hero{padding:16px 0 10px}.hero p{color:var(--muted)}
  .meta{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 16px;padding:10px 12px;margin:0 0 10px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
  .meta dt{font-size:10px;font-weight:600;color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
  .notice{border:1px solid #e8ce9f;border-inline-start:3px solid #b88431;border-radius:4px;padding:7px 10px;background:var(--amber-tint);margin:8px 0;color:#60470d}
  .kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:7px 0;border-block:1px solid var(--line);margin:10px 0}
  .kpi{padding:0 10px}.kpi+.kpi{border-inline-start:1px solid var(--line)}
  .kpi b{display:block;font-size:20px;line-height:1.2;font-variant-numeric:tabular-nums}.kpi span{color:var(--muted)}
  .section-heading{display:flex;align-items:flex-start;gap:9px;margin:14px 0 8px;break-after:avoid}
  .section-heading>span{display:grid;place-items:center;flex:none;width:25px;height:25px;border-radius:4px;background:var(--blue-tint);color:var(--blue-ink);font-weight:700}
  .section-heading p{font-size:10px;color:var(--muted);margin:2px 0 0}
  .summary-grid,.action-grid{display:grid;gap:10px;break-inside:avoid}
  .summary-grid{grid-template-columns:1fr 1.2fr}.action-grid{grid-template-columns:1fr 1.5fr}
  .chart-box{min-width:0;border:1px solid var(--line);border-radius:var(--radius);padding:9px 11px;break-inside:avoid}
  .chart-box h3{margin-bottom:6px}.coverage-grid{display:grid;grid-template-columns:86px minmax(0,1fr);gap:8px;align-items:center}
  .donut{width:86px;height:86px}.legend-item{display:grid;grid-template-columns:10px 1fr auto;gap:5px;align-items:center;margin:4px 0;font-size:10px}
  .pillar-row{display:grid;grid-template-columns:104px minmax(0,1fr) 24px;gap:6px;align-items:center;padding:4px 0;font-size:9.5px}
  .pillar-row+.pillar-row{border-top:1px solid var(--line)}.pillar-row b{text-align:right}.stacked{width:100%;height:8px;border-radius:3px}
  .fineprint{font-size:9.5px;color:var(--muted);margin:5px 0}
  .priority-line{display:grid;grid-template-columns:76px minmax(0,1fr) 16px;gap:6px;align-items:center;font-size:10px;margin:4px 0}
  .priority-line svg{width:100%;height:7px}.highlight{display:flex;gap:8px;border-bottom:1px solid var(--line);padding:4px 0}
  .highlight:last-child{border-bottom:0}.highlight-no{font-weight:700;color:var(--blue-ink)}.highlight b{font-size:10px}
  .page-start{break-before:page}
  .pillar-heading{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding:7px 0;margin-top:10px;break-after:avoid}
  .pillar-heading span{font-size:10px;color:var(--muted)}
  table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:10.5px}
  th,td{text-align:left;vertical-align:top;padding:6px 8px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
  th{font-size:10px;background:var(--surface);color:var(--muted)}tr{break-inside:avoid}
  .state,.priority{display:inline-block;border-radius:4px;padding:2px 6px;font-weight:700;font-size:9.5px}
  .measured{background:var(--blue-tint);color:var(--blue-ink)}.partial,.priority.medium{background:var(--amber-tint);color:var(--amber)}
  .missing,.na,.priority.low,.priority.undetermined{background:var(--surface);color:var(--muted)}.priority.high{background:var(--red-tint);color:var(--red)}
  .facts{margin:0}.facts div{display:flex;justify-content:space-between;gap:8px;margin-bottom:3px}
  .facts dt{color:var(--muted)}.facts dd{margin:0;text-align:right;font-weight:600;max-width:48%}
  .recommendation{padding:10px 0;border-bottom:1px solid var(--line);break-inside:avoid;overflow-wrap:anywhere}
  .rec-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px}
  .rec-top small{margin-inline-start:auto}.rec-number{font-size:10px;font-weight:700;color:var(--muted)}
  .recommendation h3{font-size:14px;margin-bottom:6px}.rec-columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
  .rec-assets,.references{margin-top:6px}.references small{margin:4px 0}
  .limitations,.ledger{margin-top:10px}.limitations ul{padding-left:17px;margin:6px 0}.limitations li{margin:4px 0;overflow-wrap:anywhere}
  .ledger pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--surface);padding:10px;font-size:9px}
  .footer{margin-top:14px;padding-top:8px;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:8px;font-size:9px;color:var(--muted);overflow-wrap:anywhere}
  @media print {
   html{background:#fff}body{margin:0;padding:0;max-width:none;-webkit-print-color-adjust:exact;print-color-adjust:exact}
   .toolbar{display:none}thead{display:table-header-group}h2,h3{break-after:avoid}
  }
  @media screen and (max-width:600px) {
   body{padding:18px;margin:0}.summary-grid,.action-grid,.rec-columns,.meta{grid-template-columns:1fr}
   .kpis{grid-template-columns:1fr 1fr;row-gap:8px}.kpi:nth-child(3){border-inline-start:0}
   .brand-name{padding:0;border:0}.masthead{align-items:flex-start}
  }
 `;
 return '<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Data Lens — '+esc(name)+'</title><style>'+css+'</style></head><body><div class="toolbar"><span>Vista de impresión · Formato A4</span><div style="display:flex;gap:8px"><button id="dl-download-html" class="secondary" type="button">Descargar HTML</button><button id="dl-print-btn" type="button">Imprimir / Guardar como PDF</button></div></div><header class="masthead"><div class="brand"><img src="'+morrisOpazoLogo+'" alt="Morris &amp; Opazo" width="531" height="77"><span class="brand-name">Data Lens</span></div><div class="doc-type"><span class="eyebrow">Informe de diagnóstico</span><small>AWS · Arquitecturas RAG</small></div></header><div class="hero"><span class="eyebrow">Diagnóstico y recomendaciones</span><h1>'+esc(name)+'</h1><p>Resumen de resultados observados y oportunidades de mejora</p></div><dl class="meta"><div><dt>Diagnóstico</dt><dd>'+esc(report.scan_id)+'</dd></div><div><dt>Fecha de evaluación</dt><dd>'+esc(dateText(report.finished_at??report.started_at))+'</dd></div><div><dt>Cuenta evaluada</dt><dd>'+esc(report.scope.account_ref??'No informada')+'</dd></div><div><dt>Regiones</dt><dd>'+esc(report.scope.regions.join(', ')||'No informadas')+'</dd></div><div><dt>Alcance</dt><dd>'+esc(scope)+'</dd></div><div><dt>Origen</dt><dd>'+esc(source==='synthetic'?'Demostración sintética':source)+'</dd></div><div><dt>Ejecución de IA</dt><dd>'+esc(execution?.run_id??'No informada')+' · '+esc(execution?.model_id??'Modelo no informado')+' · '+esc(execution?.run_id?orientationLabel(execution)+(execution.inference_config?.skills?' · Skills activadas · '+(execution.inference_config.skills.activated.join(', ')||'Ninguna'):''):'No corresponde')+'</dd></div>'+configuredModels+'<div><dt>Estado de IA</dt><dd>'+esc(reportStatus)+'</dd></div></dl>'+(source==='synthetic'?'<p class="notice">Datos sintéticos. Las recomendaciones ilustrativas no constituyen una inferencia real ni evidencia AWS.</p>':'')+'<div class="kpis">'+[[c.total,'Mediciones'],[report.resources.length,'Activos identificados'],[report.resources.filter(x=>x.type==='knowledge_base').length,'Knowledge Bases'],[recs.length,'Recomendaciones']].map(([n,l])=>'<div class="kpi"><b>'+esc(n)+'</b><span>'+esc(l)+'</span></div>').join('')+'</div>'+section('01','Resumen ejecutivo','Disponibilidad de evidencia en el alcance seleccionado.')+'<div class="summary-grid"><div class="chart-box"><h3>Estado de las mediciones</h3><div class="coverage-grid">'+donut+'<div>'+legend+'</div></div></div><div class="chart-box"><h3>Cobertura por pilar</h3>'+pillarChart+'<p class="fineprint">Medidas / consideradas</p></div></div><p class="fineprint">La disponibilidad de evidencia no representa un porcentaje de cumplimiento o madurez.</p>'+section('02','Acciones prioritarias','Ordenadas según la prioridad de las recomendaciones registradas.')+(sorted.length?'<div class="action-grid"><div class="chart-box"><h3>Distribución por prioridad</h3>'+priorityChart+'</div><div class="chart-box"><h3>Principales acciones</h3>'+highlights+'</div></div>':'<p class="notice">'+esc(statusMessage)+'</p>')+'<div class="page-start">'+section('03','Resultados por pilar','Valores resumidos del diagnóstico; no se recalculan mediante IA.')+rows+'</div><div class="page-start">'+section('04','Recomendaciones detalladas',recs.length+' acciones vinculadas a las mediciones.')+(actions||'<p>'+esc(statusMessage)+'</p>')+'</div>'+section('05','Limitaciones y alcance','Restricciones registradas en la evaluación.')+'<div class="limitations">'+([...report.limitations,...recommendationLimitations].length?'<ul>'+[...report.limitations,...recommendationLimitations].map(l=>'<li>'+esc(l)+'</li>').join('')+'</ul>':'<p>No se registraron limitaciones generales.</p>')+'</div>'+ledgerHtml+'<footer class="footer"><span>Data Lens · Reporte de evaluación</span><span>'+esc(report.scan_id)+'</span></footer></body></html>';
}

export function printDiagnostic(report:Report,recs:Recommendation[],name:string,source:string,scope:string,aiStatus:Scan['aiStatus'],recommendationLimitations:string[]=[],execution?:RecommendationResult){
 const w=window.open('','_blank');if(!w){window.alert('Permite ventanas emergentes para abrir el reporte.');return;}
 const html=renderDiagnostic(report,recs,name,source,scope,aiStatus,recommendationLimitations,execution);
 w.document.write(html);w.document.close();
 w.document.getElementById('dl-print-btn')?.addEventListener('click',()=>w.print());
 w.document.getElementById('dl-download-html')?.addEventListener('click',()=>{
  const blob=new Blob([html],{type:'text/html;charset=utf-8'});
  const url=URL.createObjectURL(blob);
  const a=w.document.createElement('a');
  a.href=url;a.download=`data-lens-reporte-${report.scan_id}.html`;
  w.document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
 });
 w.opener=null;w.focus();
}
