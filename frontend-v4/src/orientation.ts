export const orientations = {
  autonomous: {label:'Autónomo', description:'El agente decide qué investigar sin guías ni skills.'},
  guides: {label:'Guías por medición', description:'Incluye las guías de las mediciones presentes en el diagnóstico.'},
  skills: {label:'Agent Skills', description:'El agente elige entre siete skills locales y activa solo las que necesita.'},
  on_demand: {label:'Autónomo con contexto bajo demanda', description:'Consulta evidencia adicional solo cuando la necesita.'},
  grounded: {label:'Autónomo con fundamentación verificable', description:'Consulta evidencia y fundamenta las respuestas con fuentes verificables.'},
  independent_verifier: {label:'Autónomo con verificación independiente', description:'Revisa de forma independiente la fundamentación y la aplicabilidad de las recomendaciones.'},
  evidence_first: {label:'Investigación y síntesis fundamentada', description:'Investiga evidencia documental, sintetiza recomendaciones y las verifica con modelos configurables.'},
} as const;

export type Orientation = keyof typeof orientations | 'autonomous_optimized';
type Selection = {orientation?:Orientation|null; guidance_enabled?:boolean|null};

export function selectedOrientation(value:Selection):Orientation {
  return value.orientation ?? (value.guidance_enabled ? 'guides' : 'autonomous');
}

export function orientationLabel(run:Selection) {
  if (run.orientation==='autonomous_optimized') return 'Motor autónomo';
  if (run.orientation) return orientations[run.orientation].label;
  if (run.guidance_enabled == null) return 'Orientación no registrada';
  return run.guidance_enabled ? 'Con guiado' : 'Sin guiado';
}
