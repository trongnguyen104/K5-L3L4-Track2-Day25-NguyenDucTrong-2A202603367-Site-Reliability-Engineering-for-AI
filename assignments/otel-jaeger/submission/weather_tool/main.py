
import asyncio
import os

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import (
    ParentBased,
    ALWAYS_ON,
    TraceIdRatioBased,
)
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode


def configure_tracing():
    service_name = os.environ["OTEL_SERVICE_NAME"]
    endpoint = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]

    sampler_name = os.getenv(
        "OTEL_TRACES_SAMPLER", "parentbased_always_on"
    ).lower()
    sampler_arg = float(os.getenv("OTEL_TRACES_SAMPLER_ARG", "1.0"))

    if sampler_name == "parentbased_always_on":
        sampler = ParentBased(root=ALWAYS_ON)
    elif sampler_name == "parentbased_traceidratio":
        sampler = ParentBased(root=TraceIdRatioBased(sampler_arg))
    else:
        raise ValueError(f"Unsupported sampler: {sampler_name}")

    resource = Resource.create({
        "service.name": service_name,
        "service.version": "1.0.0",
    })

    provider = TracerProvider(resource=resource, sampler=sampler)
    exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    return provider


provider = configure_tracing()
app = FastAPI(title="Weather Tool Service")

FastAPIInstrumentor.instrument_app(
    app,
    tracer_provider=provider,
)

@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/weather")
async def weather(location: str = "Hanoi", fault: str | None = None):
    span = trace.get_current_span()

    if fault == "tool_timeout":
        # Lớn hơn HTTP client timeout ở Agent.
        await asyncio.sleep(1.5)

    if fault == "tool_error":
        span.set_status(
            Status(StatusCode.ERROR, "Weather Tool simulated HTTP 500")
        )
        return JSONResponse(
            status_code=500,
            content={"status": "error", "detail": "Simulated tool failure"},
        )

    return {
        "location": location,
        "temperature": "28C",
        "condition": "Sunny",
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8001)
