"""OpenTelemetry tracing: one switch, TRACING=off|console|otlp.

The Claude SDK emits its own span for every API request (anthropic.messages.create, with
model, token usage and latency) into whatever tracer provider is registered here. Our
spans wrap it: kyb.agent.run > kyb.agent.turn > (SDK request span, kyb.tool.* spans,
kyb.retrieve > kyb.rerank). Content mode is the SDK default, metadata only: prompts and
responses are not exported unless ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content.

otlp sends to OTEL_EXPORTER_OTLP_ENDPOINT (default http://localhost:4318), for example
the local Jaeger in docker-compose (`docker compose --profile tracing up -d jaeger`,
UI at http://localhost:16686), or any OTLP backend (Langfuse, Honeycomb, Grafana...).
"""

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from kyb_copilot import __version__

tracer = trace.get_tracer("kyb_copilot", __version__)  # a no-op until a provider is set


def setup_tracing(mode: str, service_name: str = "kyb-copilot") -> TracerProvider | None:
    """Register a global tracer provider. Call once, before the first traced call."""
    if mode == "off":
        return None
    resource = Resource.create({"service.name": service_name, "service.version": __version__})
    provider = TracerProvider(resource=resource)
    if mode == "console":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    elif mode == "otlp":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    else:
        raise ValueError(f"TRACING must be off, console or otlp, not {mode!r}")
    trace.set_tracer_provider(provider)
    return provider
