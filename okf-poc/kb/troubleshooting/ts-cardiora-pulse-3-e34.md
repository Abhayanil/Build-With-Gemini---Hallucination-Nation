---
id: ts-cardiora-pulse-3-e34
type: troubleshooting
title: 'Cardiora Pulse-3 error E34: Low battery'
entity: cardiora-pulse-3
status: approved
version: 1
effective_from: '2026-09-15'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/06-troubleshooting-pulse-3.md
  section: Error E34
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E34
  provenance: extracted
- key: meaning
  value: the battery is below 10 percent and recording is blocked
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: the battery does not hold charge above 20 percent after a full 3-hour charge
  provenance: extracted
---

Error E34 (Low battery) on the Cardiora Pulse-3 means the battery is below 10 percent and recording is blocked.

## Steps to fix E34 on the Cardiora Pulse-3

1. Connect the Cardiora Pulse-3 to a certified 5V USB-C power adapter.
2. Charge for at least 30 minutes before starting a new ECG capture.
3. If charging does not start, check the USB-C port for lint or bent pins.

## When to send an engineer for E34

- No service visit is needed. Book one only if the battery does not hold charge above 20 percent after a full 3-hour charge.

Cardiora Health and its products are fictional; this is synthetic test data.
