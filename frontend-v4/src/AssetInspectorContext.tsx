import React, {useState} from 'react';
import {TYPES, type Relation, type Resource} from './model.ts';
import {BAND_META, humanRelationLabel, resourceBand} from './assetMapLayout.ts';
import {officialIconUrl} from './AssetNode.tsx';
import {Glyph} from './ui.tsx';

interface Props {
  resource: Resource;
  allResources: Resource[];
  relationships: Relation[];
  relatedCount: number;
  onSelectResource: (resource: Resource) => void;
  onFocusOnMap: () => void;
  onClearSelection: () => void;
}

export function AssetInspectorContext({
  resource,
  allResources,
  relationships,
  relatedCount,
  onSelectResource,
  onFocusOnMap,
  onClearSelection,
}: Props) {
  const [expandedIn, setExpandedIn] = useState(false);
  const [expandedOut, setExpandedOut] = useState(false);

  const byId = new Map(allResources.map(r => [r.resource_id, r]));
  const band = BAND_META[resourceBand(resource.type)];
  const iconUrl = officialIconUrl(resource.type);

  const incoming = relationships
    .filter(e => e.to_resource_id === resource.resource_id && byId.has(e.from_resource_id))
    .map(e => ({edge: e, target: byId.get(e.from_resource_id)!}));

  const outgoing = relationships
    .filter(e => e.from_resource_id === resource.resource_id && e.to_resource_id && byId.has(e.to_resource_id))
    .map(e => ({edge: e, target: byId.get(e.to_resource_id!)!}));

  const renderGroup = (
    title: string,
    direction: 'in' | 'out',
    rows: Array<{edge: Relation; target: Resource}>,
    expanded: boolean,
    setExpanded: (v: boolean) => void,
  ) => {
    if (!rows.length) return null;
    const limit = 5;
    const visible = expanded ? rows : rows.slice(0, limit);
    return (
      <div className="asset-inspector-rel-group">
        <div className="asset-inspector-rel-heading">
          <span>{title}</span>
          <small>{rows.length}</small>
        </div>
        <div className="asset-inspector-rel-list">
          {visible.map(({edge, target}) => {
            const targetIcon = officialIconUrl(target.type);
            return (
              <button
                key={edge.relationship_id}
                type="button"
                className="asset-inspector-rel-chip"
                onClick={() => onSelectResource(target)}
                title={`Ir a ${target.name ?? target.resource_id} (${humanRelationLabel(edge.relation_type)})`}
              >
                <span className="asset-inspector-rel-icon">
                  {targetIcon ? (
                    <img src={targetIcon} alt="" width={18} height={18} />
                  ) : (
                    <Glyph name="layers" size={14} />
                  )}
                </span>
                <span className="asset-inspector-rel-copy">
                  <b>{target.name?.trim() || target.resource_id}</b>
                  <small>
                    {direction === 'in' ? '← ' : '→ '}
                    {humanRelationLabel(edge.relation_type)} · {TYPES[target.type] ?? target.type}
                  </small>
                </span>
                <Glyph name="arrow" size={13} />
              </button>
            );
          })}
        </div>
        {rows.length > limit && (
          <button
            type="button"
            className="link asset-inspector-more"
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? 'Mostrar menos' : `Ver ${rows.length - limit} conexiones más`}
          </button>
        )}
      </div>
    );
  };

  return (
    <div
      className="asset-inspector-context"
      style={{'--band-accent': band.accent, '--band-tint': band.tint, '--band-border': band.border} as React.CSSProperties}
    >
      <div className="asset-inspector-hero">
        <span className="asset-inspector-aws-icon">
          {iconUrl ? <img src={iconUrl} alt="" width={28} height={28} /> : <Glyph name="layers" size={22} />}
        </span>
        <div className="asset-inspector-hero-meta">
          <span className="asset-inspector-band-pill">
            <i />
            {band.title}
          </span>
          <small>
            {relatedCount > 1
              ? `${relatedCount - 1} ${relatedCount - 1 === 1 ? 'activo relacionado' : 'activos relacionados'} en la cadena`
              : 'Sin dependencias directas visibles'}
          </small>
        </div>
        <div className="asset-inspector-actions">
          <button
            type="button"
            className="secondary asset-inspector-btn"
            onClick={onFocusOnMap}
            title="Centrar este recurso en el mapa"
            aria-label="Centrar recurso en el mapa"
          >
            <Glyph name="search" size={14} />
            <span>Centrar</span>
          </button>
          <button
            type="button"
            className="icon-button asset-inspector-close"
            onClick={onClearSelection}
            title="Quitar selección"
            aria-label="Quitar selección"
          >
            ×
          </button>
        </div>
      </div>

      {(incoming.length > 0 || outgoing.length > 0) && (
        <div className="asset-inspector-relations">
          {renderGroup('Dependencias entrantes', 'in', incoming, expandedIn, setExpandedIn)}
          {renderGroup('Conexiones salientes', 'out', outgoing, expandedOut, setExpandedOut)}
        </div>
      )}
    </div>
  );
}
