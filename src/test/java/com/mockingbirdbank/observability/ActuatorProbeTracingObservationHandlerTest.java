package com.mockingbirdbank.observability;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;

import io.micrometer.observation.Observation;
import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.handler.TracingObservationHandler;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.server.observation.ServerRequestObservationContext;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

class ActuatorProbeTracingObservationHandlerTest {

    private final ActuatorProbeTracingObservationHandler handler =
            new ActuatorProbeTracingObservationHandler(Tracer.NOOP);

    @AfterEach
    void clearRequestContext() {
        RequestContextHolder.resetRequestAttributes();
    }

    @Test
    void claimsServerObservationsForHealthAndInfo() {
        assertThat(handler.supportsContext(serverContext("", "/actuator/health"))).isTrue();
        assertThat(handler.supportsContext(serverContext("", "/actuator/health/liveness")))
                .isTrue();
        assertThat(handler.supportsContext(serverContext("", "/actuator/info"))).isTrue();
    }

    @Test
    void leavesServerObservationsForEverythingElse() {
        assertThat(handler.supportsContext(serverContext("", "/"))).isFalse();
        assertThat(handler.supportsContext(serverContext("", "/accounts/1"))).isFalse();
        assertThat(handler.supportsContext(serverContext("", "/actuator/featureflags"))).isFalse();
        assertThat(handler.supportsContext(serverContext("", "/actuator/healthy"))).isFalse();
        assertThat(handler.supportsContext(serverContext("", "/actuator/information"))).isFalse();
    }

    @Test
    void matchesPathsBelowTheServletContextPath() {
        assertThat(handler.supportsContext(serverContext("/bank", "/bank/actuator/info"))).isTrue();
        assertThat(handler.supportsContext(serverContext("/bank", "/bank/accounts"))).isFalse();
    }

    @Test
    void leavesRequestsWithoutAUri() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI(null);

        assertThat(
                        handler.supportsContext(
                                new ServerRequestObservationContext(
                                        request, new MockHttpServletResponse())))
                .isFalse();
    }

    @Test
    void claimsChildObservationsStartedWhileHandlingAProbe() {
        bindCurrentRequest("/actuator/health");

        assertThat(handler.supportsContext(new Observation.Context())).isTrue();
    }

    @Test
    void leavesChildObservationsStartedWhileHandlingOtherRequests() {
        bindCurrentRequest("/accounts/1");

        assertThat(handler.supportsContext(new Observation.Context())).isFalse();
    }

    @Test
    void leavesObservationsOutsideAnyRequest() {
        assertThat(handler.supportsContext(new Observation.Context())).isFalse();
    }

    @Test
    void startLeavesAnEmptyTracingContextAndNoOtherCallbackOpensASpan() {
        Observation.Context context = serverContext("", "/actuator/health");

        handler.onStart(context);

        TracingObservationHandler.TracingContext tracingContext =
                context.get(TracingObservationHandler.TracingContext.class);
        assertThat(tracingContext).isNotNull();
        assertThat(tracingContext.getSpan()).isNull();
        assertThatCode(
                        () -> {
                            handler.onScopeOpened(context);
                            handler.onEvent(Observation.Event.of("event"), context);
                            handler.onError(context);
                            handler.onScopeClosed(context);
                            handler.onScopeReset(context);
                            handler.onStop(context);
                        })
                .doesNotThrowAnyException();
        assertThat(tracingContext.getSpan()).isNull();
        assertThat(handler.getTracer()).isSameAs(Tracer.NOOP);
    }

    private static ServerRequestObservationContext serverContext(String contextPath, String uri) {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", uri);
        request.setContextPath(contextPath);
        return new ServerRequestObservationContext(request, new MockHttpServletResponse());
    }

    private static void bindCurrentRequest(String uri) {
        RequestContextHolder.setRequestAttributes(
                new ServletRequestAttributes(new MockHttpServletRequest("GET", uri)));
    }
}
