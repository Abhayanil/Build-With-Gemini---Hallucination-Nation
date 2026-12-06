---
id: ts-cardiora-hub-h29
type: troubleshooting
title: 'Cardiora Hub error H29: Buffer storage 90 percent full'
entity: cardiora-hub
status: approved
version: 1
effective_from: '2026-10-20'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/15-troubleshooting-hub-injection.md
  section: Error H29
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: H29
  provenance: extracted
- key: meaning
  value: the Cardiora Hub's offline ECG storage is 90 percent full
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: uploaded studies stay stuck in the local buffer after the network recovers
  provenance: extracted
---

Error H29 (Buffer storage 90 percent full) on the Cardiora Hub means the Cardiora Hub's offline ECG storage is 90 percent full.

## Steps to fix H29 on the Cardiora Hub

1. Check the Cardiora Hub's internet connection so queued studies can upload to Cardiora Read.
2. Connect it to a stable Wi-Fi network, or move it to a stronger 4G signal area.
3. Confirm the queue count drops as pending studies finish uploading.

## When to send an engineer for H29

- No service visit is needed. Book one only if uploaded studies stay stuck in the local buffer after the network recovers.

Cardiora Health and its products are fictional; this is synthetic test data.
