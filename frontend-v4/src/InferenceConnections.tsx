import {catalogDefaultModelId,catalogModels,DEFAULT_RECOMMENDATION,DEFAULT_REVIEWER,MANAGED_INFERENCE_CONNECTION_ID,verifiedInferenceConnections} from './recommendationSettings.ts';
import {useEffect,useState,type FormEvent} from 'react';
import Alert from '@cloudscape-design/components/alert';
import Box from '@cloudscape-design/components/box';
import Button from '@cloudscape-design/components/button';
import Container from '@cloudscape-design/components/container';
import Form from '@cloudscape-design/components/form';
import FormField from '@cloudscape-design/components/form-field';
import Header from '@cloudscape-design/components/header';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import SpaceBetween from '@cloudscape-design/components/space-between';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import Table from '@cloudscape-design/components/table';
import {dataLens,errorMessage,regions,type InferenceConnection,type InferenceRequest,type LabDiscoverModelsResult,type LabModel,type RecommendationOptions} from './services.ts';
import {isProductionDeployment} from './runtimeConfig.ts';

export interface InferenceCatalogState {
 models:LabModel[];
 defaultModelId:string;
 warnings:string[];
 loading:boolean;
 loaded:boolean;
 error:string;
 reload:()=>void;
}

export function useInferenceCatalog(connectionId:string, enabled=true):InferenceCatalogState {
 const [state,setState]=useState<{models:LabModel[];defaultModelId:string;warnings:string[];loading:boolean;loaded:boolean;error:string}>({
  models:[],defaultModelId:'',warnings:[],loading:false,loaded:false,error:'',
 });
 const [revision,setRevision]=useState(0);
 useEffect(()=>{
  if(!enabled||!connectionId){
   setState({models:[],defaultModelId:'',warnings:[],loading:false,loaded:false,error:''});
   return;
  }
  const controller=new AbortController();
  setState(old=>({...old,loading:true,loaded:false,error:''}));
  dataLens.inferenceModels(connectionId,controller.signal).then(
   (result:LabDiscoverModelsResult)=>{
    if(controller.signal.aborted)return;
    setState({
     models:catalogModels(result),
     defaultModelId:catalogDefaultModelId(result),
     warnings:result.warnings??[],
     loading:false,loaded:true,error:'',
    });
   },
   failure=>{
    if(controller.signal.aborted)return;
    setState({models:[],defaultModelId:'',warnings:[],loading:false,loaded:true,error:errorMessage(failure)});
   });
  return()=>controller.abort();
 },[connectionId,enabled,revision]);
 return {...state,reload:()=>setRevision(value=>value+1)};
}

export function InferencePicker({connections,value,onChange,disabled=false,models=[],catalogLoading=false,catalogError=''}:{
 connections:InferenceConnection[];value:RecommendationOptions;onChange:(v:RecommendationOptions)=>void;disabled?:boolean;
 models?:LabModel[];catalogLoading?:boolean;catalogError?:string;
}){
 const production=isProductionDeployment();
 const verifiedConnections=verifiedInferenceConnections(connections,production);
 const selected=verifiedConnections.find(c=>c.id===value.inference_connection_id);
 const modelDisabled=disabled||production&&(catalogLoading||Boolean(catalogError));
 const primaryModels=production
  ? models
  : [{model_id:DEFAULT_RECOMMENDATION.model_id,label:'Claude Sonnet 5.5 Global'},{model_id:'global.anthropic.claude-haiku-5-5',label:'Claude Haiku 5.5 Global'},...models];
 const reviewerModels=production
  ? models
  : [{model_id:DEFAULT_REVIEWER,label:'Amazon Nova Lite'},...models];
 const stageModels=production
  ? models
  : [{model_id:DEFAULT_REVIEWER,label:'Amazon Nova Lite'},...models];
 return <div className="inference-form">
  <FormField label={production?'Conexión de inferencia administrada':'Conexión de inferencia'}>
   <Select disabled={disabled} placeholder="Selecciona una conexión"
    selectedOption={selected?{value:selected.id,label:`${selected.name} · ${selected.region}`}:null}
    options={verifiedConnections.map(c=>({value:c.id,label:`${c.name} · ${c.region}`}))}
    empty={production?'Sin conexión administrada verificada':'Sin conexiones verificadas'}
    onChange={({detail})=>onChange({...value,inference_connection_id:detail.selectedOption.value??''})}/></FormField>
  <ModelPicker label="Modelo principal" value={value.model_id} models={primaryModels} disabled={modelDisabled}
   allowManual={!production} restrictToChoices={production}
   onChange={model_id=>onChange({...value,model_id,reasoning_effort:undefined})}/>
  {value.review_enabled&&!(production&&value.orientation==='evidence_first')&&<ModelPicker label="Modelo revisor"
   value={production?(value.verifier_model_id??''):(value.verifier_model_id??DEFAULT_REVIEWER)}
   models={reviewerModels} disabled={modelDisabled}
   allowManual={!production} restrictToChoices={production}
   onChange={verifier_model_id=>onChange({...value,verifier_model_id,verifier_effort:undefined})}/>}
  {production&&value.orientation==='evidence_first'&&<>
   <ModelPicker label="Modelo investigador" value={value.investigator_model_id??''} models={stageModels}
    disabled={modelDisabled} allowManual={false} restrictToChoices
    onChange={investigator_model_id=>onChange({...value,investigator_model_id})}/>
   <ModelPicker label="Modelo sintetizador" value={value.synthesizer_model_id??''} models={stageModels}
    disabled={modelDisabled} allowManual={false} restrictToChoices
    onChange={synthesizer_model_id=>onChange({...value,synthesizer_model_id})}/>
   <ModelPicker label="Modelo verificador" value={value.verifier_model_id??''} models={stageModels}
    disabled={modelDisabled} allowManual={false} restrictToChoices
    onChange={verifier_model_id=>onChange({...value,verifier_model_id})}/>
   {value.document_selector_enabled&&<ModelPicker label="Modelo selector documental" value={value.document_selector_model_id??''}
    models={stageModels} disabled={modelDisabled} allowManual={false} restrictToChoices
    onChange={document_selector_model_id=>onChange({...value,document_selector_model_id})}/>}
  </>}
  {catalogLoading&&<StatusIndicator type="loading">{production?'Consultando catálogo administrado de modelos…':'Consultando modelos de la conexión…'}</StatusIndicator>}
  {catalogError&&<Alert type="warning">{production
   ?'No se pudo consultar el catálogo administrado de modelos. No se puede continuar hasta recuperarlo.'
   :'No se pudo consultar el listado. Puedes ingresar el ID del modelo.'}</Alert>}
 </div>;
}

