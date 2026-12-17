"""Read-only metadata adapters for AOSS and S3 Vectors."""
from __future__ import annotations

import re
import json
from fnmatch import fnmatchcase


def _arn_parts(arn: str | None) -> tuple[str | None, str | None]:
    match = re.match(r"arn:[^:]+:s3vectors:([^:]+):[^:]+:bucket/([^/]+)(?:/index/([^/]+))?", arn or "")
    if not match:
        return None, None
    return match.group(1), match.group(2)


def _refs(reader, mark):
    return reader.refs(mark)


def collect_vector(reader, kb: dict, parameters: dict) -> dict:
    """Resolve the vector store linked by GetKnowledgeBase configuration."""
    detail = kb.get("detail") or {}
    storage = detail.get("storageConfiguration") or {}
    kind = storage.get("type")
    result = {"type": kind, "arn": None, "index_arn": None, "index_name": None,
              "confirmed": False, "description": None, "tags": [],
              "region": None, "encryption": None, "bucket_policy": None,
              "network_policies": [], "data_policies": [], "generation": None,
              "index_schema": None, "error": None, "evidence_refs": []}
    mark = reader.mark()
    selected = parameters.get("_selected")
    inspect_policies = {
        "encryption": selected is None or bool(selected & {"SEG-01-M01", "SEG-06-M01", "SEG-06-M02"}),
        "network": selected is None or "SEG-03-M02" in selected,
        "data": selected is None or "SEG-03-M02" in selected,
    }
    if kind == "OPENSEARCH_SERVERLESS":
        cfg = storage.get("opensearchServerlessConfiguration") or {}
        result.update(arn=cfg.get("collectionArn"), index_name=cfg.get("vectorIndexName"))
        arn = result["arn"] or ""
        match = re.search(r":collection/([^/]+)$", arn)
        collection_id = match.group(1) if match else None
        region = arn.split(":")[3] if len(arn.split(":")) > 4 else reader.session.region_name
        result["region"] = region
        if collection_id:
            response = reader.call("opensearchserverless", "batch_get_collection", region=region,
                                   ids=[collection_id])
            if response:
                collections = response.get("collectionDetails", [])
                if collections:
                    collection = collections[0]
                    result.update(collection_confirmed=True, description=collection.get("description"),
                                  endpoint=collection.get("collectionEndpoint"),
                                  status=collection.get("status"), collection_group=collection.get("collectionGroupName"),
                                  collection_name=collection.get("name"), kms_key_arn=collection.get("kmsKeyArn"))
                    group_name = collection.get("collectionGroupName")
                    if group_name and selected is None:
                        group = reader.call("opensearchserverless", "batch_get_collection_group",
                                            region=region, names=[group_name])
                        if group:
                            groups = group.get("collectionGroupDetails", [])
                            if groups:
                                result["generation"] = groups[0].get("generation")
            for policy_type, out_key in (("encryption", "encryption_policies"),
                                         ("network", "network_policies"),
                                         ("data", "data_policies")):
                if not inspect_policies[policy_type]:
                    continue
                svc = "opensearchserverless"
                op = "list_security_policies" if policy_type != "data" else "list_access_policies"
                key = "securityPolicySummaries" if policy_type != "data" else "accessPolicySummaries"
                summaries = reader.pages(svc, op, key, region=region, type=policy_type)
                policies = []
                for summary in summaries or []:
                    name = summary.get("name")
                    if not name:
                        continue
                    get_op = "get_security_policy" if policy_type != "data" else "get_access_policy"
                    item = reader.call(svc, get_op, region=region, name=name, type=policy_type)
                    if item:
                        detail_key = "securityPolicyDetail" if policy_type != "data" else "accessPolicyDetail"
                        detail = item.get(detail_key, item)
                        policy_text = detail.get("policy", "")
                        try:
                            policy_doc = json.loads(policy_text) if isinstance(policy_text, str) else policy_text
                        except (TypeError, ValueError):
                            policy_doc = {}
                        tokens = [f"collection/{result.get('collection_name')}", f"collection/{collection_id}",
                                  f"index/{result.get('collection_name')}/{result.get('index_name')}"]
                        entries = policy_doc if isinstance(policy_doc, list) else [policy_doc]
                        for entry in entries:
                            if not isinstance(entry, dict):
                                continue
                            patterns = [resource for rule in entry.get("Rules") or [] if isinstance(rule, dict)
                                        for resource in rule.get("Resource") or [] if isinstance(resource, str)]
                            matches = [p for p in patterns if any(fnmatchcase(t, p) for t in tokens if "None" not in t)]
                            # Permissions only from rules whose resources match this collection or index.
                            permissions = sorted({
                                permission for rule in entry.get("Rules") or [] if isinstance(rule, dict)
                                if any(isinstance(resource, str) and resource in matches
                                       for resource in rule.get("Resource") or [])
                                for permission in rule.get("Permission") or [] if isinstance(permission, str)
                            })
                            if matches:
                                policies.append({
                                    "name": name, "type": policy_type, "matched_resource_patterns": matches,
                                    "public_network": entry.get("AllowFromPublic"),
                                    "private_endpoint_count": len(entry.get("SourceVPCEs") or []),
                                    "service_source_count": len(entry.get("SourceServices") or []),
                                    "source_vpce": entry.get("SourceVPCEs"),
                                    "source_services": entry.get("SourceServices"),
                                    "principals": entry.get("Principal") or [],
                                    "matched_permissions": permissions,
                                    "aws_owned_key": entry.get("AWSOwnedKey"),
                                    "kms_key_arn": entry.get("KmsARN"),
                                })
                result[out_key] = policies
            if result["index_name"]:
                index = reader.call("opensearchserverless", "get_index", region=region,
                                    id=collection_id, indexName=result["index_name"])
                if index:
                    result["index_schema"] = index.get("indexSchema") or index.get("mappings")
                result["confirmed"] = bool(result.get("collection_confirmed") and index)
            if selected is None:
                result["tags"] = reader.call("opensearchserverless", "list_tags_for_resource",
                                             region=region, resourceArn=arn) or []
            if selected is None and parameters.get("opt_in_enabled") and result.get("index_name"):
                metrics = reader.call("cloudwatch", "list_metrics", region=region,
                                      Namespace="AWS/AOSS", Dimensions=[{"Name": "CollectionId", "Value": collection_id}])
                result["metrics"] = metrics.get("Metrics", []) if metrics else []
    elif kind == "S3_VECTORS":
        cfg = storage.get("s3VectorsConfiguration") or {}
        index_arn = cfg.get("indexArn")
        bucket_name = cfg.get("vectorBucketName") or cfg.get("vectorBucketArn")
        index_name = cfg.get("indexName")
        if not index_arn and isinstance(bucket_name, str) and bucket_name.startswith("arn:") and index_name:
            index_arn = f"{bucket_name}/index/{index_name}"
        result.update(arn=index_arn or bucket_name, index_arn=index_arn, index_name=index_name or (index_arn.rsplit("/", 1)[-1] if index_arn else None))
        region, bucket = _arn_parts(index_arn or bucket_name)
        bucket = bucket or (bucket_name if bucket_name and not bucket_name.startswith("arn:") else None)
        result["region"] = region
        if (index_arn or bucket) and region and bucket:
            index_found = False
            bucket_found = False
            if not index_arn:
                result["confirmed"] = False
            else:
                index = reader.call("s3vectors", "get_index", region=region, indexArn=index_arn)
                if index:
                    index = index.get("index", index)
                    index_found = True
                    result["index_schema"] = {k: index.get(k) for k in ("indexName", "dimension", "distanceMetric", "dataType", "metadataConfiguration") if k in index}
                    result["encryption"] = index.get("encryptionConfiguration")
                    result["description"] = index.get("indexName")
            bucket_arn = index_arn.partition("/index/")[0] if index_arn else bucket_name
            bucket_result = reader.call("s3vectors", "get_vector_bucket", region=region, vectorBucketArn=bucket_arn)
            if bucket_result:
                bucket_result = bucket_result.get("vectorBucket", bucket_result)
                bucket_found = True
                result["encryption"] = result["encryption"] or bucket_result.get("encryptionConfiguration")
                result["bucket"] = {k: bucket_result.get(k) for k in ("vectorBucketName", "vectorBucketArn", "creationTime", "encryptionConfiguration") if k in bucket_result}
            if index_arn and selected is None:
                result["tags"] = reader.call("s3vectors", "list_tags_for_resource", region=region, resourceArn=index_arn) or []
            if inspect_policies["network"]:
                policy = reader.call("s3vectors", "get_vector_bucket_policy", region=region, vectorBucketArn=bucket_arn)
                result["bucket_policy"] = policy.get("policy") if policy else None
            result["confirmed"] = index_found and bucket_found
        if not result["confirmed"]:
            result["error"] = {"code": "VECTOR_RESOURCE_UNRESOLVED"}
    else:
        result["error"] = {"code": "UNSUPPORTED_VECTOR_STORE", "type": kind}
    result["evidence_refs"] = _refs(reader, mark)
    errors = reader.errors(mark)
    if errors:
        result["error"] = errors
    return result
