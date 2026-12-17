import assert from 'node:assert/strict';
import {test} from 'node:test';
import {fitWorldViewport,projectWorld,clampWorldPan} from '../src/worldViewport.ts';
test('world fits entire available canvas at baseline without distortion',()=>{for(const [w,h] of [[1440,900],[1920,1080],[800,500],[375,667]]){const f=fitWorldViewport(w,h);assert.ok(f.width<=w);assert.ok(f.y>=76);assert.ok(f.y+f.height<=h-42);assert.equal(f.width/f.height,2);assert.ok(Math.abs(f.width-(w-16))<.01||Math.abs(f.height-(h-118))<.01)}});
test('projection includes both poles and antimeridian',()=>{const f=fitWorldViewport(1200,800);assert.deepEqual(projectWorld(-180,90,f),{x:f.x,y:f.y});assert.deepEqual(projectWorld(180,-90,f),{x:f.x+f.width,y:f.y+f.height})});
test('full world zoom prevents panning away from the fitted map',()=>{const f=fitWorldViewport(1200,800);assert.deepEqual(clampWorldPan({x:900,y:-900},1,f),{x:0,y:0});assert.deepEqual(clampWorldPan({x:9000,y:-9000},2,f),{x:f.width/2,y:-f.height/2})});
