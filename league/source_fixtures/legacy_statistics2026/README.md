# Legacy statistics source evidence

Six official 2026 Liberty League box scores reproduce nine batting lines that
were invalid in legacy game records. Their current parsed lines contain valid
extra-base totals. The manifest pins the complete batting values, including
Quinn McDonald's one hit and one home run on March 20.

The full official calendar response also preserves event 67921: its school name
is Wheaton (Mass.), while its athletics URL points to Wesleyan. Importers must
reject those conflicting school identities.

Responses retain their source URLs, original capture timestamps, and SHA-256
digests. Compressed bodies replay without network access through
`league.test_legacy_source_audit`.
