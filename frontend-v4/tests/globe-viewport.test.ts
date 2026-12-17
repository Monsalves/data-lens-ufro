import assert from 'node:assert/strict';
import {test} from 'node:test';
import {fitGlobe,projectGlobe,rotateGlobe,globeRingPath,globeArcPath} from '../src/globeViewport.ts';
const f=fitGlobe(1200,800),r={lon:0,lat:0};
test('globe fits full available height without exceeding viewport',()=>{assert.equal(f.radius,335);assert.ok(f.cx-f.radius>=0);assert.ok(f.cy+f.radius<=758)});
test('projection distinguishes front and back',()=>{assert.deepEqual(projectGlobe(0,0,r,f),{x:f.cx,y:f.cy,z:1});assert.ok(projectGlobe(180,0,r,f).z<0)});
test('rotation wraps longitude and clamps latitude',()=>{const p=rotateGlobe(r,100000,100000,200);assert.ok(p.lon>=-180&&p.lon<180);assert.equal(p.lat,89)});
test('fully hidden polygon is not drawn',()=>assert.equal(globeRingPath([[170,0],[175,5],[175,-5],[170,0]],r,f),''));
test('visible polygon closes; crossing line clips at horizon',()=>{assert.ok(globeRingPath([[0,0],[20,5],[10,-5],[0,0]],r,f).endsWith('Z'));const d=globeArcPath([[0,0],[80,0],[100,0]],r,f);assert.ok(d.includes((f.cx+f.radius).toFixed(2)));assert.ok(!d.includes('NaN'))});
