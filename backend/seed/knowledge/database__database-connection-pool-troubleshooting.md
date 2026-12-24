# Database connection pool troubleshooting

## Symptoms

An API returns HTTP 500 and its logs contain `QueuePool limit of size N overflow M reached, connection timed out`. The database itself looks healthy: low CPU, few active queries. Response times jump to the pool timeout, usually about five seconds, because each request waits for a free connection and then gives up.

## Find out why the pool is empty

There are three common reasons. Tell them apart before you act.

A connection leak: connections in use climb steadily and never go down, also when traffic is flat. It normally starts right after a release. Look for code that opens a session without closing it when an exception is raised.

A pool that is too small: connections in use follow traffic up and down and only reach the limit at peak times.

A slow database: queries hold connections for longer. Database latency rises first, the pool fills afterwards.

## Fix a connection leak

Roll back the release that introduced the leak. A restart returns all connections at once and brings the service back, but the pool fills up again at the same rate. Use a restart only to win time when a rollback is not possible.

Do not raise DB_POOL_SIZE to hide a leak. It only delays the failure and uses up connections on the database server, which all services share.

## Fix a pool that is too small

Raise DB_POOL_SIZE in small steps. The sum over all replicas must stay below MAX_CONNECTIONS of the database, with 20 percent left free for maintenance.
