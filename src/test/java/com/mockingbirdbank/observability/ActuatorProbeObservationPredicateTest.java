package com.mockingbirdbank.observability;

import static org.assertj.core.api.Assertions.assertThat;

import io.micrometer.observation.Observation;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.server.observation.ServerRequestObservationContext;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

class ActuatorProbeObservationPredicateTest {

    private final ActuatorProbeObservationPredicate predicate =
            new ActuatorProbeObservationPredicate();

    @AfterEach
    void clearRequestContext() {
        RequestContextHolder.resetRequestAttributes();
    }

    @Test
    void skipsServerObservationsForHealthAndInfo() {
        assertThat(predicate.test("http.server.requests", serverContext("", "/actuator/health")))
                .isFalse();
        assertThat(
                        predicate.test(
                                "http.server.requests",
                                serverContext("", "/actuator/health/liveness")))
                .isFalse();
        assertThat(predicate.test("http.server.requests", serverContext("", "/actuator/info")))
                .isFalse();
    }

    @Test
    void keepsServerObservationsForEverythingElse() {
        assertThat(predicate.test("http.server.requests", serverContext("", "/"))).isTrue();
        assertThat(predicate.test("http.server.requests", serverContext("", "/accounts/1")))
                .isTrue();
        assertThat(
                        predicate.test(
                                "http.server.requests",
                                serverContext("", "/actuator/featureflags")))
                .isTrue();
        assertThat(predicate.test("http.server.requests", serverContext("", "/actuator/healthy")))
                .isTrue();
        assertThat(
                        predicate.test(
                                "http.server.requests", serverContext("", "/actuator/information")))
                .isTrue();
    }

    @Test
    void matchesPathsBelowTheServletContextPath() {
        assertThat(
                        predicate.test(
                                "http.server.requests",
                                serverContext("/bank", "/bank/actuator/info")))
                .isFalse();
        assertThat(predicate.test("http.server.requests", serverContext("/bank", "/bank/accounts")))
                .isTrue();
    }

    @Test
    void keepsRequestsWithoutAUri() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRequestURI(null);
        ServerRequestObservationContext context =
                new ServerRequestObservationContext(request, new MockHttpServletResponse());

        assertThat(predicate.test("http.server.requests", context)).isTrue();
    }

    @Test
    void skipsChildObservationsStartedWhileHandlingAProbe() {
        bindCurrentRequest("/actuator/health");

        assertThat(predicate.test("spring.security.filterchains", new Observation.Context()))
                .isFalse();
    }

    @Test
    void keepsChildObservationsStartedWhileHandlingOtherRequests() {
        bindCurrentRequest("/accounts/1");

        assertThat(predicate.test("spring.security.filterchains", new Observation.Context()))
                .isTrue();
    }

    @Test
    void keepsObservationsOutsideAnyRequest() {
        assertThat(predicate.test("some.background.task", new Observation.Context())).isTrue();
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
