# High CPU and slow responses

## Separate load from cost

High CPU has two basic explanations: the service does more work, or each piece of work costs more.

Compare requests per second with CPU over the same period. If both rise together, the service needs more capacity. If traffic is flat and CPU rises, something became more expensive. Look at the last deployment first.

## Worker queue saturated

`Worker queue saturated` with `RequestTimeout` errors means that requests arrive faster than the replicas can answer. Latency then grows much faster than traffic, because requests wait in the queue. A restart does not help. It empties the queue for a moment and then the same load returns.

## Add capacity

Scale out until CPU per replica is below 60 percent. As a first estimate, multiply the current replicas by current CPU demand and divide by 60. When CPU is pinned at 100 percent the real demand is higher than it looks, so use the growth in traffic instead: three times the traffic needs about three times the replicas.

Check AUTOSCALING_ENABLED as well. If autoscaling was turned off, the number of replicas stays fixed whatever the load is.
