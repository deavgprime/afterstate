# Safety and privacy

The default Docker runner creates its own labelled containers and volumes on an explicitly selected local Unix-socket engine. It does not operate on an arbitrary existing container. It uses private namespaces, resource limits, no host filesystem mounts, no host network, no published ports and no privileged flag. A Unix socket can be a proxy; socket locality is configuration evidence, not proof of physical host locality.

Guest commands require the controller-created ownership marker. Generated names and bounded payloads avoid scanning application data. Files are opened through anchored, symlink-resistant Linux operations. Helpers are signalled through verified pidfds. If ownership cannot be established, the tool refuses individual cleanup and relies on disposal of its enclosing owned environment. An adversarial same-UID process racing namespace bindings is outside this model.

POSIX queue observation consumes and restores one owned message with its priority. This requires a quiescent queue. It does not certify general queue ordering or notification behavior. SysV identifier errors can be ambiguous and remain inconclusive. Container replacement creates the destination while the source namespaces still exist, then stops the source, so namespace-identifier reuse cannot masquerade as a verified new namespace.

The CRIU fixture is separate. It adds checkpoint/ptrace/admin/network capabilities inside disposable containers, relaxes their syscall and AppArmor profiles, and uses no host mounts or production credentials. It does not modify host sysctls or clocks. Restoration uses CRIU's unprivileged mode, so the test is resident process-state restoration, not restoration of the host kernel or time state. Run it only on disposable local or ephemeral CI infrastructure.

Recovery journals contain private engine identifiers, handles and receipts. Keep their directory private and outside the repository. Creation intent is persisted before allocation; recovery reconciles exact ownership labels even when a response was lost. SIGKILL, power loss or an unavailable engine can delay cleanup. Retain the journal and run recovery after access returns.

Public reports are structurally separate from operational evidence. They contain fixed probe/source names, expectations, status/reason codes and counts. They exclude provider IDs, hostnames, process arguments, arbitrary labels, environment variables, raw stderr, payloads and snapshot images. There is no telemetry or automatic upload. Do not publish private work directories or raw checkpoint logs.

This threat model covers accidental contamination, malformed input and diagnostic robustness. It does not cover malicious adapters, malicious test code printing its own inputs, guest escapes, cryptographic certification or attestation.
