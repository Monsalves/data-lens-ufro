import {readFileSync} from 'node:fs';
import {renderDiagnostic} from '../src/printDiagnostic.ts';

const args=JSON.parse(readFileSync(0,'utf8'));
process.stdout.write(renderDiagnostic(...args));
