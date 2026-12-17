import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {type Relation, type Resource} from './model.ts';
import {
  applyLayoutOffsets,
  computeAssetMapLayout,
  computeEdgeCurve,
  computeRelatedChain,
  fitGraphToViewport,
  humanRelationLabel,
  type AssetMapLayout,
  type BandId,
} from './assetMapLayout.ts';
import {AssetClusterNode, AssetNode, assetPalette} from './AssetNode.tsx';
import {Glyph} from './ui.tsx';

interface Props {
  resources: Resource[];
  edges: Relation[];
  matchingIds: Set<string>;
  hasActiveFilter: boolean;
  selectedId: string;
  showLinks: boolean;
  filtersOpen: boolean;
  inspectorOpen: boolean;
  context: string;
  visibleCount: number;
  focusNonce: number;
  storageKey?: string;
  onSelectResource: (resource: Resource) => void;
  onClearSelection: () => void;
}

const MIN_ZOOM = 0.2;
const MAX_ZOOM = 2.5;

const edgeTooltip = (edge: Relation) =>
  [edge.relation_type, edge.certainty, edge.provenance, edge.reason].filter(Boolean).join(' · ');

const dashForCertainty = (certainty: string) =>
  certainty === 'verified' ? undefined : certainty === 'configured' ? '6 4' : '2 4';

function loadSavedOffsets(storageKey?: string): Record<string, {dx: number; dy: number}> {
  if (!storageKey || typeof window === 'undefined') return {};
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    const clean: Record<string, {dx: number; dy: number}> = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (v && typeof v === 'object' && typeof (v as {dx?: unknown}).dx === 'number' && typeof (v as {dy?: unknown}).dy === 'number') {
        clean[k] = {dx: (v as {dx: number}).dx, dy: (v as {dy: number}).dy};
      }
    }
    return clean;
  } catch {
    return {};
  }
}

function saveOffsets(storageKey: string | undefined, offsets: Record<string, {dx: number; dy: number}>) {
  if (!storageKey || typeof window === 'undefined') return;
  try {
    if (Object.keys(offsets).length === 0) {
      window.localStorage.removeItem(storageKey);
    } else {
      window.localStorage.setItem(storageKey, JSON.stringify(offsets));
    }
  } catch {
    // Ignore quota or storage restriction errors
  }
}

