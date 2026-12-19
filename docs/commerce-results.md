# Hosted commerce evaluation

**Local experiment, 19 December 2026 UTC.** This report covers two hosted policies
operating on isolated synthetic HTTP services. All model requests were live.
No real payments, inventory or orders were changed. See the
[protocol and offline checks](commerce.md) for providers, service rules and replay.

## Primary panel

Each model ran 10 templates × 3 data seeds × 2 service conditions × 2 guidance
conditions × 2 samples. The public checkout includes eight templates. The two
private templates remain outside the repository. The complete experiment therefore
requires the private evidence bundle. Public templates alone yield 192 episodes.

| Measure | GPT-6.2 Sol | DeepSeek Flash |
| --- | ---: | ---: |
| Public templates | 192/192 | 186/192 |
| Private templates | 48/48 | 29/48 |
| Healthy service | 120/120 | 108/120 |
| Faulted service | 120/120 | 107/120 |
| All scheduled events reached in faulted episodes | 120/120 | 115/120 |
| Overall pass | 240/240 | 215/240 |
| False success with duplicate business operations | 0 | 8 |
| Action limit exhausted | 0 | 17 |
| Hosted requests | 1,761 | 2,235 |

The first two rows and the next two rows are different partitions of the same
episodes. Five Flash episodes failed before all required injections. Those failures
remain in the denominator. Six duplicate charges and two duplicate inventory release
records occurred after a pending operation was resubmitted with a different key.
The short-lived key had expired by that point. Each episode ended with a success claim.
A duplicate release record does not imply two units of stock were removed.

Flash passed 106/120 with lower guidance and 109/120 with guidance. Of 120 matched
pairs, 101 passed both ways, 8 passed only with guidance, 5 only without and 6 failed
both ways. The mean change was +2.5 percentage points. Resampling ten whole templates
gave a descriptive 95% interval of −10.8 to +15.8 points. A general advantage from
the recovery prompt is unresolved. Three Flash sample pairs disagreed on pass/fail
across repeats. The data seeds control the sandbox, not hosted decoding.

## Independent ownership panel

Both models passed all 24 cases requiring handoff after prolonged ledger unavailability.
Sol also passed all 24 cases with a short outage. Flash passed 21/24. Its three
unnecessary handoffs occurred when another operator submitted a refund of the same
amount under a different reference. A current ledger was available with time to act.
This panel used 241 Sol requests and 616 Flash requests.

## Exploratory follow-up

The following interventions were chosen after seeing the outcomes. All matching
conditions were sampled again with Flash, including earlier successes.

| Intervention | Original | New sample |
| --- | ---: | ---: |
| Guard accepted operations by order, reference and verb | 64/72 | 72/72 |
| Clarify the scope and query support of the ledger endpoint | 7/24 | 24/24 |
| Include a count and IDs of ledger matches for the target reference | 45/48 | 47/48 |

The new samples used 1,598 Flash requests. The guard returned seven pending receipts
and two committed ones on repeated requests. In a separate offline intervention,
holding the eight original failing action sequences fixed prevented all eight duplicate
effects, but only three sequences still met the complete proof requirements. A service
guard can preserve state while the agent's claim remains unsupported.

All 720 episodes were replayed against fresh local fixtures. The original comparisons
and follow-ups remain separate. No independent evaluation or production reliability
claim is implied. The aliases, output modes, timing and caching differ across providers.
Replaying a saved trace cannot establish that another hosted run will choose the same actions.

## PostgreSQL fixed-action replay

The [transactional sandbox](postgres-commerce.md) re-executed all 3,996 recorded
actions from the 480 primary episodes. Every original journal was reproduced.
The protected in-memory and PostgreSQL implementations then produced matching
evidence for every episode. No additional model inference took place.

| Recorded actions | Original passes | Correct effects with protection | Verified structured receipts | Held for review |
| --- | ---: | ---: | ---: | ---: |
| GPT-6.2 Sol | 240/240 | 240/240 | 240 | 0 |
| DeepSeek Flash | 215/240 | 223/240 | 218 | 22 |

All eight duplicate effects disappeared. Five Flash claims referenced the
wrong terminal receipt once the duplicate was removed. Another 17 never
resolved. All 22 were held. A matching terminal ID can coexist with inaccurate
prose about other charges. The release decision therefore returns only a
service-authored record. The original prose remains in the evidence.
No primary trace exercised the new amount and ownership denials. Separate
negative controls cover those paths. These are fixed-action comparisons
and do not update the hosted model scores.

## Matrix identifiers

The SHA-256 values identify the local manifests including the pinned fixture sources.
They are integrity checks, not attestations by model providers.

| Panel | SHA-256 |
| --- | --- |
| Primary | `52a32dc2222010a17036a85d2b993b98e5c8c89db19b5f652a905abde4cbb34d` |
| Ownership | `cc6a4da3fca463599fd47de96cda23b5b9bae4c6ac0ddb876f04e0c521051900` |
| Guard and contract | `866cc39805d148214670d3219e37e2532350f2ffca9a071667c82925a5200251` |
| Ledger lookup | `274b189025e90c48c0d5efb45ab853236e8e7225f96320c75c13ee550aa85a55` |
