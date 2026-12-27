# Option A joined rehearsal

This is a disabled, trial-only synthetic test. It has no path to a real sign-in, model call or shared memory. It never starts or replaces the enrolled workload. The signed-out fixture keeps its 90-second watchdog and six-second RPC timeout.

## What runs

The controller requires root on srv2065995, assertions enabled and explicit HEARTH_JOINED_MOCK=1. It uses the existing image, binary, config, bridge and synthetic record pins. Only the disposable proof label is eligible for removal. A private Unix socket serves the two read-only memory tools. The second socket goes through SignInRoute to an in-process mock with exactly three responses. No OpenAI transport is constructed.

The unprivileged container has no external network. Its temporary hosts entry maps the sign-in name to loopback. A fresh per-case CA signs a disposable leaf. The CA signing key is removed before container creation. Only the leaf, its key and the public CA are mounted individually, read-only. Only the login subprocess gets the CA variables. Nothing changes the host trust store.

The login and status processes share the same private tmpfs home. The client checks the directory and login file identities, the closed TLS port and the closed login socket before both status operations. Native status uses only initialization and account/read with refreshToken=false. A fake Business claim never proves a real seat.

## Limits and cleanup

The joined watchdog starts before container startup. Its 600 seconds cover the 30-second idle limit, 480-second device window, up to 60 seconds for the native session and 30 seconds of margin. The scripted login has a shorter 20-second bound because its local mock responds immediately. The joined RPC wait is 50 seconds because signed-in initialization took about 43 seconds offline. Nothing extends the outside deadline. The cutoff case uses six seconds to exercise actual removal and check the independent receipt. It does not measure a full ten-minute run.

Before arming for 6 or 600 seconds, the watchdog checks the exact staging container for both HEARTH_JOINED_MOCK=1 and the matching hearth.option-a.joined-seconds label. The ordinary 90-second path needs neither.

At cutoff the watchdog starts cleanup immediately. A separate 60-second monotonic budget covers retries with a one-second pause between rounds. Each round rechecks the staging label and exact ID before removal. Lookups allow up to eight seconds and forced removal up to three seconds, capped by the remaining budget. The cutoff harness allows five more seconds to observe exit and the receipt.

A lost removal reply still requires confirmation of exact ID absence. A changed owner stops retries. Unconfirmed cleanup records removed=false and leaves the memory socket alone. On failed arming the controller revokes access first and only stops the spawned watchdog after confirming container absence. If the child ignores termination for four seconds, the controller kills it and waits up to four more seconds to reap it.

The harness checks removal by label and exact container ID, grant closure, socket removal and watchdog exit. Cases cover the forced cutoff, failure after login, successful CLI-only cleanup and the separate native status check. If the controller dies, the watchdog can remove the owned container and memory socket. Inspect the private staging directory for residual fixture files after a crash. Never adopt a leftover container or start an uncertain attempt.

## Reproduction and result

Use a clean LF export of the review commit. Windows CRLF conversion changes the pinned bridge hash and must be refused. The offline unit tests use Python unittest discovery in test with the patterns test_option_a*.py, test_relay*.py and test_hearth2*broker*.py. Use the project environment in a network namespace with only loopback.

Only on the authorized trial host, use a root-private export directory with the pinned files already in place. From that directory run the following command.

    HEARTH_JOINED_MOCK=1 PYTHONPATH=ops/hearth2:mcp/memory:test:test/manual python3 -B test/manual/option_a_joined.py

The trial passed the search and exact read, denial of writes, unrelated reads and scope overrides, revoked reads, blocked model and fallback paths, fake device flow and same-home CLI status. The cutoff, injected failure and CLI-only cases cleaned up. Native status remains blocked. A redacted diagnostic of the pinned client returned RPC -32603, “failed to load workspace requirements”, on account/read after initialization. The normal harness reports account_status_unavailable, exits nonzero and cleans up. Do not promote CLI status to a native pass, fabricate workspace policy or reopen egress to make the check pass. An approved way to validate workspace requirements offline is still needed before supervised sign-in. No real workspace, seat, provider route or turn was verified.
