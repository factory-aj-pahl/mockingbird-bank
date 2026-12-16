# Tracing

`spring-boot-starter-opentelemetry` creates a span for every incoming HTTP request. No application code touches the tracing API. Export over OTLP is opt-in: spans leave the app only when `management.opentelemetry.tracing.export.otlp.endpoint` is set, and neither cluster sets it.

## Configuration

| Property | Env var | Default | Set in |
| --- | --- | --- | --- |
| `management.tracing.sampling.probability` | `MANAGEMENT_TRACING_SAMPLING_PROBABILITY` | `1.0` | `src/main/resources/application.yml` |
| `management.opentelemetry.tracing.export.otlp.endpoint` | `MANAGEMENT_OPENTELEMETRY_TRACING_EXPORT_OTLP_ENDPOINT` | not set, so no span exporter | Deliberately absent from `src/main/resources/application.yml` |
| `management.otlp.metrics.export.enabled` | | `false` | `src/main/resources/application.yml`, see [Metrics](metrics.md) |

The dependency is `org.springframework.boot:spring-boot-starter-opentelemetry` in `build.gradle`. Its comment notes that in Spring Boot 4 tracing moved out of the Actuator starter into this module.

Spring Boot creates the OTLP connection details and span exporter only when the endpoint property is present. Any value counts, including an empty string, so leave the variable unset rather than empty to keep export off. `src/test/java/com/mockingbirdbank/observability/OtlpTracingExportConfigTest.java` checks both cases against the real `application.yml`.

`ActuatorProbeTracingObservationHandler` (`src/main/java/com/mockingbirdbank/observability/`) keeps `/actuator/health` and `/actuator/info` out of traces, including child observations such as Spring Security's filter chain, so health probes do not fill a collector. It only affects tracing: those requests still count in the `http.server.requests` metric (see [Metrics](metrics.md)).

## Per environment

| Environment | Sampling | Endpoint | Result |
| --- | --- | --- | --- |
| `./gradlew bootRun` | `1.0` | not set | Nothing exported. Set the endpoint to export to a local Jaeger (recipe below) |
| k3d (`k8s/local/kustomization.yaml`) | `0.0` | not set | Nothing exported |
| LAB (`k8s/02-app-configmap.yaml`) | not set, so `1.0` | not set | Spans are created but not exported, and nothing logs export errors |
| CI smoke test, DAST and QA | `1.0` (QA: `0.0`) | not set | Nothing exported |

Earlier builds fell back to `http://localhost:4318/v1/traces`, so every environment without a collector logged "Failed to export spans" errors.

## Local Jaeger

From the "Distributed tracing" section of `AGENTS.md`:

```bash
docker run -d --name jaeger -p 4318:4318 -p 16686:16686 jaegertracing/all-in-one:latest
MANAGEMENT_OPENTELEMETRY_TRACING_EXPORT_OTLP_ENDPOINT=http://localhost:4318/v1/traces \
  ./gradlew bootRun
# use the app, then:
curl http://localhost:16686/api/traces?service=mockingbird-bank
# or open http://localhost:16686
```
The service name is `mockingbird-bank`, from `spring.application.name`. Remove the container with `docker rm -f jaeger` when done.

To trace a k3d deploy, add both env vars to the `configMapGenerator` in `k8s/local/kustomization.yaml`: set the sampling probability to `1.0` and the endpoint to a collector the pod can reach, such as a Jaeger deployment in the same namespace. Then redeploy with `./scripts/k3d-deploy.sh` (see [Local k3d](../deployment/local-k3d.md)).

## What a trace contains

Expect one server span per HTTP request, except `/actuator/health` and `/actuator/info` (and their sub-paths), which produce none. `build.gradle` declares no JDBC, JPA or Resilience4j tracing instrumentation, so database queries and circuit breaker decisions do not appear as child spans. `docs/runbooks/error-spike.md` suggests using the trace to see "which downstream call (database query, circuit breaker trip)" a request spent time on; with the current dependencies that detail is not in the trace.

Vaadin Flow sends each UI interaction as its own request, so one click is one trace, and a user session is many unrelated traces.

## Trace IDs and correlation IDs

Both IDs end up in MDC and in the log bracket `[correlationId,traceId,spanId]` set by `logging.pattern.level`.

| | Correlation ID | Trace ID |
| --- | --- | --- |
| Set by | `src/main/java/com/mockingbirdbank/observability/CorrelationIdFilter.java` | Micrometer Tracing via the OpenTelemetry bridge |
| Source | Incoming `X-Correlation-Id` header, otherwise a random UUID | New per request, or continued from incoming trace context headers |
| Returned to the caller | Yes, `X-Correlation-Id` response header | No |
| In analytics event lines | Yes, `correlationId=` | No |
| In the console log | Yes | Yes, while a span is active |
| Depends on sampling or a collector | No | Export does; see [Logging](logging.md#the-console-log-line) for the IDs in logs |

The correlation ID is not added to spans as an attribute. To go from a user report to a trace:

1. Get the `X-Correlation-Id` from the user's browser dev tools, or find it on an `outcome=error` analytics line.
2. Grep the console log for that ID. The same lines carry the `traceId`.
3. Look up the `traceId` in Jaeger or whichever backend receives the spans.

## Key source files

| File | Purpose |
| --- | --- |
| `build.gradle` | `spring-boot-starter-opentelemetry` dependency |
| `src/main/resources/application.yml` | Sampling, log pattern; the OTLP endpoint is deliberately not set |
| `src/main/java/com/mockingbirdbank/observability/ActuatorProbeTracingObservationHandler.java` | Keeps health and info probes out of traces |
| `k8s/local/kustomization.yaml` | Sampling set to `0.0` for k3d |
| `k8s/02-app-configmap.yaml` | LAB environment, no tracing overrides |
| `src/main/java/com/mockingbirdbank/observability/CorrelationIdFilter.java` | The other request ID |

[Observability](../systems/observability.md) covers the code side.
