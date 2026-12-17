import BarChart from '@cloudscape-design/components/bar-chart';
import PieChart from '@cloudscape-design/components/pie-chart';
import Box from '@cloudscape-design/components/box';
import {fmt} from './model.ts';

type Segment = {name: string; value: number; color: string};

const CLOUDSCAPE_PALETTE: Record<string, string> = {
  '#285bd7': '#0972d3',
  '#0972d3': '#0972d3',
  '#a7b5ca': '#8c9bab',
  '#718399': '#65778c',
  '#8495ab': '#8c9bab',
  '#d09a3c': '#e07941',
  '#d8a54d': '#e07941',
  '#c56b60': '#d91515',
  '#8da9d1': '#539fe5',
  '#e3e8f2': '#d1d5db',
  '#d7e0ea': '#d1d5db',
  '#64748b': '#687078',
};

const themeColor = (color: string) => CLOUDSCAPE_PALETTE[color.toLowerCase()] ?? color;

export function MeasurementDonut({
  label,
  segments,
  value,
  description,
  selected = 'all',
}: {
  label: string;
  segments: Segment[];
  value: string;
  description: string;
  selected?: string;
}) {
  const hasSelection = segments.some(segment => segment.name === selected);
  const data = segments
    .filter(segment => segment.value > 0)
    .map(segment => {
      const base = themeColor(segment.color);
      return {
        title: segment.name,
        value: segment.value,
        color:
          hasSelection && segment.name !== selected
            ? `color-mix(in srgb, ${base} 22%, white)`
            : base,
      };
    });

  if (!data.length) {
    return (
      <div className="measurement-donut-empty">
        <Box variant="h2" tagOverride="strong">
          {value}
        </Box>
        <Box variant="small" color="text-body-secondary">
          {description}
        </Box>
      </div>
    );
  }

  return (
    <div className="measurement-donut">
      <PieChart
        ariaLabel={label}
        ariaDescription={description}
        data={data}
        variant="donut"
        size="medium"
        hideFilter
        hideLegend
        hideTitles
        hideDescriptions
        innerMetricValue={value}
        innerMetricDescription={description}
        i18nStrings={{
          detailsValue: 'Cantidad',
          detailsPercentage: 'Proporción',
          chartAriaRoleDescription: 'Gráfico circular de distribución',
          detailPopoverDismissAriaLabel: 'Cerrar detalle',
          legendAriaLabel: 'Leyenda',
          filterLabel: 'Filtrar datos',
          filterPlaceholder: 'Filtrar datos',
          filterSelectedAriaLabel: 'seleccionado',
        }}
        detailPopoverContent={(segment, total) => [
          {key: 'Cantidad', value: fmt(segment.value)},
          {
            key: 'Proporción',
            value: total > 0 ? `${fmt((segment.value / total) * 100)} %` : '—',
          },
        ]}
      />
    </div>
  );
}

export function MeasurementBar({
  label,
  segments,
  total,
  selected = 'all',
}: {
  label: string;
  segments: Segment[];
  total: number;
  selected?: string;
}) {
  if (total <= 0 || !segments.some(segment => segment.value > 0)) return null;
  const series = segments
    .filter(segment => segment.value > 0)
    .map(segment => {
      const base = themeColor(segment.color);
      return {
        type: 'bar' as const,
        title: segment.name,
        color:
          selected !== 'all' && segment.name !== selected
            ? `color-mix(in srgb, ${base} 28%, white)`
            : base,
        data: [{x: label, y: (segment.value / total) * 100}],
        valueFormatter: () =>
          `${fmt(segment.value)} (${fmt((segment.value / total) * 100)} %)`,
      };
    });

  return (
    <div className="measurement-bar-wrap">
      <BarChart
        className="measurement-bar"
        ariaLabel={label}
        series={series}
        horizontalBars
        stackedBars
        hideFilter
        hideLegend
        emphasizeBaselineAxis
        height={44}
        yDomain={[0, 100]}
        yTickFormatter={value => (value === 0 || value === 50 || value === 100 ? `${value} %` : '')}
        i18nStrings={{
          legendAriaLabel: 'Leyenda',
          chartAriaRoleDescription: 'Gráfico de barras apiladas',
          detailPopoverDismissAriaLabel: 'Cerrar detalle',
        }}
      />
    </div>
  );
}
