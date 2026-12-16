package com.mockingbirdbank.observability;

import io.micrometer.observation.Observation;
import io.micrometer.observation.ObservationPredicate;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import org.springframework.http.server.observation.ServerRequestObservationContext;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/**
 * Keeps the public {@code /actuator/health} and {@code /actuator/info} probes out of tracing. Load
 * balancers and Kubernetes poll them every few seconds, so traced they would bury real user
 * requests in a collector (and, with no collector, still create spans for nothing).
 *
 * <p>Two kinds of observation are skipped: the HTTP server observation itself, which carries the
 * request, and every observation started while such a request is being handled (for example Spring
 * Security's filter-chain observations). The second check matters because once the parent server
 * observation is skipped, those child observations would otherwise each start a trace of their own.
 */
@Component
public class ActuatorProbeObservationPredicate implements ObservationPredicate {

    private static final List<String> EXCLUDED_PATHS =
            List.of("/actuator/health", "/actuator/info");

    @Override
    public boolean test(String name, Observation.Context context) {
        HttpServletRequest request = requestFor(context);
        return request == null || !isProbe(request);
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
