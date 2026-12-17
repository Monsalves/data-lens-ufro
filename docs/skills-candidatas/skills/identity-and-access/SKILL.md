---
name: identity-and-access
description: Investiga confianza y permisos declarados de roles de agentes, Gateway, Lambda o KB, acciones, recursos y condiciones IAM. Úsala para cuestiones de autorización, incluso cuando varias funciones comparten un rol.
---

# Delimitar quién puede hacer qué

Contrasta `linked_functions` con la certeza del vínculo en `architecture`. Distingue un rol sugerido de uno configurado para un agente, Gateway, Lambda o KB. La configuración por sí sola no acredita uso efectivo. Separa al principal que lo asume, al rol que accede al recurso y a la identidad usada para medir. Un acceso denegado durante la recolección no describe por sí solo los permisos de la carga.

1. Distingue la política de confianza de las concesiones de la identidad y de las políticas del recurso. ¿Qué relación está representada y qué tramo falta? No traslades una concesión de lectura a escritura ni entre origen, clave e índice.
2. Para interpretar un comodín, identifica el servicio y la operación pública. Contrasta la referencia de autorización del servicio con la guía del rol para esa modalidad. Revisa si la acción admite restricción por recurso, requiere acciones adicionales o comparte funciones observadas. Evita llamar excesivo a todo comodín.
3. Si la conclusión depende de una condición, profundiza en las claves que admite la operación, su disponibilidad en la solicitud y el tratamiento de claves ausentes y operadores de conjunto. No deduzcas una condición ausente de un resumen que solo expone recuentos.
4. Contrasta denegaciones y límites únicamente donde haya información sobre ellos. Una política aislada describe una concesión declarada. Para afirmar acceso efectivo haría falta resolver las demás capas aplicables, incluidas las de servicio.

Cierra cuando la relación, la operación y la restricción estén sustentadas o sepas qué capa impide resolverlas. Si el vacío es la finalidad autorizada del rol, la documentación pública no puede definirla. Evita generar políticas o sugerir ampliar permisos de la aplicación para completar el diagnóstico.
