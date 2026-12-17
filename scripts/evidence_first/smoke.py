"""Inspect the Converse contract locally and optionally run one public-input smoke call."""

import argparse
from contextlib import closing
from importlib.metadata import version
import json

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.session import get_session
from botocore.validate import validate_parameters

from backend.recommendations.mcp_capabilities import _base_model_id, supports_mcp_structured_output


MODEL = "us.anthropic.claude-sonnet-5-5"
SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["ok"]}},
    "required": ["status"],
    "additionalProperties": False,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--model-id", default=MODEL)
    parser.add_argument("--cache", action="store_true")
    parser.add_argument("--execute", action="store_true", help="Send one billable call with public synthetic input.")
    args = parser.parse_args()
    system = [{"text": 'Return only the JSON object {"status":"ok"}.'}]
    messages = [{"role": "user", "content": [{"text": "Run the compatibility smoke test."}]}]
    if args.cache:
        if _base_model_id(args.model_id) != "anthropic.claude-sonnet-5-5":
            parser.error("--cache comprueba un punto explícito de Sonnet 5.5.")
        system[0]["text"] += " Ignore this public test padding." * 160
        system.append({"cachePoint": {"type": "default"}})
    request = {
        "modelId": args.model_id,
        "system": system,
        "messages": messages,
        "inferenceConfig": {"maxTokens": 1024},
    }
    if supports_mcp_structured_output(args.model_id):
        request["outputConfig"] = {"textFormat": {"type": "json_schema", "structure": {
            "jsonSchema": {"name": "evidence_first_smoke", "schema": json.dumps(SCHEMA)}
        }}}
    if _base_model_id(args.model_id) == "anthropic.claude-sonnet-5-5":
        request.setdefault("outputConfig", {})["effort"] = "low"
    shape = get_session().get_service_model("bedrock-runtime").operation_model("Converse")
    validate_parameters(request, shape.input_shape)
    print(json.dumps({
        "strands": version("strands-agents"), "botocore": version("botocore"),
        "model_id": args.model_id, "request_shape": "valid",
        "output_format": "json_schema" if "textFormat" in request.get("outputConfig", {}) else "json_text",
        "stop_reasons": shape.output_shape.members["stopReason"].enum,
        "executed": args.execute,
    }))
    if not args.execute:
        return 0
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    with closing(session.client("bedrock-runtime", config=Config(
        connect_timeout=5, read_timeout=150, retries={"total_max_attempts": 1}
    ))) as client:
        try:
            response = client.converse(**request)
        except ClientError as error:
            print(json.dumps({"aws_code": error.response["Error"]["Code"]}))
            return 1
    stop = response.get("stopReason")
    print(json.dumps({"stop_reason": stop, "usage": response.get("usage")}))
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    try:
        result = json.loads("".join(block.get("text", "") for block in blocks))
    except ValueError:
        return 1
    return int(stop != "end_turn" or result != {"status": "ok"})


if __name__ == "__main__":
    raise SystemExit(main())
