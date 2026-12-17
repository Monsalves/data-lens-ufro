import React from 'react';
import {TYPES, type Resource} from './model.ts';
import {NODE_HEIGHT, NODE_WIDTH, type LayoutClusterItem} from './assetMapLayout.ts';
import bedrock from './assets/aws/bedrock.svg';
import agentcore from './assets/aws/agentcore.svg';
import bucket from './assets/aws/bucket.svg';
import vector from './assets/aws/vector.svg';
import opensearch from './assets/aws/opensearch.svg';
import kms from './assets/aws/kms.svg';
import iam from './assets/aws/iam.svg';
import cloudwatch from './assets/aws/cloudwatch.svg';
import logs from './assets/aws/logs.svg';
import cloudtrail from './assets/aws/cloudtrail.svg';
import backup from './assets/aws/backup.svg';
import vault from './assets/aws/vault.svg';

const officialIcons: Record<string, string> = {
  agent: bedrock,
  agent_alias: bedrock,
  knowledge_base: bedrock,
  inference_profile: bedrock,
  data_source: bedrock,
  runtime: agentcore,
  agent_endpoint: agentcore,
  harness: agentcore,
  gateway: agentcore,
  s3_bucket: bucket,
  vector_bucket: vector,
  vector_index: vector,
  aoss_collection: opensearch,
  aoss_index: opensearch,
  kms_key: kms,
  iam_role: iam,
  trail: cloudtrail,
  log_group: logs,
  log_destination: cloudwatch,
  alarm: cloudwatch,
  backup_vault: vault,
  recovery_point: backup,
};

export function AssetIcon({type, size = 48, x = 0, y = 0}: {type: string; size?: number; x?: number; y?: number}) {
  const url = officialIcons[type];
  return url ? (
    <image href={url} x={x} y={y} width={size} height={size} preserveAspectRatio="xMidYMid meet" />
  ) : (
    <g transform={`translate(${x} ${y}) scale(${size / 48})`}>
      <rect x="1" y="1" width="46" height="46" rx="4" fill="#edf2f7" stroke="#8ba0b6" />
      <path d="M12 14h24v20H12z M12 20h24 M18 26h12" fill="none" stroke="#647b95" strokeWidth="2" strokeLinejoin="round" />
    </g>
  );
}

export function officialIconUrl(type: string): string | undefined {
  return officialIcons[type];
}

export const ASSET_WIDTH = NODE_WIDTH;
export const ASSET_HEIGHT = NODE_HEIGHT;
export const ASSET_CENTER_X = NODE_WIDTH / 2;
export const ASSET_CENTER_Y = NODE_HEIGHT / 2;

const kinds: Record<string, {kind: string; color: string; bg: string}> = {
  agent: {kind: 'agent', color: '#6e49b8', bg: '#f2ecfb'},
  agent_alias: {kind: 'agent', color: '#6e49b8', bg: '#f2ecfb'},
  runtime: {kind: 'agent', color: '#6e49b8', bg: '#f2ecfb'},
  inference_profile: {kind: 'agent', color: '#6e49b8', bg: '#f2ecfb'},
  agent_endpoint: {kind: 'gateway', color: '#4d6f9e', bg: '#ebf2fa'},
  harness: {kind: 'gateway', color: '#4d6f9e', bg: '#ebf2fa'},
  gateway: {kind: 'gateway', color: '#4d6f9e', bg: '#ebf2fa'},
  gateway_target: {kind: 'gateway', color: '#4d6f9e', bg: '#ebf2fa'},
  knowledge_base: {kind: 'kb', color: '#1d5bbf', bg: '#eaf1fc'},
  s3_bucket: {kind: 'bucket', color: '#2c7a4b', bg: '#e9f6ee'},
  data_source: {kind: 'source', color: '#b87424', bg: '#fcf2e3'},
  vector_bucket: {kind: 'vector', color: '#0d8280', bg: '#e5f5f4'},
  vector_index: {kind: 'vector', color: '#0d8280', bg: '#e5f5f4'},
  aoss_collection: {kind: 'vector', color: '#0d8280', bg: '#e5f5f4'},
  aoss_index: {kind: 'vector', color: '#0d8280', bg: '#e5f5f4'},
  kms_key: {kind: 'key', color: '#9c6c2d', bg: '#faf1e4'},
  trail: {kind: 'log', color: '#4b6c94', bg: '#ebf1f8'},
  log_group: {kind: 'log', color: '#4b6c94', bg: '#ebf1f8'},
  log_destination: {kind: 'log', color: '#4b6c94', bg: '#ebf1f8'},
  alarm: {kind: 'log', color: '#4b6c94', bg: '#ebf1f8'},
  backup_vault: {kind: 'vault', color: '#546c86', bg: '#edf2f7'},
  recovery_point: {kind: 'vault', color: '#546c86', bg: '#edf2f7'},
};

