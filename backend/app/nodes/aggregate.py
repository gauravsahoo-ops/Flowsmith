"""Aggregate node.

Collects multiple input items into a single list. Useful after a loop
to recombine split items back into one item containing the full list.

Parameters:
  - field: optional field name to store the aggregated list under
    (default: "items").
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.engine.node_base import BaseNode, NodeContext, NodeResult
from app.nodes.registry import register


class AggregateParams(BaseModel):
    field: str = Field(default="items", description="Field name for the aggregated list")
    batch_size: int = Field(
        default=0,
        ge=0,
        description=(
            "Optional batch size. When > 0, emit one item per batch "
            "(each containing up to this many input items)."
        ),
    )


@register
class AggregateNode(BaseNode[AggregateParams]):
    node_type = "aggregate"
    display_name = "Aggregate"
    version = 1
    description = "Collect multiple items into a single list."
    category = "Transform"
    icon = "aggregate"
    parameters_schema = AggregateParams

    async def run(
        self,
        ctx: NodeContext,
        params: AggregateParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        if params.batch_size and params.batch_size > 0:
            batches = [
                {params.field: input_items[index:index + params.batch_size]}
                for index in range(0, len(input_items), params.batch_size)
            ]
            return NodeResult(output_items=batches)
        return NodeResult(output_items=[{params.field: input_items}])
