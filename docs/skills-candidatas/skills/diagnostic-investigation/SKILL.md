---
name: diagnostic-investigation
description: Resuelve contradicciones, cobertura parcial o causalidad dudosa entre hallazgos E6. Úsala también si una acción parece exceder su cita. Evita activarla como paso rutinario.
---

# Delimitar qué se puede concluir

1. Formula la duda por unidad. ¿Qué hecho haría cambiar la interpretación? Sigue `facts[].scope_refs` hasta los recursos y las relaciones de `architecture`. Contrasta su certeza y procedencia antes de unir servicios. Dos fallos en la misma ventana pueden ser independientes.
2. Compara `values.indicators` y `values.facts` con el estado de la unidad y el agregado de `measurement_results`. Un indicador medido puede coexistir con otro inaccesible. Diferencia cero, falso y nulo. Si falta un campo, trata su valor como desconocido salvo que una marca explique la ausencia. Una definición o una guía presente tampoco acredita ejecución.
3. Aísla la razón del vacío. Revisa `omission_reason`, `omitted_operations`, limitaciones, alcance, paginación y resultado de la evidencia vinculada. `query_coverage` describe consultas y no amplía las referencias citables. Ante `skipped_by_config`, aparta la parte omitida de la inferencia. Una operación que Data Lens no recoge, un permiso del recolector y un control ausente son situaciones distintas. Si solo consta una limitación de recolección, explicita el límite sin proponer reparar el entorno. Una verificación requiere una duda concreta y útil sobre el caso.
4. Para cada hipótesis plausible, identifica el dato que la distinguiría de otra. Consulta documentación pública del mecanismo y modalidad solo si puede resolver una diferencia técnica. Una guía de errores no identifica la causa de este caso. Si falta una observación del cliente, otra búsqueda no la aportará.

## Comprobar el respaldo

Descompón mentalmente una acción compuesta en afirmaciones. Para cada una identifica la unidad que motiva intervenir y el pasaje que explica el mecanismo, sus requisitos y su efecto. Reutiliza el pasaje entre unidades solo si comparten esas condiciones. Si el extracto describe la función pero omite una excepción decisiva, profundiza en esa sección. Retira la parte sin respaldo, incluso cuando otra unidad sí tenga evidencia válida. Cierra al resolver la duda o delimitar lo que sigue indeterminado. Evita abrir una revisión completa del marco por una pregunta puntual.
