// Presentation-only formatting of the observed AWS lifecycle configuration.
const obj=(x:unknown):Record<string,any>=>x&&typeof x==='object'&&!Array.isArray(x)?x as Record<string,any>:{};
const arr=(x:unknown):any[]=>Array.isArray(x)?x:[];
const val=(v:unknown):string|null=>typeof v==='string'&&v!==''?v:typeof v==='number'&&Number.isFinite(v)?String(v):null;
const join=(v:(string|null)[],separator=' · ')=>v.filter(x=>x!==null&&x!=='').join(separator)||null;
const named=(k:string,v:unknown)=>val(v)===null?null:k+': '+val(v);
const days=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=0?v+' días':null;
export function lifecycleFilter(v:unknown):string|null{
 if(typeof v==='string')return v===''?'Bucket completo':'Prefijo: '+v;
 if(v===null||v===undefined)return null;
 const f=obj(v),a=obj(f.And),fields=[f,a];
 const terms=fields.flatMap(x=>[
  typeof x.Prefix==='string'?'Prefijo: '+(x.Prefix||'(todos)'):typeof x.prefix==='string'?'Prefijo: '+(x.prefix||'(todos)'):null,
  ...[...(x.Tag?[x.Tag]:[]),...arr(x.Tags)].map(t=>typeof t?.Key==='string'?'Etiqueta: '+t.Key+(typeof t.Value==='string'?' = '+t.Value:''):null),
  named('Tamaño mayor que (bytes)',x.ObjectSizeGreaterThan),
  named('Tamaño menor que (bytes)',x.ObjectSizeLessThan)]);
 const text=join(terms);
 return text??(Object.keys(f).length===0?'Bucket completo':typeof f.Prefix==='string'&&f.Prefix===''?'Bucket completo':'Filtro registrado; consultar evidencia original');
}
export function lifecycleExpiration(v:unknown):string|null{
 const f=obj(v);
 return join([days(f.Days??f.days??f.NoncurrentDays),named('Fecha',f.Date),named('Versiones más recientes conservadas',f.NewerNoncurrentVersions),typeof f.ExpiredObjectDeleteMarker==='boolean'?'Eliminar marcador expirado: '+(f.ExpiredObjectDeleteMarker?'Sí':'No'):null]);
}
export function lifecycleTransitions(v:unknown):string|null{
 return join(arr(v).map(x=>join([val(x.StorageClass),days(x.Days??x.NoncurrentDays),named('Fecha',x.Date),named('Versiones más recientes conservadas',x.NewerNoncurrentVersions)])), '; ');
}
export function backupLifecycle(v:unknown):string|null{
 const f=obj(v);
 return join([f.DeleteAfterDays===-1?'Eliminación: sin plazo configurado':days(f.DeleteAfterDays)?'Eliminar después de '+days(f.DeleteAfterDays):null,f.MoveToColdStorageAfterDays===-1?'Sin transición a almacenamiento frío':days(f.MoveToColdStorageAfterDays)?'Almacenamiento frío después de '+days(f.MoveToColdStorageAfterDays):null,typeof f.OptInToArchiveForSupportedResources==='boolean'?'Archivo de recursos compatibles: '+(f.OptInToArchiveForSupportedResources?'Sí':'No'):null]);
}
