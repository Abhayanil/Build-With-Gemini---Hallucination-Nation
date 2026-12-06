---
id: ts-cardiora-hub-h29
title: 'Cardiora Hub error H29: Buffer storage 90 percent full'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/15-troubleshooting-hub-injection.md#Error H29
tags:
- okf
- troubleshooting
- cardiora-hub
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-10-20'
facts:
  fault_code: H29
  meaning: the Cardiora Hub's offline ECG storage is 90 percent full
  escalate_to_service: false
  escalate_when: uploaded studies stay stuck in the local buffer after the network
    recovers
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-hub-h29.md
---

About: cardiora-hub

Error H29 (Buffer storage 90 percent full) on the Cardiora Hub means the Cardiora Hub's offline ECG storage is 90 percent full.

## Steps to fix H29 on the Cardiora Hub

1. Check the Cardiora Hub's internet connection so queued studies can upload to Cardiora Read.
2. Connect it to a stable Wi-Fi network, or move it to a stronger 4G signal area.
3. Confirm the queue count drops as pending studies finish uploading.

## When to send an engineer for H29

- No service visit is needed. Book one only if uploaded studies stay stuck in the local buffer after the network recovers.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): H29
- meaning (meaning): the Cardiora Hub's offline ECG storage is 90 percent full
- escalate to service (escalate_to_service): false
- escalate when (escalate_when): uploaded studies stay stuck in the local buffer after the network recovers
- valid from: 2026-10-20
