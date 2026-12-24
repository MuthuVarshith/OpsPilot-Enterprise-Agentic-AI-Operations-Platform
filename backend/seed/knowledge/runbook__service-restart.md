# Runbook: restart a service

## When to restart

Restart a service when its in-memory state is broken: a stuck worker, a full connection pool, a stale cache. A restart is quick and has little risk, but it does not remove a cause that is in the code or the configuration.

## Before you restart

Save the evidence first, because a restart clears it. Note the error messages, the metrics and the time of the first failure. Check that at least two replicas are running, so that the rolling restart keeps the service available.

## After the restart

Watch health and error rate for at least ten minutes. If the same symptom comes back, stop restarting and look for the cause.
