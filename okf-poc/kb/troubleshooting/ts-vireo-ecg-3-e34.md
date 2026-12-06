---
id: ts-vireo-ecg-3-e34
type: troubleshooting
title: Vireo ECG-3 error E34
entity: vireo-ecg-3
status: approved
version: 1
effective_from: '2026-09-25'
owner: Customer Support Operations
source:
  doc: inbox/dev/d08-troubleshooting-ecg-3.md
  section: Error E34
approved_by: gold-fixture
languages:
- en
relations: []
facts:
- key: fault_code
  value: E34
  provenance: extracted
- key: meaning
  value: battery critically low, recording will stop
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: battery_threshold_percent
  value: 5
  unit: percent
  provenance: extracted
---

Error E34 on the Vireo ECG-3 means: the battery has dropped below 5 percent and recording will stop.

## Steps to fix E34 on the Vireo ECG-3

1. Connect the USB-C charger.
2. Wait 10 minutes before resuming a recording.

## When to escalate E34

- No service visit is needed.

Vireo Cardiac Systems and its products are fictional; this is synthetic data from okf-poc.
