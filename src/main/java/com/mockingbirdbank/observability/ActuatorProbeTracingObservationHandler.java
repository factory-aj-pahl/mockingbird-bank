package com.mockingbirdbank.observability;

import io.micrometer.observation.Observation;
import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.handler.TracingObservationHandler;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.server.observation.ServerRequestObservationContext;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/**
 * Keeps the public {@code /actuator/health} and {@code /actuator/info} probes out of tracing while
 * leaving their metrics alone. Load balancers and Kubernetes poll them every few seconds, so traced
 * they would bury real user requests in a collector; their {@code http.server.requests} samples
 * (status counts, latency) are still worth keeping, for example when the database check fails.
 *
 * <p>Spring Boot registers every {@link TracingObservationHandler} bean in one first-match group,
 * in bean order, separately from the metrics handlers. This handler sorts first and claims probe
 * observations without creating a span, so the span-creating handlers never see them, while the
 * metrics handlers still record them. It claims both the HTTP server observation, which carries the
 * request, and every observation started while such a request is bound to the thread (for example
 * Spring Security's filter-chain observations); otherwise those would each start a trace of their
 * own once their parent has no span.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class ActuatorProbeTracingObservationHandler
        implements TracingObservationHandler<Observation.Context> {

    private static final List<String> EXCLUDED_PATHS =
            List.of("/actuator/health", "/actuator/info");

    private final Tracer tracer;

    public ActuatorProbeTracingObservationHandler(Tracer tracer) {
        this.tracer = tracer;
    }

    @Override
    public Tracer getTracer() {
        return tracer;
    }

    @Override
    public boolean supportsContext(Observation.Context context) {
        HttpServletRequest request = requestFor(context);
        return request != null && isProbe(request);
    }

    @Override
    public void onStart(Observation.Context context) {
        // Micrometer's tracing-aware metrics handler requires a TracingContext on every
        // observation; an empty one (no span) makes it record the metric without trace exemplars.
        getTracingContext(context);
    }

    @Override
    public void onScopeOpened(Observation.Context context) {
        // No span, so there is nothing to put in scope.
    }

    @Override
    public void onScopeClosed(Observation.Context context) {
        // No span, so there is nothing to put in scope.
    }

    @Override
    public void onScopeReset(Observation.Context context) {
        // No span, so there is nothing to put in scope.
    }

    @Override
    public void onEvent(Observation.Event event, Observation.Context context) {
        // No span to record the event on.
    }

    @Override
    public void onError(Observation.Context context) {
        // No span to record the error on.
    }

    @Override
    public void onStop(Observation.Context context) {
        // No span to end.
    }

    private static HttpServletRequest requestFor(Observation.Context context) {
        if (context instanceof ServerRequestObservationContext serverContext) {
            return serverContext.getCarrier();
        }
        RequestAttributes attributes = RequestContextHolder.getRequestAttributes();
        if (attributes instanceof ServletRequestAttributes servletAttributes) {
            return servletAttributes.getRequest();
        }
        return null;
    }

    private static boolean isProbe(HttpServletRequest request) {
        String uri = request.getRequestURI();
        if (uri == null) {
            return false;
        }
        String contextPath = request.getContextPath();
        String path =
                contextPath != null && uri.startsWith(contextPath)
                        ? uri.substring(contextPath.length())
                        : uri;
        for (String excluded : EXCLUDED_PATHS) {
            if (path.equals(excluded) || path.startsWith(excluded + "/")) {
                return true;
            }
        }
        return false;
    }
}
