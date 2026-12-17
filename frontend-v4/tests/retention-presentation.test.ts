import assert from 'node:assert/strict';
import {test} from 'node:test';
import {lifecycleFilter,lifecycleExpiration,lifecycleTransitions,backupLifecycle} from '../src/retentionPresentation.ts';
test('prefix and absent filter remain distinct',()=>{assert.equal(lifecycleFilter({Prefix:'docs/'}),'Prefijo: docs/');assert.equal(lifecycleFilter(''),'Bucket completo');assert.equal(lifecycleFilter(null),null)});
test('compound filter is human readable',()=>assert.equal(lifecycleFilter({And:{Prefix:'docs/',Tags:[{Key:'class',Value:'archive'}],ObjectSizeGreaterThan:100}}),'Prefijo: docs/ · Etiqueta: class = archive · Tamaño mayor que (bytes): 100'));
test('expiration supports day, date and previous versions',()=>{assert.equal(lifecycleExpiration({Days:365}),'365 días');assert.equal(lifecycleExpiration({Date:'2027-01-01'}),'Fecha: 2027-01-01');assert.equal(lifecycleExpiration({NoncurrentDays:30,NewerNoncurrentVersions:2}),'30 días · Versiones más recientes conservadas: 2')});
test('transition list retains every observed action',()=>assert.equal(lifecycleTransitions([{Days:90,StorageClass:'GLACIER'},{NoncurrentDays:180,StorageClass:'DEEP_ARCHIVE'}]),'GLACIER · 90 días; DEEP_ARCHIVE · 180 días'));
test('backup retention separates unknown, cold storage and expiry',()=>{assert.equal(backupLifecycle(null),null);assert.equal(backupLifecycle({DeleteAfterDays:365,MoveToColdStorageAfterDays:90}),'Eliminar después de 365 días · Almacenamiento frío después de 90 días')});