function ModelPicker({label,value,models,disabled,onChange,allowManual=true,restrictToChoices=false}:{
 label:string;value:string;models:{model_id:string;label?:string}[];disabled:boolean;onChange:(value:string)=>void;
 allowManual?:boolean;restrictToChoices?:boolean;
}){
 const [manual,setManual]=useState(false);
 const choices=new Map<string,string>();
 for(const model of models)if(!choices.has(model.model_id))choices.set(model.model_id,model.label&&model.label!==model.model_id?`${model.label} · ${model.model_id}`:model.label||model.model_id);
 if(value&&!choices.has(value)&&!restrictToChoices)choices.set(value,value);
 const showManual=allowManual&&!restrictToChoices&&manual;
 return <FormField label={label} secondaryControl={allowManual&&!restrictToChoices?<Button variant="inline-link" disabled={disabled} onClick={()=>setManual(!manual)}>
   {manual?'Elegir del listado':'Ingresar ID manualmente'}</Button>:undefined}>
  {showManual?<Input disabled={disabled} value={value} onChange={({detail})=>onChange(detail.value)} placeholder="ID de modelo o perfil"/>
   :<Select disabled={disabled} placeholder="Selecciona un modelo" selectedOption={value&&choices.has(value)?{value,label:choices.get(value)??value}:null}
    options={Array.from(choices,([id,name])=>({value:id,label:name}))} filteringType="auto"
    empty={restrictToChoices?'Sin modelos autorizados':'Sin modelos disponibles'}
    onChange={({detail})=>onChange(detail.selectedOption.value??'')}/>}
 </FormField>;
}

