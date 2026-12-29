"""100% synthetic GCP portfolio, telemetry baselines, and enabled API mocks.

No real customer names, project IDs, case numbers, or internal identifiers appear here.
"""

from __future__ import annotations

from typing import Any

SYNTHETIC_PROJECTS: dict[str, dict[str, Any]] = {
    "acme-shop-prod": {
        "enabled_idle_apis": [
            "spanner.googleapis.com",
            "pubsublite.googleapis.com",
            "vmwareengine.googleapis.com",
        ],
        "workloads": [
            {
                "workload_id": "vertex-image-global",
                "service_key": "vertex_ai",
                "api_name": "aiplatform.googleapis.com",
                "resource_type": "aiplatform.googleapis.com/Endpoint",
                "location": "global",
                "topology": "global_single_endpoint",
                "features": ["1p_model", "provisioned_throughput", "no_regional_failover"],
                "active_30d": True,
                "monthly_requests_est": 12_000_000,
                "is_spof": True,
                "risk_tier": "critical",
                "recommended_for_auto_case": True,
                "telemetry_present": [
                    "Cloud Monitoring publisher model invocation & latency metrics",
                    "Provisioned Throughput / quota utilization metric to separate 429 vs 5xx",
                ],
                "baseline_error_spikes_30d": {"conservative": 1, "standard": 3, "sensitive": 9},
            },
            {
                "workload_id": "vertex-chat-regional",
                "service_key": "vertex_ai",
                "api_name": "aiplatform.googleapis.com",
                "resource_type": "aiplatform.googleapis.com/Endpoint",
                "location": "us-central1,europe-west4",
                "topology": "regional_multi_active",
                "features": ["1p_model", "provisioned_throughput", "multi_region"],
                "active_30d": True,
                "monthly_requests_est": 25_000_000,
                "is_spof": False,
                "risk_tier": "high",
                "recommended_for_auto_case": True,
                "telemetry_present": [
                    "Cloud Monitoring publisher model invocation & latency metrics",
                    "Provisioned Throughput / quota utilization metric to separate 429 vs 5xx",
                    "Inference request/error logging (enable sampling or exclusion filters to cap ingestion cost)",
                    "Cloud Trace IDs propagated from client gateway",
                ],
                "baseline_error_spikes_30d": {"conservative": 0, "standard": 2, "sensitive": 7},
            },
            {
                "workload_id": "orders-db-primary",
                "service_key": "cloud_sql",
                "api_name": "sqladmin.googleapis.com",
                "resource_type": "sqladmin.googleapis.com/Instance",
                "location": "us-central1",
                "topology": "regional_ha",
                "features": ["mysql_8_4", "regional_ha", "read_replica"],
                "active_30d": True,
                "monthly_requests_est": 8_500_000,
                "is_spof": False,
                "risk_tier": "high",
                "recommended_for_auto_case": True,
                "telemetry_present": [
                    "Cloud SQL CPU, memory, disk, and connection count metrics",
                ],
                "baseline_error_spikes_30d": {"conservative": 1, "standard": 2, "sensitive": 6},
            },
            {
                "workload_id": "edge-gateway-gke",
                "service_key": "gke",
                "api_name": "container.googleapis.com",
                "resource_type": "container.googleapis.com/Cluster",
                "location": "us-central1",
                "topology": "regional_cluster",
                "features": ["standard", "workload_identity", "multi_zone"],
                "active_30d": True,
                "monthly_requests_est": 40_000_000,
                "is_spof": False,
                "risk_tier": "high",
                "recommended_for_auto_case": True,
                "telemetry_present": [
                    "GKE System & Workload metrics enabled",
                    "Control plane and node event logs",
                ],
                "baseline_error_spikes_30d": {"conservative": 1, "standard": 3, "sensitive": 11},
            },
            {
                "workload_id": "webhook-relay-run",
                "service_key": "cloud_run",
                "api_name": "run.googleapis.com",
                "resource_type": "run.googleapis.com/Service",
                "location": "us-central1",
                "topology": "serverless_regional",
                "features": ["cloud_run_v2", "min_instances_1"],
                "active_30d": True,
                "monthly_requests_est": 2_200_000,
                "is_spof": False,
                "risk_tier": "medium",
                "recommended_for_auto_case": False,
                "telemetry_present": [
                    "Cloud Run request count, latency, and container instance metrics",
                    "Structured JSON application logs with trace correlation",
                ],
                "baseline_error_spikes_30d": {"conservative": 0, "standard": 1, "sensitive": 4},
            },
            {
                "workload_id": "analytics-dw-bq",
                "service_key": "bigquery",
                "api_name": "bigquery.googleapis.com",
                "resource_type": "bigquery.googleapis.com/Reservation",
                "location": "US",
                "topology": "multi_region_slot_pool",
                "features": ["editions_enterprise", "partitioned_logs"],
                "active_30d": True,
                "monthly_requests_est": 450_000,
                "is_spof": False,
                "risk_tier": "medium",
                "recommended_for_auto_case": False,
                "telemetry_present": [
                    "BigQuery job error count split by internalError vs user query error",
                ],
                "baseline_error_spikes_30d": {"conservative": 0, "standard": 1, "sensitive": 5},
            },
        ],
    },
}
