# Security model

**This is the threat *model*: what an attacker gets by compromising MESH_SILOS,
and the design decisions behind identity and database egress.** The security
*policy* — what the product enforces, which gates check it, and how to report a
vulnerability — is [`SECURITY.md`](../SECURITY.md) at the repository root. Two
documents with two jobs. Where they overlap (the air-gap vectors, the escape
hatch) they must agree, and a control's numbers live in the policy, not here.

What an attacker gets by compromising MESH_SILOS, what the program refuses to
do on its own, and which of those refusals are enforced rather than merely
declared. Written for the appliance deployment: one binary, local UI, access to
the company's internal databases, and an air-gap between the Internet and the
program.

For the evidence behind these claims see `docs/APPLIANCE_AUDIT.md`; for the
mesh and identity findings that motivate them, the same document.

---

## 1. The threat model

MESH_SILOS can read the databases it is pointed at. An agent that compromises
the program inherits that reach, so the program's own capability is the blast
radius. Three consequences follow, and they are not symmetric:

1. **Reaching a database you did not declare is the serious failure.** Reading
   one silo more than you meant to is still a disclosure of company data.
2. **Reaching the Internet is the worse one.** A program that can phone home can
   be given instructions by someone who never touched the machine.
3. **Losing the audit trail is the quiet one.** Every decision MESH_SILOS makes
   about company data should leave a signed record of who caused it.

## 2. Identity — and what giving it up costs

**There is no login in the default flow.** The program is used by opening it.
The identity written into the audit chain is the **operating system's** —
user and host, read locally, with no network call and no password.

This is deliberate and it is right for the intended deployment: a managed
workstation is already authenticated by the machine it runs on, and a login
screen with an undiscoverable bootstrap credential makes the product unusable.

**It has a cost, and the cost is not optional to state.** The audit chain goes
from *"which employee of the company decided this"* to *"on which machine was
this decided"*. On a personal workstation that is enough. **On a shared machine
it is not**, because every action attributes to the same OS account.

That is why local authentication (Argon2, `bootstrap_admin`) is **kept** as an
opt-in hardening for shared machines, default off. It is not removed.

### Why there is no Entra ID / OIDC

Validating an Entra token means reaching the identity provider, which may live
on the Internet. Adopting it would reopen exactly the hole this document exists
to close. The supported pattern for corporate SSO is a **reverse proxy** or an
OS integration that injects an identity header — a separate project, out of
scope here, and **not implemented**.

## 3. The air-gap

`mesh_silos/security/air_gap.py` patches **six** egress entry points and leaves
**four** legacy resolvers unpatched on purpose. Both numbers are measured, not
recalled:

```
python tools/_audit_air_gap_probe.py
  patched: ['connect', 'connect_ex', 'create_connection', 'getaddrinfo', 'sendmsg', 'sendto']
  declared unguarded: ['socket.gethostbyname', 'socket.gethostbyname_ex',
                       'socket.gethostbyaddr', 'socket.getnameinfo']
```

| Vector | Effect |
| --- | --- |
| `socket.create_connection` | always refused |
| `socket.socket.connect` / `.connect_ex` | refused for any non-loopback destination |
| `socket.getaddrinfo` | refused unless loopback or the name is allowlisted |
| `socket.socket.sendto` / `.sendmsg` | refused (UDP) |

**And the four it does not patch**, which are the half a security document is
tempted to leave out: `socket.gethostbyname`, `gethostbyname_ex`,
`gethostbyaddr` and `getnameinfo`. They appear in
`mesh_silos.security.air_gap.UNGUARDED_ENTRY_POINTS`, and the probe prints them
as `[LEAK]` — a name is data, so a lookup is a leak. `probe()` and `status()`
report them so the gap is visible rather than implied away.

**This section said "four CPython callables" and listed only the patched ones.**
That was true when the software patched four entry points; it stopped being true
when `connect_ex` and `sendmsg` were added, and the omission was the worse half:
a table of what is guarded, with no row for what is not. Corrected here, and the
policy at the root carries the same two numbers so the pair cannot drift.

`MESH_ALLOW_DNS_NAMES` permits **resolving** a corporate name. It does not
permit connecting to it. This asymmetry is deliberate in the design of the two
lists, and it is easy to misread: an allowlisted DNS name is a *resolution*
convenience, never reachability.

`air_gap_enforced()` answers whether the guard is installed and the hatch is
closed. It is a structural check, not a behavioural one: it tells you what the
process is, not what a given destination will do.

### `MESH_ALLOW_NETWORK=1` is a development hatch

Setting it **does not install the guard at all** — installation returns before
any patching happens. It is not "enforcement weakened"; it is "no enforcement
present". It is reported by `GET /air-gap` as `escape_hatch: "MESH_ALLOW_NETWORK=1"`
with the note *"Escape hatch open: this process is NOT air-gapped."*

**It is never the answer to reaching internal databases.** If that is how the
programme is being pointed at production, the deployment is wrong and the
configuration is hiding it.

