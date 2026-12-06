---
id: ts-vireo-ecg-3-e47
type: troubleshooting
title: Vireo ECG-3 error E47
entity: vireo-ecg-3
status: approved
version: 1
effective_from: '2026-09-25'
owner: Customer Support Operations
source:
  doc: inbox/dev/d08-troubleshooting-ecg-3.md
  section: Error E47
approved_by: gold-fixture
languages:
- en
relations: []
facts:
- key: fault_code
  value: E47
  provenance: extracted
- key: meaning
  value: recorder could not sync to the gateway
  provenance: extracted
- key: escalate_to_service
  value: true
  provenance: extracted
- key: escalation_condition
  value: error repeats three times
  provenance: extracted
---

Error E47 on the Vireo ECG-3 means: the recorder could not sync to the Vireo Link gateway.

## Steps to fix E47 on the Vireo ECG-3

1. Move the recorder within 5 metres of the gateway.
2. Restart Bluetooth on the recorder.

## When to escalate E47

- If the error repeats three times, raise a service ticket: a service visit is needed.

Vireo Cardiac Systems and its products are fictional; this is synthetic data from okf-poc.
