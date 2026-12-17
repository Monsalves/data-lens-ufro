# Data Lens v4.15.1 — visor React

Esta copia integra el diseño de `prototipo/frontend-v4/` del
[commit aprobado de `Monsalves/data-lens`](https://github.com/Monsalves/data-lens/commit/116b01a55193e11dfa4999a1edc1182a5df0300c).

Con Node.js 22, ejecuta `npm ci`, `npm test` y `npm run build`.
`npm run dev` sirve la aplicación para desarrollo en loopback.
Usa **Importar E6** para abrir una fotografía del catálogo `2026-11-28`.
Los ejemplos del diseño se abren con `?demo=1`.
Para ejecutar un diagnóstico nuevo, abre la compilación desde FastAPI en
`127.0.0.1:8830`. La [guía de integración](../docs/INTEGRACION.md) describe
el arranque local, la conexión por perfil AWS y los reportes de prueba.

Datos cartográficos de Natural Earth, de dominio público.

## Alcance del laboratorio: rol IAM v0.3

El asistente visual representa las asociaciones nativas, las sugerencias basadas en IAM y la selección manual para casos sin evidencia. Mantiene los 18 indicadores y ofrece ampliaciones técnicas opcionales sin muestreos de objetos ni enriquecimientos masivos. Las recomendaciones usarán una identidad separada. Los escenarios nuevos no contienen muestras de metadatos o cifrado por objeto; se conserva la lectura de fotografías históricas. La integración conectada y los permisos efectivos de AWS quedan pendientes de la etapa backend; esta demostración no verifica ni utiliza credenciales reales.
