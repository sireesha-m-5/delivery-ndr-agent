# Discovery note

Sources: client brief and kick-off transcript in the pilot pack.

## Users
- **Customer** of a D2C brand whose COD parcel failed delivery. Replies in Hinglish (much of the north),
  Tamil (mostly Tamil Nadu), Hindi script (some older customers in UP and Bihar) or English. May be angry.
- **NDR desk** (40 people, Gurugram): calls from a spreadsheet; needs every chat visible and takeover.
- **Head of last-mile operations**: wants rescues and cost per rescued shipment.
- **Brands**: pay for each return, and will not accept promises made in their name.

## Today
About 18% of COD shipments raise an NDR. The desk reaches about 35% of those customers, usually after the
courier has already marked the parcel for return. Each RTO costs Rs 150-200 in freight.

## Success metrics (4 weeks, pilot brands)
| Metric | Definition | Target |
|---|---|---|
| RTO rate | RTO / COD shipments | 31% to below 24% |
| Re-attempt success | rescued parcels later delivered / rescued | above 70% |
| Time to resolve | median, NDR to outcome | under 2 hours |
| Time to contact | NDR to first message | under 30 minutes |
| Cost per rescue | (messaging + model) / rescued | under Rs 10 |
| Reply rate | replied / contacted (leading indicator) | measure in week 1 |

"Rescued" in the console means a next step was agreed. Re-attempt success and RTO need delivery status back
from the TMS, and a control group to credit the change to the agent. The console shows the average time to
resolve, not yet the median.

## Scope (5 days)
Five NDR reason codes plus the "not ordered" remark; web chat; four languages; re-attempt, address (with
pincode check), prepaid, RTO and opt-out write-backs; one reminder then hand to the desk; console; brand config.

## Not in scope
Real WhatsApp Business API and template approval, voice calls, collecting payment (the TMS sends the link),
refunds or discounts, more than one server, delivery-outcome attribution.

## Constraints and risks
| Risk | Mitigation |
|---|---|
| A retried reschedule puts a parcel in a courier's run twice | same Idempotency-Key on every retry |
| Webhook drops events | polling stays on; duplicates ignored |
| 30 requests/min per key; TMS returns 500s | limiter, backoff, pending-write retry; NDR records carry enough to start 50 chats from one request |
| Unusual phrasing is misread | confirm before every write; LLM fallback; human takeover |
| "Not ordered" is sometimes a family member's order | confirm once; if they insist, RTO without arguing |
| Phone or address reaches a third-party AI log | masking; address messages are never sent |
| Messaging after STOP | opt-out recorded locally and in the TMS before any further send |
| Kick-off says pincodes are often wrong | check serviceability; re-ask if the TMS rejects |

## Open questions for the client
1. Should an opt-out apply across brands for the same phone? (Now: per TMS key and phone.)
2. May the agent act without a yes if the customer never confirms? (Now: no.)
3. What should customers with no stated language get first? (Now: Tamil in Tamil Nadu cities, else English.)
