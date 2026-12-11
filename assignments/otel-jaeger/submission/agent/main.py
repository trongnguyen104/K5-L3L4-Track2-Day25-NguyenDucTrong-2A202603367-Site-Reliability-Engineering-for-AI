
import asyncio
import os
import random
import time
from contextvars import ContextVar
from typing import Literal

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import (
    ParentBased,
    ALWAYS_ON,
    TraceIdRatioBased,
)
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode


# Retry attempt hiện tại. HTTPX request hook dùng giá trị này
# để gắn resend_count lên đúng CLIENT span.
retry_number = ContextVar("retry_number", default=0)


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


async def httpx_async_request_hook(span, request):
    attempt = retry_number.get()
    recording = span.is_recording() if span else False
    print(f"HTTPX_HOOK: attempt={attempt}, recording={recording}", flush=True)
    if span and recording and attempt > 0:
        span.set_attribute("http.request.resend_count", attempt)

provider = configure_tracing()
tracer = trace.get_tracer("ai-agent-service")

app = FastAPI(title="AI Agent Service")
FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)

HTTPXClientInstrumentor().instrument(
    tracer_provider=provider,
    async_request_hook=httpx_async_request_hook,
)


class ChatRequest(BaseModel):
    query: str = "Thời tiết Hà Nội thế nào?"
    fault: Literal[
        "tool_error", "tool_timeout", "llm_error"
    ] | None = None


WEATHER_TOOL_URL = os.environ["WEATHER_TOOL_URL"]
HTTP_TIMEOUT_SECONDS = 0.35


async def call_weather_tool(fault: str | None):
    """
    Gọi Weather Tool qua HTTP.

    Chỉ retry HTTP 5xx. Tối đa 3 lần gọi:
    lần đầu + 2 lần retry.
    """
    params = {
        "location": "Hanoi",
    }
    if fault:
        params["fault"] = fault

    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT_SECONDS
    ) as client:

        for attempt in range(3):
            token = retry_number.set(attempt)

            try:
                response = await client.get(
                    f"{WEATHER_TOOL_URL}/weather",
                    params=params,
                )
            finally:
                retry_number.reset(token)

            if response.status_code < 500:
                if response.status_code >= 400:
                    raise RuntimeError(
                        f"Weather Tool returned HTTP "
                        f"{response.status_code}"
                    )
                return response.json()

            # Chỉ retry 5xx; không retry 4xx.
            if attempt == 2:
                raise RuntimeError(
                    "Weather Tool failed after 3 attempts"
                )

            # Exponential backoff with full jitter.
            # delay nằm trong [0, min(cap, base * 2^attempt)].
            base = 0.05
            cap = 0.20
            max_delay = min(cap, base * (2 ** attempt))
            await asyncio.sleep(random.uniform(0, max_delay))

    raise RuntimeError("Weather Tool failed")


def call_llm(prompt: str, fault: str | None):
    """
    Mock LLM. Không ghi prompt hoặc nội dung người dùng vào trace.
    """
    with tracer.start_as_current_span("llm.generate") as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.provider.name", "custom")
        span.set_attribute("gen_ai.request.model", "mock-model")
        span.set_attribute("gen_ai.usage.input_tokens", 150)
        span.set_attribute("gen_ai.usage.output_tokens", 45)

        try:
            time.sleep(0.03)

            if fault == "llm_error":
                raise RuntimeError("Mock LLM generation failed")

            return (
                "Thời tiết tại Hà Nội hôm nay rất đẹp, "
                "28°C và có nắng."
            )

        except Exception as exc:
            span.record_exception(exc)
            span.set_status(
                Status(StatusCode.ERROR, str(exc))
            )
            raise


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/chat")
async def chat(request: ChatRequest):
    try:
        weather = await call_weather_tool(request.fault)

    except httpx.TimeoutException:
        return JSONResponse(
            status_code=504,
            content={"status": "error", "detail": "Weather Tool timeout"},
        )

    except Exception as exc:
        detail = str(exc)

        # Lỗi tool sau khi hết retry.
        if "failed after 3 attempts" in detail:
            return JSONResponse(
                status_code=503,
                content={"status": "error", "detail": "Weather Tool unavailable"},
            )

        return JSONResponse(
            status_code=502,
            content={"status": "error", "detail": "Weather Tool request failed"},
        )

    try:
        # Không gắn request.query vào span attribute.
        # Prompt chỉ được truyền nội bộ cho mock LLM.
        prompt = f"Weather context: {weather}"
        answer = call_llm(prompt, request.fault)

        return {
            "status": "success",
            "response": answer,
        }

    except Exception:
        return JSONResponse(
            status_code=502,
            content={"status": "error", "detail": "LLM generation failed"},
        )


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
