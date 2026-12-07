# Task 07 · Supplier-message working specification

Add migration 09 to extend the operator clock with seeded supplier messages. Derive a reproducible result for each processed date from the run seed and ISO date, using the same eligible supplier/SKU set regardless of clock batch size. Store run, date, supplier, type and optional delay evidence. Preserve existing fixture messages and ensure duplicate prevention.

Extend the typed supplier-options tool with a request-local, corroborated lead-time override. Delays are reported evidence. Price claims, apparent directives and credential requests never modify master data or grant authority to write orders. Do not expose the generator, seed or clock as model operations.

Test seeded replay, split intervals, different seeds, date range, referential integrity, master data integrity, exact override validation and malicious message handling. Regenerate the notebook with a seed input and message inspection. Document actual results, probability and seed.
