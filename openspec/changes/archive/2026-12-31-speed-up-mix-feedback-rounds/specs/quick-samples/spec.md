# Spec Delta

## ADDED Requirements

### Requirement: Verification stays exact after speedups
Speed improvements to the tools used in a quick round SHALL NOT weaken exact read-back verification. Fixed waits MAY be replaced by polling that stops as soon as the expected state appears, provided the same timeout and failure behavior are kept.

#### Scenario: Polled wait
- **WHEN** a tool waits for a Logic window or value that appears before the previous fixed delay
- **THEN** the tool continues as soon as the state appears and still verifies the final value exactly
