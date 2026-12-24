# INC-0871: Orders API errors after release 2.9.0

## Summary

orders-api returned HTTP 500 for 34 minutes. The database connection pool was exhausted, with `QueuePool limit` timeouts in the logs.

## Root cause

Release 2.9.0 added a code path that did not close its database session when an order was not found. Connections in use climbed for 20 minutes after the release until none were left. Traffic was normal the whole time and orders-db was healthy.

## Resolution

The first restart helped for six minutes, then errors returned. A rollback to 2.8.3 fixed it for good. The session handling was corrected in 2.9.1.

## Lessons

Roll back first when pool usage climbs after a release. An alert at 80 percent pool usage was added.
