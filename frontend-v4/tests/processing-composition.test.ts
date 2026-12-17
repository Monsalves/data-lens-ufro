import assert from 'node:assert/strict';
import {test} from 'node:test';
import {scans} from '../src/fixtures.ts';
import {processingComposition} from '../src/metrics.ts';
function groups(id:string){
 const r=scans.find(s=>s.report.scan_id==='demo-processing-'+id)!.report;
 return processingComposition(r.measurements.find(m=>m.measurement_id==='VIS-04-M01')!,r);
}
test('three source strategies, one embedding model for one knowledge base',()=>{
 const [p,c,e]=groups('multi-source');
 assert.equal(p.total,3);assert.equal(c.total,3);assert.equal(e.total,1);
 assert.deepEqual(c.items.map(x=>x.label).sort(),['Jerárquico','Semántico','Tamaño fijo'].sort());
 assert.deepEqual(e.items,[{label:'Titan Text v2',count:1}]);
});
test('managed configurations are distinct from omitted parameters',()=>{
 assert.deepEqual(groups('managed')[0].items,[{label:'Administrado',count:1}]);
 assert.deepEqual(groups('omitted')[0].items,[{label:'No informado',count:1}]);
});
test('denied knowledge bases are not invented sources',()=>{
 const [p,c,e]=groups('denied');
 assert.equal(p.total,0);assert.equal(c.total,0);
 assert.deepEqual(e.items,[{label:'Sin verificar',count:2}]);
});
test('mixed base types count distinct embedding configurations',()=>{
 const e=groups('mixed')[2];assert.equal(e.total,2);
 assert.equal(e.items.length,2);assert.equal(e.items.reduce((n,x)=>n+x.count,0),2);
});