const fallback = {kind: 'generic', color: '#5a718a', bg: '#edf2f7'};
export function assetPalette(type: string) {
  return kinds[type] ?? fallback;
}

const truncate = (text: string, max: number) => {
  const chars = Array.from(text);
  return chars.length > max ? chars.slice(0, max - 1).join('') + '…' : text;
};

export interface AssetNodeProps {
  resource: Resource;
  x: number;
  y: number;
  selected: boolean;
  related?: boolean;
  hovered?: boolean;
  dragging?: boolean;
  dimmed: boolean;
  inDegree?: number;
  outDegree?: number;
  onSelect: () => void;
  onHover?: (hovered: boolean) => void;
  onDragStart?: (e: React.PointerEvent<SVGGElement>) => void;
}

export function AssetNode({
  resource,
  x,
  y,
  selected,
  related = false,
  hovered = false,
  dragging = false,
  dimmed,
  inDegree = 0,
  outDegree = 0,
  onSelect,
  onHover,
  onDragStart,
}: AssetNodeProps) {
  const palette = assetPalette(resource.type);
  const name = resource.name?.trim() || resource.resource_id;
  const typeLabel = TYPES[resource.type] ?? resource.type;
  const totalLinks = inDegree + outDegree;
  const isSharedHub = inDegree >= 2 && (resource.type === 'knowledge_base' || resource.type === 'vector_bucket' || resource.type === 'aoss_collection' || resource.type === 's3_bucket');
  const regionText = resource.region?.trim() || '';

  const stateClass = [
    'asset-card-node',
    selected ? 'is-selected' : '',
    related ? 'is-related' : '',
    hovered ? 'is-hovered' : '',
    dragging ? 'is-dragging' : '',
    dimmed && !selected ? 'is-dimmed' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const cardStroke = selected ? '#0972d3' : hovered || dragging ? palette.color : related ? '#5a94d6' : '#c6d4e3';
  const cardFill = selected ? '#f2f8ff' : '#ffffff';

  return (
    <g
      data-node="true"
      className={stateClass}
      role="button"
      tabIndex={0}
      aria-label={`${name} · ${typeLabel}${regionText ? ' · ' + regionText : ''}`}
      aria-pressed={selected}
      onPointerDown={e => {
        if (e.button !== 0) return;
        onDragStart?.(e);
      }}
      onClick={e => {
        e.stopPropagation();
        onSelect();
      }}
      onMouseEnter={() => onHover?.(true)}
      onMouseLeave={() => onHover?.(false)}
      onKeyDown={e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect();
        }
      }}
      transform={`translate(${x} ${y})`}
    >
      <title>{`${name} · ${typeLabel}${regionText ? ' · ' + regionText : ''}${totalLinks ? ` · ${totalLinks} vínculos` : ''}`}</title>

      {/* Outer selection / hover halo */}
      <rect
        className="asset-card-halo"
        x="-3.5"
        y="-3.5"
        width={NODE_WIDTH + 7}
        height={NODE_HEIGHT + 7}
        rx="11"
        fill="none"
        stroke={selected ? '#0972d3' : palette.color}
        strokeWidth={selected ? 2 : 1.4}
        opacity={selected ? 0.34 : hovered ? 0.24 : 0}
      />

      {/* Main card surface */}
      <rect
        className="asset-card-bg"
        x="0"
        y="0"
        width={NODE_WIDTH}
        height={NODE_HEIGHT}
        rx="8"
        fill={cardFill}
        stroke={cardStroke}
        strokeWidth={selected ? 1.8 : hovered || related ? 1.35 : 1}
        filter={selected ? 'url(#asset-shadow-active)' : 'url(#asset-shadow)'}
      />

      {/* Left category accent bar */}
      <path
        d={`M 4 1 L 4 ${NODE_HEIGHT - 1}`}
        stroke={palette.color}
        strokeWidth="3.2"
        strokeLinecap="round"
        opacity={selected || hovered || related ? 1 : 0.82}
      />

      {/* Official AWS icon container */}
      <rect
        x="13"
        y="15"
        width="44"
        height="44"
        rx="7"
        fill={palette.bg}
        stroke={selected ? '#b7d4f2' : '#e2eaf2'}
        strokeWidth="0.9"
      />
      <AssetIcon type={resource.type} size={32} x={19} y={21} />

      {/* Title */}
      <text x="66" y="29" fontSize="12" fontWeight="650" fill="#16233d">
        {truncate(name, 21)}
      </text>

      {/* Type subtitle */}
      <text x="66" y="45" fontSize="10" fontWeight="500" fill="#5b7088">
        {truncate(typeLabel, 24)}
      </text>

      {/* Bottom metadata row: region / shared badge / link count */}
      {isSharedHub ? (
        <g transform="translate(66 53)">
          <rect x="0" y="0" width="66" height="15" rx="7.5" fill={palette.bg} stroke={palette.color} strokeOpacity="0.35" strokeWidth="0.8" />
          <text x="33" y="10.5" textAnchor="middle" fontSize="8.5" fontWeight="700" fill={palette.color}>
            Compartida
          </text>
          {regionText && (
            <text x="72" y="10.5" fontSize="8.8" fill="#73879e">
              {truncate(regionText, 12)}
            </text>
          )}
        </g>
      ) : (
        <g transform="translate(66 54)">
          <text x="0" y="9.5" fontSize="8.8" fill="#73879e">
            {regionText ? truncate(regionText, 14) : totalLinks > 0 ? `${totalLinks} ${totalLinks === 1 ? 'vínculo' : 'vínculos'}` : 'Sin vínculo'}
          </text>
          {regionText && totalLinks > 0 && (
            <text x={NODE_WIDTH - 76} y="9.5" textAnchor="end" fontSize="8.8" fontWeight="600" fill="#5e7691">
              {totalLinks} {totalLinks === 1 ? 'vínculo' : 'vínculos'}
            </text>
          )}
        </g>
      )}

      {/* Subtle connection ports */}
      {inDegree > 0 && (
        <circle
          cx="0"
          cy={NODE_HEIGHT / 2}
          r={selected || hovered ? 3.5 : 2.6}
          fill={selected || hovered || related ? '#0972d3' : '#9ab0c7'}
          stroke="#ffffff"
          strokeWidth="1.2"
        />
      )}
      {outDegree > 0 && (
        <circle
          cx={NODE_WIDTH}
          cy={NODE_HEIGHT / 2}
          r={selected || hovered ? 3.5 : 2.6}
          fill={selected || hovered || related ? '#0972d3' : '#9ab0c7'}
          stroke="#ffffff"
          strokeWidth="1.2"
        />
      )}
    </g>
  );
}

