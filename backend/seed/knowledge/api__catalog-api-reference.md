# Catalog API reference

## GET /v1/products/search

Full-text product search with facets. Reads from search-index. The most expensive call of the service: one request uses about six milliseconds of CPU for each facet.

Returns 504 when a request takes longer than REQUEST_TIMEOUT_MS, 5000 by default.

## Capacity

One replica serves about 30 requests per second at 40 percent CPU. The service runs three replicas at normal load and can run at most twelve. With AUTOSCALING_ENABLED set to true, replicas are added when CPU stays above 40 percent.
