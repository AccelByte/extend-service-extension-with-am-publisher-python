# Observability in this Extend app

This app is instrumented for distributed tracing and structured logging with
[OpenTelemetry](https://opentelemetry.io/), and exports traces over OTLP. This document explains
what the app produces, how to configure it, what changed from earlier versions of this template,
and the conventions to follow as you add your own endpoints and logic.

The conventions are part of AccelByte Extend's observability guidelines, which apply to every
Extend app type (service extension, function override, event handler) and every language the
templates are offered in. Following them means your app's telemetry lines up with the rest of the
platform, and with the Go, Java and C# versions of this template.

## What you get

- **One trace per request, across every hop.** A REST call enters through the grpc-gateway (a Go
  process in the same container), crosses into the Python gRPC server, and fans out to the async
  messaging publisher service and to AccelByte Gaming Services (AGS) through the SDK. Each of those
  hops is instrumented and carries the trace context forward, so the whole request appears as a
  single trace:

  ```
  extend-gateway                         SERVER    inbound REST request (gateway)
  └── service.Service/Join               CLIENT    gateway → gRPC server
      └── /service.Service/Join          SERVER    Python gRPC server
          └── /…/PublishMessage          CLIENT    gRPC call to the publisher service
  ```

  `Check` has the same shape, with the AGS SDK's HTTP call (httpx, CLIENT) in place of the
  publish call.

- **The trace follows the message.** `Join` puts the request's trace context in the published
  message's `metadata` (a W3C `traceparent`, plus baggage and B3 headers), next to `PlayerId`, so
  a consumer can start its own span and *link* it back to this request. Only identifiers and trace
  context go in the metadata; the message body is never logged or recorded.

- **Logs that join to their trace.** Logs from both processes are JSON on stdout. Every line logged
  while a span is active carries `trace_id` and `span_id`, so you can jump from a log line to its
  trace and back:

  ```json
  {"timestamp": "2026-11-02T08:15:30.123456+00:00", "level": "error", "message": "failed to publish message", "logger": "app", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "span_id": "00f067aa0ba902b7", "messaging.destination.name": "PlayerJoined", "error": "..."}
  ```

- **Interoperable context propagation.** The app reads and writes W3C Trace Context, W3C Baggage
  and B3 (multi-header) headers, so traces stay connected whether the caller or callee is another
  Extend app, an AGS service, or your own system.

- **Consistent identity and attributes.** Every span carries the same `service.name` the platform
  uses for your app, plus a fixed, documented set of attribute keys that dashboards can filter on.

## Configuration

Tracing stays **disabled until an OTLP endpoint is configured**, so the app always boots normally.
Observability never blocks startup. The gRPC server and the gateway read the same variables.

| Variable | Default | Purpose |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | *(unset: tracing off)* | OTLP collector endpoint, e.g. `http://localhost:4317`. Setting it turns tracing on. `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` also works if you want a traces-only endpoint. |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `grpc` | `grpc` (port 4317) or `http/protobuf` (port 4318). Any other value turns tracing off and logs a warning. |
| `OTEL_SERVICE_NAME` | `extend-app-service-extension` | Reported as `service.name`, exactly as given, by both the gRPC server and the gateway. The Extend platform sets it to your app's name; set it yourself when running locally. |
| `DEPLOYMENT_ENVIRONMENT` | *(unset)* | Reported as `deployment.environment.name`, e.g. `local`, `dev`. Optional. |
| `APP_VERSION` | `dev` | Reported as `service.version`. A Docker build argument, baked into the image: `docker compose build` passes it from `.env`, or pass `--build-arg APP_VERSION=$(git describe)`. |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warn` or `error`. Applies to the app's own logs; a few third-party loggers stay at a fixed level whatever it is set to (see [A few choices explained](#a-few-choices-explained)). |
| `LOG_FORMAT` | `json` | `json`, or `text` for easier reading during local development. Use `json` anywhere the logs are collected. |

The exporters also honour the other standard `OTEL_EXPORTER_OTLP_*` variables (headers, TLS,
timeouts), as described in the
[OpenTelemetry exporter configuration](https://opentelemetry.io/docs/specs/otel/protocol/exporter/).

Propagators are set in code, in `src/observability/tracing.py` and
`gateway/pkg/observability/tracing.go`. This app ignores `OTEL_PROPAGATORS`, so any value set for
it, including the one the Extend platform provides, has no effect here.

> **Deployed apps:** support for OTLP trace export on the Extend platform is still being rolled
> out. Until it reaches your environment, tracing stays disabled in deployed apps built from this
> version of the template. The app runs normally, and logs still carry `trace_id` and `span_id`
> for requests that arrive with trace context.

To view traces while developing locally, see
[Test Observability](../README.md#test-observability) in the README.

## What changed from earlier versions of this template

Earlier versions of this template exported traces in Zipkin format, from an `AppOptionZipkin`
option in the gRPC server and from `gateway/pkg/common/tracerProvider.go` in the gateway. This
version adopts the Extend observability guidelines. If you built your app from an earlier version,
these are the differences:

| Area | Before | Now |
|---|---|---|
| Trace export | Zipkin, to `OTEL_EXPORTER_ZIPKIN_ENDPOINT`, switched by `ENABLE_ZIPKIN` | OTLP, to `OTEL_EXPORTER_OTLP_ENDPOINT` (gRPC by default). `OTEL_EXPORTER_ZIPKIN_ENDPOINT` and `ENABLE_ZIPKIN` are no longer read. |
| Tracing when no endpoint is set | Tried to export to `http://localhost:9411` by default | Disabled cleanly; propagators are still installed so incoming trace IDs still reach the logs |
| `service.name` | gRPC server: `extend-app-se-` plus the lowercased `OTEL_SERVICE_NAME`. Gateway: `OTEL_SERVICE_NAME`, defaulting to `ExtendCustomServiceGrpcGateway` | `OTEL_SERVICE_NAME` exactly as given, in both processes, which on the Extend platform is the app name with no prefix. The same in every language. The metrics resource uses the same name. |
| Resource attributes | `service.name` only | Also `service.version`, `extend.app.type`, the OpenTelemetry SDK defaults, and optionally `deployment.environment.name`. `ags.namespace` is the request's namespace, so it goes on the gRPC SERVER span of each call, not on the resource |
| Propagators | gRPC server: OpenTelemetry defaults (W3C). Gateway: B3 single-header, then W3C | W3C Trace Context, W3C Baggage, then B3 **multi-header**, in both processes |
| REST gateway | Not instrumented: the REST leg had no span, and the caller's trace context was dropped before it reached the gRPC server | Instrumented on both sides of the gateway → gRPC hop, so a REST call and its caller share one trace |
| Health checks and reflection | Traced | Not traced; they are called constantly and say nothing about app traffic |
| URLs in spans | Recorded as-is, query string included | Every query-parameter value and any user info redacted on export, whichever instrumentation recorded the URL |
| Log output | Plain-text lines on stderr from the `app` logger only; logrus text in the gateway | JSON on stdout from every logger in both processes: `timestamp` (UTC), `level` (`debug`/`info`/`warn`/`error`), `message`, plus `trace_id` and `span_id` while a span is active |
| Log level | `SERVICE_LOG_LEVEL`, defaulting to `DEBUG`, on the app logger only | `LOG_LEVEL`, defaulting to `info`, for the whole process, except a few third-party loggers held at a fixed level. `SERVICE_LOG_LEVEL` still overrides the app logger if set |
| Error reporting | A publish failure was returned to the caller with the error text in the abort detail | `record_error`, once, in `Join`, then `context.abort()` with a constant detail |
| Message publishing | The message was logged in full when publishing was disabled; the trace context was not passed on | The publisher channel is instrumented, the message metadata carries the trace context, and only the topic and player are logged |
| Code location | `src/accelbyte_grpc_plugin/options/zipkin.py`, `gateway/pkg/common/tracerProvider.go` | `src/observability`, `gateway/pkg/observability` |

### Upgrading an app built from an earlier version

1. Copy the [`src/observability`](../src/observability) package into your app, and add the OTLP
   exporters to `requirements.txt` in place of `opentelemetry-exporter-zipkin-json` (see this
   template's [`requirements.txt`](../requirements.txt)). Take `APP_VERSION` as a Docker build
   argument, as in this template's [`Dockerfile`](../Dockerfile).
2. Delete `src/accelbyte_grpc_plugin/options/zipkin.py` and the `ENABLE_ZIPKIN` block in
   `src/app/__main__.py`. Call `init_logging` and `init_tracing` at the start of `main()`, as in
   this template's [`__main__.py`](../src/app/__main__.py).
3. In `src/accelbyte_grpc_plugin/app.py`, remove the `TracerProvider` creation and use
   `grpc_server_interceptor()` instead of `aio_server_interceptor()`. OpenTelemetry allows the
   global tracer provider to be set only once, and `init_tracing` now sets it.
4. In the gateway, copy [`gateway/pkg/observability`](../gateway/pkg/observability), delete
   `gateway/pkg/common/tracerProvider.go`, and follow this template's
   [`gateway/main.go`](../gateway/main.go) and
   [`gateway/pkg/common/gateway.go`](../gateway/pkg/common/gateway.go).
5. Replace `OTEL_EXPORTER_ZIPKIN_ENDPOINT` with `OTEL_EXPORTER_OTLP_ENDPOINT` in your local `.env`
   and `docker-compose.yaml`.
6. If you have dashboards, alerts or saved queries that filter on `service_name="extend-app-se-…"`,
   update them to the bare app name. Traces and metrics recorded before and after the upgrade carry
   different service names.
7. If you parse your app's logs, they are now JSON on stdout rather than text on stderr.
8. Move your own spans and log calls onto the conventions below.

## Where the code lives

| File | What it holds |
|---|---|
| [`src/app/__main__.py`](../src/app/__main__.py) | Logging and tracing setup at startup |
| [`src/observability/tracing.py`](../src/observability/tracing.py) | Exporter, resource, propagators, `start_span`, `detached_context`, `inject_carrier` / `link_from_carrier`, the gRPC server interceptor |
| [`src/observability/export.py`](../src/observability/export.py) | The exporter wrapper that redacts URLs and exception text, and drops the exception events the gRPC instrumentation records for `context.abort()` |
| [`src/observability/redact.py`](../src/observability/redact.py) | `redact_url`, `redact_text` |
| [`src/observability/errors.py`](../src/observability/errors.py) | `record_error`, `record_client_error` |
| [`src/observability/logging.py`](../src/observability/logging.py) | `init_logging`, `JsonFormatter`, `bind`, and the fixed levels for third-party loggers |
| [`src/observability/attributes.py`](../src/observability/attributes.py) | The attribute key registry and the platform's reserved labels (checked by [`test_attributes.py`](../src/observability/test_attributes.py)) |
| [`src/app/services/my_service.py`](../src/app/services/my_service.py) | The example gRPC handlers, including the traced publish |
| [`gateway/main.go`](../gateway/main.go) | The gateway's logging and tracing setup and its traced HTTP handler |
| [`gateway/pkg/common/gateway.go`](../gateway/pkg/common/gateway.go) | The gateway's instrumented dial to the gRPC server |
| [`gateway/pkg/observability`](../gateway/pkg/observability) | The gateway's tracing and logging helpers, shared with the Go version of this template |

## Conventions at a glance

| # | What it requires | Where it's applied here |
|---|---|---|
| 0 — span budget | Sample everything in the app; spend span detail on errors, not happy-path noise | `tracing.py`: `sampler=ALWAYS_ON`. The platform applies its own sampling downstream, so the app itself keeps every span |
| 1 — service identity | `service.name` from `OTEL_SERVICE_NAME`, as-is; `deployment.environment.name` (not a bare `environment` key); never set the platform's reserved labels | `tracing.py: init_tracing` sets `service.name`, `service.version` (from `APP_VERSION`, which the Dockerfile takes as a build argument), `extend.app.type` and, if configured, `deployment.environment.name`. It sets no reserved labels (`environment_name`, `product`, `scenario`, `union_namespace`, `game_namespace`, `app_name`, `job`, `instance`): the platform sets those itself and overwrites anything the app sends |
| 2 — exporter & propagation | OTLP exporter; propagators `tracecontext, baggage, b3multi`; startup never blocks on tracing | `tracing.py: init_tracing` disables tracing cleanly when no OTLP endpoint is configured or the exporter cannot be created, and installs propagators either way |
| 3 — instrumentation scope | One tracer per app, not one per module or class | `tracing.py: tracer()`: a single scope for the app's own spans, named for the app by `init_tracing`. Spans from the gRPC and httpx instrumentations report those libraries' own scopes |
| 4 — span naming | `[package.]Type.Method`, using the proto method name, low-cardinality, never an interpolated ID | This app creates no manual spans: the SERVER and CLIENT spans come from the gRPC and httpx instrumentations and are not renamed. Name your own `Type.Method`, in PascalCase even in Python, so the names match every language version of this app |
| 5 — attributes | One registry, named constants only, no secrets or PII | `attributes.py` is the single definition site; `test_attributes.py` enforces key syntax, uniqueness, registration, and no collision with the reserved labels. `export.py` redacts every query-parameter *value* and any user info in `url.full` / `http.url`, and URLs quoted in exception text, on every exported span |
| 6 — events vs. attributes vs. spans | An attribute for a fact, an event for a timestamped moment, a child span for work that can fail on its own | The publish call and the AGS call are CLIENT spans from the instrumentations. The request's identity goes on the SERVER span as attributes (`ags.namespace`, `ags.user.id`). No ad-hoc events yet |
| 7 — errors & status | Exactly one error record per fault; the layer that *handles* the error records it, wrapping layers do not; expected client errors leave span status `UNSET` | `my_service.py: Join` calls `record_error` ("failed to publish message", with `messaging.destination.name`) where the publish failure is handled, then aborts `INTERNAL` with a constant detail |
| 8 — context propagation | Inbound via instrumentation; outbound clients instrumented; the grpc-gateway HTTP hop instrumented; background work uses `detached_context` | `gateway/main.go`: `otelhttp.NewHandler` wraps the gateway mux. `gateway/pkg/common/gateway.go`: an `otelgrpc` client handler on the dial to the gRPC server. `app.py`: the gRPC SERVER interceptor runs first. `__main__.py`: the publisher channel is created with the instrumentation's client interceptors, and `Join` writes `inject_carrier()` into the message metadata. `accelbyte_grpc_plugin/utils.py: instrument_sdk_http_client` instruments the AGS SDK's httpx (or requests) client, which injects trace headers on every outbound call |
| 9 — structured logging | JSON to stdout; `trace_id`/`span_id` in snake_case, omitted when no span is active | `logging.py: init_logging` installs `JsonFormatter` on the root logger, so every logger in the process, third-party ones included, writes the same shape. The formatter reads the active span itself, so any `logging` call inside a request is correlated. `LOG_LEVEL` never opens up the third-party loggers that would log secrets or duplicate errors (see [A few choices explained](#a-few-choices-explained)) |

## Logging

Get a logger with `obs.get_logger(__name__)` (or `logging.getLogger`) and log as usual: the
formatter adds `trace_id` and `span_id` from the active span. Put variable detail in `extra=`,
keyed by the attribute constants, so log fields and span attributes line up:

```python
import observability as obs
from observability import attributes as attr

log = obs.get_logger(__name__)

log.info("player joined", extra={attr.AGS_USER_ID: player_id})
```

To add a field to every line for the rest of a request, use `obs.bind(...)`. It is held in a
context variable, so it follows the request across `await` and into `asyncio.create_task`:

```python
with obs.bind(**{attr.AGS_USER_ID: user_id}):
    ...
```

Do not attach `logging.StreamHandler`s to individual loggers: records already reach the root
logger's handler, and an extra handler prints each line twice, in a different format.

## Logging a failure exactly once

Each fault is recorded one time, by the layer that handles it. A layer that only wraps an error
and returns it must **not** record it again; otherwise one failure becomes several ERROR log lines
and several recorded exceptions.

In this app, `Join` records a publish failure where it is handled, then aborts the call with
`INTERNAL` and the constant detail `failed to publish message`. The error text is on the span and
the log line; keeping it out of the abort detail keeps the SERVER span's status description low
cardinality.

`start_span` deliberately does not record exceptions raised inside it. `context.abort()` works by
raising, so recording there would mark every aborted call as a fault, expected client errors
included, and record real faults twice. An exception nothing handles is still recorded, on the
gRPC SERVER span, by the gRPC instrumentation.

The gRPC instrumentation also records every `context.abort()` as an exception on the SERVER span,
twice, client errors included. It means to skip aborts, but recognises one only as a bare
`Exception`, which is what the synchronous server's abort raises; the asynchronous server raises
`grpc.aio.AbortError`, so the abort is recorded by the instrumentation and again by the SDK as it
leaves the span. `export.py` drops those `AbortError` events from the gRPC SERVER span before
export. An abort is the handler's chosen response, not a fault: the span's status and
`rpc.grpc.status_code` already reflect it, and any fault behind it was recorded once by
`record_error`. Every other exception event, on every span, is kept, so a failure shows exactly
one `exception` event, on the span where it was handled. If a later version of the
instrumentation stops recording aborts, the filter finds nothing to drop.

Error status can still appear on several spans, and that is expected. `record_error` is called
once, but the instrumentation sets status on its own spans from the result: for a gRPC `INTERNAL`,
the gRPC SERVER and CLIENT spans are marked, and `extend-gateway` is marked because the gateway
returns a 500.

## A few choices explained

1. **Two processes, one service.** The gRPC server is Python, but the REST gateway in front of it
   is a small Go program in the same container. Both report the same `service.name`, so Tempo shows
   one service, and the gateway uses the same tracing and logging helpers as the Go version of this
   template. The gateway's `otelgrpc` client handler is what carries the trace across the hop
   between them; without it a single REST request shows up as two disconnected traces.

2. **Cleanup at export time.** URLs are redacted by a wrapper around the exporter
   (`export.py`), not where each span is created, so it covers every instrumentation, including the
   AGS SDK's HTTP client spans, which record the full URL. The same wrapper drops the gRPC
   instrumentation's `AbortError` exception events (see
   [Logging a failure exactly once](#logging-a-failure-exactly-once)), because those are recorded
   inside a library the app cannot change.

3. **Client errors stay off the error dashboards.** The gRPC instrumentation marks the SERVER span
   as an error only for server-fault codes (`UNKNOWN`, `DEADLINE_EXCEEDED`, `UNIMPLEMENTED`,
   `INTERNAL`, `UNAVAILABLE`, `DATA_LOSS`). Client-fault codes such as `INVALID_ARGUMENT` and
   `NOT_FOUND` leave it `UNSET`, and `record_client_error` does the same for the app's own span.
   The status description the instrumentation records includes the abort message, which is why
   `Join` aborts with a constant message.

4. **`LOG_LEVEL` does not reach every library.** `LOG_LEVEL` sets Python's root logger, which
   every library's logger inherits from, so on its own `LOG_LEVEL=debug` would turn on every
   library's debug output too. `init_logging` holds these loggers at a fixed level instead
   (`_LIBRARY_LOG_FLOORS` in `logging.py`):

   | Logger | Held at | Why |
   |---|---|---|
   | `accelbyte_py_sdk.http` | `CRITICAL` | At `DEBUG` the AGS SDK logs every request with its headers, `Authorization: Bearer …` included. It also logs every non-2xx response at `ERROR`, which would be a second ERROR line for a failure `record_error` already logged |
   | `httpx` | `WARNING` | At `INFO` it logs every request's full URL, query string included, unredacted |
   | `httpcore`, `hpack`, `h2` | `WARNING` | HTTP/2 internals; at `DEBUG` they dump header tables and encoded header blocks |

   Nothing is lost: every outbound call is still recorded as a CLIENT span, with its URL redacted,
   and every failure as one `record_error` line. This matches the Go version, where `LOG_LEVEL`
   sets only the app's own logger and the AGS SDK logs separately. If you add a library that logs
   secrets or request bodies, add it to `_LIBRARY_LOG_FLOORS`.

## Patterns not used yet, and when to add them

This app is small, so a few parts of the toolkit aren't exercised yet. Reach for them when your
code grows into them:

- **Span events** (convention 6): add one the first time a handler has a moment worth timestamping
  but not worth a span of its own, such as a cache miss or a retry.
- **`detached_context`** (convention 8): use it for fire-and-forget or background work (for
  example, publishing an event after the response is already sent) so the work stays attached to
  the trace without holding on to a span that has already ended.
- **`record_client_error`** (convention 7): `Check` treats any CloudSave error as "data not found"
  and returns normally. If you start returning client-fault codes, record them with
  `record_client_error` so the span stays `UNSET`.
- **`link_from_carrier`** (convention 8): a consumer of the published messages should start a new
  root span and attach `link_from_carrier(message.metadata)` as a link, not a parent.
