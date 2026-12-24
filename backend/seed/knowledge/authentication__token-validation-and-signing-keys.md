# Token validation and signing keys

## How validation works

The identity provider signs access tokens with a private key and publishes the matching public keys as a JSON Web Key Set (JWKS). Every token names its key in the `kid` header. auth-service keeps a cached copy of the key set and looks up the `kid` there.

## Signing key not found in cached JWKS

`signing key '...' not found in cached JWKS` means that a token was signed with a key the service does not have yet. The usual reason is that the identity provider rotated its keys and the cached copy is older than the rotation. Valid users then receive 401 Unauthorized right after they sign in.

Check two things: the age of the cache in the log line, and the value of JWKS_CACHE_TTL_SECONDS. The recommended value is 300. With a much larger value the service can keep rejecting valid tokens for hours or days.

## Fix

Set JWKS_CACHE_TTL_SECONDS back to 300. auth-service restarts to load the setting and fetches the current keys as it starts. A restart alone also fetches the keys, but leaves the long cache time in place, so the next rotation causes the same outage.

## Expired tokens

`token expired` is a different fault. Compare clocks between the service and the provider, and check TOKEN_LEEWAY_SECONDS. A clock that is more than a minute off makes fresh tokens look expired.
