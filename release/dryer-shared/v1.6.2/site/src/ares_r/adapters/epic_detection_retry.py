"""Bounded fresh-camera retries. This module has no robot command API."""
import time


def retryable_result(result):
    # A new capture can resolve acquisition failure / no match. Malformed data,
    # wrong profile, calibration, controller or motion errors are not retried.
    return not result.success and str(result.raw_response).strip() in ("000,3015", "000,3020")


def detect_with_retry(attempt, *, maximum=3, guard=lambda: None,
                      audit=lambda record: None, sleep=time.sleep, clock=time.monotonic):
    if type(maximum) is not int or not 1 <= maximum <= 3:
        raise ValueError("detection attempts must be between 1 and 3")
    history = []
    for index in range(1, maximum + 1):
        guard()
        started = clock()
        result = attempt()
        guard()
        retryable = retryable_result(result)
        record = dict(attempt=index, maximum=maximum, request_id=result.request_id,
                      timestamp=result.timestamp, success=bool(result.success),
                      raw_response=result.raw_response, error=result.error,
                      retryable=retryable, duration_s=clock()-started)
        history.append(record)
        audit(record)
        result.meta = dict(result.meta or {}, detection_attempts=list(history),
                           detection_attempt_count=index, detection_max_attempts=maximum,
                           detection_attempts_exhausted=not result.success and index == maximum)
        if result.success or not retryable or index == maximum:
            return result
        # Half a second between captures; cancellation remains responsive.
        for _ in range(5):
            guard()
            sleep(.1)

