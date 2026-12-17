"""Model and execution limits for the production EC2 inference connection."""

from dataclasses import dataclass, replace
import json
from os import environ

from backend.recommendations.autonomous_settings import DEFAULTS as AUTONOMOUS_DEFAULTS
from backend.recommendations.execution import DEFAULTS, ExecutionSettings
from backend.recommendations.inference import InferenceConfig, InstanceRoleInference, OperationError, describe_model_capabilities
from backend.recommendations.mcp_capabilities import public_model_limits
from backend.recommendations.telemetry import lookup_pricing_rate


MANAGED_CONNECTION_ID = "server-managed"
_LIMIT_FIELDS = tuple(DEFAULTS)


@dataclass(frozen=True)
class ManagedInference:
    config: InferenceConfig
    limits: ExecutionSettings
    max_active_runs: int

    def __post_init__(self):
        policy = self.config.instance_role
        if not policy or self.config.model_id not in policy.models:
            raise ValueError("El modelo predeterminado debe estar en DATA_LENS_BEDROCK_ALLOWED_MODELS.")
        if not 1 <= self.max_active_runs <= 4:
            raise ValueError("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS debe estar entre 1 y 4.")
        if self.limits.mode != "custom" or any(value is None for value in self.ceilings.values()):
            raise ValueError("Todos los límites de producción deben ser finitos.")
        if self.limits.max_output_tokens != policy.max_output_tokens:
            raise ValueError("El límite de salida del rol debe coincidir con el límite de producción.")
        if any(not lookup_pricing_rate(model, self.config.region) for model in policy.models):
            raise ValueError("Los modelos de producción requieren una tarifa en el catálogo para la región elegida.")

    @classmethod
    def from_environment(cls, env=None):
        env = environ if env is None else env
        config = InferenceConfig.from_env(env)
        if config is None or config.credential_source != "default_chain" or config.profile is not None:
            raise ValueError("Configura región, modelo y default_chain sin perfil para la inferencia de producción.")
        models = tuple(dict.fromkeys(model.strip() for model in env.get("DATA_LENS_BEDROCK_ALLOWED_MODELS", "").split(",")))
        if any(not model or len(model) > 512 or any(char.isspace() or not char.isprintable() for char in model)
               for model in models):
            raise ValueError("DATA_LENS_BEDROCK_ALLOWED_MODELS requiere IDs o ARNs separados por comas.")
        try:
            overrides = json.loads(env.get("DATA_LENS_INFERENCE_LIMITS_JSON", "{}"))
            if not isinstance(overrides, dict) or not overrides.keys() <= DEFAULTS.keys():
                raise ValueError("Invalid limit keys")
            limits = ExecutionSettings(mode="custom", **(AUTONOMOUS_DEFAULTS["limits"] | overrides))
        except ValueError:
            raise ValueError("DATA_LENS_INFERENCE_LIMITS_JSON requiere límites positivos válidos.") from None
        policy = InstanceRoleInference(env.get("DATA_LENS_BEDROCK_ROLE_ARN", ""), models, limits.max_output_tokens)
        max_active = env.get("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS", "2")
        if max_active not in {"1", "2", "3", "4"}:
            raise ValueError("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS debe estar entre 1 y 4.")
        return cls(replace(config, instance_role=policy, allow_same_account_local=True,
                           allow_same_principal_local=False), limits, int(max_active))

    @property
    def ceilings(self):
        return {field: getattr(self.limits, field) for field in _LIMIT_FIELDS}

    def check_connection(self, connection_id):
        if connection_id is not None and connection_id != MANAGED_CONNECTION_ID:
            raise OperationError("InferenceConnectionNotFound", "La conexión de inferencia no existe.", 404)

    def bounded_settings(self, requested, model_ids, *, autonomous=False):
        if requested.mode == "unbounded":
            raise OperationError("UnboundedInferenceDisabled", "La ejecución sin límites está deshabilitada.", 422)
        defaults = AUTONOMOUS_DEFAULTS["limits"] if autonomous else DEFAULTS
        caps = self.ceilings
        for model_id in dict.fromkeys(model_ids):
            if model_id not in self.config.instance_role.models:
                raise OperationError("InferenceModelNotAllowed", "El modelo de inferencia no está autorizado.", 403)
            provider = public_model_limits(model_id)
            for key, provider_key in (("max_output_tokens", "max_output_tokens"),
                                      ("read_timeout_seconds", "inference_timeout_seconds")):
                if provider[provider_key] is not None:
                    caps[key] = min(caps[key], provider[provider_key])
        effective = {}
        for key, cap in caps.items():
            value = defaults[key] if requested.mode == "default" else getattr(requested, key)
            effective[key] = cap if value is None else min(value, cap)
        return ExecutionSettings(mode="custom", prompt_caching=requested.prompt_caching, **effective)

    def models_view(self, identity_arn):
        region = self.config.region
        models = []
        for model_id in self.config.instance_role.models:
            rate = lookup_pricing_rate(model_id, region)
            models.append({"model_id": model_id, "label": model_id, "provider": rate["model_family"],
                           "recommended_regions": [region], "capabilities": describe_model_capabilities(model_id),
                           "has_pricing": True, "pricing_by_region": {region: rate}})
        return {"identity_arn": identity_arn, "region": region, "models": models, "count": len(models),
                "default_model_id": self.config.model_id,
                "warnings": ["Los costos son estimaciones y el listado no verifica permisos efectivos de invocación."]}
