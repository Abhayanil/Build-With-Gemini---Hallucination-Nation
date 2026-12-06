---
id: ts-cardiora-pulse-3-e47
type: troubleshooting
title: 'Cardiora Pulse-3 error E47: Upload failed'
entity: cardiora-pulse-3
status: approved
version: 1
effective_from: '2026-09-15'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/06-troubleshooting-pulse-3.md
  section: Error E47
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E47
  provenance: extracted
- key: meaning
  value: an ECG study could not transfer to the Cardiora Hub or to cloud ingestion
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: the queued transfer still fails after a device restart and a pairing reset
  provenance: extracted
---

Error E47 (Upload failed) on the Cardiora Pulse-3 means an ECG study could not transfer to the Cardiora Hub or to cloud ingestion.

## Steps to fix E47 on the Cardiora Pulse-3

1. Keep the Cardiora Pulse-3 within 10 metres of the Cardiora Hub, with Bluetooth on.
2. Check that the Cardiora Hub shows an active cellular or Wi-Fi link.
3. Retry the upload from the device queue; if offline, keep the study stored on the device.

## When to send an engineer for E47

- No service visit is needed. Book one only if the queued transfer still fails after a device restart and a pairing reset.

Cardiora Health and its products are fictional; this is synthetic test data.
