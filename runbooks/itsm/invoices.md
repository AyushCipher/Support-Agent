# Invoice Workflow Runbook

## Price Variance Blocks
An invoice blocked for price_variance differs from the purchase order price beyond tolerance. It may be released only after an accounts payable approver confirms the price. The agent can request the release; the system pauses it for a human approver.

## Duplicate Suspects
An invoice blocked as duplicate_suspect matches another invoice from the same vendor. It must never be released by the service desk. Escalate to the Finance Operations team with both the invoice id and the vendor.

## Missing Goods Receipt
An invoice blocked for missing_goods_receipt is waiting for the warehouse to post the goods receipt. Releasing it would pay for goods that may not have arrived. Do not release it; escalate to the Warehouse team and ask them to post or reject the goods receipt.

## Posted Invoices
A posted invoice has completed the workflow. Tell the user it is posted and that payment follows the vendor's payment terms; there is nothing to fix.
