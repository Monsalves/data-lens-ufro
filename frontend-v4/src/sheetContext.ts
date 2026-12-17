import {CATALOG,type Measurement,type Unit} from './model.ts';
export type SheetContext={measurement:Measurement;unit:Unit};
export type SheetMode='all'|'metric'|'sovereignty';
export const sovereigntyMetrics=['CUM-02','SEG-01-06','SEG-02'] as const;
const key=(x:SheetContext)=>x.measurement.measurement_id+'|'+x.unit.unit_id;
export function partitionSheetResults(candidates:SheetContext[],mode:SheetMode,selected?:SheetContext){
 const distinct=new Map<string,SheetContext>();
 for(const x of candidates)distinct.set(key(x),x);
 if(selected)distinct.set(key(selected),selected);
 const all=[...distinct.values()].sort((a,b)=>CATALOG.findIndex(c=>c[0]===a.measurement.measurement_id)-CATALOG.findIndex(c=>c[0]===b.measurement.measurement_id));
 const selectedId=selected?.measurement.measurement_id;
 const isPrimary=(x:SheetContext)=>mode==='all'||mode==='metric'&&x.measurement.measurement_id===selectedId||mode==='sovereignty'&&sovereigntyMetrics.some(id=>id===x.measurement.measurement_id);
 const primary=all.filter(isPrimary),other=all.filter(x=>!isPrimary(x));
 if(mode==='metric'&&selected)primary.sort((a,b)=>Number(key(b)===key(selected))-Number(key(a)===key(selected)));
 if(mode==='sovereignty')primary.sort((a,b)=>sovereigntyMetrics.findIndex(id=>id===a.measurement.measurement_id)-sovereigntyMetrics.findIndex(id=>id===b.measurement.measurement_id));
 return {all,primary,other};
}