---

## 4. Reaching the company's databases: `MESH_EGRESS_ALLOW`

The air-gap denies every non-loopback destination. Declaring *which* databases
are in bounds is a second, narrower control:

```
MESH_EGRESS_ALLOW="10.20.0.0/16:5432,10.20.1.5:3306,db.corp.local:27017"
```

Each entry is an IP literal or a CIDR, optionally followed by `:<port>`. A
missing port means any port.

**The rules:**

- **Deny by default is preserved.** With the variable unset, nothing that is not
  loopback is reachable — exactly as before this control existed. An allowlist
  only ever widens what an operator wrote down, one line at a time.
- **The check runs on the resolved address, never on the name.** A name is
  resolved first and the resulting addresses are what get matched against the
  CIDRs. A name whose answer contains even one address outside every declared
  network is refused outright.
- **An unresolvable name is refused**, not treated as a pass. Failing to look a
  host up is not permission to reach it.
- **The port is part of the decision.** An entry declaring `:5432` does not open
  `:3306` on the same network.
- **Loopback is unaffected.** Local IPC, `localhost` and `auth.sqlite` keep
  working regardless of the allowlist.

### Why a name-based allowlist is not a boundary

A control that reads the name, checks it, and then lets the resolver run again
inside `connect()` leaves a window: an answer that changes between the check and
the connection passes the check and then lands somewhere never declared. That is
DNS rebinding, and it is the reason the check here is against the address.

**The residual, stated plainly.** This implementation resolves and checks, then
connects to the original host, so the connection performs its own resolution.
The check and the connection are therefore two lookups, not one. Two mitigations
are available without a redesign: declare **IP literals** wherever the network
allows it (then there is no second lookup at all), and note that a name whose
answer changes between the two lookups can still slip through.

Connecting to the *checked IP* instead would close the window completely, but it
changes what TLS sees: the driver would validate its certificate against an
address rather than the hostname. That trade-off is not resolved here, and
should be decided against a real driver before it is changed.

### Reporting

`GET /air-gap` and `status()` report the policy in effect, next to the air-gap
state, rather than only the variable's presence:

```json
{
  "air_gap_enforced": true,
  "egress_allow": ["10.20.0.0/16:5432", "db.corp.local:27017"],
  "egress_allowed_count": 3,
  "refusals": {"socket.connect": 12}
}
```

A refusal is a security signal, not noise: it is counted per vector and shown,
so an operator can tell "nothing was attempted" from "everything was refused".

---

## 5. What is deliberately not protected here

- **A privileged local user can edit the program's own files.** MESH_SILOS
  assumes the installation directory is as trusted as the binary in it.
- **The signed audit chain is tamper-*evident*, not tamper-proof.** Whoever can
  write the file can re-sign it. The screen says so rather than claiming
  custody it cannot provide.
- **SQL fixtures and fixtures in general are not a control.** They exist to make
  the product demonstrable; the UI says plainly that they are not your data.

---

## 6. Where the controls are written down, and why not here

This document models the attacker. It does not keep the numbers, and the reason
is the one this repository keeps re-learning: **a number duplicated in two
documents drifts in one of them.** So each control has exactly one home, and this
document links to it instead of restating it.

| Control | Where its claim lives | Why it is not modelled here |
| --- | --- | --- |
| The air-gap, vector by vector | root [`SECURITY.md`](../SECURITY.md) §Local-first, measured by `tools/_audit_air_gap_probe.py` | §3 above carries the same six-plus-four split because the design decision is about which vectors matter; the *list* is the policy's |
| Encryption at rest (the profile cache, AES-256-GCM) | root [`SECURITY.md`](../SECURITY.md) §Encryption at rest | It is an enforced control, not an assumption about the attacker. `/healthz/deep` reports the state it is actually in |
| Backup and restore, and the key that does not travel | root [`SECURITY.md`](../SECURITY.md) §Backup and restore | Availability is Art. 32(1)(c)/(d), a policy obligation |
| The data-root boundary, and that it binds the API and not the CLI | root [`SECURITY.md`](../SECURITY.md) §Where the data-root boundary applies | — |
| Read-only on user data, layer by layer | root [`SECURITY.md`](../SECURITY.md) §Read-only on user data | — |
| Which gates check any of this | root [`SECURITY.md`](../SECURITY.md) §Automated checks | — |
| **Reporting a vulnerability** | root [`SECURITY.md`](../SECURITY.md) §Reporting a vulnerability | A reporting channel in a file three directories down is a channel nobody finds |

The two documents are gated: both are in `tools/_verify_doc_citations.py`'s
`LIVE_DOCS` and in the same list in `tools/_verify_doc_numbers.py`, so every
anchor here resolves today and every quantity either matches a source or is
listed as unattributed. Neither gate can tell whether the *arguments* still hold,
which is what the table above is for: it names, per control, the one place where
the argument is maintained.
