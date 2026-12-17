"""Central classification for S3 objects associated with a Knowledge Base."""

from pathlib import PurePosixPath
import json

from .e6_model import SAMPLE_LIMIT, opaque


def document_ref(scan, source, key):
    return "doc-" + opaque(scan.scan_id, source["bucket_arn"], key)

CUSTOM_FORMATS = {".txt", ".md", ".html", ".doc", ".docx", ".csv", ".xls", ".xlsx", ".pdf"}
CUSTOM_MULTIMODAL = {".jpg", ".jpeg", ".png"}
MANAGED_VISUAL = {".jpg", ".jpeg", ".jpe", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".svg", ".jp2", ".heic"}
MANAGED_AUDIO = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
MANAGED_VIDEO = {".mp4", ".mov", ".m4v"}
SIDECAR_SUFFIXES = (".metadata.json",)
RECOGNIZED_FORMATS = CUSTOM_FORMATS | CUSTOM_MULTIMODAL | MANAGED_VISUAL | MANAGED_AUDIO | MANAGED_VIDEO | {
    ".zip", ".ppt", ".pptx", ".json", ".xml", ".eml", ".avro", ".parquet", ".gz", ".tar"}


def classify_objects(scan, source, objects, *, kb_type, source_config=None, ingestion=None, key_startswith=str.startswith):
    """Return object roles and document eligibility, retaining unknowns explicitly."""
    source_config = source_config or {}
    ingestion = ingestion or {}
    parser = ingestion.get("parsingConfiguration") or {}
    parser_kind = parser.get("parsingStrategy")
    multimodal_parser = parser_kind in {"BEDROCK_DATA_AUTOMATION", "BEDROCK_FOUNDATION_MODEL"}
    visual_indexing = source_config.get("visual_content_indexing_enabled")
    rows = []
    keys = set(objects or {})
    for key, item in sorted((objects or {}).items()):
        lower = key.lower()
        extension = PurePosixPath(lower).suffix
        sidecar = (lower.endswith(SIDECAR_SUFFIXES)
                   or key == source_config.get("global_acl_document_key"))
        size_bytes = item.get("Size") if isinstance(item, dict) else None
        if sidecar:
            reason = "GLOBAL_ACL_FILE" if key == source_config.get("global_acl_document_key") else "SIDECAR_FILE"
            role, eligibility = "auxiliary", "not_applicable"
        elif kb_type == "VECTOR":
            if extension in CUSTOM_FORMATS:
                role, eligibility, reason = ("document", "eligible", "SUPPORTED_DOCUMENT_FORMAT")
                if size_bytes is None:
                    eligibility, reason = "unknown", "FILE_SIZE_NOT_OBSERVED"
                elif size_bytes > 50 * 1024 * 1024:
                    eligibility, reason = "unsupported", "FILE_SIZE_LIMIT_EXCEEDED"
            elif extension in CUSTOM_MULTIMODAL:
                role = "document"
                if multimodal_parser:
                    eligibility, reason = "eligible", "MULTIMODAL_PARSER_OBSERVED"
                    if size_bytes is None:
                        eligibility, reason = "unknown", "FILE_SIZE_NOT_OBSERVED"
                    elif size_bytes > 3.75 * 1024 * 1024:
                        eligibility, reason = "unsupported", "FILE_SIZE_LIMIT_EXCEEDED"
                else:
                    eligibility, reason = "unknown", "MULTIMODAL_PROCESSING_NOT_VERIFIED"
            elif not extension:
                role, eligibility, reason = "document_candidate", "unknown", "EXTENSION_NOT_AVAILABLE"
            else:
                role, eligibility, reason = "document", "unsupported", "FORMAT_NOT_SUPPORTED"
        elif kb_type == "MANAGED":
            modalities = ({"visual": visual_indexing,
                           "audio": source_config.get("audio_content_indexing_enabled"),
                           "video": source_config.get("video_content_indexing_enabled")})
            modality = ("visual" if extension in MANAGED_VISUAL else "audio" if extension in MANAGED_AUDIO
                        else "video" if extension in MANAGED_VIDEO else None)
            configured = source_config.get("managed_source_config_observed") is True or any(
                source_config.get(f"{name}_content_indexing_enabled") is not None
                for name in ("visual", "audio", "video"))
            file_limit = source_config.get("max_file_size_mb")
            if file_limit is None and configured and not source_config.get("managed_file_size_limit_unresolved"):
                file_limit = 500
            if extension in CUSTOM_FORMATS or (modality and modalities[modality] is True):
                role, eligibility, reason = "document", "eligible", "SUPPORTED_DOCUMENT_FORMAT"
                if size_bytes is None:
                    eligibility, reason = "unknown", "FILE_SIZE_NOT_OBSERVED"
                elif file_limit is None:
                    eligibility, reason = "unknown", "FILE_SIZE_LIMIT_NOT_OBSERVED"
                elif size_bytes > file_limit * 1024 * 1024:
                    eligibility, reason = "unsupported", "FILE_SIZE_LIMIT_EXCEEDED"
            elif modality and modalities[modality] is None:
                role, eligibility, reason = "document", "unknown", "PROCESSING_CONFIGURATION_NOT_VERIFIED"
            elif not extension:
                role, eligibility, reason = "document_candidate", "unknown", "EXTENSION_NOT_AVAILABLE"
            elif extension in CUSTOM_MULTIMODAL and source_config.get("visual_content_indexing_enabled") is None:
                role, eligibility, reason = "document", "unknown", "PROCESSING_CONFIGURATION_NOT_VERIFIED"
            else:
                role, eligibility, reason = "document", "unsupported", "FORMAT_NOT_SUPPORTED"
        else:
            role, eligibility, reason = "unknown", "unknown", "KNOWLEDGE_BASE_MODE_UNKNOWN"
        excluded = key_startswith(key, tuple(source.get("exclusions", [])))
        if excluded:
            role, eligibility, reason = "excluded", "excluded", "EXCLUDED_BY_SOURCE_PREFIX"
        rows.append({"document_ref": document_ref(scan, source, key), "object_role": role,
                     "format": extension.lstrip(".").upper() if extension in RECOGNIZED_FORMATS else "OTHER" if extension else None,
                     "eligibility": eligibility, "reason_code": reason,
                     "size_bytes": item.get("Size") if isinstance(item, dict) else None,
                     "sidecar_for_present_document": key[:-len(".metadata.json")] in keys
                         if lower.endswith(".metadata.json") else None})
    return rows


