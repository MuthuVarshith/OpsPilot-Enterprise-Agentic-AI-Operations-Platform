# INC-0902: Sign-in failures after a clock problem

## Summary

About 15 percent of users received 401 Unauthorized after signing in. The logs of auth-service showed `token expired` for tokens that were seconds old.

## Root cause

Time synchronisation had stopped on one host. Its clock was four minutes ahead, so the replica on that host treated fresh tokens as expired. Signing keys were not involved.

## Resolution

Time synchronisation was restarted and the replica was replaced. Monitoring of clock offset was added for all hosts.
