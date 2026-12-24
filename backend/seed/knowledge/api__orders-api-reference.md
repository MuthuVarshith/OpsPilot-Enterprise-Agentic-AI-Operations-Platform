# Orders API reference

## POST /v1/orders

Creates an order. Needs an access token with the scope `orders:write` and an `Idempotency-Key` header. Returns 201 with the order, 400 for invalid lines, 401 without a valid token and 409 when the key was used with a different body.

A 500 response means that the order was not saved. Clients can repeat the request with the same idempotency key without creating a second order.

## GET /v1/orders/{id}

Returns one order. Reads go to the primary database. Each request uses one pooled database connection.

## Health endpoint

GET /healthz reports the connection pool and the state of orders-db and auth-service. It answers 503 when the pool is exhausted.

## Settings

DB_POOL_SIZE is the number of database connections for each replica, 30 by default. DB_POOL_TIMEOUT_SECONDS is how long a request waits for a free connection, 5 by default.
