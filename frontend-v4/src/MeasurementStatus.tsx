import StatusIndicator from '@cloudscape-design/components/status-indicator';
import {STATES, type Status} from './model.ts';

const types = {
 MEASURED: 'success',
 PARTIALLY_MEASURED: 'warning',
 NOT_MEASURED: 'stopped',
 NOT_APPLICABLE: 'info',
} as const;

export function MeasurementStatus({s}:{s?:Status}) {
 return <StatusIndicator type={s ? types[s] : 'not-started'}>{s ? STATES[s] : 'No incluida'}</StatusIndicator>;
}
