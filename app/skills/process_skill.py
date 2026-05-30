from __future__ import annotations

from app.models.schemas import ParameterSchema
from app.skills.base_skill import BaseSkill

# ---------------------------------------------------------------------------
# Mock process data store — replace with real DB calls in production
# ---------------------------------------------------------------------------

_PROCESSES: dict[str, dict] = {
    "order_to_cash": {
        "display_name": "Order-to-Cash",
        "health_score": 0.72,
        "avg_cycle_time_days": 14.3,
        "sla_breach_rate": 0.08,
        "kpis": {
            "throughput_orders_per_day": 342,
            "avg_order_value_usd": 4_820,
            "first_pass_yield": 0.91,
            "on_time_delivery_rate": 0.87,
            "invoice_accuracy": 0.96,
        },
        "bottlenecks": [
            {
                "step": "Credit Check",
                "avg_wait_hours": 18.2,
                "breach_count_last_30d": 47,
                "severity": "high",
                "root_cause": "Manual approval queue backlog during peak hours",
            },
            {
                "step": "Goods Issue",
                "avg_wait_hours": 6.5,
                "breach_count_last_30d": 21,
                "severity": "medium",
                "root_cause": "Warehouse staffing gaps on weekday mornings",
            },
        ],
        "summary": (
            "Order-to-Cash is operating at moderate efficiency. "
            "Credit check delays are the primary SLA risk. "
            "On-time delivery has improved 4 pp vs last quarter."
        ),
    },
    "procure_to_pay": {
        "display_name": "Procure-to-Pay",
        "health_score": 0.85,
        "avg_cycle_time_days": 22.1,
        "sla_breach_rate": 0.04,
        "kpis": {
            "po_cycle_time_days": 3.2,
            "invoice_processing_time_hours": 11.4,
            "early_payment_discount_capture_rate": 0.68,
            "supplier_on_time_delivery": 0.93,
            "three_way_match_rate": 0.97,
        },
        "bottlenecks": [
            {
                "step": "Invoice Approval",
                "avg_wait_hours": 9.1,
                "breach_count_last_30d": 12,
                "severity": "low",
                "root_cause": "Approvers not reviewing invoices > $50k within SLA window",
            },
        ],
        "summary": (
            "Procure-to-Pay is healthy with a strong three-way match rate. "
            "Minor delays in high-value invoice approvals slightly reduce "
            "early-payment discount capture."
        ),
    },
    "hire_to_retire": {
        "display_name": "Hire-to-Retire",
        "health_score": 0.61,
        "avg_cycle_time_days": 45.7,
        "sla_breach_rate": 0.17,
        "kpis": {
            "time_to_hire_days": 38.4,
            "offer_acceptance_rate": 0.74,
            "onboarding_completion_rate": 0.88,
            "voluntary_turnover_rate": 0.13,
            "training_completion_rate": 0.79,
        },
        "bottlenecks": [
            {
                "step": "Background Screening",
                "avg_wait_hours": 72.0,
                "breach_count_last_30d": 63,
                "severity": "critical",
                "root_cause": "Third-party screening vendor SLA breaches for international hires",
            },
            {
                "step": "IT Provisioning",
                "avg_wait_hours": 38.5,
                "breach_count_last_30d": 41,
                "severity": "high",
                "root_cause": "Manual ticket creation; no automated provisioning workflow",
            },
        ],
        "summary": (
            "Hire-to-Retire has the lowest health score across tracked processes. "
            "Background screening vendor issues and manual IT provisioning are "
            "causing significant delays and high SLA breach rates."
        ),
    },
}


# ---------------------------------------------------------------------------
# Skill implementation
# ---------------------------------------------------------------------------


class ProcessIntelligenceSkill(BaseSkill):
    skill_name = "process_intelligence"
    description = (
        "Analyse SAP business processes to surface KPIs, bottlenecks, and "
        "executive summaries using process mining data."
    )
    required_scope = "read"
    actions = ["summarize_process", "get_kpi", "analyze_bottleneck"]
    parameters_schema = [
        ParameterSchema(
            name="process_name",
            type="string",
            required=True,
            description="Identifier of the business process to analyse.",
            allowed_values=list(_PROCESSES.keys()),
        ),
        ParameterSchema(
            name="metric",
            type="string",
            required=False,
            description="Metric focus for get_kpi. Ignored by other actions.",
            allowed_values=["throughput", "quality", "time", "cost"],
        ),
    ]

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def execute(
        self,
        action: str,
        parameters: dict,
        context: list[dict],
    ) -> dict:
        self.validate_action(action)
        self.validate_required_params(parameters, required=["process_name"])

        process_name = parameters["process_name"].lower().replace(" ", "_").replace("-", "_")
        process = _PROCESSES.get(process_name)

        if process is None:
            raise ValueError(
                f"Process '{process_name}' not found. "
                f"Available: {list(_PROCESSES.keys())}"
            )

        dispatch = {
            "summarize_process": self._summarize,
            "get_kpi": self._get_kpi,
            "analyze_bottleneck": self._analyze_bottleneck,
        }
        return dispatch[action](process_name, process, parameters)

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------

    def _summarize(self, name: str, data: dict, _params: dict) -> dict:
        return {
            "process_name": name,
            "display_name": data["display_name"],
            "summary": data["summary"],
            "health_score": data["health_score"],
            "avg_cycle_time_days": data["avg_cycle_time_days"],
            "sla_breach_rate": data["sla_breach_rate"],
            "findings": [
                f"Health score: {data['health_score']:.0%}",
                f"Average cycle time: {data['avg_cycle_time_days']} days",
                f"SLA breach rate: {data['sla_breach_rate']:.0%}",
                f"Active bottlenecks: {len(data['bottlenecks'])}",
            ],
        }

    def _get_kpi(self, name: str, data: dict, params: dict) -> dict:
        metric_filter = params.get("metric")
        kpis = data["kpis"]

        if metric_filter:
            category_map = {
                "throughput": ["throughput_orders_per_day", "po_cycle_time_days", "time_to_hire_days"],
                "quality": ["first_pass_yield", "three_way_match_rate", "invoice_accuracy", "offer_acceptance_rate"],
                "time": ["avg_cycle_time_days", "invoice_processing_time_hours", "po_cycle_time_days"],
                "cost": ["avg_order_value_usd", "early_payment_discount_capture_rate"],
            }
            keys = category_map.get(metric_filter, list(kpis.keys()))
            filtered = {k: v for k, v in kpis.items() if k in keys}
            kpis = filtered if filtered else data["kpis"]

        return {
            "process_name": name,
            "display_name": data["display_name"],
            "metric_filter": metric_filter,
            "kpis": kpis,
            "health_score": data["health_score"],
            "period": "last_30_days",
        }

    def _analyze_bottleneck(self, name: str, data: dict, _params: dict) -> dict:
        bottlenecks = data["bottlenecks"]
        severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        sorted_bottlenecks = sorted(
            bottlenecks, key=lambda b: severity_rank.get(b["severity"], 9)
        )
        overall_severity = sorted_bottlenecks[0]["severity"] if sorted_bottlenecks else "none"

        return {
            "process_name": name,
            "display_name": data["display_name"],
            "overall_severity": overall_severity,
            "bottleneck_count": len(bottlenecks),
            "bottlenecks": sorted_bottlenecks,
            "sla_breach_rate": data["sla_breach_rate"],
        }
