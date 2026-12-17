import type {RecommendationResult} from './services.ts';
import ExpandableSection from '@cloudscape-design/components/expandable-section';

const bytes=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?`${value.toLocaleString('es-CL')} B`:'No informado';
const jsonText=(value:unknown)=>{
 try{return JSON.stringify(value,null,2)??'No informado'}catch{return 'No se pudo representar este dato.'}
};
export function verificationStatus(status:unknown) {
 if(status==='verified')return 'Verificada';
 if(status==='incomplete')return 'Revisión con pendientes';
 if(status==='failed')return 'Verificación fallida';
 return 'Estado no informado';
}

export function RecommendationTrace({result}:{result?:RecommendationResult|null}) {
 if(!result)return null;
 const initialBytes=result.context_breakdown?.initial_diagnostic_bytes;
 const calls=result.inference_config?.local_evidence_calls??[];
 const passages=result.research_trace?.passages??[];
 const grounding=result.research_trace?.grounding??[];
 const recovery=result.research_trace?.grounding_recovery;
 const verification=result.verification_trace;
 const ledger=result.evidence_ledger;
 if(initialBytes==null&&!calls.length&&!passages.length&&!grounding.length&&!verification&&!recovery&&!ledger)return null;
 return <ExpandableSection className="recommendation-trace" headerText="Trazabilidad de contexto y fundamentación" variant="container">
  {initialBytes!=null&&<p className="muted">Diagnóstico inicial compacto: <b>{bytes(initialBytes)}</b></p>}
  {calls.length>0&&<div className="table-scroll"><h4>Evidencia local consultada</h4><table>
   <thead><tr><th>Ronda</th><th>Referencia</th><th>Estado</th><th>Bytes</th><th>Tokens est.</th><th>Duración</th></tr></thead>
   <tbody>{calls.map((call,index)=><tr key={`${call.round??index}-${call.ref??'ref'}`}>
    <td>{call.round??'—'}</td><td><code>{call.ref??'—'}{call.path?.length?` · ${call.path.join(' / ')}`:''}{call.offset?` · offset ${call.offset}`:''}</code></td>
    <td>{call.status??'—'}</td><td>{bytes(call.bytes)}</td><td>{call.estimated_tokens??'—'}</td><td>{call.duration_ms==null?'—':`${call.duration_ms} ms`}</td>
   </tr>)}</tbody>
  </table></div>}
  {passages.length>0&&<div className="trace-passages"><h4>Pasajes recuperados</h4>{passages.map((passage,index)=><ExpandableSection key={passage.id??`${passage.source_id??'passage'}-${index}`} variant="inline" headerText={`${passage.id??passage.source_id??`Pasaje ${index+1}`} · ${passage.origin??'origen no informado'} · ${passage.start_index??'—'}–${passage.end_index??'—'}${passage.truncated?' · fragmento parcial':''}`}>
   <pre>{passage.text??'Texto no informado'}</pre>
   {passage.next_start_index!=null&&<small>Continuar desde el índice {passage.next_start_index}</small>}
  </ExpandableSection>)}</div>}
  {grounding.length>0&&<div className="trace-grounding"><h4>Fundamentación por recomendación</h4>{grounding.map((entry,index)=><ExpandableSection key={entry.recommendation_id??index} variant="inline" headerText={entry.recommendation_id??`Recomendación ${index+1}`}>
   <pre>{jsonText(entry.grounding)}</pre>
  </ExpandableSection>)}</div>}
  {Boolean(recovery)&&<ExpandableSection className="trace-grounding" headerText="Correcciones y exclusiones" variant="inline"><pre>{jsonText(recovery)}</pre></ExpandableSection>}
  {verification&&<ExpandableSection className="trace-grounding" headerText={`Verificación técnica independiente · ${verificationStatus(verification.status)}`} variant="inline"><pre>{jsonText(verification)}</pre></ExpandableSection>}
  {ledger&&<ExpandableSection className="trace-grounding" headerText="Evidence Ledger · etapas, cobertura y revisión" variant="inline">
   {ledger.models&&<><h4>Modelos configurados</h4><pre>{jsonText(ledger.models)}</pre></>}
   {ledger.stages&&<><h4>Etapas registradas</h4><pre>{jsonText(ledger.stages)}</pre></>}
   {ledger.coverage&&<><h4>Cobertura</h4><pre>{jsonText(ledger.coverage)}</pre></>}
   {ledger.synthesis&&<><h4>Síntesis</h4><pre>{jsonText(ledger.synthesis)}</pre></>}
   {ledger.document_selection&&<><h4>Selección documental</h4><pre>{jsonText(ledger.document_selection)}</pre></>}
   {ledger.verification&&<><h4>Verificación</h4><pre>{jsonText(ledger.verification)}</pre></>}
   {Boolean(ledger.exclusions?.length)&&<><h4>Exclusiones</h4><pre>{jsonText(ledger.exclusions)}</pre></>}
  </ExpandableSection>}
 </ExpandableSection>;
}
