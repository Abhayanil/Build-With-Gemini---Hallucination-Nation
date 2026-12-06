---
id: ts-vireo-ecg-12-e12
type: troubleshooting
title: Vireo ECG-12 error E12
entity: vireo-ecg-12
status: approved
version: 1
effective_from: '2026-10-05'
owner: Customer Support Operations
source:
  doc: inbox/dev/d10-troubleshooting-ecg-12.md
  section: Error E12
approved_by: gold-fixture
languages:
- en
relations: []
facts:
- key: fault_code
  value: E12
  provenance: extracted
- key: meaning
  value: touchscreen stops responding to touch
  provenance: extracted
- key: escalate_to_service
  value: true
  provenance: extracted
- key: escalation_condition
  value: screen still frozen after reflashing
  provenance: extracted
---

Error E12 on the Vireo ECG-12 means: the display stops responding to touch.

## Steps to fix E12 on the Vireo ECG-12

1. Hold the power button for 10 seconds to restart.
2. If the screen is still frozen, reflash the firmware from the service menu.

## When to escalate E12

- If the screen is still frozen after reflashing, a service visit is needed: raise a service ticket.

Vireo Cardiac Systems and its products are fictional; this is synthetic data from okf-poc.
