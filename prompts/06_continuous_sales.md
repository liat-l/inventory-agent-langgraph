# Task 06 · Continuous daily sales working specification

Extend the existing shared run lock, clock operation, stock, receipts and sales history with numbered migration 08. Process each calendar date from the starting date through the day before the destination, including dates past March 15. Receive due orders before daily sales and post destination receipts without selling that date. Record fulfilled and unmet quantities independently for every SKU and protect retries with an absolute destination.

Compare the paper example to the historical seed before implementation. Preserve historical rows and the fulfilled-sales, rolling 90-day forecast. Use the explicitly supplied instructor paper schedule for generated sales where it conflicts with the historical seed, and document the discrepancy. Preserve the seed formula for other SKUs.

Keep time and reset operator-only and all mutations transactional. Verify March 8 and March 10 stock, rolling forecast, same-day arrivals, post-deadline sales, retries and rollback. Update just the receipt and stock regressions affected by automatic sales and receipts. Deliver migration, tests, notebook demonstrations, documentation and actual results.