export function InferenceConnections({connections,onRefresh}:{connections:InferenceConnection[];onRefresh:()=>void}){
 const production=isProductionDeployment();
 const [source,setSource]=useState<InferenceRequest['credential_source']>(production?'temporary':'profile'),[profile,setProfile]=useState(''),[alias,setAlias]=useState(''),[region,setRegion]=useState('us-east-1'),[key,setKey]=useState(''),[secret,setSecret]=useState(''),[token,setToken]=useState(''),[expires,setExpires]=useState(''),[profiles,setProfiles]=useState<string[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 useEffect(()=>{
  if(production)return;
  const c=new AbortController();dataLens.listLocalProfiles(c.signal).then(setProfiles,()=>{});return()=>c.abort()
 },[production]);
 async function save(e:FormEvent){e.preventDefault();setError('');setBusy(true);try{await dataLens.createInferenceConnection({credential_source:source,region,alias:alias||undefined,...(source==='profile'?{profile}:{}),...(source==='temporary'?{access_key_id:key,secret_access_key:secret,session_token:token,expires_at:expires?new Date(expires).toISOString():undefined}:{})});setKey('');setSecret('');setToken('');setExpires('');onRefresh()}catch(e){setError(errorMessage(e))}finally{setKey('');setSecret('');setToken('');setExpires('');setBusy(false)}}
 async function remove(id:string){setError('');try{await dataLens.deleteInferenceConnection(id);onRefresh()}catch(e){setError(errorMessage(e))}}
 const sourceOptions=[{value:'profile',label:'Perfil local'},{value:'default_chain',label:'Cadena predeterminada'},{value:'temporary',label:'Credenciales temporales'}];
 const stateLabel=(state:string)=><StatusIndicator type={state==='verified'?'success':state==='expired'?'warning':'pending'}>{state==='verified'?'Verificada':state==='expired'?'Vencida':state}</StatusIndicator>;
 const visibleConnections=production?connections.filter(connection=>connection.id===MANAGED_INFERENCE_CONNECTION_ID):connections;
 return <SpaceBetween size="l">
  <Table variant="container" trackBy="id" items={visibleConnections}
   header={<Header variant="h2" description={production
    ?'El despliegue administrado usa una única identidad de inferencia Bedrock configurada en el servidor. No se registran ni eliminan conexiones desde el navegador.'
    :'Configura la conexión AWS para invocar Bedrock. En ejecución local puede usar otra cuenta o la misma cuenta e identidad autorizada para Bedrock.'}>Conexiones de inferencia</Header>}
   empty={<Box textAlign="center" color="inherit">{production?'La conexión administrada de inferencia no está disponible.':'Todavía no hay conexiones registradas para inferencia Bedrock.'}</Box>}
   columnDefinitions={[
    {id:'name',header:'Nombre',cell:c=><b>{c.name}</b>},
    {id:'region',header:'Región',cell:c=>c.region},
    {id:'state',header:'Estado',cell:c=>stateLabel(c.state)},
    {id:'identity',header:'Identidad',cell:c=><Box variant="code">{c.identity_arn}</Box>},
    {id:'expires',header:'Expira',cell:c=>c.expires_at?new Date(c.expires_at).toLocaleString('es-CL'):'—'},
    ...(production?[]:[{id:'actions',header:'',cell:(c:InferenceConnection)=><Button onClick={()=>void remove(c.id)}>Eliminar</Button>}]),
   ]}/>
  {production&&<Alert type="info">Las conexiones de inferencia son administradas por el despliegue. Las credenciales temporales se usan solo para conectar la cuenta de diagnóstico en <b>Conexiones</b>.</Alert>}
  {!production&&<form onSubmit={save} autoComplete="off">
   <Form errorText={error||undefined} actions={<Button variant="primary" formAction="submit" loading={busy}>{busy?'Verificando…':'Verificar y guardar'}</Button>}>
    <Container header={<Header variant="h2">Verificar conexión</Header>}>
     <SpaceBetween size="l">
      <FormField label="Alias"><Input value={alias} onChange={({detail})=>setAlias(detail.value)}/></FormField>
      <FormField label="Región"><Select selectedOption={{value:region,label:region}} options={regions.map(r=>({value:r,label:r}))} filteringType="auto"
       onChange={({detail})=>setRegion(detail.selectedOption.value??region)}/></FormField>
      <FormField label="Credenciales"><Select selectedOption={sourceOptions.find(o=>o.value===source)??sourceOptions[0]} options={sourceOptions}
       onChange={({detail})=>{setKey('');setSecret('');setToken('');setExpires('');setSource(detail.selectedOption.value as InferenceRequest['credential_source'])}}/></FormField>
      {source==='profile'&&<FormField label="Perfil"><Select selectedOption={profile?{value:profile,label:profile}:null} options={profiles.map(p=>({value:p,label:p}))}
       placeholder="Selecciona un perfil" empty="Sin perfiles disponibles" filteringType="auto" onChange={({detail})=>setProfile(detail.selectedOption.value??'')}/></FormField>}
      {source==='temporary'&&<>
       <FormField label="Access Key ID"><Input autoComplete={false} value={key} onChange={({detail})=>setKey(detail.value)}/></FormField>
       <FormField label="Secret Access Key"><Input type="password" autoComplete={false} value={secret} onChange={({detail})=>setSecret(detail.value)}/></FormField>
       <FormField label="Session Token"><Input type="password" autoComplete={false} value={token} onChange={({detail})=>setToken(detail.value)}/></FormField>
       <FormField label="Expiración"><input className="ds-native-input" type="datetime-local" value={expires} onChange={e=>setExpires(e.target.value)}/></FormField>
      </>}
     </SpaceBetween>
    </Container>
   </Form>
  </form>}
 </SpaceBetween>;
}
