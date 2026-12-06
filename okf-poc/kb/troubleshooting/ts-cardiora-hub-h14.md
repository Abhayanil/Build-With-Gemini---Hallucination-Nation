---
id: ts-cardiora-hub-h14
type: troubleshooting
title: 'Cardiora Hub error H14: SIM card not detected'
entity: cardiora-hub
status: approved
version: 1
effective_from: '2026-10-20'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/15-troubleshooting-hub-injection.md
  section: Error H14
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: H14
  provenance: extracted
- key: meaning
  value: the Cardiora Hub cannot read the primary or secondary cellular SIM
  provenance: extracted
- key: escalate_to_service
  value: true
  provenance: extracted
- key: escalate_when
  value: neither SIM slot detects a SIM after testing with a known-working SIM
  provenance: extracted
---

Error H14 (SIM card not detected) on the Cardiora Hub means the Cardiora Hub cannot read the primary or secondary cellular SIM.

## Steps to fix H14 on the Cardiora Hub

1. Power off the Cardiora Hub before opening the SIM tray.
2. Reseat the Nano-SIM in slot 1 or slot 2 and check its orientation.
3. Power on the Cardiora Hub and check the cellular signal bars after 60 seconds.

## When to send an engineer for H14

- Yes, a service visit is needed if neither SIM slot detects a SIM after testing with a known-working SIM.

Cardiora Health and its products are fictional; this is synthetic test data.
