"""Tracing: an agent run produces one trace, with turns and tools nested correctly."""

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from kyb_copilot.agent import run_agent
from tests.test_agent import FakeClient, _final, _msg, _tool_use, _toolbox

EXPORTER = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
trace.set_tracer_provider(_provider)  # global and set-once: the only test that sets it


async def test_agent_run_is_one_trace_with_nested_spans() -> None:
    EXPORTER.clear()
    script = [
        _msg(
            [
                _tool_use(1, "get_company_profile", {}),
                _tool_use(2, "search_filings", {"query": "going concern"}),
            ],
            "tool_use",
        ),
        _final(
            [
                {
                    "title": "Charges",
                    "severity": "low",
                    "detail": "d",
                    "evidence": ["R1"],
                    "rule": "HAS_CHARGES",
                }
            ]
        ),
    ]
    await run_agent(_toolbox(), FakeClient(script))  # type: ignore[arg-type]

    spans = {s.name: s for s in EXPORTER.get_finished_spans()}
    root, turn = spans["kyb.agent.run"], spans["kyb.agent.turn"]
    tool = spans["kyb.tool.search_filings"]
    assert len({s.context.trace_id for s in spans.values()}) == 1  # one trace
    assert turn.parent is not None and turn.parent.span_id == root.context.span_id
    # tools ran in parallel tasks, and still nest under their turn
    assert tool.parent is not None and tool.parent.span_id in {
        s.context.span_id for s in EXPORTER.get_finished_spans() if s.name == "kyb.agent.turn"
    }
    assert tool.attributes is not None and tool.attributes["kyb.tool.evidence_ids"] == ("S1",)
    assert root.attributes is not None and root.attributes["kyb.status"] == "completed"
    assert root.attributes["kyb.cost_usd"] > 0
