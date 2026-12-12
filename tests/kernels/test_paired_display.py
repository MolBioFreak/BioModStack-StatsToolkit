"""Group names belong to retained inputs, not to numerical inference."""

import pytest
from bms_stats_toolkit.execution import TOOL_HANDLERS, execute_tool


@pytest.mark.parametrize(
    "tool", ["inference.paired_t", "inference.wilcoxon_signed_rank"]
)
def test_pair_labels_leave_result_unchanged(tool):
    raw = {"before": [1, 2, 4, 5, 8], "after": [3, 6, 5, 9, 12]}
    named = {**raw, "before_label": "Apo", "after_label": "Bound"}
    assert execute_tool(tool, named) == execute_tool(tool, raw)
    assert TOOL_HANDLERS[tool](**named) == TOOL_HANDLERS[tool](**raw)
