import {useEffect,useRef,useState,type FormEvent} from 'react';
import Alert from '@cloudscape-design/components/alert';
import Autosuggest from '@cloudscape-design/components/autosuggest';
import Button from '@cloudscape-design/components/button';
import Container from '@cloudscape-design/components/container';
import Form from '@cloudscape-design/components/form';
import FormField from '@cloudscape-design/components/form-field';
import Header from '@cloudscape-design/components/header';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import SpaceBetween from '@cloudscape-design/components/space-between';
import {dataLens,errorMessage,regions,type Connection} from './services.ts';
import {isProductionDeployment} from './runtimeConfig.ts';

export const connectionStates:Record<Connection['state'],string>={verified:'Identidad verificada',expired:'Verificación vencida',unverified:'Sin verificación AWS'};

export function ConnectionForm({onBack,onSaved}:{onBack:()=>void;onSaved:(connection:Connection)=>void}) {
 const production=isProductionDeployment();
 const [alias,setAlias]=useState(''),[profile,setProfile]=useState(''),[region,setRegion]=useState('us-east-1');
 const [temporary,setTemporary]=useState(production);
 const [pending,setPending]=useState(false),[error,setError]=useState('');
 const [profiles,setProfiles]=useState<string[]>([]),[profilesLoading,setProfilesLoading]=useState(!production);
 const [profilesError,setProfilesError]=useState(''),[profileRetry,retryProfiles]=useState(0);
 const request=useRef<AbortController>();
 useEffect(()=>()=>request.current?.abort(),[]);
 useEffect(()=>{
  if (production || temporary) return;
  const controller=new AbortController();
  setProfilesLoading(true);setProfilesError('');
  void dataLens.listLocalProfiles(controller.signal).then(names=>{
   if (controller.signal.aborted) return;
   setProfiles(names);
   setProfile(selected=>names.includes(selected)?selected:names.length===1?names[0]:'');
  },error=>{
   if (controller.signal.aborted) return;
   setProfiles([]);setProfile('');setProfilesError(errorMessage(error));
  }).finally(()=>{if (!controller.signal.aborted) setProfilesLoading(false);});
  return ()=>controller.abort();
 },[production,temporary,profileRetry]);
 const profileReady=!profilesLoading&&!profilesError&&profiles.includes(profile);

 async function verify(e:FormEvent<HTMLFormElement>) {
  e.preventDefault();
  const useTemporary=temporary||production;
  if (request.current||(!useTemporary&&!profileReady)||!region.trim()) return;
  const form=e.currentTarget;
  const takeValue=(name:string)=>{
   const input=form.elements.namedItem(name) as HTMLInputElement;
   const value=input.value.trim();
   input.value='';
   return value;
  };
  const settings={region:region.trim(),alias:alias.trim()||undefined};
  const controller=new AbortController();
  request.current=controller;
  setPending(true);setError('');
  try {
   const connection=useTemporary?await dataLens.verifyTemporaryConnection({
    ...settings,access_key_id:takeValue('access_key_id'),secret_access_key:takeValue('secret_access_key'),session_token:takeValue('session_token'),
   },controller.signal):await dataLens.verifyConnection({...settings,profile},controller.signal);
   if (!controller.signal.aborted) onSaved(connection);
  } catch (e) {
   if (!controller.signal.aborted) setError(errorMessage(e));
  } finally {
   request.current=undefined;
   if (!controller.signal.aborted) setPending(false);
  }
 }

 const methodOptions=[{value:'profile',label:'Perfil AWS local'},{value:'temporary',label:'Credenciales temporales'}];
 const canSubmit=!pending&&(temporary||production||profileReady)&&Boolean(region.trim());
 return <form method="post" onSubmit={e=>void verify(e)} aria-busy={pending} autoComplete="off">
  <Form errorText={error||undefined} actions={<SpaceBetween direction="horizontal" size="xs">
   <Button formAction="none" variant="link" disabled={pending} onClick={onBack}>Cancelar</Button>
   <Button formAction="submit" variant="primary" loading={pending} disabled={!canSubmit}>{pending?'Verificando identidad…':'Verificar y registrar conexión'}</Button>
  </SpaceBetween>}>
   <Container header={<Header variant="h2" description="Data Lens verifica la identidad de la conexión mediante AWS STS.">Conectar cuenta AWS</Header>}>
    <SpaceBetween size="l">
     <FormField label="Nombre de conexión"><Input value={alias} disabled={pending} placeholder="Ej. Cliente producción" onChange={({detail})=>setAlias(detail.value.slice(0,128))}/></FormField>
     {!production&&<FormField label="Método de conexión"><Select selectedOption={temporary?methodOptions[1]:methodOptions[0]} options={methodOptions} disabled={pending}
      onChange={({detail})=>{setTemporary(detail.selectedOption.value==='temporary');setError('')}}/></FormField>}
     {temporary?<>
      <Alert type="info">{production
       ?'El despliegue administrado solo admite credenciales temporales de AWS para la cuenta de diagnóstico. La conexión se conserva en memoria del servidor y queda asociada a tu sesión.'
       :'Usa los tres valores de la misma sesión. La conexión temporal se conserva en memoria del servidor local.'}</Alert>
      <FormField label="Access Key ID"><input className="ds-native-input" name="access_key_id" required type="password" autoComplete="new-password" maxLength={128} disabled={pending}/></FormField>
      <FormField label="Secret Access Key"><input className="ds-native-input" name="secret_access_key" required type="password" autoComplete="new-password" maxLength={128} disabled={pending}/></FormField>
      <FormField label="Token de sesión"><input className="ds-native-input" name="session_token" required type="password" autoComplete="new-password" maxLength={16384} disabled={pending}/></FormField>
     </>:<FormField label="Perfil AWS local" errorText={profilesError||undefined}
      constraintText={!profilesLoading&&!profilesError&&profiles.length===0?'El SDK no encontró perfiles en la configuración AWS del equipo.':undefined}
      secondaryControl={profilesError?<Button onClick={()=>retryProfiles(n=>n+1)}>Reintentar perfiles</Button>:undefined}>
      <Select selectedOption={profile?{value:profile,label:profile}:null} options={profiles.map(name=>({value:name,label:name}))}
       placeholder={profilesLoading?'Buscando perfiles…':'Selecciona un perfil'} statusType={profilesLoading?'loading':'finished'} loadingText="Buscando perfiles…"
       empty="Sin perfiles disponibles" disabled={pending||profilesLoading||!profiles.length} onChange={({detail})=>setProfile(detail.selectedOption.value??'')}/>
     </FormField>}
     <FormField label="Región"><Autosuggest value={region} disabled={pending} options={regions.map(r=>({value:r}))} enteredTextLabel={v=>`Usar: ${v}`}
      onChange={({detail})=>setRegion(detail.value.slice(0,40))} placeholder="us-east-1"/></FormField>
    </SpaceBetween>
   </Container>
  </Form>
 </form>;
}
