import {useEffect, useMemo, useRef, useState} from 'react';
import {type Relation, type Report, type Resource} from './model.ts';
import world from './world.json';
import {clampWorldPan, fitWorldViewport, projectWorld} from './worldViewport.ts';
import {fitGlobe, globeArcPath, globeRingPath, projectGlobe, rotateGlobe} from './globeViewport.ts';
import {
  buildSovereigntySummary,
  CERTAINTY_LABEL,
  REGION_COORDS,
  regionalRelationships,
  type GeoFlowArc,
  type RegionSummary,
} from './sovereigntyModel.ts';
import {humanRelationLabel} from './assetMapLayout.ts';
import {AssetMapCanvas} from './AssetMapCanvas.tsx';
import {ChoiceSelect, Glyph} from './ui.tsx';
import './sovereignty.css';

interface Props {
  report: Report;
  region: string;
  onSelectRegion: (region: string) => void;
  matchingIds: Set<string>;
  hasActiveFilter: boolean;
  selectedId: string;
  showLinks: boolean;
  filtersOpen: boolean;
  inspectorOpen: boolean;
  context: string;
  visibleCount: number;
  focusNonce: number;
  onSelectResource: (resource: Resource) => void;
  onClearSelection: () => void;
}

const dashForCertainty = (certainty: string) =>
  certainty === 'verified' ? undefined : certainty === 'configured' ? '6 4' : '2 5';

const certaintyColor = (certainty: string) =>
  certainty === 'verified' ? '#7ce6f7' : certainty === 'configured' ? '#f3c669' : '#b7cef2';

