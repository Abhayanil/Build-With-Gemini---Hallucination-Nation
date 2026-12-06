---
id: ts-cardiora-pulse-3-e47
title: 'Cardiora Pulse-3 error E47: Upload failed'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/06-troubleshooting-pulse-3.md#Error E47
tags:
- okf
- troubleshooting
- cardiora-pulse-3
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-09-15'
facts:
  fault_code: E47
  meaning: an ECG study could not transfer to the Cardiora Hub or to cloud ingestion
  escalate_to_service: false
  escalate_when: the queued transfer still fails after a device restart and a pairing
    reset
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-pulse-3-e47.md
---

About: cardiora-pulse-3

Error E47 (Upload failed) on the Cardiora Pulse-3 means an ECG study could not transfer to the Cardiora Hub or to cloud ingestion.

## Steps to fix E47 on the Cardiora Pulse-3

1. Keep the Cardiora Pulse-3 within 10 metres of the Cardiora Hub, with Bluetooth on.
2. Check that the Cardiora Hub shows an active cellular or Wi-Fi link.
3. Retry the upload from the device queue; if offline, keep the study stored on the device.

## When to send an engineer for E47

- No service visit is needed. Book one only if the queued transfer still fails after a device restart and a pairing reset.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): E47
- meaning (meaning): an ECG study could not transfer to the Cardiora Hub or to cloud ingestion
- escalate to service (escalate_to_service): false
- escalate when (escalate_when): the queued transfer still fails after a device restart and a pairing reset
- valid from: 2026-09-15
