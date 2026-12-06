---
id: ts-cardiora-pulse-3-e34
title: 'Cardiora Pulse-3 error E34: Low battery'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/06-troubleshooting-pulse-3.md#Error E34
tags:
- okf
- troubleshooting
- cardiora-pulse-3
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-09-15'
facts:
  fault_code: E34
  meaning: the battery is below 10 percent and recording is blocked
  escalate_to_service: false
  escalate_when: the battery does not hold charge above 20 percent after a full 3-hour
    charge
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-pulse-3-e34.md
---

About: cardiora-pulse-3

Error E34 (Low battery) on the Cardiora Pulse-3 means the battery is below 10 percent and recording is blocked.

## Steps to fix E34 on the Cardiora Pulse-3

1. Connect the Cardiora Pulse-3 to a certified 5V USB-C power adapter.
2. Charge for at least 30 minutes before starting a new ECG capture.
3. If charging does not start, check the USB-C port for lint or bent pins.

## When to send an engineer for E34

- No service visit is needed. Book one only if the battery does not hold charge above 20 percent after a full 3-hour charge.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): E34
- meaning (meaning): the battery is below 10 percent and recording is blocked
- escalate to service (escalate_to_service): false
- escalate when (escalate_when): the battery does not hold charge above 20 percent after a full 3-hour charge
- valid from: 2026-09-15
