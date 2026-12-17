import {useEffect, useMemo, useRef, useState} from 'react';
import {type Report, type Resource, type Recommendation, type Scan, TYPES, getMeasure, unique} from './model.ts';
import {AssetMapCanvas} from './AssetMapCanvas.tsx';
import {AssetInspectorContext} from './AssetInspectorContext.tsx';
import {SovereigntyCanvas} from './SovereigntyCanvas.tsx';
import {computeRelatedChain} from './assetMapLayout.ts';
import {ResourceTechnicalSheet} from './ResourceTechnicalSheet.tsx';
import {ChoiceSelect, Glyph, ViewSwitch, type Choice} from './ui.tsx';
import Button from '@cloudscape-design/components/button';
import Input from '@cloudscape-design/components/input';
import Select from '@cloudscape-design/components/select';
import './assetMap.css';

export function Explorer({
  report,
  tab,
  setTab,
  recommendations,
  aiStatus,
  selectedId,
  onSelectResourceId,
  onOpenResourceDiagnostic,
  onBack,
  expanded,
  onToggleExpanded,
  context,
  scope,
  scopeOptions,
  onScopeChange,
}: {
  report: Report;
  tab: 'graph' | 'geo';
  setTab: (v: 'graph' | 'geo') => void;
  recommendations: Recommendation[];
  aiStatus: Scan['aiStatus'];
  selectedId?: string;
  onSelectResourceId?: (id: string) => void;
  onOpenResourceDiagnostic?: (resourceId: string) => void;
  onBack: () => void;
  expanded: boolean;
  onToggleExpanded: () => void;
  context: string;
  scope: string;
  scopeOptions: Choice[];
  onScopeChange: (v: string) => void;
}) {
  const [q, setQ] = useState('');
  const [type, setType] = useState('all');
  const [sel, setSel] = useState(selectedId ?? '');
  const [region, setRegion] = useState('all');
  const [showLinks, setShowLinks] = useState(true);
  const [inspectorOpen, setInspectorOpen] = useState(Boolean(selectedId));
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [focusNonce, setFocusNonce] = useState(0);

  const searchRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (selectedId && report.resources.some(r => r.resource_id === selectedId)) {
      setSel(selectedId);
      setInspectorOpen(true);
    }
  }, [selectedId, report]);

  useEffect(() => {
    if (!searchOpen) return;
    const close = (e: PointerEvent) => {
      if (!searchRef.current?.contains(e.target as Node)) setSearchOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSearchOpen(false);
    };
    document.addEventListener('pointerdown', close);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('pointerdown', close);
      document.removeEventListener('keydown', key);
    };
  }, [searchOpen]);

  const switchTab = (next: 'graph' | 'geo') => {
    if (next !== tab) {
      setTab(next);
      setSel('');
      onSelectResourceId?.('');
      setRegion('all');
      setInspectorOpen(false);
      setSearchOpen(false);
      setType('all');
    }
  };

  const visibleResources = tab === 'graph' ? report.resources.filter(r => r.type !== 'iam_role') : report.resources;
  const list = visibleResources.filter(
    r =>
      (type === 'all' || r.type === type) &&
      `${r.name} ${r.resource_id} ${r.type}`.toLowerCase().includes(q.toLowerCase()),
  );
  const matching = new Set(list.map(r => r.resource_id));

  const edges = report.relationships.filter(
    e =>
      e.to_resource_id &&
      report.resources.some(r => r.resource_id === e.to_resource_id) &&
      report.resources.some(r => r.resource_id === e.from_resource_id),
  );
  const graphResources = report.resources.filter(r => r.type !== 'iam_role');
  const graphIds = new Set(graphResources.map(r => r.resource_id));
  const graphEdges = edges.filter(
    e => graphIds.has(e.from_resource_id) && e.to_resource_id && graphIds.has(e.to_resource_id),
  );
  const graphConnected = new Set(graphEdges.flatMap(e => [e.from_resource_id, e.to_resource_id!]));
  const activeGraphChain = useMemo(
    () => (tab === 'graph' && sel ? computeRelatedChain(sel, graphEdges) : null),
    [tab, sel, graphEdges],
  );

  // CUM-02 locations lookup for jumping from search into the right region in Sovereignty mode
  const allLoc = useMemo(
    () =>
      unique(
        (getMeasure(report, 'CUM-02')?.units ?? [])
          .flatMap(u => (Array.isArray(u.facts.locations) ? u.facts.locations : []))
          .filter(l => l && report.resources.some(r => r.resource_id === l.resource_ref)),
        l => String(l.resource_ref) + '|' + String(l.role) + '|' + String(l.region),
      ),
    [report],
  );

  const selectRegion = (r: string) => {
    setRegion(r);
    setSel('');
    onSelectResourceId?.('');
    setInspectorOpen(false);
    setSearchOpen(false);
  };

  const choose = (r: Resource, centerOnMap = false) => {
    if (tab === 'geo') {
      const inCurrentRegion =
        region !== 'all' &&
        (region === 'unknown'
          ? !allLoc.some(l => l.resource_ref === r.resource_id && typeof l.region === 'string' && l.region.length > 0)
          : allLoc.some(l => l.resource_ref === r.resource_id && l.region === region));
      if (!inCurrentRegion) {
        const observed = allLoc.find(
          l => l.resource_ref === r.resource_id && typeof l.region === 'string' && l.region.length > 0,
        )?.region;
        setRegion(typeof observed === 'string' ? observed : 'unknown');
      }
    }
    setSel(r.resource_id);
    onSelectResourceId?.(r.resource_id);
    setInspectorOpen(true);
    setSearchOpen(false);
    if (centerOnMap) setFocusNonce(n => n + 1);
  };

  const clearSelection = () => {
    setSel('');
    onSelectResourceId?.('');
    setInspectorOpen(false);
  };

  const active = report.resources.find(r => r.resource_id === sel);
  const hasActiveFilter = type !== 'all' || q.trim().length > 0;

  return (
    <div
      className={
        'explorer explorer-immersive ' +
        (tab === 'graph' || region !== 'all' ? 'asset-map-active ' : '') +
        (inspectorOpen ? 'inspector-visible' : 'inspector-hidden')
      }
      aria-label="Explorador de activos"
      role="region"
      onKeyDown={event => {
        if (event.key === 'Escape' && expanded && !searchOpen && !event.defaultPrevented) {
          event.stopPropagation();
          onToggleExpanded();
        }
      }}
    >
      <header className="immersive-heading">
        <Button
          variant="icon"
          className="immersive-back"
          onClick={expanded ? onToggleExpanded : onBack}
          ariaLabel={expanded ? 'Volver al Explorador' : 'Volver a la vista anterior'}
        >
          <Glyph name="back" size={19} />
        </Button>
      </header>

      <div className="immersive-top-tools">
        <ViewSwitch className="explorer-view-switch" label="Modo de exploración" value={tab} onChange={switchTab} options={[
          {value: 'graph', label: 'Mapa de activos', icon: 'layers'},
          {value: 'geo', label: 'Soberanía digital', icon: 'globe'},
        ]} />

        <div className="immersive-search-wrap" ref={searchRef}>
          <form
            className="immersive-search"
            role="search"
            onSubmit={e => {
              e.preventDefault();
              if (list.length === 1) choose(list[0], true);
              else setSearchOpen(true);
            }}
          >
            <Input
              ariaLabel="Buscar activo"
              placeholder="Buscar activo…"
              value={q}
              onFocus={() => {
                if (q) setSearchOpen(true);
              }}
              onChange={({detail}) => {
                setQ(detail.value);
                setSearchOpen(Boolean(detail.value.trim()));
              }}
            />
            {q && (
              <Button
                variant="icon"
                className="immersive-search-clear"
                ariaLabel="Limpiar búsqueda"
                onClick={() => {
                  setQ('');
                  setSearchOpen(false);
                }}
              >
                ×
              </Button>
            )}
            <button className="immersive-search-go icon-button" type="submit" aria-label="Buscar">
              <Glyph name="search" size={17} />
            </button>
          </form>

          {searchOpen && (
            <div className="immersive-search-results" aria-label="Resultados de búsqueda">
              <small>{list.length} recursos encontrados</small>
              {list.length ? (
                list.slice(0, 80).map(r => (
                  <button key={r.resource_id} onClick={() => choose(r, true)}>
                    <span>
                      <b>{r.name ?? r.resource_id}</b>
                      <small>
                        {TYPES[r.type] ?? r.type}
                        {tab === 'graph' && !graphConnected.has(r.resource_id) ? ' · Sin vínculo' : ''}
                      </small>
                    </span>
                    <Glyph name="arrow" size={14} />
                  </button>
                ))
              ) : (
                <p>No hay coincidencias.</p>
              )}
              {list.length > 80 && <small>Refina la búsqueda para ver los demás recursos.</small>}
            </div>
          )}
        </div>

        <div className="immersive-type-wrap">
          <Select ariaLabel="Filtrar por tipo de recurso" selectedOption={{
            value:type,label:type==='all'?'Todos los tipos':TYPES[type]??type,
          }} options={['all',...new Set(visibleResources.map(r=>r.type))].map(t=>({
            value:t,label:t==='all'?'Todos los tipos':TYPES[t]??t,
          }))} onChange={({detail})=>setType(detail.selectedOption.value??'all')}/>
        </div>

        <Button
          variant="icon"
          className={'immersive-tool-button ' + (filtersOpen ? 'selected' : '')}
          onClick={() => setFiltersOpen(v => !v)}
          aria-expanded={filtersOpen}
          ariaLabel="Alcance y conexiones"
        >
          <Glyph name="settings" size={17} />
        </Button>

        <Button
          variant="icon"
          className="immersive-tool-button explorer-expand"
          ariaLabel={expanded ? 'Salir de pantalla completa' : 'Pantalla completa'}
          aria-pressed={expanded}
          onClick={onToggleExpanded}
        >
          <Glyph name={expanded ? 'contract' : 'expand'} size={16} />
        </Button>

        {filtersOpen && (
          <div className="immersive-advanced">
            <div className="immersive-filter-row">
              <ChoiceSelect label="Alcance" value={scope} onChange={onScopeChange} options={scopeOptions} />
              <Button
                variant="normal"
                className="secondary immersive-link-toggle"
                aria-pressed={showLinks}
                onClick={() => setShowLinks(v => !v)}
              >
                {showLinks ? 'Ocultar' : 'Mostrar'} conexiones
              </Button>
            </div>
          </div>
        )}
      </div>

      <div className="explorer-layout">
        {tab === 'graph' ? (
          <AssetMapCanvas
            resources={graphResources}
            edges={graphEdges}
            matchingIds={matching}
            hasActiveFilter={hasActiveFilter}
            selectedId={sel}
            showLinks={showLinks}
            filtersOpen={filtersOpen}
            inspectorOpen={inspectorOpen}
            context={context}
            visibleCount={list.length}
            focusNonce={focusNonce}
            storageKey={`datalens.assetMap.positions.v1:${report.scan_id}:${scope}`}
            onSelectResource={r => choose(r, false)}
            onClearSelection={clearSelection}
          />
        ) : (
          <SovereigntyCanvas
            report={report}
            region={region}
            onSelectRegion={selectRegion}
            matchingIds={matching}
            hasActiveFilter={hasActiveFilter}
            selectedId={sel}
            showLinks={showLinks}
            filtersOpen={filtersOpen}
            inspectorOpen={inspectorOpen}
            context={context}
            visibleCount={list.length}
            focusNonce={focusNonce}
            onSelectResource={r => choose(r, false)}
            onClearSelection={clearSelection}
          />
        )}

        <button
          className="immersive-inspector-tab"
          onClick={() => setInspectorOpen(v => !v)}
          aria-expanded={inspectorOpen}
          aria-controls="explorer-inspector"
          title={inspectorOpen ? 'Plegar panel lateral' : 'Desplegar panel lateral'}
          aria-label={inspectorOpen ? 'Plegar panel lateral' : 'Desplegar panel lateral'}
        >
          <span>{inspectorOpen ? '›' : '‹'}</span>
        </button>

        <aside
          id="explorer-inspector"
          className="inspector immersive-inspector"
          aria-label="Ficha técnica del recurso"
          aria-hidden={!inspectorOpen}
          hidden={!inspectorOpen}
        >
          {active ? (
            <>
              {(tab === 'graph' || region !== 'all') && (
                <AssetInspectorContext
                  resource={active}
                  allResources={tab === 'graph' ? graphResources : report.resources}
                  relationships={tab === 'graph' ? graphEdges : edges}
                  relatedCount={activeGraphChain?.chainNodes.size ?? 1}
                  onSelectResource={r => choose(r, true)}
                  onFocusOnMap={() => setFocusNonce(n => n + 1)}
                  onClearSelection={clearSelection}
                />
              )}
              <ResourceTechnicalSheet
                key={tab + '-' + active.resource_id}
                report={report}
                resourceId={active.resource_id}
                mode={tab === 'geo' ? 'sovereignty' : 'all'}
                summaryOnly={tab === 'graph'}
                onOpenDiagnostic={tab === 'graph' ? onOpenResourceDiagnostic : undefined}
                recommendations={recommendations}
                aiStatus={aiStatus}
              />
            </>
          ) : (
            <div className="immersive-empty-sheet">
              <Glyph name="file" size={32} />
              <h3>Ficha técnica del recurso</h3>
              <p>Selecciona un activo en el lienzo o mediante el buscador.</p>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