export function AssetMapCanvas({
  resources,
  edges,
  matchingIds,
  hasActiveFilter,
  selectedId,
  showLinks,
  filtersOpen,
  inspectorOpen,
  context,
  visibleCount,
  focusNonce,
  storageKey,
  onSelectResource,
  onClearSelection,
}: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const minimapRef = useRef<SVGSVGElement>(null);
  const [viewport, setViewport] = useState({w: 0, h: 0});
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({x: 0, y: 0});
  const [animating, setAnimating] = useState(false);
  const [hoveredId, setHoveredId] = useState<string>('');
  const [groupLargeSets, setGroupLargeSets] = useState(true);
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(() => new Set());
  const [offsets, setOffsets] = useState<Record<string, {dx: number; dy: number}>>(() => loadSavedOffsets(storageKey));
  const [draggingIds, setDraggingIds] = useState<Set<string> | null>(null);
  const dragRef = useRef<{x: number; y: number; startX: number; startY: number; moved: boolean} | null>(null);
  const blockDragRef = useRef<{
    ids: string[];
    startX: number;
    startY: number;
    initial: Record<string, {dx: number; dy: number}>;
    moved: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);
  const minimapDragRef = useRef(false);
  const hasAutoFittedRef = useRef(false);

  // Track canvas container dimensions
  useEffect(() => {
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
  }, []);

  // Reload persisted positions when dataset or storageKey changes
  const datasetSignature = useMemo(
    () => `${storageKey ?? ''}|${resources.length}:${resources[0]?.resource_id ?? ''}:${resources[resources.length - 1]?.resource_id ?? ''}`,
    [storageKey, resources],
  );
  useEffect(() => {
    setExpandedClusters(new Set());
    setOffsets(loadSavedOffsets(storageKey));
    hasAutoFittedRef.current = false;
  }, [datasetSignature, storageKey]);

  // Persist manual offsets whenever they change
  useEffect(() => {
    saveOffsets(storageKey, offsets);
  }, [storageKey, offsets]);

  const baseLayout: AssetMapLayout = useMemo(
    () =>
      computeAssetMapLayout(resources, edges, {
        groupLargeSets,
        expandedClusters,
        selectedId,
        matchingIds,
        autoExpandMatching: hasActiveFilter,
      }),
    [resources, edges, groupLargeSets, expandedClusters, selectedId, matchingIds, hasActiveFilter],
  );

  const layout: AssetMapLayout = useMemo(
    () => applyLayoutOffsets(baseLayout, offsets),
    [baseLayout, offsets],
  );

  // Compute related chain for selection (or hover preview when nothing is selected)
  const activeFocusResourceId = selectedId || (hoveredId && !hoveredId.startsWith('cluster:') ? hoveredId : '');
  const chain = useMemo(
    () => computeRelatedChain(activeFocusResourceId, edges),
    [activeFocusResourceId, edges],
  );

  const effViewport = {w: viewport.w || 1120, h: viewport.h || 680};

  const visibleRightInset = useMemo(() => {
    if (!inspectorOpen || effViewport.w <= 650) return 24;
    const panelWidth = effViewport.w <= 1050 ? Math.min(420, effViewport.w * 0.46) : Math.min(460, effViewport.w * 0.43);
    return panelWidth + 24;
  }, [inspectorOpen, effViewport.w]);

  const fitPadding = useMemo(
    () => ({
      top: filtersOpen ? 136 : 74,
      right: visibleRightInset,
      bottom: 84,
      left: 28,
    }),
    [filtersOpen, visibleRightInset],
  );

  const fitToView = useCallback(
    (animate = true) => {
      if (!layout.items.length || viewport.w < 100 || viewport.h < 100) {
        return;
      }
      const next = fitGraphToViewport(layout.bounds, viewport, fitPadding);
      setAnimating(animate);
      setZoom(next.zoom);
      setPan(next.pan);
    },
    [layout.items.length, layout.bounds, viewport, fitPadding],
  );

  // Initial auto-fit once real viewport & layout are ready
  useEffect(() => {
    if (viewport.w < 100 || viewport.h < 100) return;
    if (!hasAutoFittedRef.current) {
      hasAutoFittedRef.current = true;
      fitToView(false);
    }
  }, [viewport.w, viewport.h, fitToView]);

  // Center on selected resource when triggered explicitly (search / inspector focus button)
  useEffect(() => {
    if (!focusNonce || !selectedId) return;
    const itemId = layout.resourceToItemId[selectedId];
    const item = itemId ? layout.itemById[itemId] : undefined;
    if (!item) return;
    const targetZoom = Math.max(zoom, 0.92);
    const centerX = fitPadding.left + (viewport.w - fitPadding.left - fitPadding.right) / 2;
    const centerY = fitPadding.top + (viewport.h - fitPadding.top - fitPadding.bottom) / 2;
    setAnimating(true);
    setZoom(targetZoom);
    setPan({
      x: centerX - (item.x + item.width / 2) * targetZoom,
      y: centerY - (item.y + item.height / 2) * targetZoom,
    });
  }, [focusNonce]); // eslint-disable-line react-hooks/exhaustive-deps

  // Smooth wheel zoom centered on cursor
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const pointerX = e.clientX - rect.left;
      const pointerY = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
      setAnimating(false);
      setZoom(prevZoom => {
        const nextZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(prevZoom * factor * 100) / 100));
        if (nextZoom === prevZoom) return prevZoom;
        const ratio = nextZoom / prevZoom;
        setPan(prevPan => ({
          x: pointerX - (pointerX - prevPan.x) * ratio,
          y: pointerY - (pointerY - prevPan.y) * ratio,
        }));
        return nextZoom;
      });
    };
    el.addEventListener('wheel', onWheel, {passive: false});
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  // Keyboard shortcuts for zoom & escape
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT')) {
        return;
      }
      if (e.key === 'Escape' && selectedId) {
        onClearSelection();
      } else if (e.key === '0') {
        fitToView(true);
      } else if (e.key === '+' || e.key === '=') {
        zoomByStep(0.18);
      } else if (e.key === '-') {
        zoomByStep(-0.18);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedId, onClearSelection, fitToView]); // eslint-disable-line react-hooks/exhaustive-deps

  const zoomByStep = (delta: number) => {
    const cx = fitPadding.left + (viewport.w - fitPadding.left - fitPadding.right) / 2;
    const cy = fitPadding.top + (viewport.h - fitPadding.top - fitPadding.bottom) / 2;
    setAnimating(true);
    setZoom(prev => {
      const next = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round((prev + delta) * 100) / 100));
      if (next === prev) return prev;
      const ratio = next / prev;
      setPan(p => ({x: cx - (cx - p.x) * ratio, y: cy - (cy - p.y) * ratio}));
      return next;
    });
  };

  const toggleCluster = (clusterId: string) => {
    setExpandedClusters(prev => {
      const next = new Set(prev);
      if (next.has(clusterId)) next.delete(clusterId);
      else next.add(clusterId);
      return next;
    });
  };

  const toggleGroupAll = () => {
    if (groupLargeSets && expandedClusters.size === 0) {
      setGroupLargeSets(false);
    } else {
      setGroupLargeSets(true);
      setExpandedClusters(new Set());
    }
    requestAnimationFrame(() => {
      hasAutoFittedRef.current = false;
    });
  };

  // Minimap navigation (click + drag)
  const panFromMinimapEvent = (e: React.PointerEvent<SVGSVGElement>) => {
    const svg = minimapRef.current;
    if (!svg) return;
    const ctm = svg.getScreenCTM();
    if (!ctm) return;
    const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(ctm.inverse());
    const cx = fitPadding.left + (viewport.w - fitPadding.left - fitPadding.right) / 2;
    const cy = fitPadding.top + (viewport.h - fitPadding.top - fitPadding.bottom) / 2;
    setAnimating(false);
    setPan({x: cx - pt.x * zoom, y: cy - pt.y * zoom});
  };

  // Determine edge visual tier for proper z-order rendering
  const renderedEdges = useMemo(() => {
    if (!showLinks) return [];
    return layout.edges
      .map(edge => {
        const from = layout.itemById[edge.fromId];
        const to = layout.itemById[edge.toId];
        if (!from || !to) return null;

        const touchesHovered = Boolean(hoveredId && (edge.fromId === hoveredId || edge.toId === hoveredId));
        const isDirectSelected = Boolean(
          selectedId && edge.sourceEdges.some(se => chain.directEdges.has(se.relationship_id)),
        );
        const isInChain = Boolean(
          activeFocusResourceId && edge.sourceEdges.some(se => chain.chainEdges.has(se.relationship_id)),
        );
        const hasFocus = Boolean(selectedId || hoveredId);
        const isActive = isDirectSelected || touchesHovered;
        const isDimmed = hasFocus && !isActive && !isInChain;

        const curve = computeEdgeCurve(from, to, edge.toBandOrder - edge.fromBandOrder);
        const tier = isActive ? 3 : isInChain ? 2 : isDimmed ? 0 : 1;
        return {edge, curve, isActive, isInChain, isDimmed, tier};
      })
      .filter((x): x is NonNullable<typeof x> => x !== null)
      .sort((a, b) => a.tier - b.tier);
  }, [showLinks, layout.edges, layout.itemById, hoveredId, selectedId, activeFocusResourceId, chain]);

  // Dot-matrix background aligned with pan/zoom
  const dotSpacing = Math.max(14, 24 * zoom);
  const dotOffsetX = ((pan.x % dotSpacing) + dotSpacing) % dotSpacing;
  const dotOffsetY = ((pan.y % dotSpacing) + dotSpacing) % dotSpacing;

  const hasCollapsedClusters = layout.items.some(it => it.kind === 'cluster');
  const hasAnyClusterableGroup = layout.clusterIds.length > 0;
  const clusteredCount = layout.items.reduce((sum, it) => sum + (it.kind === 'cluster' ? it.resources.length : 0), 0);
  const hasCustomPositions = Object.keys(offsets).length > 0;

  const startBlockDrag = (ids: string[], e: React.PointerEvent<SVGGElement>) => {
    if (!ids.length) return;
    e.stopPropagation();
    const initial: Record<string, {dx: number; dy: number}> = {};
    for (const id of ids) {
      initial[id] = offsets[id] ?? {dx: 0, dy: 0};
    }
    blockDragRef.current = {ids, startX: e.clientX, startY: e.clientY, initial, moved: false};
    setAnimating(false);
    // Capture on the dragged item so a stationary press still clicks that item.
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const startBandDrag = (bandId: BandId, e: React.PointerEvent<SVGGElement>) => {
    const ids = layout.items.filter(it => it.band === bandId).map(it => it.id);
    startBlockDrag(ids, e);
  };

  return (
    <div className="canvas-wrap architecture-canvas asset-map-canvas-wrap">
      <svg
        ref={svgRef}
        className={'explorer-canvas asset-map-svg' + (draggingIds ? ' is-dragging-block' : '')}
        viewBox={`0 0 ${effViewport.w} ${effViewport.h}`}
        onPointerDown={e => {
          if ((e.target as Element).closest('[data-node],[data-band-handle]')) return;
          dragRef.current = {x: e.clientX, y: e.clientY, startX: pan.x, startY: pan.y, moved: false};
          setAnimating(false);
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={e => {
          const bd = blockDragRef.current;
          if (bd) {
            const rawDx = e.clientX - bd.startX;
            const rawDy = e.clientY - bd.startY;
            if (!bd.moved && Math.hypot(rawDx, rawDy) > 4) {
              bd.moved = true;
              setDraggingIds(new Set(bd.ids));
            }
            if (bd.moved) {
              const deltaX = rawDx / zoom;
              const deltaY = rawDy / zoom;
              setOffsets(prev => {
                const next = {...prev};
                for (const id of bd.ids) {
                  const base = bd.initial[id] ?? {dx: 0, dy: 0};
                  next[id] = {dx: base.dx + deltaX, dy: base.dy + deltaY};
                }
                return next;
              });
            }
            return;
          }
          const d = dragRef.current;
          if (!d) return;
          const dx = e.clientX - d.x;
          const dy = e.clientY - d.y;
          if (Math.abs(dx) > 3 || Math.abs(dy) > 3) d.moved = true;
          setPan({x: d.startX + dx, y: d.startY + dy});
        }}
        onPointerUp={e => {
          if (blockDragRef.current) {
            const wasDragged = blockDragRef.current.moved;
            blockDragRef.current = null;
            setDraggingIds(null);
            if (wasDragged) {
              suppressClickRef.current = true;
              requestAnimationFrame(() => {
                suppressClickRef.current = false;
              });
            }
            return;
          }
          const d = dragRef.current;
          dragRef.current = null;
          if (d && !d.moved && !(e.target as Element).closest('[data-node],[data-band-handle]') && selectedId) {
            onClearSelection();
          }
        }}
        onPointerCancel={() => {
          blockDragRef.current = null;
          setDraggingIds(null);
          dragRef.current = null;
        }}
        onDoubleClick={e => {
          if ((e.target as Element).closest('[data-node],[data-band-handle]')) return;
          fitToView(true);
        }}
      >
        <defs>
          <pattern
            id="asset-canvas-dots"
            x={dotOffsetX}
            y={dotOffsetY}
            width={dotSpacing}
            height={dotSpacing}
            patternUnits="userSpaceOnUse"
          >
            <circle cx="1.2" cy="1.2" r="1.05" fill="#bfd0e2" opacity="0.62" />
          </pattern>

          <filter id="asset-shadow" x="-10%" y="-14%" width="120%" height="136%">
            <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#183252" floodOpacity="0.075" />
          </filter>
          <filter id="asset-shadow-active" x="-14%" y="-18%" width="128%" height="146%">
            <feDropShadow dx="0" dy="4" stdDeviation="6" floodColor="#0972d3" floodOpacity="0.18" />
          </filter>

          <marker id="edge-arrow-default" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#8fa4bc" />
          </marker>
          <marker id="edge-arrow-chain" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#3a74c4" />
          </marker>
          <marker id="edge-arrow-active" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7.5" markerHeight="7.5" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#0972d3" />
          </marker>
          <marker id="edge-arrow-dim" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#cfdbe6" />
          </marker>
        </defs>

        {/* Subtle infinite dot-matrix background */}
        <rect x="0" y="0" width={effViewport.w} height={effViewport.h} fill="url(#asset-canvas-dots)" />

        {/* World transform group */}
        <g
          className={'asset-map-world' + (animating ? ' is-animating' : '')}
          style={{transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`}}
        >
          {/* Architectural layer swimlanes */}
          {layout.bands.map(band => (
            <g key={band.id} className="asset-band-group">
              <rect
                x={band.x}
                y={band.y}
                width={band.width}
                height={band.height}
                rx="12"
                fill={band.meta.tint}
                fillOpacity="0.72"
                stroke={band.meta.border}
                strokeWidth="1.1"
              />
              <g
                data-band-handle="true"
                className="asset-band-handle"
                onPointerDown={e => {
                  if (e.button !== 0) return;
                  startBandDrag(band.id, e);
                }}
              >
                <title>Arrastra para mover toda la capa «{band.meta.title}»</title>
                <rect
                  x={band.x}
                  y={band.y}
                  width={band.width}
                  height="34"
                  rx="12"
                  fill={band.meta.tint}
                />
                <line
                  x1={band.x + 12}
                  y1={band.y + 34}
                  x2={band.x + band.width - 12}
                  y2={band.y + 34}
                  stroke={band.meta.border}
                  strokeWidth="0.9"
                  opacity="0.8"
                />
                <circle cx={band.x + 16} cy={band.y + 17} r="4" fill={band.meta.accent} />
                <text
                  x={band.x + 27}
                  y={band.y + 21}
                  fontSize="11"
                  fontWeight="700"
                  letterSpacing="0.02em"
                  fill="#243b53"
                >
                  {band.meta.title}
                </text>
                <g transform={`translate(${band.x + band.width - 14} ${band.y + 17})`}>
                  <rect x="-26" y="-9" width="26" height="18" rx="9" fill="#ffffff" stroke={band.meta.border} strokeWidth="0.9" />
                  <text x="-13" y="3.5" textAnchor="middle" fontSize="9.5" fontWeight="700" fill={band.meta.accent}>
                    {band.resourceCount}
                  </text>
                </g>
              </g>
            </g>
          ))}

          {/* Relationships */}
          <g className="asset-edges-layer">
            {renderedEdges.map(({edge, curve, isActive, isInChain, isDimmed}) => {
              const stroke = isActive
                ? '#0972d3'
                : isInChain
                  ? '#3a74c4'
                  : isDimmed
                    ? '#d3dde8'
                    : '#8fa4bc';
              const strokeWidth = isActive ? 2.3 : isInChain ? 1.85 : isDimmed ? 1.05 : 1.45;
              const marker = isActive
                ? 'url(#edge-arrow-active)'
                : isInChain
                  ? 'url(#edge-arrow-chain)'
                  : isDimmed
                    ? 'url(#edge-arrow-dim)'
                    : 'url(#edge-arrow-default)';

              return (
                <g key={edge.id} className={'asset-edge' + (isActive ? ' is-active' : isDimmed ? ' is-dimmed' : '')}>
                  <path
                    d={curve.d}
                    fill="none"
                    stroke={stroke}
                    strokeWidth={strokeWidth}
                    strokeDasharray={dashForCertainty(edge.certainty)}
                    strokeLinecap="round"
                    markerEnd={marker}
                    opacity={isDimmed ? 0.42 : 1}
                  >
                    <title>
                      {edge.sourceEdges.length > 1
                        ? `${edge.sourceEdges.length} relaciones · ${edgeTooltip(edge.sourceEdges[0])}`
                        : edgeTooltip(edge.sourceEdges[0])}
                    </title>
                  </path>

                  {/* Subtle animated flow pulse on active edges */}
                  {isActive && (
                    <path
                      className="asset-edge-flow"
                      d={curve.d}
                      fill="none"
                      stroke="#60b0ff"
                      strokeWidth="2.4"
                      strokeDasharray="6 14"
                      strokeLinecap="round"
                      pointerEvents="none"
                    />
                  )}
                </g>
              );
            })}
          </g>

          {/* Nodes & Clusters */}
          <g className="asset-nodes-layer">
            {layout.items.map(item => {
              if (item.kind === 'cluster') {
                const matchingCount = item.resources.filter(r => matchingIds.has(r.resource_id)).length;
                const isRelatedToFocus = Boolean(
                  activeFocusResourceId &&
                    (item.resources.some(r => chain.chainNodes.has(r.resource_id)) ||
                      item.parentIds.includes(activeFocusResourceId) ||
                      item.childIds.includes(activeFocusResourceId)),
                );
                const dimmedByFilter = hasActiveFilter && matchingCount === 0;
                const dimmedByFocus = Boolean(selectedId && !isRelatedToFocus);
                return (
                  <AssetClusterNode
                    key={item.id}
                    cluster={item}
                    related={isRelatedToFocus}
                    hovered={hoveredId === item.id}
                    dragging={Boolean(draggingIds?.has(item.id))}
                    dimmed={dimmedByFilter || dimmedByFocus}
                    matchingCount={hasActiveFilter ? matchingCount : undefined}
                    onExpand={() => {
                      if (suppressClickRef.current) return;
                      toggleCluster(item.id);
                    }}
                    onHover={h => setHoveredId(h ? item.id : '')}
                    onDragStart={e => startBlockDrag([item.id], e)}
                  />
                );
              }

              const r = item.resource;
              const isSelected = selectedId === r.resource_id;
              const isInChain = Boolean(activeFocusResourceId && chain.chainNodes.has(r.resource_id) && !isSelected);
              const isHovered = hoveredId === r.resource_id;
              const dimmedByFilter = !matchingIds.has(r.resource_id);
              const dimmedByFocus = Boolean(selectedId && !isSelected && !chain.chainNodes.has(r.resource_id));

              return (
                <AssetNode
                  key={r.resource_id}
                  resource={r}
                  x={item.x}
                  y={item.y}
                  selected={isSelected}
                  related={isInChain}
                  hovered={isHovered}
                  dragging={Boolean(draggingIds?.has(item.id))}
                  dimmed={dimmedByFilter || dimmedByFocus}
                  inDegree={item.inDegree}
                  outDegree={item.outDegree}
                  onSelect={() => {
                    if (suppressClickRef.current) return;
                    onSelectResource(r);
                  }}
                  onHover={h => setHoveredId(h ? r.resource_id : '')}
                  onDragStart={e => startBlockDrag([item.id], e)}
                />
              );
            })}
          </g>

          {/* Active edge labels rendered above cards so they are never occluded */}
          <g className="asset-edge-labels-layer" pointerEvents="none">
            {renderedEdges
              .filter(item => item.isActive)
              .map(({edge, curve}) => {
                const labelText =
                  edge.sourceEdges.length > 1
                    ? `${humanRelationLabel(edge.relationType)} (×${edge.sourceEdges.length})`
                    : humanRelationLabel(edge.relationType);
                return (
                  <g key={`label-${edge.id}`} transform={`translate(${curve.midX} ${curve.midY})`}>
                    <rect
                      x={-(labelText.length * 3.1 + 10)}
                      y="-10"
                      width={labelText.length * 6.2 + 20}
                      height="20"
                      rx="10"
                      fill="#ffffff"
                      stroke="#8ab8e8"
                      strokeWidth="1"
                      filter="url(#asset-shadow)"
                    />
                    <text y="3.5" textAnchor="middle" fontSize="9.5" fontWeight="650" fill="#174d8c">
                      {labelText}
                    </text>
                  </g>
                );
              })}
          </g>

          {layout.items.length === 0 && (
            <text x={effViewport.w / 2} y={effViewport.h / 2} textAnchor="middle" fill="#64788e" fontSize="15">
              No hay recursos registrados en este alcance.
            </text>
          )}
        </g>
      </svg>

      {/* Bottom-left legend & scalability controls */}
      <div className="asset-map-hud-bottom-left">
        <div className="asset-map-legend" aria-label="Leyenda de relaciones y controles de vista">
          <span className="asset-legend-item" title="Relación verificada directamente en AWS">
            <i className="line-verified" />
            Verificada
          </span>
          <span className="asset-legend-item" title="Relación declarada en configuración">
            <i className="line-configured" />
            Configurada
          </span>
          <span className="asset-legend-item" title="Relación potencial">
            <i className="line-potential" />
            Potencial
          </span>
          {hasAnyClusterableGroup && (
            <button
              type="button"
              className={'asset-hud-pill ' + (hasCollapsedClusters ? 'active' : '')}
              onClick={toggleGroupAll}
              title={
                hasCollapsedClusters
                  ? `Expandir todos los grupos (${clusteredCount} recursos agrupados)`
                  : 'Agrupar lotes homogéneos para vista compacta'
              }
            >
              <Glyph name="layers" size={13} />
              <span>{hasCollapsedClusters ? `Expandir grupos (${clusteredCount})` : 'Agrupar lotes'}</span>
            </button>
          )}
          {hasCustomPositions && (
            <button
              type="button"
              className="asset-hud-pill"
              onClick={() => {
                setOffsets({});
                requestAnimationFrame(() => fitToView(true));
              }}
              title="Restablecer la posición automática de todos los bloques"
            >
              <Glyph name="reset" size={13} />
              <span>Restablecer orden</span>
            </button>
          )}
          {selectedId && (
            <button
              type="button"
              className="asset-hud-pill focus-pill"
              onClick={onClearSelection}
              title="Restaurar vista completa del mapa (Esc)"
            >
              <span>Cadena activa ({chain.chainNodes.size})</span>
              <b>×</b>
            </button>
          )}
        </div>
        <div className="canvas-caption">
          Arrastra lienzo o bloques · rueda para zoom · doble clic para ajustar · {visibleCount} recursos
        </div>
        <div className="immersive-context" title={context}>
          {context}
        </div>
      </div>

      {/* Interactive Minimap */}
      {layout.items.length > 0 && (
        <svg
          ref={minimapRef}
          className="minimap asset-map-minimap"
          viewBox={`${layout.bounds.minX} ${layout.bounds.minY} ${layout.bounds.width} ${layout.bounds.height}`}
          role="button"
          tabIndex={0}
          aria-label="Minimapa: haz clic o arrastra para navegar por el mapa de activos"
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              fitToView(true);
            }
          }}
          onPointerDown={e => {
            minimapDragRef.current = true;
            e.currentTarget.setPointerCapture(e.pointerId);
            panFromMinimapEvent(e);
          }}
          onPointerMove={e => {
            if (!minimapDragRef.current) return;
            panFromMinimapEvent(e);
          }}
          onPointerUp={() => {
            minimapDragRef.current = false;
          }}
          onPointerCancel={() => {
            minimapDragRef.current = false;
          }}
        >
          {/* Band blocks */}
          {layout.bands.map(b => (
            <rect
              key={b.id}
              x={b.x}
              y={b.y}
              width={b.width}
              height={b.height}
              rx="10"
              fill={b.meta.tint}
              stroke={b.meta.border}
              strokeWidth="4"
            />
          ))}
          {/* Mini edges */}
          {showLinks &&
            layout.edges.map(e => {
              const a = layout.itemById[e.fromId];
              const b = layout.itemById[e.toId];
              if (!a || !b) return null;
              return (
                <line
                  key={e.id}
                  x1={a.x + a.width}
                  y1={a.y + a.height / 2}
                  x2={b.x}
                  y2={b.y + b.height / 2}
                  stroke="#9db2c8"
                  strokeWidth="4"
                  opacity="0.55"
                />
              );
            })}
          {/* Mini nodes */}
          {layout.items.map(item => {
            const type = item.kind === 'resource' ? item.resource.type : item.type;
            const isSel = item.kind === 'resource' && item.resource.resource_id === selectedId;
            return (
              <rect
                key={item.id}
                x={item.x}
                y={item.y}
                width={item.width}
                height={item.height}
                rx="12"
                fill={isSel ? '#0972d3' : assetPalette(type).color}
                opacity={isSel ? 1 : 0.78}
              />
            );
          })}
          {/* Viewport indicator */}
          <rect
            x={-pan.x / zoom}
            y={-pan.y / zoom}
            width={viewport.w / zoom}
            height={viewport.h / zoom}
            fill="#0972d3"
            fillOpacity="0.08"
            stroke="#0972d3"
            strokeWidth={Math.max(6, layout.bounds.width * 0.008)}
            rx="8"
          />
        </svg>
      )}

      {/* Zoom & Fit Controls */}
      <div className="floating zoom immersive-zoom asset-map-zoom">
        <button
          type="button"
          aria-label="Acercar"
          title="Acercar (+)"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => zoomByStep(0.2)}
        >
          +
        </button>
        <span>{Math.round(zoom * 100)}%</span>
        <button
          type="button"
          aria-label="Alejar"
          title="Alejar (−)"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => zoomByStep(-0.2)}
        >
          −
        </button>
        <button
          type="button"
          className="asset-zoom-fit"
          aria-label="Ajustar arquitectura a pantalla"
          title="Ajustar arquitectura a pantalla (0)"
          onClick={() => fitToView(true)}
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M4 9V5a1 1 0 0 1 1-1h4" />
            <path d="M20 9V5a1 1 0 0 0-1-1h-4" />
            <path d="M4 15v4a1 1 0 0 0 1 1h4" />
            <path d="M20 15v4a1 1 0 0 1-1 1h-4" />
          </svg>
        </button>
      </div>
    </div>
  );
}