export function SovereigntyCanvas({
  report,
  region,
  onSelectRegion,
  matchingIds,
  hasActiveFilter,
  selectedId,
  showLinks,
  filtersOpen,
  inspectorOpen,
  context,
  visibleCount,
  focusNonce,
  onSelectResource,
  onClearSelection,
}: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const [viewport, setViewport] = useState({w: 1120, h: 680});
  const [projection, setProjection] = useState<'2d' | '3d'>('2d');
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({x: 0, y: 0});
  const [rotation, setRotation] = useState({lon: -45, lat: 15});
  const [hoveredRegion, setHoveredRegion] = useState<string>('');
  const [hoveredArcId, setHoveredArcId] = useState<string>('');
  const dragRef = useRef<{x: number; y: number; startX: number; startY: number} | null>(null);

  const isWorld = region === 'all';
  const globeMode = isWorld && projection === '3d';

  // Observe world canvas size
  useEffect(() => {
    if (!isWorld) return;
    const el = svgRef.current;
    if (!el) return;
    const update = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) setViewport({w: Math.round(r.width), h: Math.round(r.height)});
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [isWorld]);

  const summary = useMemo(
    () => buildSovereigntySummary(report, matchingIds),
    [report, matchingIds],
  );

  // All regions (unfiltered) for dropdown options
  const allSummary = useMemo(
    () => buildSovereigntySummary(report, new Set(report.resources.map(r => r.resource_id))),
    [report],
  );

  const worldFit = useMemo(
    () => fitWorldViewport(viewport.w, viewport.h, filtersOpen ? 142 : 78, 46),
    [viewport.w, viewport.h, filtersOpen],
  );
  const globeFit = useMemo(
    () => fitGlobe(viewport.w, viewport.h, filtersOpen ? 142 : 78, 46),
    [viewport.w, viewport.h, filtersOpen],
  );

  const worldPan = clampWorldPan(pan, zoom, worldFit);

  const switchProjection = (next: '2d' | '3d') => {
    setProjection(next);
    setZoom(1);
    setPan({x: 0, y: 0});
    dragRef.current = null;
  };

  // Wheel zoom in world 2D and 3D modes
  useEffect(() => {
    if (!isWorld) return;
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.14 : 1 / 1.14;
      setZoom(prev => {
        const next = Math.max(1, Math.min(3.2, Math.round(prev * factor * 100) / 100));
        if (!globeMode) {
          setPan(p => clampWorldPan(p, next, worldFit));
        }
        return next;
      });
    };
    el.addEventListener('wheel', onWheel, {passive: false});
    return () => el.removeEventListener('wheel', onWheel);
  }, [isWorld, globeMode, worldFit]);

  // Smoothly rotate globe to first active region when switching to 3D if default view doesn't face it
  const focusGlobeOnRegion = (r: string) => {
    const c = REGION_COORDS[r];
    if (!c) return;
    setRotation({lon: c[0], lat: Math.max(-55, Math.min(55, c[1]))});
  };

  const project = (lon: number, lat: number) => projectWorld(lon, lat, worldFit);

  const land = useMemo(
    () =>
      world.map(
        ring =>
          ring
            .map((p, i) => {
              const t = project(p[0], p[1]);
              return (i ? 'L' : 'M') + t.x.toFixed(1) + ' ' + t.y.toFixed(1);
            })
            .join(' ') + 'Z',
      ),
    [worldFit], // eslint-disable-line react-hooks/exhaustive-deps
  );

  const globeLand = useMemo(
    () => (globeMode ? world.map(ring => globeRingPath(ring, rotation, globeFit)).filter(Boolean) : []),
    [globeMode, rotation, globeFit],
  );

  const worldRegions = useMemo(
    () => summary.regions.filter(r => Boolean(r.coords)),
    [summary.regions],
  );

  const maxRegionCount = Math.max(1, ...worldRegions.map(r => r.resourceCount));
  const pinRadius = (count: number) => 9.5 + Math.min(5.5, (count / maxRegionCount) * 4.5 + (count > 1 ? 1 : 0));

  // Collision-free pin labels in 2D
  const pinLabels = useMemo(() => {
    const out: Record<string, {x: number; y: number}> = {};
    const sorted = [...worldRegions].sort((a, b) => project(...a.coords!).x - project(...b.coords!).x);
    for (const r of sorted) {
      const p = project(...r.coords!);
      let y = p.y + 24;
      while (Object.values(out).some(l => Math.abs(l.x - p.x) < 88 && Math.abs(l.y - y) < 22)) {
        y += 22;
      }
      out[r.region] = {x: p.x, y};
    }
    return out;
  }, [worldRegions, worldFit]); // eslint-disable-line react-hooks/exhaustive-deps

  const globeRegions = useMemo(
    () =>
      globeMode
        ? worldRegions
            .map(rs => ({rs, p: projectGlobe(...rs.coords!, rotation, globeFit)}))
            .filter(item => item.p.z >= 0)
        : [],
    [globeMode, worldRegions, rotation, globeFit],
  );

  // Region options for ChoiceSelect
  const regionOptions = useMemo(
    () => [
      {value: 'all', label: 'Vista mundial', icon: 'globe'},
      ...allSummary.regions.map(r => ({
        value: r.region,
        label: `${r.region}${r.country ? ' · ' + r.country : ''} (${summary.regionById[r.region]?.resourceCount ?? 0})`,
        icon: 'database',
      })),
      {
        value: 'unknown',
        label: `Sin región identificada · ${summary.unknownResources.length}`,
        icon: 'info',
      },
    ],
    [allSummary.regions, summary.regionById, summary.unknownResources.length],
  );

  const hoveredSummary: RegionSummary | undefined = hoveredRegion ? summary.regionById[hoveredRegion] : undefined;
  const hoveredArc: GeoFlowArc | undefined = hoveredArcId ? summary.arcs.find(a => a.id === hoveredArcId) : undefined;

  // Regional drill-down view: reuses AssetMapCanvas with full architectural clarity & persistent free dragging!
  if (!isWorld) {
    const activeRegionSummary = summary.regionById[region];
    const regionResources =
      region === 'unknown'
        ? summary.unknownResources
        : report.resources.filter(r => activeRegionSummary?.resourceIds.includes(r.resource_id));
    const regionIds = new Set(regionResources.map(r => r.resource_id));
    const regionEdges: Relation[] =
      region === 'unknown' ? [] : regionalRelationships(regionIds, report.relationships);

    const relatedRegions = activeRegionSummary
      ? [...new Set([...activeRegionSummary.incomingRegions, ...activeRegionSummary.outgoingRegions])]
      : [];
    const otherRegions = summary.regions
      .map(r => r.region)
      .filter(r => r !== region)
      .sort((a, b) => Number(relatedRegions.includes(b)) - Number(relatedRegions.includes(a)) || a.localeCompare(b));

    const regionCertText = activeRegionSummary?.certainties
      .map(c => CERTAINTY_LABEL[c] ?? c)
      .join(' · ');

    return (
      <div className="sov-region-shell">
        <AssetMapCanvas
          resources={regionResources}
          edges={regionEdges}
          matchingIds={matchingIds}
          hasActiveFilter={hasActiveFilter}
          selectedId={selectedId}
          showLinks={showLinks}
          filtersOpen={true}
          inspectorOpen={inspectorOpen}
          context={context}
          visibleCount={regionResources.length}
          focusNonce={focusNonce}
          storageKey={`datalens.sovereignty.region.v1:${report.scan_id}:${region}`}
          onSelectResource={onSelectResource}
          onClearSelection={onClearSelection}
        />

        <div className="geo-region-nav sov-region-nav">
          <div className="geo-region-nav-main">
            <button type="button" className="secondary geo-world-back" onClick={() => onSelectRegion('all')}>
              <Glyph name="back" size={15} /> Vista mundial
            </button>
            <div className="geo-region-select">
              <ChoiceSelect label="Región" value={region} onChange={onSelectRegion} options={regionOptions} />
            </div>
          </div>

          <div className="geo-region-context sov-region-context">
            <div className="sov-region-context-head">
              <b>
                {region === 'unknown' ? 'Sin región identificada' : region}
                {activeRegionSummary?.country ? ` · ${activeRegionSummary.country}` : ''}
              </b>
              {regionCertText && <span className="sov-cert-badge">{regionCertText}</span>}
              <small>
                {regionResources.length} {regionResources.length === 1 ? 'recurso' : 'recursos'} · posiciones esquemáticas
              </small>
            </div>

            {otherRegions.length > 0 && (
              <div className="geo-region-neighbors">
                <small>{relatedRegions.length > 0 ? 'Regiones conectadas y otras' : 'Otras regiones'}</small>
                {otherRegions.slice(0, 6).map(r => {
                  const isLinked = relatedRegions.includes(r);
                  return (
                    <button
                      type="button"
                      key={r}
                      className={isLinked ? 'is-linked' : ''}
                      title={isLinked ? `Flujo transfronterizo registrado con ${r}` : `Ir a ${r}`}
                      onClick={() => onSelectRegion(r)}
                    >
                      {isLinked && <Glyph name="layers" size={11} />} {r}
                    </button>
                  );
                })}
                {otherRegions.length > 6 && <small>+{otherRegions.length - 6}</small>}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  // World view (2D & 3D)
  const renderArc = (
    arc: GeoFlowArc,
    a: {x: number; y: number},
    b: {x: number; y: number},
    liftFactor: number,
  ) => {
    const color = certaintyColor(arc.certainty);
    const isFocused =
      hoveredArcId === arc.id ||
      (Boolean(hoveredRegion) && (arc.from === hoveredRegion || arc.to === hoveredRegion));
    const isDimmed = (Boolean(hoveredRegion) || Boolean(hoveredArcId)) && !isFocused;
    const midX = (a.x + b.x) / 2;
    const ctrlY = Math.min(a.y, b.y) - Math.min(88, Math.max(26, Math.abs(a.x - b.x) * liftFactor));
    const d = `M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${midX.toFixed(1)} ${ctrlY.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}`;
    const markerId =
      arc.certainty === 'verified'
        ? 'url(#sov-arrow-verified)'
        : arc.certainty === 'configured'
          ? 'url(#sov-arrow-configured)'
          : 'url(#sov-arrow-potential)';

    return (
      <g
        key={arc.id}
        className={'sov-arc-group' + (isFocused ? ' is-focused' : isDimmed ? ' is-dimmed' : '')}
        onMouseEnter={() => setHoveredArcId(arc.id)}
        onMouseLeave={() => setHoveredArcId('')}
      >
        <path
          d={d}
          fill="none"
          stroke={color}
          strokeWidth={isFocused ? 2.5 : 1.7}
          strokeDasharray={dashForCertainty(arc.certainty)}
          strokeLinecap="round"
          markerEnd={markerId}
          opacity={isDimmed ? 0.22 : 0.92}
        >
          <title>{`${arc.from} → ${arc.to} · ${humanRelationLabel(arc.relationType)} · ${CERTAINTY_LABEL[arc.certainty] ?? arc.certainty}${arc.count > 1 ? ` (×${arc.count})` : ''}`}</title>
        </path>
        {!isDimmed && (
          <path
            className="sov-arc-flow"
            d={d}
            fill="none"
            stroke="#ffffff"
            strokeWidth={isFocused ? 2.4 : 1.5}
            strokeDasharray="4 18"
            strokeLinecap="round"
            opacity={isFocused ? 0.85 : 0.45}
            pointerEvents="none"
          />
        )}
      </g>
    );
  };

  return (
    <div className="canvas-wrap geo-world-canvas sov-world-wrap">
      <svg
        ref={svgRef}
        className="explorer-canvas"
        viewBox={`0 0 ${viewport.w} ${viewport.h}`}
        onPointerDown={e => {
          if ((e.target as Element).closest('[data-node]') || (!globeMode && zoom <= 1)) return;
          dragRef.current = {
            x: e.clientX,
            y: e.clientY,
            startX: globeMode ? rotation.lon : worldPan.x,
            startY: globeMode ? rotation.lat : worldPan.y,
          };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={e => {
          const d = dragRef.current;
          if (!d) return;
          if (globeMode) {
            setRotation(rotateGlobe({lon: d.startX, lat: d.startY}, e.clientX - d.x, e.clientY - d.y, globeFit.radius * zoom));
            return;
          }
          const next = {x: d.startX + (e.clientX - d.x), y: d.startY + (e.clientY - d.y)};
          setPan(clampWorldPan(next, zoom, worldFit));
        }}
        onPointerUp={() => {
          dragRef.current = null;
        }}
        onPointerCancel={() => {
          dragRef.current = null;
        }}
      >
        <defs>
          <radialGradient id="world-ocean" cx=".34" cy=".27" r=".82">
            <stop stopColor="#265475" />
            <stop offset=".62" stopColor="#163550" />
            <stop offset="1" stopColor="#0a1d31" />
          </radialGradient>
          <radialGradient id="world-land" cx=".32" cy=".25" r=".85">
            <stop stopColor="#3f8590" />
            <stop offset="1" stopColor="#214f5d" />
          </radialGradient>
          <clipPath id="world-disc">
            <circle cx={globeFit.cx} cy={globeFit.cy} r={globeFit.radius} />
          </clipPath>
          <marker id="sov-arrow-verified" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#7ce6f7" />
          </marker>
          <marker id="sov-arrow-configured" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#f3c669" />
          </marker>
          <marker id="sov-arrow-potential" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#b7cef2" />
          </marker>
        </defs>

        {globeMode ? (
          <g
            className="world-globe"
            transform={`translate(${globeFit.cx} ${globeFit.cy}) scale(${zoom}) translate(${-globeFit.cx} ${-globeFit.cy})`}
          >
            {/* Atmospheric halo rings */}
            <circle cx={globeFit.cx} cy={globeFit.cy} r={globeFit.radius + 14} fill="none" stroke="#4daec6" strokeWidth="1" opacity=".16" />
            <circle cx={globeFit.cx} cy={globeFit.cy} r={globeFit.radius + 6} fill="none" stroke="#68c9df" strokeWidth="1.4" opacity=".32" />
            <circle cx={globeFit.cx} cy={globeFit.cy} r={globeFit.radius} fill="url(#world-ocean)" stroke="#75bfd4" strokeWidth="1.2" />

            <g clipPath="url(#world-disc)">
              {[-60, -30, 0, 30, 60].map(lat => (
                <path
                  key={'lat' + lat}
                  d={globeArcPath(
                    Array.from({length: 73}, (_, i) => [-180 + i * 5, lat]),
                    rotation,
                    globeFit,
                  )}
                  fill="none"
                  stroke="#7db8d0"
                  strokeWidth={lat === 0 ? '.85' : '.6'}
                  opacity={lat === 0 ? '.34' : '.2'}
                />
              ))}
              {[-180, -120, -60, 0, 60, 120].map(lon => (
                <path
                  key={'lon' + lon}
                  d={globeArcPath(
                    Array.from({length: 37}, (_, i) => [lon, -90 + i * 5]),
                    rotation,
                    globeFit,
                  )}
                  fill="none"
                  stroke="#7db8d0"
                  strokeWidth=".6"
                  opacity=".2"
                />
              ))}
              {globeLand.map((d, i) => (
                <path key={i} d={d} fill="url(#world-land)" stroke="#75bcc2" strokeWidth=".65" />
              ))}
              {showLinks &&
                summary.arcs.map(arc => {
                  const a = projectGlobe(...REGION_COORDS[arc.from], rotation, globeFit);
                  const b = projectGlobe(...REGION_COORDS[arc.to], rotation, globeFit);
                  return a.z >= 0 && b.z >= 0 ? renderArc(arc, a, b, 0.2) : null;
                })}
            </g>

            {globeRegions.map(({rs, p}) => {
              const r = pinRadius(rs.resourceCount);
              const ringColor = certaintyColor(rs.dominantCertainty);
              const hasFlows = rs.incomingRegions.length > 0 || rs.outgoingRegions.length > 0;
              const isFocus = hoveredRegion === rs.region;
              return (
                <g
                  key={rs.region}
                  data-node="true"
                  className={'geo-region-pin' + (isFocus ? ' is-hovered' : '')}
                  role="button"
                  tabIndex={0}
                  aria-label={`${rs.region} · ${rs.resourceCount} recursos`}
                  onClick={() => onSelectRegion(rs.region)}
                  onMouseEnter={() => setHoveredRegion(rs.region)}
                  onMouseLeave={() => setHoveredRegion('')}
                  onKeyDown={ev => {
                    if (ev.key === 'Enter' || ev.key === ' ') {
                      ev.preventDefault();
                      onSelectRegion(rs.region);
                    }
                  }}
                >
                  {hasFlows && <circle className="sov-pin-pulse" cx={p.x} cy={p.y} r={r + 8} fill={ringColor} opacity=".16" />}
                  <circle className="region-pin-halo" cx={p.x} cy={p.y} r={r + 7} fill={ringColor} opacity={isFocus ? '.28' : '.11'} />
                  <circle cx={p.x} cy={p.y} r={r + 3.2} fill="none" stroke={ringColor} strokeWidth="1" opacity=".7" strokeDasharray={dashForCertainty(rs.dominantCertainty)} />
                  <circle cx={p.x} cy={p.y} r={r} fill="#10364e" stroke={ringColor} strokeWidth="1.8" />
                  <text x={p.x} y={p.y + 3.5} fontSize="9.5" fontWeight="700" fill="#ecfdff" textAnchor="middle">
                    {rs.resourceCount}
                  </text>
                  <rect className="region-pin-label" x={p.x - 42} y={p.y + r + 7} width="84" height="20" rx="4" fill="#10283d" stroke={isFocus ? ringColor : '#5b97ae'} strokeWidth={isFocus ? '1.3' : '.85'} />
                  <text x={p.x} y={p.y + r + 20} fontSize="10.2" fontWeight="650" fill="#dff4fa" textAnchor="middle">
                    {rs.region}
                  </text>
                </g>
              );
            })}
          </g>
        ) : (
          <g
            transform={`translate(${worldPan.x} ${worldPan.y}) translate(${worldFit.cx} ${worldFit.cy}) scale(${zoom}) translate(${-worldFit.cx} ${-worldFit.cy})`}
          >
            {/* Subtle lat/lon graticule */}
            <g stroke="#5d9ab4" strokeWidth=".6" opacity=".22">
              {[-120, -60, 0, 60, 120].map(lon => {
                const p = project(lon, 0);
                return <path key={lon} d={`M${p.x} ${worldFit.y} V${worldFit.y + worldFit.height}`} />;
              })}
              {[-60, -30, 0, 30, 60].map(lat => {
                const p = project(0, lat);
                return (
                  <path
                    key={lat}
                    d={`M${worldFit.x} ${p.y} H${worldFit.x + worldFit.width}`}
                    strokeWidth={lat === 0 ? '.85' : '.6'}
                    opacity={lat === 0 ? '.42' : '1'}
                  />
                );
              })}
            </g>

            {/* Continents */}
            {land.map((d, i) => (
              <path key={i} d={d} fill="#2b5a67" stroke="#5d98a2" strokeWidth=".65" />
            ))}

            {/* Cross-region arcs */}
            {showLinks &&
              summary.arcs.map(arc => {
                const a = project(...REGION_COORDS[arc.from]);
                const b = project(...REGION_COORDS[arc.to]);
                return renderArc(arc, a, b, 0.24);
              })}

            {/* Enriched region pins */}
            {worldRegions.map(rs => {
              const p = project(...rs.coords!);
              const l = pinLabels[rs.region];
              const r = pinRadius(rs.resourceCount);
              const ringColor = certaintyColor(rs.dominantCertainty);
              const hasFlows = rs.incomingRegions.length > 0 || rs.outgoingRegions.length > 0;
              const isFocus = hoveredRegion === rs.region;
              const isNeighbor =
                Boolean(hoveredRegion) &&
                (rs.incomingRegions.includes(hoveredRegion) || rs.outgoingRegions.includes(hoveredRegion));
              const isDim = Boolean(hoveredRegion) && !isFocus && !isNeighbor;

              return (
                <g
                  key={rs.region}
                  data-node="true"
                  className={'geo-region-pin' + (isFocus ? ' is-hovered' : '')}
                  opacity={isDim ? 0.36 : 1}
                  onClick={() => onSelectRegion(rs.region)}
                  onMouseEnter={() => setHoveredRegion(rs.region)}
                  onMouseLeave={() => setHoveredRegion('')}
                  role="button"
                  tabIndex={0}
                  aria-label={`${rs.region} · ${rs.resourceCount} recursos`}
                  onKeyDown={e => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectRegion(rs.region);
                    }
                  }}
                >
                  {hasFlows && <circle className="sov-pin-pulse" cx={p.x} cy={p.y} r={r + 8} fill={ringColor} opacity=".16" />}
                  <circle className="region-pin-halo" cx={p.x} cy={p.y} r={r + 7} fill={ringColor} opacity={isFocus ? '.28' : '.11'} />
                  <circle cx={p.x} cy={p.y} r={r + 3.2} fill="none" stroke={ringColor} strokeWidth="1" opacity=".72" strokeDasharray={dashForCertainty(rs.dominantCertainty)} />
                  <circle cx={p.x} cy={p.y} r={r} fill="#10364e" stroke={ringColor} strokeWidth="1.8" />
                  <text x={p.x} y={p.y + 3.5} textAnchor="middle" fontSize="9.5" fontWeight="700" fill="#ecfdff">
                    {rs.resourceCount}
                  </text>
                  <path d={`M${p.x} ${p.y + r + 2} L${l.x} ${l.y - 10}`} stroke="#7db6c9" strokeWidth=".85" opacity=".8" />
                  <rect
                    className="region-pin-label"
                    x={l.x - 42}
                    y={l.y - 10}
                    width="84"
                    height="20"
                    rx="4"
                    fill="#10283d"
                    stroke={isFocus || isNeighbor ? ringColor : '#5b97ae'}
                    strokeWidth={isFocus ? '1.3' : '.85'}
                  />
                  <text x={l.x} y={l.y + 3} textAnchor="middle" fontSize="10.2" fontWeight="650" fill="#dff4fa">
                    {rs.region}
                  </text>
                </g>
              );
            })}
          </g>
        )}
      </svg>

      {/* Top controls: 2D/3D toggle + Region selector + Residency Summary HUD */}
      <div className="geo-region-nav sov-world-nav">
        <div className="geo-region-nav-main">
          <div className="geo-projection-toggle" role="group" aria-label="Proyección del mapa">
            <button
              type="button"
              aria-pressed={projection === '2d'}
              className={projection === '2d' ? 'active' : ''}
              onClick={() => switchProjection('2d')}
            >
              2D
            </button>
            <button
              type="button"
              aria-pressed={projection === '3d'}
              className={projection === '3d' ? 'active' : ''}
              onClick={() => {
                switchProjection('3d');
                if (worldRegions[0]) focusGlobeOnRegion(worldRegions[0].region);
              }}
            >
              3D
            </button>
          </div>
          <div className="geo-region-select">
            <ChoiceSelect label="Región" value={region} onChange={onSelectRegion} options={regionOptions} />
          </div>
        </div>

        {/* Residency Summary HUD */}
        <div className="sov-summary-hud" aria-label="Resumen de soberanía y residencia">
          <div className="sov-stat">
            <strong>{summary.regions.length}</strong>
            <span>{summary.regions.length === 1 ? 'Región' : 'Regiones'}</span>
          </div>
          <div className="sov-stat" title={summary.countries.join(', ') || 'Sin países informados'}>
            <strong>{summary.countries.length}</strong>
            <span>{summary.countries.length === 1 ? 'Jurisdicción' : 'Jurisdicciones'}</span>
          </div>
          <div className="sov-stat" title="Flujos transfronterizos observados en CUM-02">
            <strong>{summary.flowCounts.total}</strong>
            <span>Flujos entre regiones</span>
          </div>
          {summary.unknownResources.length > 0 && (
            <button
              type="button"
              className="sov-stat sov-stat-warn"
              onClick={() => onSelectRegion('unknown')}
              title="Ver activos sin región identificada"
            >
              <strong>{summary.unknownResources.length}</strong>
              <span>Sin región →</span>
            </button>
          )}
        </div>
      </div>

      {/* Interactive Region / Arc Hover Card */}
      {(hoveredSummary || hoveredArc) && (
        <div className="sov-hover-card" role="status" aria-live="polite">
          {hoveredSummary ? (
            <>
              <div className="sov-hover-head">
                <b>{hoveredSummary.region}</b>
                {hoveredSummary.country && <span>{hoveredSummary.country}</span>}
              </div>
              <div className="sov-hover-meta">
                <span>
                  {hoveredSummary.resourceCount} {hoveredSummary.resourceCount === 1 ? 'activo' : 'activos'}
                </span>
                <span>·</span>
                <span>{CERTAINTY_LABEL[hoveredSummary.dominantCertainty] ?? hoveredSummary.dominantCertainty}</span>
              </div>
              {hoveredSummary.typeBreakdown.length > 0 && (
                <div className="sov-hover-chips">
                  {hoveredSummary.typeBreakdown.slice(0, 4).map(item => (
                    <span key={item.type}>
                      {item.count} {item.label}
                    </span>
                  ))}
                </div>
              )}
              {(hoveredSummary.outgoingRegions.length > 0 || hoveredSummary.incomingRegions.length > 0) && (
                <div className="sov-hover-flows">
                  {hoveredSummary.outgoingRegions.length > 0 && (
                    <small>Salidas → {hoveredSummary.outgoingRegions.join(', ')}</small>
                  )}
                  {hoveredSummary.incomingRegions.length > 0 && (
                    <small>Entradas ← {hoveredSummary.incomingRegions.join(', ')}</small>
                  )}
                </div>
              )}
              <small className="sov-hover-cta">Clic para explorar recursos en esta región</small>
            </>
          ) : hoveredArc ? (
            <>
              <div className="sov-hover-head">
                <b>
                  {hoveredArc.from} → {hoveredArc.to}
                </b>
              </div>
              <div className="sov-hover-meta">
                <span>{humanRelationLabel(hoveredArc.relationType)}</span>
                <span>·</span>
                <span>{CERTAINTY_LABEL[hoveredArc.certainty] ?? hoveredArc.certainty}</span>
                {hoveredArc.count > 1 && <span>· ×{hoveredArc.count}</span>}
              </div>
            </>
          ) : null}
        </div>
      )}

      {/* Bottom-left legend + caption + context */}
      <div className="sov-hud-bottom-left">
        <div className="sov-legend" aria-label="Leyenda de certeza de localización">
          <span className="sov-legend-item">
            <i className="verified" />
            Verificada
          </span>
          <span className="sov-legend-item">
            <i className="configured" />
            Configurada
          </span>
          <span className="sov-legend-item">
            <i className="potential" />
            Potencial
          </span>
        </div>
        <div className="canvas-caption">
          {globeMode
            ? 'Arrastra para girar · rueda para zoom · selecciona una región'
            : zoom > 1
              ? 'Arrastra para desplazarte · rueda para zoom · selecciona una región'
              : 'Rueda para zoom · selecciona una región · mapa completo'}{' '}
          · {visibleCount} recursos
        </div>
        <div className="immersive-context" title={context}>
          {context}
        </div>
      </div>

      {/* Zoom controls */}
      <div className="floating zoom immersive-zoom">
        <button
          type="button"
          aria-label="Acercar"
          title="Acercar"
          disabled={zoom >= 3.2}
          onClick={() => setZoom(z => Math.min(3.2, Math.round((z + 0.25) * 100) / 100))}
        >
          +
        </button>
        <span>{Math.round(zoom * 100)}%</span>
        <button
          type="button"
          aria-label="Alejar"
          title="Alejar"
          disabled={zoom <= 1}
          onClick={() => {
            const next = Math.max(1, Math.round((zoom - 0.25) * 100) / 100);
            if (!globeMode) setPan(p => clampWorldPan(p, next, worldFit));
            setZoom(next);
          }}
        >
          −
        </button>
        <button
          type="button"
          aria-label="Restablecer vista"
          title="Restablecer vista"
          onClick={() => {
            setPan({x: 0, y: 0});
            setZoom(1);
            if (globeMode) setRotation({lon: -45, lat: 15});
          }}
        >
          <Glyph name="reset" size={17} />
        </button>
      </div>
    </div>
  );
}
