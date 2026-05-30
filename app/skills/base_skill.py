from __future__ import annotations

from abc import ABC, abstractmethod

from app.models.schemas import ParameterSchema, SkillInfo


class BaseSkill(ABC):
    """
    Every Joule-style skill must subclass this.

    Subclasses declare class-level attributes (skill_name, description, etc.)
    and implement execute().  The framework calls get_info() to populate the
    skill registry exposed via GET /api/v1/skill/list.
    """

    skill_name: str
    description: str
    required_scope: str  # "read" | "admin"
    actions: list[str]
    parameters_schema: list[ParameterSchema]

    # ------------------------------------------------------------------
    # Contract
    # ------------------------------------------------------------------

    @abstractmethod
    def execute(
        self,
        action: str,
        parameters: dict,
        context: list[dict],
    ) -> dict:
        """
        Run the skill action and return a raw result dict.

        Args:
            action:     One of self.actions.
            parameters: Caller-supplied key/value pairs.
            context:    Recent session turns — list of {"role", "content"} dicts.

        Returns:
            A plain dict that will be placed in SkillExecuteResponse.result
            before being optionally enriched by the LLM layer.
        """

    # ------------------------------------------------------------------
    # Helpers available to all subclasses
    # ------------------------------------------------------------------

    def validate_action(self, action: str) -> None:
        if action not in self.actions:
            raise ValueError(
                f"Unknown action '{action}' for skill '{self.skill_name}'. "
                f"Available actions: {self.actions}"
            )

    def validate_required_params(self, parameters: dict, required: list[str]) -> None:
        missing = [k for k in required if k not in parameters]
        if missing:
            raise ValueError(
                f"Missing required parameters for skill '{self.skill_name}': {missing}"
            )

    def get_info(self) -> SkillInfo:
        return SkillInfo(
            skill_name=self.skill_name,
            description=self.description,
            required_scope=self.required_scope,
            actions=self.actions,
            parameters=self.parameters_schema,
        )
