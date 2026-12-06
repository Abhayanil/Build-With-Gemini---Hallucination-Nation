---
id: ts-cardiora-pulse-12-e11
type: troubleshooting
title: 'Cardiora Pulse-12 error E11: Precordial lead fault'
entity: cardiora-pulse-12
status: approved
version: 1
effective_from: '2026-10-10'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/12-troubleshooting-pulse-12.md
  section: Error E11
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E11
  provenance: extracted
- key: meaning
  value: high impedance or loose placement on one or more chest leads (V1 to V6)
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: the fault stays on one channel after swapping the patient cable
  provenance: extracted
---

Error E11 (Precordial lead fault) on the Cardiora Pulse-12 means high impedance or loose placement on one or more chest leads (V1 to V6).

## Steps to fix E11 on the Cardiora Pulse-12

1. Check V1 to V6 chest electrode placement against the standard anatomical landmarks.
2. Wipe the skin with a prep pad and replace any dried or lifted chest electrodes.
3. Reseat the 12-lead trunk connector firmly in the Cardiora Pulse-12.

## When to send an engineer for E11

- No service visit is needed. Book one only if the fault stays on one channel after swapping the patient cable.

Cardiora Health and its products are fictional; this is synthetic test data.
