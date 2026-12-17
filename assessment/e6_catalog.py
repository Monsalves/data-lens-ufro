"""Approved evidence measurements and traceability to catalog v6.1."""

CURRENT_VERSION = ("1.1", "2026-12-04")
MULTIFORMAT_VERSION = ("1.1", "2026-12-03")
PDF_VERSION = ("1.0", "2026-11-28")
SUPPORTED_VERSIONS = (PDF_VERSION, MULTIFORMAT_VERSION, CURRENT_VERSION)

PILLARS = {
    "responsibility": "Responsabilidad", "visibility": "Visibilidad", "quality": "Calidad",
    "security": "Seguridad", "compliance": "Cumplimiento y privacidad",
}

CATALOG = {
    "RES-01-M01": ("responsibility", "Existencia de etiquetado e indicios de responsabilidad", ("RES-01-M01", "OBS-RESOURCE-TAG-KEYS")),
    "VIS-02-M01": ("visibility", "Metadatos adicionales", ("VIS-02-M01",)),
    "VIS-02-M02": ("visibility", "Cobertura de archivos de metadatos RAG", ("VIS-02-M02", "OBS-DOCUMENT-METADATA-FILES")),
    "VIS-04-M01": ("visibility", "Configuración del procesamiento", ("VIS-04-M01", "OBS-PROCESSING-MODELS")),
    "VIS-05-M02": ("visibility", "Registros y alarmas de ingesta", ("VIS-05-M02",)),
    "CAL-02": ("quality", "Frescura de los datos", ("CAL-02-M01", "CAL-02-M02")),
    "CAL-04": ("quality", "Cobertura e indexación", ("CAL-04-M01", "CAL-04-M02")),
    "CAL-07": ("quality", "Fiabilidad de ingestas", ("CAL-07-M01", "CAL-07-M02")),
    "CAL-08": ("quality", "Salud operativa del índice vectorial", ("CAL-08",)),
    "SEG-01-06": ("security", "Cifrado en reposo y control criptográfico",
                  ("SEG-01-M01", "SEG-06-M01", "SEG-06-M02", "OBS-INGESTION-KMS")),
    "SEG-02": ("security", "Cifrado en tránsito", ("SEG-02-M01",)),
    "SEG-03": ("security", "Exposición y acceso a datos",
               ("SEG-03-M01", "SEG-03-M02", "OBS-SOURCE-OWNER", "OBS-SOURCE-WRITE-ACCESS",
                "OBS-VECTOR-DATA-ACCESS", "OBS-KB-RESOURCE-POLICY")),
    "SEG-04": ("security", "Gestión de permisos e identidades",
               ("SEG-04-M01", "OBS-KB-ROLE-TRUST")),
    "SEG-07": ("security", "Auditoría de actividades",
               ("SEG-07-M01", "SEG-07-M02", "OBS-VECTOR-DATA-EVENTS")),
    "SEG-08": ("security", "Protección contra malware en fuentes", ("SEG-08", "OBS-MALWARE-PROTECTION")),
    "CUM-01": ("compliance", "Clasificación y sensibilidad", ("CUM-01-M01", "CUM-01-M02", "OBS-RESOURCE-TAG-KEYS")),
    "CUM-02": ("compliance", "Residencia y localización", ("CUM-02-M01", "CUM-02-M02", "CUM-02-M03", "OBS-PROCESSING-MODELS")),
    "CUM-06": ("compliance", "Retención y ciclo de vida",
               ("CUM-06-M01", "CUM-06-M02",
                "OBS-SOURCE-DELETION-POLICY")),
}
ALIASES = {"SEG-01": "SEG-01-06", "SEG-06": "SEG-01-06", "SEG-01/SEG-06": "SEG-01-06",
           "RES-01": "RES-01-M01", "VIS-04": "VIS-04-M01", "VIS-05": "VIS-05-M02"}
# Historical IDs retained for interpreting exported snapshots.
ENRICHMENTS = ("OBS-SECURITY-HUB-FINDINGS", "OBS-KB-RETRIEVE-IDENTITIES")
