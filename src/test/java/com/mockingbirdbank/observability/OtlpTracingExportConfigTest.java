package com.mockingbirdbank.observability;

import static org.assertj.core.api.Assertions.assertThat;

import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.io.IOException;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.boot.micrometer.tracing.opentelemetry.autoconfigure.otlp.OtlpTracingAutoConfiguration;
import org.springframework.boot.micrometer.tracing.opentelemetry.autoconfigure.otlp.OtlpTracingConnectionDetails;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.MutablePropertySources;
import org.springframework.core.env.PropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.io.ClassPathResource;

/**
 * OTLP span export is opt-in: with this app's own application.yml and no endpoint set, Spring Boot
 * must not create a span exporter (one pointed at a missing collector logs "Failed to export spans"
 * on every batch). Setting the endpoint must still turn export on.
 */
class OtlpTracingExportConfigTest {

    private static final String ENDPOINT_PROPERTY =
            "management.opentelemetry.tracing.export.otlp.endpoint";

    private final ApplicationContextRunner runner =
            new ApplicationContextRunner()
                    .withConfiguration(AutoConfigurations.of(OtlpTracingAutoConfiguration.class))
                    .withInitializer(
                            context -> {
                                MutablePropertySources sources =
                                        context.getEnvironment().getPropertySources();
                                // A developer or CI shell may export the endpoint variable that
                                // turns export on; only application.yml and the values a test
                                // sets explicitly should decide here.
                                sources.remove(
                                        StandardEnvironment
                                                .SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
                                sources.remove(
                                        StandardEnvironment.SYSTEM_PROPERTIES_PROPERTY_SOURCE_NAME);
                                sources.addLast(applicationYaml());
                            });

    @Test
    void applicationYamlDoesNotSetAnEndpoint() {
        assertThat(applicationYaml().containsProperty(ENDPOINT_PROPERTY)).isFalse();
    }

    @Test
    void noSpanExporterWithoutAnEndpoint() {
        runner.run(
                context ->
                        assertThat(context)
                                .hasNotFailed()
                                .doesNotHaveBean(OtlpTracingConnectionDetails.class)
                                .doesNotHaveBean(SpanExporter.class));
    }

    @Test
    void spanExporterOnceAnEndpointIsSet() {
        runner.withPropertyValues(ENDPOINT_PROPERTY + "=http://localhost:4318/v1/traces")
                .run(
                        context -> {
                            assertThat(context)
                                    .hasNotFailed()
                                    .hasSingleBean(OtlpTracingConnectionDetails.class)
                                    .hasSingleBean(SpanExporter.class);
                            // The exporter class is a runtime-only dependency, so check it by name.
                            assertThat(context.getBean(SpanExporter.class).getClass().getName())
                                    .isEqualTo(
                                            "io.opentelemetry.exporter.otlp.http.trace.OtlpHttpSpanExporter");
                        });
    }

    private static PropertySource<?> applicationYaml() {
        try {
            return new YamlPropertySourceLoader()
                    .load("application.yml", new ClassPathResource("application.yml"))
                    .get(0);
        } catch (IOException e) {
            throw new IllegalStateException("Could not read application.yml", e);
        }
    }
}
