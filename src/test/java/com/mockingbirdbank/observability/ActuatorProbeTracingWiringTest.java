package com.mockingbirdbank.observability;

import static org.assertj.core.api.Assertions.assertThat;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import io.micrometer.observation.Observation;
import io.micrometer.observation.ObservationRegistry;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.util.Collection;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.micrometer.metrics.autoconfigure.MetricsAutoConfiguration;
import org.springframework.boot.micrometer.metrics.autoconfigure.export.simple.SimpleMetricsExportAutoConfiguration;
import org.springframework.boot.micrometer.observation.autoconfigure.ObservationAutoConfiguration;
import org.springframework.boot.micrometer.tracing.autoconfigure.MicrometerTracingAutoConfiguration;
import org.springframework.boot.micrometer.tracing.opentelemetry.autoconfigure.OpenTelemetryTracingAutoConfiguration;
import org.springframework.boot.opentelemetry.autoconfigure.OpenTelemetrySdkAutoConfiguration;
import org.springframework.boot.test.context.assertj.AssertableApplicationContext;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.filter.ServerHttpObservationFilter;

/**
 * Runs a request through Spring Boot's real observation, metrics and OpenTelemetry tracing wiring
 * (with an in-memory span exporter) to show what {@link ActuatorProbeTracingObservationHandler}
 * changes: probe requests keep their {@code http.server.requests} metric but export no spans, not
 * even orphaned child spans, while other requests are traced as before.
 */
class ActuatorProbeTracingWiringTest {

    private static final String CHILD_OBSERVATION = "spring.security.filterchains";

    private final ApplicationContextRunner runner =
            new ApplicationContextRunner()
                    .withConfiguration(
                            AutoConfigurations.of(
                                    ObservationAutoConfiguration.class,
                                    MetricsAutoConfiguration.class,
                                    SimpleMetricsExportAutoConfiguration.class,
                                    OpenTelemetrySdkAutoConfiguration.class,
                                    OpenTelemetryTracingAutoConfiguration.class,
                                    MicrometerTracingAutoConfiguration.class))
                    .withUserConfiguration(RecordingExporterConfig.class)
                    .withPropertyValues("management.tracing.sampling.probability=1.0");

    @Test
    void probeRequestsRecordMetricsButExportNoSpans() {
        runner.withUserConfiguration(ActuatorProbeTracingObservationHandler.class)
                .run(
                        context -> {
                            handle(context, "/actuator/health");
                            handle(context, "/actuator/health/readiness");
                            handle(context, "/actuator/info");

                            assertThat(exportedSpans(context)).isEmpty();
                            assertThat(timerCount(context, "http.server.requests")).isEqualTo(3);
                            assertThat(timerCount(context, CHILD_OBSERVATION)).isEqualTo(3);
                        });
    }

    @Test
    void otherRequestsAreStillTracedWithTheirChildSpans() {
        runner.withUserConfiguration(ActuatorProbeTracingObservationHandler.class)
                .run(
                        context -> {
                            handle(context, "/accounts/1");

                            List<SpanData> spans = exportedSpans(context);
                            assertThat(spans).hasSize(2);
                            SpanData server = span(spans, true);
                            SpanData child = span(spans, false);
                            assertThat(child.getTraceId()).isEqualTo(server.getTraceId());
                            assertThat(child.getParentSpanId()).isEqualTo(server.getSpanId());
                            assertThat(timerCount(context, "http.server.requests")).isEqualTo(1);
                        });
    }

    @Test
    void withoutTheHandlerProbesWouldBeTraced() {
        runner.run(
                context -> {
                    handle(context, "/actuator/health");

                    assertThat(exportedSpans(context)).hasSize(2);
                });
    }

    /**
     * Mimics the servlet chain: Spring's observation filter around the request, then (as
     * RequestContextFilter does) the request bound to the thread while a nested observation, like
     * Spring Security's filter chain, runs.
     */
    private static void handle(AssertableApplicationContext context, String uri) throws Exception {
        ObservationRegistry registry = context.getBean(ObservationRegistry.class);
        MockHttpServletRequest request = new MockHttpServletRequest("GET", uri);
        new ServerHttpObservationFilter(registry)
                .doFilter(
                        request,
                        new MockHttpServletResponse(),
                        (req, res) -> {
                            RequestContextHolder.setRequestAttributes(
                                    new ServletRequestAttributes(request));
                            try {
                                Observation.createNotStarted(CHILD_OBSERVATION, registry)
                                        .observe(() -> {});
                            } finally {
                                RequestContextHolder.resetRequestAttributes();
                            }
                        });
    }

    private static List<SpanData> exportedSpans(AssertableApplicationContext context) {
        context.getBean(SdkTracerProvider.class).forceFlush().join(10, TimeUnit.SECONDS);
        return context.getBean(RecordingExporter.class).spans;
    }

    private static SpanData span(List<SpanData> spans, boolean root) {
        return spans.stream()
                .filter(s -> s.getParentSpanContext().isValid() != root)
                .findFirst()
                .orElseThrow();
    }

    private static long timerCount(AssertableApplicationContext context, String name) {
        return context.getBean(MeterRegistry.class).find(name).timers().stream()
                .mapToLong(Timer::count)
                .sum();
    }

    @Configuration(proxyBeanMethods = false)
    static class RecordingExporterConfig {

        @Bean
        RecordingExporter recordingExporter() {
            return new RecordingExporter();
        }
    }

    static class RecordingExporter implements SpanExporter {

        final List<SpanData> spans = new CopyOnWriteArrayList<>();

        @Override
        public CompletableResultCode export(Collection<SpanData> batch) {
            spans.addAll(batch);
            return CompletableResultCode.ofSuccess();
        }

        @Override
        public CompletableResultCode flush() {
            return CompletableResultCode.ofSuccess();
        }

        @Override
        public CompletableResultCode shutdown() {
            return CompletableResultCode.ofSuccess();
        }
    }
}
