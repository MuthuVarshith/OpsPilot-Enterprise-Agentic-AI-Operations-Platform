# INC-0934: Slow catalogue during a sale

## Summary

Catalogue pages took four to six seconds during a campaign. Traffic was 2.6 times the usual level and CPU of all catalog-api replicas was at 100 percent.

## Root cause

The replica count was capped at three for a cost review and had not been raised before the campaign. Requests queued and timed out.

## Resolution

Scaling catalog-api from three to nine replicas brought latency back to normal within two minutes. The campaign checklist now includes a capacity check.
