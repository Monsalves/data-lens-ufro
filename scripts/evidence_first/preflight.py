"""Free pre-flight: stage plan, limits and MCP availability. Never invokes Bedrock.

Usage:
    .venv/bin/python -m scripts.evidence_first.preflight --mcp both --mode custom --read-timeout 180 \\
        --investigator global.anthropic.claude-haiku-5-5 --synthesizer global.anthropic.claude-haiku-5-5 \\
        --verifier global.anthropic.claude-haiku-5-5

The Documentation MCP command is read from DATA_LENS_DOCUMENTATION_MCP_STDIO of *this* process. Use the same
shell that starts serve_local.sh; the value `default` selects the pinned awslabs package.
"""

import argparse
import json

from backend.recommendations.evidence_first import DEFAULT_SELECTOR_MODEL_ID
from backend.recommendations.evidence_preflight import check_mcp_servers, preflight_plan
from backend.recommendations.execution import DEFAULT_VERIFIER_MODEL_ID, ExecutionSettings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mcp", choices=("knowledge", "documentation", "both"), default="both")
    parser.add_argument("--no-mcp-check", action="store_true", help="Only compute the stage plan.")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--investigator", default=DEFAULT_VERIFIER_MODEL_ID)
    parser.add_argument("--synthesizer", default=DEFAULT_VERIFIER_MODEL_ID)
    parser.add_argument("--verifier", default=DEFAULT_VERIFIER_MODEL_ID)
    parser.add_argument("--selector", default=None, help=f"Enable document selection (e.g. {DEFAULT_SELECTOR_MODEL_ID}).")
    parser.add_argument("--mode", choices=("default", "custom", "unbounded"), default="unbounded")
    parser.add_argument("--prompt-caching", action="store_true")
    for name in ("max-rounds", "max-queries", "max-total-tokens", "max-output-tokens"):
        parser.add_argument("--" + name, type=int)
    for name in ("max-seconds", "max-cost", "read-timeout"):
        parser.add_argument("--" + name, type=float)
    args = parser.parse_args()
    settings = ExecutionSettings(
        mode=args.mode, prompt_caching=args.prompt_caching, max_rounds=args.max_rounds,
        max_queries=args.max_queries, max_seconds=args.max_seconds, max_total_tokens=args.max_total_tokens,
        max_estimated_cost_usd=args.max_cost, read_timeout_seconds=args.read_timeout,
        max_output_tokens=args.max_output_tokens) if args.mode == "custom" else ExecutionSettings(
        mode=args.mode, prompt_caching=args.prompt_caching)
    models = {"investigator_model_id": args.investigator, "synthesizer_model_id": args.synthesizer,
              "verifier_model_id": args.verifier}
    report = preflight_plan(settings, models, region=args.region, selector_model_id=args.selector,
                            selector_enabled=args.selector is not None)
    result = {"bedrock_calls": 0, "plan": report}
    if not args.no_mcp_check:
        result["mcp"] = check_mcp_servers(args.mcp)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not report["ok"] or not result.get("mcp", {"ok": True})["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