export function AssetClusterNode({
  cluster,
  dimmed,
  related,
  hovered,
  dragging = false,
  matchingCount,
  onExpand,
  onHover,
  onDragStart,
}: {
  cluster: LayoutClusterItem;
  dimmed: boolean;
  related: boolean;
  hovered: boolean;
  dragging?: boolean;
  matchingCount?: number;
  onExpand: () => void;
  onHover?: (hovered: boolean) => void;
  onDragStart?: (e: React.PointerEvent<SVGGElement>) => void;
}) {
  const palette = assetPalette(cluster.type);
  const stateClass = [
    'asset-card-node',
    'asset-cluster-node',
    related ? 'is-related' : '',
    hovered ? 'is-hovered' : '',
    dragging ? 'is-dragging' : '',
    dimmed ? 'is-dimmed' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <g
      data-node="true"
      className={stateClass}
      role="button"
      tabIndex={0}
      aria-label={`Grupo de ${cluster.resources.length} recursos: ${cluster.label}. Pulsar para expandir`}
      onPointerDown={e => {
        if (e.button !== 0) return;
        onDragStart?.(e);
      }}
      onClick={e => {
        e.stopPropagation();
        onExpand();
      }}
      onMouseEnter={() => onHover?.(true)}
      onMouseLeave={() => onHover?.(false)}
      onKeyDown={e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onExpand();
        }
      }}
      transform={`translate(${cluster.x} ${cluster.y})`}
    >
      <title>{`${cluster.label} (${cluster.subtitle}) · Clic para expandir los ${cluster.resources.length} recursos`}</title>

      {/* Stacked card shadow layers */}
      <rect x="6" y="6" width={NODE_WIDTH} height={NODE_HEIGHT} rx="8" fill="#edf2f8" stroke="#c7d5e4" strokeWidth="1" />
      <rect x="3" y="3" width={NODE_WIDTH} height={NODE_HEIGHT} rx="8" fill="#f7fafe" stroke="#bfd0e2" strokeWidth="1" />

      {/* Top card */}
      <rect
        className="asset-card-bg"
        x="0"
        y="0"
        width={NODE_WIDTH}
        height={NODE_HEIGHT}
        rx="8"
        fill="#ffffff"
        stroke={hovered ? palette.color : related ? '#5a94d6' : '#adc1d6'}
        strokeWidth={hovered || related ? 1.5 : 1.1}
        strokeDasharray={hovered ? undefined : '5 3'}
        filter="url(#asset-shadow)"
      />

      {/* Accent stripe */}
      <path d={`M 4 1 L 4 ${NODE_HEIGHT - 1}`} stroke={palette.color} strokeWidth="3.2" strokeLinecap="round" />

      {/* AWS icon */}
      <rect x="13" y="15" width="44" height="44" rx="7" fill={palette.bg} stroke="#dce6f0" strokeWidth="0.9" />
      <AssetIcon type={cluster.type} size={32} x={19} y={21} />

      {/* Count pill */}
      <rect x="66" y="13" width="60" height="17" rx="8.5" fill={palette.color} />
      <text x="96" y="24.5" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="#ffffff">
        {cluster.resources.length} activos
      </text>

      {/* Expand cue */}
      <text x={NODE_WIDTH - 10} y="24.5" textAnchor="end" fontSize="9.5" fontWeight="650" fill="#0972d3">
        + Expandir
      </text>

      {/* Type label */}
      <text x="66" y="45" fontSize="11.5" fontWeight="650" fill="#16233d">
        {truncate(TYPES[cluster.type] ?? cluster.type, 21)}
      </text>

      {/* Range subtitle or match count */}
      <text x="66" y="61" fontSize="9.2" fill="#60768f">
        {matchingCount !== undefined && matchingCount < cluster.resources.length
          ? `${matchingCount} coinciden con el filtro`
          : truncate(cluster.subtitle, 24)}
      </text>

      {/* Connection ports */}
      {cluster.parentIds.length > 0 && (
        <circle cx="0" cy={NODE_HEIGHT / 2} r="3" fill={hovered || related ? '#0972d3' : '#9ab0c7'} stroke="#ffffff" strokeWidth="1.2" />
      )}
      {cluster.childIds.length > 0 && (
        <circle cx={NODE_WIDTH} cy={NODE_HEIGHT / 2} r="3" fill={hovered || related ? '#0972d3' : '#9ab0c7'} stroke="#ffffff" strokeWidth="1.2" />
      )}
    </g>
  );
}

export function assetEdgePath(a: {x: number; y: number}, b: {x: number; y: number}) {
  const ax = a.x + ASSET_CENTER_X;
  const ay = a.y + ASSET_CENTER_Y;
  const bx = b.x + ASSET_CENTER_X;
  const by = b.y + ASSET_CENTER_Y;
  if (ax === bx) {
    const dir = by >= ay ? 1 : -1;
    const sy = ay + dir * 30;
    const ey = by - dir * 30;
    return `M${ax} ${sy} C${ax + 52} ${sy + dir * 13},${bx + 52} ${ey - dir * 13},${bx} ${ey}`;
  }
  const dir = bx > ax ? 1 : -1;
  const sx = ax + dir * 31;
  const ex = bx - dir * 31;
  const m = (sx + ex) / 2;
  return `M${sx} ${ay} C${m} ${ay},${m} ${by},${ex} ${by}`;
}