def eligibility_summary(rows, *, listing_complete, filters_resolved):
    docs = [row for row in rows or [] if row["object_role"] in {"document", "document_candidate", "unknown"}]
    eligible = sum(row["eligibility"] == "eligible" for row in docs)
    unknown = sum(row["eligibility"] == "unknown" for row in docs)
    unsupported = sum(row["eligibility"] == "unsupported" for row in docs)
    complete = bool(listing_complete and filters_resolved and unknown == 0)
    return {"objects_discovered_count": len(rows) if rows is not None else None,
            "eligible_document_count": eligible if listing_complete else None,
            "unknown_eligibility_count": unknown if listing_complete else None,
            "unsupported_format_count": unsupported if listing_complete else None,
            "auxiliary_object_count": sum(row["object_role"] == "auxiliary" for row in rows or []) if listing_complete else None,
            "excluded_object_count": sum(row["object_role"] == "excluded" for row in rows or []) if listing_complete else None,
            "eligibility_complete": complete, "documents": rows[:SAMPLE_LIMIT] if rows is not None else None}


def classify_inventory(scan, source, objects, *, kb_type, source_config=None, ingestion=None,
                       listing_complete, filters_resolved):
    if objects is None:
        return None, eligibility_summary(None, listing_complete=False, filters_resolved=filters_resolved), {}
    settings = json.dumps([source_config or {}, ingestion or {}], sort_keys=True, default=str)
    cache_key = ("document-classification", source["bucket_arn"], source["region"],
                 source.get("bucket_owner_account_id"), tuple(source["prefixes"]),
                 tuple(source["exclusions"]), source["unknown_filters"], listing_complete,
                 filters_resolved, source.get("metadata_files_prefix"), kb_type, settings)
    if cache_key not in scan.cache:
        rows = classify_objects(scan, source, objects, kb_type=kb_type, source_config=source_config,
                                ingestion=ingestion, key_startswith=scan.reader.object_key_startswith)
        summary = eligibility_summary(rows, listing_complete=listing_complete,
                                      filters_resolved=filters_resolved)
        ref_to_key = {document_ref(scan, source, key): key for key in objects}
        scan.cache[cache_key] = rows, summary, ref_to_key
    return scan.cache[cache_key]
