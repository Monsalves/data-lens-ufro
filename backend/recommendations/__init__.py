"""Lazy package exports for active recommendation modules."""

from importlib import import_module

_EXPORTS = {'AdaptedCase': ('recommendations.evidence_adapter', 'AdaptedCase'),
 'FindingMetadata': ('recommendations.evidence_adapter', 'FindingMetadata'),
 'ReferenceMap': ('recommendations.evidence_adapter', 'ReferenceMap'),
 'SensitiveLeakError': ('recommendations.evidence_adapter', 'SensitiveLeakError'),
 'adapt_e6_report': ('recommendations.evidence_adapter', 'adapt_e6_report'),
 'assert_no_sensitive_leaks': ('recommendations.evidence_adapter', 'assert_no_sensitive_leaks'),
 'ConverseResult': ('recommendations.inference', 'ConverseResult'),
 'DiagnosticProvenance': ('recommendations.inference', 'DiagnosticProvenance'),
 'InferenceConfig': ('recommendations.inference', 'InferenceConfig'),
 'OperationError': ('recommendations.inference', 'OperationError'),
 'check_model_availability': ('recommendations.inference', 'check_model_availability'),
 'describe_model_capabilities': ('recommendations.inference', 'describe_model_capabilities'),
 'detect_inference_mode': ('recommendations.inference', 'detect_inference_mode'),
 'invoke_converse': ('recommendations.inference', 'invoke_converse'),
 'is_pseudonymized_account_ref': ('recommendations.inference', 'is_pseudonymized_account_ref'),
 'validate_diagnostic_provenance': ('recommendations.inference', 'validate_diagnostic_provenance'),
 'AttemptTelemetry': ('recommendations.telemetry', 'AttemptTelemetry'),
 'ExperimentLimits': ('recommendations.telemetry', 'ExperimentLimits'),
 'aggregate_attempt_telemetry': ('recommendations.telemetry', 'aggregate_attempt_telemetry'),
 'calculate_cost_estimate': ('recommendations.telemetry', 'calculate_cost_estimate'),
 'estimate_pre_invocation_cost': ('recommendations.telemetry', 'estimate_pre_invocation_cost'),
 'export_experiments_csv': ('recommendations.telemetry', 'export_experiments_csv'),
 'export_experiments_json': ('recommendations.telemetry', 'export_experiments_json'),
 'load_pricing_catalog': ('recommendations.telemetry', 'load_pricing_catalog'),
 'lookup_pricing_rate': ('recommendations.telemetry', 'lookup_pricing_rate'),
 'sanitize_experiment_for_export': ('recommendations.telemetry', 'sanitize_experiment_for_export')}

__all__ = list(_EXPORTS)

def __getattr__(name):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    value = getattr(import_module(target[0]), target[1])
    globals()[name] = value
    return value
